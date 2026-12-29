"""Web 模式 Agent 运行管理：后台执行、HITL 交互与结果查询。"""
import hashlib
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

from src.logs.app_log import get_log
from src.utils.agent_mode import AGENT_MODE
from src.utils.exceptions import AgentCancelled
from src.utils.interaction import (
    DEFAULT_TIMEOUT,
    clear_interaction_handler,
    set_interaction_handler,
)
from src.web.service.web_session import (
    ensure_web_session,
    load_web_session_messages,
    repair_tool_call_contract,
    save_web_session_messages,
    sync_web_sessions,
)

logger = get_log()

ACTIVE_STATUSES = {"running", "waiting_approval"}
# 定时任务共用会话的固定 id：由常量派生，重启后仍指向同一会话
CRON_SESSION_ID = hashlib.md5(b"sebastian-web-cron").hexdigest()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class RunState:
    run_id: int
    session_id: str
    status: str = "running"
    error: str | None = None
    reply: str | None = None
    created_at: str = field(default_factory=_now_iso)
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)

    def to_dict(self) -> dict:
        return {
            "run_id": self.run_id,
            "session_id": self.session_id,
            "status": self.status,
            "error": self.error,
            "reply": self.reply,
        }


@dataclass
class InteractionState:
    id: int
    run_id: int
    session_id: str
    kind: str
    tool_name: str
    payload: dict
    status: str = "pending"
    decision: str | None = None
    response: str | None = None
    created_at: str = field(default_factory=_now_iso)
    event: threading.Event = field(default_factory=threading.Event, repr=False)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "run_id": self.run_id,
            "session_id": self.session_id,
            "kind": self.kind,
            "tool_name": self.tool_name,
            "payload": self.payload,
            "status": self.status,
            "decision": self.decision,
            "response": self.response,
            "created_at": self.created_at,
        }


class _WebInteractionHandler:
    """运行线程内的 HITL 处理器：把审批/提问变成 interaction 并阻塞等待。"""

    def __init__(self, manager: "RunManager", run: RunState):
        self.manager = manager
        self.run = run

    def approve(
        self,
        tool_name: str,
        tool_args: dict,
        timeout: float | None = DEFAULT_TIMEOUT,
        agent_name: str | None = None,
    ) -> bool:
        wait = DEFAULT_TIMEOUT if timeout is None else timeout
        item = self.manager.create_interaction(
            self.run,
            kind="approval",
            tool_name=tool_name,
            payload={"tool_args": tool_args or {}, "agent_name": agent_name},
        )
        resolved = item.event.wait(wait)
        with self.manager._lock:
            self._resume_run_locked()
            if not resolved:
                item.status = "timeout"
        return resolved and item.status == "allowed"

    def question(
        self,
        question: str,
        options: list,
        timeout: float | None = DEFAULT_TIMEOUT,
    ) -> dict:
        wait = DEFAULT_TIMEOUT if timeout is None else timeout
        item = self.manager.create_interaction(
            self.run,
            kind="question",
            tool_name="question",
            payload={"question": question, "options": list(options or [])},
        )
        resolved = item.event.wait(wait)
        with self.manager._lock:
            self._resume_run_locked()
            if not resolved:
                item.status = "timeout"
                return {
                    "status": "timeout",
                    "answer": None,
                    "selected_option": None,
                    "is_free_text": False,
                    "error": f"用户 {wait:g} 秒内未作答",
                }
            if item.status == "cancelled":
                return {
                    "status": "cancelled",
                    "answer": None,
                    "selected_option": None,
                    "is_free_text": False,
                    "error": "用户中断了回答",
                }
            answer = item.response
            selected = answer if answer in (options or []) else None
            return {
                "status": "answered",
                "answer": answer,
                "selected_option": selected,
                "is_free_text": selected is None,
                "error": None,
            }

    def _resume_run_locked(self) -> None:
        if self.run.status == "waiting_approval":
            self.run.status = "running"


class RunManager:
    def __init__(self):
        self._lock = threading.RLock()
        self._runs: dict[int, RunState] = {}
        self._interactions: dict[int, InteractionState] = {}
        self._next_run_id = 1
        self._next_interaction_id = 1
        self._active_run_id: int | None = None
        self._cron_thread: threading.Thread | None = None

    # ---------- 查询 ----------
    def is_active(self) -> bool:
        with self._lock:
            return self._is_active_locked()

    def is_session_active(self, session_id: str) -> bool:
        """该会话是否有运行正在执行"""
        with self._lock:
            if not self._is_active_locked():
                return False
            run = self._runs.get(self._active_run_id)
            return bool(run is not None and run.session_id == session_id)

    def get_run(self, run_id: int) -> dict | None:
        with self._lock:
            run = self._runs.get(run_id)
            return run.to_dict() if run is not None else None

    def get_active_run(self, session_id: str) -> dict | None:
        """返回指定会话正在执行的运行（用于刷新/打开会话后恢复审批卡片）"""
        with self._lock:
            if not self._is_active_locked():
                return None
            run = self._runs.get(self._active_run_id)
            if run is None or run.session_id != session_id:
                return None
            return run.to_dict()

    def get_interactions(self, run_id: int) -> list[dict] | None:
        with self._lock:
            if run_id not in self._runs:
                return None
            return [
                item.to_dict()
                for item in self._interactions.values()
                if item.run_id == run_id
            ]

    # ---------- 发起运行 ----------
    def start_run(self, session_id: str, prompt: str) -> RunState | None:
        """创建运行并启动后台线程；已有运行在执行中时返回 None"""
        with self._lock:
            if self._is_active_locked():
                return None
            run = RunState(run_id=self._next_run_id, session_id=session_id)
            self._next_run_id += 1
            self._runs[run.run_id] = run
            self._active_run_id = run.run_id

        thread = threading.Thread(
            target=self._execute_run,
            args=(run, prompt),
            name=f"web-run-{run.run_id}",
            daemon=True,
        )
        thread.start()
        return run

    # ---------- 定时任务 ----------
    def start_cron_worker(self) -> None:
        """启动 Web 模式的 cron 消费线程（幂等）"""
        with self._lock:
            if self._cron_thread is not None and self._cron_thread.is_alive():
                return
            thread = threading.Thread(
                target=self._cron_loop,
                name="web-cron-worker",
                daemon=True,
            )
            self._cron_thread = thread
        thread.start()

    def _cron_loop(self) -> None:
        from src.utils.cron_job_manager import get_cron_job_manager

        cron_manager = get_cron_job_manager()
        while True:
            time.sleep(1)
            try:
                if cron_manager.has_pending_jobs():
                    self.start_cron_run()
            except Exception as exc:
                logger.error(f"Web 定时任务调度失败：{exc}")

    def start_cron_run(self) -> RunState | None:
        """把已触发的 cron 任务作为无输入运行执行；当前有运行或队列为空时返回 None"""
        from src.utils.cron_job_manager import get_cron_job_manager

        if not get_cron_job_manager().has_pending_jobs():
            return None
        ensure_web_session(CRON_SESSION_ID)
        with self._lock:
            if self._is_active_locked():
                return None
            run = RunState(run_id=self._next_run_id, session_id=CRON_SESSION_ID)
            self._next_run_id += 1
            self._runs[run.run_id] = run
            self._active_run_id = run.run_id

        thread = threading.Thread(
            target=self._execute_run,
            args=(run, None),
            name=f"web-run-{run.run_id}",
            daemon=True,
        )
        thread.start()
        return run

    def cancel_run(self, run_id: int) -> tuple[dict | None, str | None]:
        """请求中断运行：设置取消标记并唤醒等待中的交互；已结束的运行幂等返回"""
        with self._lock:
            run = self._runs.get(run_id)
            if run is None:
                return None, "not_found"
            if run.status in ACTIVE_STATUSES:
                run.cancel_event.set()
                for item in self._interactions.values():
                    if item.run_id == run_id and item.status == "pending":
                        item.status = "cancelled"
                        item.event.set()
            return {"run_id": run.run_id, "status": run.status}, None

    # ---------- 交互 ----------
    def create_interaction(
        self,
        run: RunState,
        kind: str,
        tool_name: str,
        payload: dict,
    ) -> InteractionState:
        with self._lock:
            item = InteractionState(
                id=self._next_interaction_id,
                run_id=run.run_id,
                session_id=run.session_id,
                kind=kind,
                tool_name=tool_name,
                payload=payload,
            )
            self._next_interaction_id += 1
            self._interactions[item.id] = item
            if run.status in ACTIVE_STATUSES:
                run.status = "waiting_approval"
            return item

    def resolve_interaction(
        self,
        interaction_id: int,
        decision: str,
        answer: str | None,
    ) -> tuple[dict | None, str | None]:
        with self._lock:
            item = self._interactions.get(interaction_id)
            if item is None:
                return None, "not_found"
            allowed = ("allow", "deny") if item.kind == "approval" else ("answer",)
            if decision not in allowed:
                return None, "mismatch"
            if item.status != "pending":
                return item.to_dict(), None

            answer_text = None
            if decision == "answer":
                answer_text = (answer or "").strip()
                if not answer_text:
                    return None, "empty_answer"

            if decision == "allow":
                item.status = "allowed"
            elif decision == "deny":
                item.status = "denied"
            else:
                item.status = "answered"
            item.decision = decision
            item.response = answer_text
            item.event.set()
            return item.to_dict(), None

    # ---------- 内部 ----------
    def _is_active_locked(self) -> bool:
        if self._active_run_id is None:
            return False
        run = self._runs.get(self._active_run_id)
        if run is None or run.status not in ACTIVE_STATUSES:
            self._active_run_id = None
            return False
        return True

    def _checkpoint(self, session_id: str, brain_agent) -> None:
        try:
            save_web_session_messages(session_id, brain_agent.get_context())
        except Exception as exc:
            logger.error(f"Web 会话检查点失败：{exc}")

    def _cancel_pending_interactions(self, run_id: int) -> None:
        with self._lock:
            for item in self._interactions.values():
                if item.run_id == run_id and item.status == "pending":
                    item.status = "cancelled"
                    item.event.set()

    def _execute_run(self, run: RunState, prompt: str | None) -> None:
        """prompt 为 None 表示为 cron 唤醒运行（run_stream 会消费定时任务队列）"""
        handler = _WebInteractionHandler(self, run)
        brain_agent = None
        context_ready = False
        prev_mode = None
        try:
            # 与 CLI 一致：cron 唤醒时临时以 Build 模式运行，结束后恢复原模式
            if prompt is None and AGENT_MODE.is_plan():
                prev_mode = AGENT_MODE.get()
                AGENT_MODE.set(AGENT_MODE.BUILD)
            # 与 CLI 相同的导入顺序：hooks 必须先于 brain_agent
            from src.hooks import hooks_registry  # noqa: F401
            from src.agents.brain_agent import brain_agent
            from src.tools.toolkits.todo_manager import todo
            from src.utils.session_id_container import get_session_id_container

            get_session_id_container().set_session_id(run.session_id)
            todo().reset()

            history = load_web_session_messages(run.session_id) or []
            repaired = repair_tool_call_contract(history)
            if repaired != history:
                logger.warning(f"Web 会话 {run.session_id} 存在悬空 tool_call，已自动修复")
                save_web_session_messages(run.session_id, repaired)
            brain_agent.set_context(repaired)
            # 用户输入写入上下文后 run_stream 会立即触发该监听器落盘；
            # 之后助手消息、工具结果同样逐次检查点保存，与 CLI 一致
            brain_agent.set_context_listener(
                lambda: self._checkpoint(run.session_id, brain_agent)
            )
            context_ready = True
            set_interaction_handler(handler)

            brain_agent.run_stream(prompt, cancel_check=run.cancel_event.is_set)
            reply = brain_agent.last_reply or ""
            if not reply:
                raise RuntimeError("Agent 未返回有效回复")

            # 先落盘再标 completed，前端看到完成时 jsonl 已包含最终回复
            save_web_session_messages(run.session_id, brain_agent.get_context())
            sync_web_sessions()

            with self._lock:
                run.reply = reply
                run.status = "completed"
        except AgentCancelled:
            logger.info(f"Web 运行已中断 [run={run.run_id}]")
            with self._lock:
                run.status = "cancelled"
        except Exception as exc:
            logger.error(f"Web 运行失败 [run={run.run_id}]: {exc}")
            with self._lock:
                run.error = str(exc)
                run.status = "failed"
        finally:
            if prev_mode is not None:
                AGENT_MODE.set(prev_mode)
            clear_interaction_handler()
            if brain_agent is not None:
                try:
                    brain_agent.set_context_listener(None)
                except Exception:
                    pass
                if context_ready:
                    try:
                        context = repair_tool_call_contract(brain_agent.get_context())
                        save_web_session_messages(run.session_id, context)
                        sync_web_sessions()
                    except Exception as exc:
                        logger.error(f"Web 会话保存失败：{exc}")
            self._cancel_pending_interactions(run.run_id)
            with self._lock:
                if self._active_run_id == run.run_id:
                    self._active_run_id = None


RUN_MANAGER = RunManager()
