"""CLI命令行入口"""
import os
import threading

os.environ['http_proxy'] = ''
os.environ['https_proxy'] = ''
os.environ['all_proxy'] = ''

import select
import sys

from dotenv import load_dotenv, set_key
load_dotenv(override=True)

from src.utils.user_info import get_username
try:
    import readline
    readline.parse_and_bind("set enable-bracketed-paste on")
    readline.parse_and_bind("set horizontal-scroll-mode off")
except ImportError:
    readline = None
import typer
from src.logs.app_log import get_log
from src.utils.session_id_container import get_session_id_container
from pathlib import Path
import time
from datetime import datetime
import json
from src.utils.compaction_pipeline import compact_history, message_without_images
from src.utils.agent_mode import AGENT_MODE
from src.utils import ui_redraw
from src.utils.interaction import (
    TERMINAL_IO_LOCK,
    sanitize,
    set_confirm_handler,
    set_question_handler,
)
from src.utils.wake_queue import WAKE_QUEUE
logger = get_log()

_PENDING_LOCK = threading.Lock()
_PENDING = None


def _divider() -> str:
    """固定长度的输出分隔线。"""
    return "-" * 60


class _PendingInteraction:
    """由 Agent 线程发起、由主输入循环回答的审批/提问。"""

    def __init__(self, kind: str, timeout: float, options: list | None = None):
        self.kind = kind
        self.timeout = timeout
        self.options = list(options or [])
        self.event = threading.Event()
        self.result = None


def _input_prompt() -> str:
    if AGENT_MODE.is_plan():
        return "[PLAN]> "
    if AGENT_MODE.is_auto():
        return "[YOLO]> "
    return "> "


def _format_pending_args(tool_args: dict | None) -> str:
    try:
        text = json.dumps(tool_args or {}, ensure_ascii=False, indent=2)
    except Exception:
        text = str(tool_args or {})
    text = sanitize(text)
    if len(text) > 1200:
        text = text[:1200] + "\n...(参数过长已截断)"
    return text


def _yellow(text: str) -> str:
    return typer.style(text, fg=typer.colors.YELLOW, bold=True) if text else text


def _emit_hitl(text: str = "") -> None:
    # allow_ansi=True：提示符活跃时 ui_redraw 默认会剥离 ANSI，导致审批块没有颜色
    ui_redraw.emit(_yellow(text), allow_ansi=True, nl=True)


def _request_confirm(tool_name, tool_args=None, timeout=None, agent_name=None) -> bool:
    """Agent 线程调用：打印审批块，等主输入循环把 y/n 写回。"""
    wait_seconds = timeout if timeout and timeout > 0 else 120
    pending = _PendingInteraction("confirm", wait_seconds)
    global _PENDING
    with _PENDING_LOCK:
        _PENDING = pending
    try:
        _emit_hitl("")
        _emit_hitl(f"[审批] {sanitize(agent_name or 'Agent')} 请求执行工具：{sanitize(tool_name)}")
        _emit_hitl(_divider())
        _emit_hitl(_format_pending_args(tool_args))
        _emit_hitl(_divider())
        _emit_hitl(f"回复 y 允许 / n 拒绝（{wait_seconds} 秒超时默认拒绝）")

        pending.event.wait(wait_seconds)
        with _PENDING_LOCK:
            if _PENDING is pending:
                _PENDING = None
        if pending.result is None:
            _emit_hitl("[审批] 超时，已拒绝")
            return False
        approved = bool(pending.result)
        _emit_hitl("[审批] 已允许" if approved else "[审批] 已拒绝")
        return approved
    finally:
        with _PENDING_LOCK:
            if _PENDING is pending:
                _PENDING = None


def _request_question(question, options=None, timeout=None) -> dict:
    """Agent 线程调用：打印提问块，等主输入循环写回答案。"""
    wait_seconds = timeout if timeout and timeout > 0 else 300
    opts = list(options or [])
    pending = _PendingInteraction("question", wait_seconds, opts)
    global _PENDING
    with _PENDING_LOCK:
        _PENDING = pending
    try:
        _emit_hitl("")
        _emit_hitl("[提问] Agent 需要你的回答：")
        _emit_hitl(_divider())
        _emit_hitl(sanitize(question))
        for index, option in enumerate(opts, 1):
            _emit_hitl(f"  {index}) {sanitize(option)}")
        _emit_hitl(f"回答（编号或文本，{wait_seconds} 秒超时）")

        pending.event.wait(wait_seconds)
        with _PENDING_LOCK:
            if _PENDING is pending:
                _PENDING = None
        if pending.result is None:
            _emit_hitl("[提问] 超时")
            return {
                "status": "timeout",
                "answer": None,
                "selected_option": None,
                "is_free_text": False,
                "error": "用户在等待时间内未作答",
            }
        return pending.result
    finally:
        with _PENDING_LOCK:
            if _PENDING is pending:
                _PENDING = None


def _resolve_pending(text: str) -> bool:
    """主输入循环调用：如果当前有审批/提问，返回 True 表示已消费本次输入。"""
    global _PENDING
    with _PENDING_LOCK:
        pending = _PENDING
    if pending is None:
        return False

    raw = (text or "").strip()
    if pending.kind == "confirm":
        lowered = raw.lower()
        if lowered in ("y", "yes"):
            pending.result = True
        elif lowered in ("n", "no"):
            pending.result = False
        else:
            typer.echo("请输入 y 允许，或 n 拒绝")
            return True
        pending.event.set()
        with _PENDING_LOCK:
            if _PENDING is pending:
                _PENDING = None
        return True

    if not raw:
        typer.echo("回答不能为空，请重新输入")
        return True

    selected = None
    is_free_text = True
    if pending.options and raw.isdigit():
        index = int(raw)
        if 1 <= index <= len(pending.options):
            selected = pending.options[index - 1]
            raw = selected
            is_free_text = False
    pending.result = {
        "status": "answered",
        "answer": raw,
        "selected_option": selected,
        "is_free_text": is_free_text,
        "error": None,
    }
    pending.event.set()
    with _PENDING_LOCK:
        if _PENDING is pending:
            _PENDING = None
    return True


# 注意：brain_agent / CRON_SCHEDULE / start_cron_scheduler / hooks_registry
# 不在模块顶层导入，而是在使用它们的函数内局部导入——
# brain_agent 导入即构造 OpenAI 客户端（无 .env 凭证会抛 OpenAIError），
# cron_schedule/hooks_registry 会级联拉起整条工具链（含 MCP server）。
# 惰性化后 `sebastian setup` / `--version` 等子命令无需凭证即可运行。
# （不能用模块级 __getattr__：它只对 cli.xxx 属性访问生效，函数体内的裸全局名查找不会触发。）


def _stdin_pending() -> bool:
    """True if more bytes are already waiting (typical of a multi-line paste)."""
    if not sys.stdin.isatty():
        return False
    try:
        return bool(select.select([sys.stdin], [], [], 0)[0])
    except (OSError, ValueError):
        return False


def read_user_message(prompt) -> str:
    """Read one user turn: drain pasted extra lines, honor trailing '\\' continuation.

    prompt 可以是字符串，也可以是每次渲染时重新求值的 callable。
    输入优先走 prompt_toolkit（斜杠命令实时补全）；非 TTY/未安装时回退 readline。
    粘贴的额外行与行尾 '\\' 续行逻辑保持不变。

    持全局终端锁：避免 cron/后台线程的终端降级提示与主 REPL 同时抢 stdin。
    """
    from src.utils.completion_input import completing_input

    with TERMINAL_IO_LOCK:
        lines = [completing_input(prompt)]
        while _stdin_pending():
            try:
                lines.append(completing_input())
            except EOFError:
                break
        while lines and lines[-1].endswith("\\"):
            lines[-1] = lines[-1][:-1]
            lines.append(completing_input("... "))
        return "\n".join(lines)


app = typer.Typer(no_args_is_help=False, help="AutomaticTaskAssistant")

AGENT_SESSION_DIR = Path.home() / ".sebastian" / "session"
SETTINGS = Path.home() / ".sebastian" / "settings.json"
DEFAULT_SETTINGS = Path(__file__).parent / "src" / "settings.json"

@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    version: bool = typer.Option(False, "--version", "-v", help="Show version and exit"),
    session_id: str = typer.Option(None, "--session", "-s", help="Use Session ID To Restore The Conversation")
):
    if version:
        typer.echo("Automatic Task Assistant V 0.2")
        raise typer.Exit(code=0)
    if ctx.invoked_subcommand is None:
        # 类似于：20260730-2346-a7f3
        if not session_id:
            session_id = datetime.now().strftime("%Y%m%d-%H%M") + "-" + hex(int(time.time()))[-4:]
        _run_chat(session_id)

#进入AgentLoop前还原上下文内容
def restore_context(session_id: str) -> str | None:
    from src.agents.brain_agent import brain_agent
    session_file = AGENT_SESSION_DIR / f"{session_id}.jsonl"
    #如果存在保存过的历史会话文件
    if session_file.is_file():
        try:
            with session_file.open("r", encoding="utf-8") as f:
                context = [json.loads(line) for line in f if line.strip()]
            brain_agent.set_context(context)
            typer.echo(typer.style(f"已恢复会话：{session_id}", fg=typer.colors.WHITE, bold=True))
        except json.JSONDecodeError as e:
            logger.error(f"错误：无法解析会话文件 {session_file}：{e}")
            typer.echo(typer.style(f"错误：无法解析会话文件 {session_file}：{e}", fg=typer.colors.RED, bold=True))
        except Exception as e:
            logger.error(f"恢复会话失败：{e}")
            typer.echo(typer.style(f"恢复会话失败：{e}", fg=typer.colors.RED, bold=True))

        return None

    #如果不存在该session_id,则重置session_id的值并返回
    session_id = datetime.now().strftime("%Y%m%d-%H%M") + "-" + hex(int(time.time()))[-4:]
    return session_id

def clear_session(keep: int = 10):
    #保留最近10个会话文件，删除旧的
    session_files = sorted(AGENT_SESSION_DIR.glob("*.jsonl"), key=lambda f: f.stat().st_mtime, reverse=True)
    if len(session_files) > keep:
        for old_file in session_files[keep:]:
            try:
                old_file.unlink()
                logger.info(f"已删除旧会话文件：{old_file}")
            except Exception as e:
                logger.error(f"删除旧会话文件失败 {old_file}：{e}")
                typer.echo(typer.style(f"删除旧会话文件失败 {old_file}：{e}", fg=typer.colors.RED, bold=True))

#保存会话
def save_session(context: list, session_id: str):
    session_file = AGENT_SESSION_DIR / f"{session_id}.jsonl"

    try:
        #清空覆写（图片 base64 不落盘，替换为文本标记）
        with session_file.open("w", encoding="utf-8") as f:
            for message in context:
                if message["role"] == "system":
                    continue
                f.write(json.dumps(message_without_images(message), ensure_ascii=False) + "\n")

        typer.echo(typer.style(f"会话已保存，使用：sebastian -s {session_id} 即可恢复会话", fg=typer.colors.WHITE, bold=True))
    except PermissionError:
        logger.error(f"错误：没有权限写入：{session_file}")
        typer.echo(typer.style(f"错误：没有权限写入：{session_file}", fg=typer.colors.RED, bold=True))
    except OSError as e:
        logger.error(f"错误：无法写入文件 {session_file}：{e}")
        typer.echo(typer.style(f"错误：无法写入文件 {session_file}：{e}", fg=typer.colors.RED, bold=True))
    except Exception as e:
        logger.error(f"保存会话失败：{e}")
        typer.echo(typer.style(f"保存会话失败：{e}", fg=typer.colors.RED, bold=True))

    #保留最近10个会话文件，删除旧的
    clear_session()

def _process_queues_once(brain_agent) -> bool:
    """处理一次收件箱中的 cron 事件；后台任务完成不唤醒，留给下一次用户轮次注入"""
    from src.hooks import hooks_registry
    from src.tools.toolkits.cron_schedule import CRON_SCHEDULE

    #只有 cron 触发唤醒；background 事件留在收件箱，等下一次用户输入时注入
    if "cron" not in WAKE_QUEUE.pending_kinds(brain_agent.inbox_id):
        return False
    #与用户轮次互斥：用户轮次持锁时本轮不执行，200ms 后重试
    if not CRON_SCHEDULE.agent_lock.acquire(blocking=False):
        return False
    try:
        #持锁二次检查：预检后事件可能已被用户 turn drain
        kinds = WAKE_QUEUE.pending_kinds(brain_agent.inbox_id)
        if "cron" not in kinds:
            return False

        logger.info("[queue processor] delivering scheduled starts")
        #cron 唤醒的终端提示：只展示任务 id 与描述，不打印后台任务日志
        for event in WAKE_QUEUE.peek(brain_agent.inbox_id, "cron"):
            ui_redraw.emit(
                typer.style(
                    f"\n> [cron trigger] {event.label or event.content}",
                    fg=typer.colors.GREEN,
                ),
                allow_ansi=True,
            )
        #定时任务在 Plan 模式下强制以 Build 模式运行（否则执行类工具被禁），执行完毕恢复原模式
        prev_mode = AGENT_MODE.get()
        if AGENT_MODE.is_plan():
            AGENT_MODE.set(AGENT_MODE.BUILD)

        thinking_open = False

        def on_reasoning(token: str):
            nonlocal thinking_open
            if not thinking_open:
                ui_redraw.emit(
                    typer.style("Thinking...", fg=typer.colors.BRIGHT_BLACK),
                    allow_ansi=True,
                )
                thinking_open = True
            ui_redraw.emit_reasoning_token("brain", token)

        def on_token(token: str):
            nonlocal thinking_open
            if thinking_open:
                ui_redraw.flush_reasoning()
                ui_redraw.emit(_divider())
                thinking_open = False
            ui_redraw.emit_token("brain", token)

        ui_redraw.emit(_divider())
        try:
            brain_agent.run_stream(None, on_token=on_token, on_reasoning=on_reasoning)
        finally:
            AGENT_MODE.set(prev_mode)

        ui_redraw.flush_tokens()
        if thinking_open:
            ui_redraw.flush_reasoning()
        ui_redraw.emit(_divider())

        #Stop钩子照常执行并显示统计（与用户轮次一致）
        result = hooks_registry.get_hooks_registry().trigger_hooks("Stop")
        if result is not None:
            logger.error(f"Stop钩子触发错误：{result}")
            typer.echo(typer.style(result, fg=typer.colors.RED, bold=True))
        typer.echo()
        return True
    except Exception as e:
        logger.error(f"Brain_Agent出现故障: {str(e)}")
        typer.echo(typer.style(f"Ops！Brain_Agent出现故障：{str(e)}", fg=typer.colors.RED, bold=True))
        return False
    finally:
        CRON_SCHEDULE.agent_lock.release()


def wake_queue_processor_loop():
    """agent_lock互斥锁保证与用户主线程并发执行"""
    from src.agents.brain_agent import brain_agent
    while True:
        time.sleep(0.2)
        _process_queues_once(brain_agent)


def _run_chat(session_id: str):
    ui_redraw.install()
    if sys.stdin.isatty() and sys.stdout.isatty():
        set_confirm_handler(_request_confirm)
        set_question_handler(_request_question)
    from src.config import API_KEY
    if not API_KEY:
        typer.echo(typer.style(
            "未检测到 API Key，请先运行 `sebastian setup` 完成模型配置",
            fg=typer.colors.RED, bold=True,
        ))
        raise typer.Exit(code=1)

    # hooks 必须先于 brain_agent 导入：agent_runner 第 8 行会级联触发 src/hooks/__init__，
    # 若 hooks 包在半初始化链中加载，钩子的注册顺序与失败处理都更脆弱；先导 hooks 可恢复
    # 旧版顶层导入时代的稳定顺序。
    from src.hooks import hooks_registry
    from src.agents.brain_agent import brain_agent
    from src.tools.toolkits.cron_schedule import CRON_SCHEDULE, start_cron_scheduler

    uname = get_username()
    logger.info(f"{uname} 登陆系统")
    typer.echo(
        typer.style(
            f"Welcome {uname}！",
            fg=typer.colors.BLUE,
            bold=True,
        )
    )

    # 初始化重要递归目录：~/.sebastian/session
    if not Path.is_dir(AGENT_SESSION_DIR):
        Path(AGENT_SESSION_DIR).mkdir(parents=True, exist_ok=True)

    #初始化用户配置文件
    if not SETTINGS.is_file():
        logger.info("未找到用户配置文件，将使用默认配置创建")
        try:
            with open(str(DEFAULT_SETTINGS), "r", encoding="utf-8") as f:
                default_settings = json.load(f)
            with open(str(SETTINGS), "w", encoding="utf-8") as f:
                json.dump(default_settings, f, ensure_ascii=False, indent=4)
            logger.info(f"已创建默认用户配置文件：{str(SETTINGS)}")
        except Exception as e:
            logger.error(f"创建默认用户配置文件失败：{e}")
            typer.echo(typer.style(f"创建默认用户配置文件失败：{e}", fg=typer.colors.RED, bold=True))

    # 根据session_id初始化上下文内容
    restored = restore_context(session_id)
    if restored is not None:
        session_id = restored

    get_session_id_container().set_session_id(session_id)

    #启动Scheduled Cron守护线程，在用户空闲时检查并运行定时任务
    start_cron_scheduler()
    threading.Thread(target=wake_queue_processor_loop, daemon=True).start()
    typer.echo(typer.style("\n> [queue processor] Successfully start",fg=typer.colors.GREEN, bold=True))
    logger.info("Queue Processor Loop Successfully start")
    typer.echo()

    agent_thread = None

    def run_agent(user_text: str):
        nonlocal agent_thread
        thinking_open = False
        try:
            with CRON_SCHEDULE.agent_lock:
                def on_reasoning(token: str):
                    nonlocal thinking_open
                    if not thinking_open:
                        ui_redraw.emit(
                            typer.style("Thinking...", fg=typer.colors.BRIGHT_BLACK),
                            allow_ansi=True,
                        )
                        thinking_open = True
                    ui_redraw.emit_reasoning_token("brain", token)

                def on_token(token: str):
                    nonlocal thinking_open
                    if thinking_open:
                        ui_redraw.flush_reasoning()
                        ui_redraw.emit(_divider())
                        thinking_open = False
                    ui_redraw.emit_token("brain", token)

                brain_agent.run_stream(
                    user_text,
                    on_token=on_token,
                    on_reasoning=on_reasoning,
                )
                ui_redraw.flush_tokens()
                if thinking_open:
                    ui_redraw.flush_reasoning()
                ui_redraw.emit(_divider())

                result = hooks_registry.get_hooks_registry().trigger_hooks("Stop")
                if result is not None:
                    logger.error(f"Stop钩子触发错误：{result}")
                    typer.echo(typer.style(result, fg=typer.colors.RED, bold=True))
                # 统计输出后空一行，再回到输入行
                typer.echo()
        except Exception as e:
            typer.echo(
                typer.style(
                    f"Ops！Brain_Agent出现故障：{str(e)}",
                    fg=typer.colors.RED,
                    bold=True,
                )
            )
            logger.error(f"Brain_Agent出现故障: {str(e)}")
        finally:
            agent_thread = None

    while True:
        if agent_thread is not None and not agent_thread.is_alive():
            agent_thread = None
        try:
            question = read_user_message(_input_prompt)
        except (EOFError, KeyboardInterrupt):
            typer.echo(typer.style("\nBye", fg=typer.colors.BLUE, bold=True))
            raise typer.Exit(code=0)

        text = question.strip()
        if _resolve_pending(text):
            continue
        if agent_thread is not None and agent_thread.is_alive():
            if text:
                typer.echo(typer.style(
                    "当前任务执行中，请等待完成",
                    fg=typer.colors.YELLOW,
                ))
            continue

        cmd = text.lower()

        if cmd in ("/quit", "/exit"):
            typer.echo(typer.style("Bye", fg=typer.colors.BLUE, bold=True))
            #保存对话历史；与队列线程的 Brain 运行互斥
            with CRON_SCHEDULE.agent_lock:
                session = brain_agent.get_context()
                save_session(session, session_id)
            logger.info(f"{uname} 已成功保存会话并登出系统")
            raise typer.Exit(code=0)

        if cmd == "/compact":
            with CRON_SCHEDULE.agent_lock:
                brain_agent.set_context(compact_history(brain_agent.get_context()))
            logger.info(f"{uname} 手动压缩历史对话")
            typer.echo(typer.style("已压缩历史对话", fg=typer.colors.GREEN, bold=True))
            continue

        if cmd == "/model":
            from src.config import BASE_URL, MODEL
            from src.utils.thinking import detect_provider, thinking_options
            from src.utils.thinking_state import THINKING_STATE

            provider = detect_provider(BASE_URL)
            if provider is None:
                typer.echo(typer.style(
                    "当前 BASE_URL 未识别厂商，无法设置思考强度",
                    fg=typer.colors.YELLOW, bold=True,
                ))
                continue

            options = thinking_options(provider, MODEL)
            current = THINKING_STATE.snapshot()
            typer.echo(typer.style(f"\n当前模型：{MODEL}", fg=typer.colors.CYAN, bold=True))
            for index, option in enumerate(options, 1):
                marker = "*" if option["level"] == current else " "
                text = f"{marker} {index}. {option['label']}"
                if option["available"]:
                    typer.echo(text)
                else:
                    typer.echo(typer.style(f"{text}（{option['note']}）", dim=True))

            while True:
                try:
                    choice = ui_redraw.gated_input("选择思考强度（回车取消）：").strip()
                except (EOFError, KeyboardInterrupt):
                    choice = ""
                if not choice:
                    typer.echo(typer.style("已取消", fg=typer.colors.YELLOW))
                    break
                if not choice.isdigit() or not (1 <= int(choice) <= len(options)):
                    typer.echo(typer.style("无效编号，请重新输入", fg=typer.colors.RED))
                    continue
                option = options[int(choice) - 1]
                if not option["available"]:
                    typer.echo(typer.style(f"无法选择：{option['note']}", fg=typer.colors.RED))
                    continue
                with CRON_SCHEDULE.agent_lock:
                    THINKING_STATE.set(option["level"])
                logger.info(f"{uname} 设置思考强度为 {option['level']}")
                typer.echo(typer.style(
                    f"思考强度已设置为：{option['label']}",
                    fg=typer.colors.GREEN, bold=True,
                ))
                break
            continue

        if cmd == "/plan":
            with CRON_SCHEDULE.agent_lock:
                AGENT_MODE.set(AGENT_MODE.PLAN)
            logger.info(f"{uname} 进入 Plan 模式")
            typer.echo(typer.style(
                "已进入 Plan 模式（只读规划），输入 /approvals 退出并执行",
                fg=typer.colors.CYAN, bold=True,
            ))
            continue

        if cmd == "/approvals":
            with CRON_SCHEDULE.agent_lock:
                AGENT_MODE.set(AGENT_MODE.BUILD)
            logger.info(f"{uname} 进入审批执行模式（Build）")
            typer.echo(typer.style(
                "已进入审批执行模式（Build，全部工具可用，危险操作需人工审批），输入 /plan 进入规划，/yolo 免审批",
                fg=typer.colors.CYAN, bold=True,
            ))
            continue

        if cmd == "/yolo":
            with CRON_SCHEDULE.agent_lock:
                AGENT_MODE.set(AGENT_MODE.AUTO)
            logger.info(f"{uname} 进入 YOLO 免审批模式（Auto）")
            typer.echo(typer.style(
                "已进入 YOLO 免审批模式（全部工具可用，所有工具调用不再人工审批，请谨慎使用），输入 /approvals 恢复审批",
                fg=typer.colors.CYAN, bold=True,
            ))
            continue

        if not text:
            continue

        # 提交后立即在输入行下方补一条分割线（此时线程可能还在等 agent_lock）
        typer.echo(_divider())
        agent_thread = threading.Thread(target=run_agent, args=(question,), daemon=True)
        agent_thread.start()


def _prompt_api_key_with_prefix(prompt: str, prefix_len: int = 3) -> str:
    """读取API_KEY，前缀明文回显，其余字符显示为*（POSIX平台逐字符读取）"""
    styled_prompt = typer.style(prompt, fg=typer.colors.CYAN, bold=True)

    if os.name != "posix" or not sys.stdin.isatty():
        # 非 POSIX 或 stdin 被管道/重定向时，退回通用隐藏输入
        return typer.prompt(prompt, hide_input=True)

    import termios
    import tty

    fd = sys.stdin.fileno()
    old_attrs = termios.tcgetattr(fd)
    buffer = []

    def repaint():
        visible = "".join(buffer[:prefix_len]) + "*" * max(0, len(buffer) - prefix_len)
        sys.stdout.write("\r" + styled_prompt + ": " + visible + " ")
        sys.stdout.flush()

    try:
        # 先进入raw模式再打印提示符，避免输入竞态（TCSAFLUSH会丢弃输入队列）
        tty.setraw(fd)
        sys.stdout.write(styled_prompt + ": ")
        sys.stdout.flush()
        while True:
            ch = sys.stdin.read(1)
            if ch in ("\r", "\n"):
                break
            if ch in ("\x7f", "\x08"):
                if buffer:
                    buffer.pop()
                    repaint()
                continue
            if ch == "\x03":
                raise KeyboardInterrupt
            if ch == "\x1b":
                continue
            if ch.isprintable():
                buffer.append(ch)
                repaint()
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old_attrs)
        sys.stdout.write("\n")
        sys.stdout.flush()

    return "".join(buffer)


@app.command()
def setup():
    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")

    if not os.path.isfile(env_path):
        with open(env_path, "w"):
            pass

    model = typer.prompt("请输入模型名称 MODEL")
    api_key = _prompt_api_key_with_prefix("请输入模型的API_KEY")
    base_url = typer.prompt("请输入模型的BASE_URL")

    set_key(env_path, "LLM_MODEL", model)
    set_key(env_path, "LLM_API_KEY", api_key)
    set_key(env_path, "LLM_BASE_URL", base_url)

    typer.echo("\n配置保存成功")
    typer.echo("思考强度默认中等；进入会话后用 /model 调整，setup 不设置思考强度。")


if __name__ == "__main__":
    app()
