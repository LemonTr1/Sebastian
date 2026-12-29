"""CLI命令行入口"""
import os

os.environ['http_proxy'] = ''
os.environ['https_proxy'] = ''
os.environ['all_proxy'] = ''

import select
import signal
import sys

from dotenv import load_dotenv, set_key
load_dotenv(override=True)

from src.utils.user_info import get_username
import typer
from src.logs.app_log import get_log
from src.utils.session_id_container import get_session_id_container
from pathlib import Path
import time
from datetime import datetime
import json
from src.utils.compaction_pipeline import compact_history, message_without_images
from src.utils.agent_mode import AGENT_MODE
from src.utils import console
from src.utils.completion_input import completing_input
from src.utils.interaction import TERMINAL_IO_LOCK
from src.utils.cron_job_manager import get_cron_job_manager
from src.utils.slash_commands import SLASH_COMMANDS

CRON_JOB_MANAGER = get_cron_job_manager()
logger = get_log()


def _divider() -> str:
    """固定长度的输出分隔线。"""
    return "-" * 60


def _input_prompt() -> str:
    if AGENT_MODE.is_plan():
        return "[PLAN]> "
    if AGENT_MODE.is_auto():
        return "[YOLO]> "
    return "> "


def _shorten(text: object, limit: int = 120) -> str:
    """把任意值压成单行短文本，避免命令输出被长 prompt/参数撑爆。"""
    value = str(text).replace("\n", " ").strip()
    if len(value) <= limit:
        return value
    return value[: limit - 3] + "..."


def _tool_summary(description: str, limit: int = 100) -> str:
    """从工具手册中提取第一行有效描述，跳过标题和 HITL 提示。"""
    for raw_line in description.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(("#", ">")):
            continue
        line = line.replace("**", "").replace("`", "").lstrip("- ").strip()
        if line:
            return _shorten(line, limit)
    return ""


def _print_cron_jobs() -> None:
    """打印所有已计划的定时任务。"""
    with CRON_JOB_MANAGER.cron_lock:
        jobs = sorted(CRON_JOB_MANAGER.scheduled_jobs.values(), key=lambda job: job.id)
    if not jobs:
        typer.echo(typer.style("当前没有定时任务", fg=typer.colors.YELLOW))
        return
    typer.echo(typer.style(f"定时任务（{len(jobs)}）：", fg=typer.colors.CYAN, bold=True))
    for job in jobs:
        mode = "持久化" if job.durable else "一次性"
        typer.echo(f"- {job.id}  [{job.cron}]  {mode}  {_shorten(job.prompt)}")
    typer.echo()


def _print_background_tasks() -> None:
    """打印所有当前仍在运行的后台任务。"""
    from src.utils.background_task_manager import get_background_task_manager

    tasks = get_background_task_manager().list_running_tasks()
    if not tasks:
        typer.echo(typer.style("当前没有正在运行的后台任务", fg=typer.colors.YELLOW))
        return
    typer.echo(typer.style(f"后台任务（{len(tasks)}）：", fg=typer.colors.CYAN, bold=True))
    for task in tasks:
        args = _shorten(json.dumps(task["tool_args"], ensure_ascii=False), 100)
        typer.echo(f"- {task['bg_id']}  {task['tool_name']}  {args}")
    typer.echo()


def _print_agent_tools() -> None:
    """打印主 Agent 可调用的工具及简要描述。"""
    from src.tools.tools_registry import get_tools_registry

    registry = get_tools_registry()
    tools, _ = registry.get_tools_for_agent("Brain_Agent")
    if not tools:
        typer.echo(typer.style("主 Agent 当前没有可用工具", fg=typer.colors.YELLOW))
        return

    rows = []
    for _, schema in tools:
        function = schema.get("function", {})
        name = function.get("name", "unknown")
        rows.append((name, function.get("description") or ""))

    typer.echo(typer.style(f"主 Agent 可用工具（{len(rows)}）：", fg=typer.colors.CYAN, bold=True))
    for name, description in sorted(rows):
        hitl = " [HITL]" if registry.is_hitl_tool(name) else ""
        summary = _tool_summary(description) or "(无描述)"
        typer.echo(f"- {name}{hitl}: {summary}\n")
    typer.echo()


def _print_help() -> None:
    """打印所有命令的用法。"""
    typer.echo(typer.style("可用命令：", fg=typer.colors.CYAN, bold=True))
    width = max(len(command) for command in SLASH_COMMANDS)
    for command, description in SLASH_COMMANDS.items():
        typer.echo(f"  {command:<{width}}  {description}")
    typer.echo()


def _stdin_pending() -> bool:
    """True if more bytes are already waiting (typical of a multi-line paste)."""
    if not sys.stdin.isatty():
        return False
    try:
        return bool(select.select([sys.stdin], [], [], 0)[0])
    except (OSError, ValueError):
        return False


def read_user_message(prompt: str) -> str:
    """读取一次用户输入：合并粘贴的额外行，并处理行尾 '\\' 续行。

    持全局终端锁：避免审批/提问与主 REPL 同时抢 stdin。
    """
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
            context = []
            with session_file.open("r", encoding="utf-8") as f:
                for line_number, line in enumerate(f, 1):
                    if not line.strip():
                        continue
                    try:
                        context.append(json.loads(line))
                    except json.JSONDecodeError:
                        #进程被强杀时可能留下半行 JSON，跳过即可，不影响前面的消息
                        logger.warning(f"跳过无法解析的会话行 {session_file}:{line_number}")

            repaired = _repair_tool_call_contract(context)
            if repaired != context:
                #补齐悬空 tool_call 后立刻写回，保证磁盘文件本身符合 OpenAI 契约
                context = repaired
                try:
                    _write_session_file(context, session_id)
                except Exception as e:
                    logger.error(f"修复会话文件失败 {session_file}：{e}")

            brain_agent.set_context(context)
            typer.echo(typer.style(f"已恢复会话：{session_id}", fg=typer.colors.WHITE, bold=True))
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

INTERRUPTED_TOOL_RESULT = (
    "[会话中断] 进程在该工具执行完成前被终止，未获得结果。"
    "请勿假设该调用成功，需要时重新调用。"
)


def _repair_tool_call_contract(context: list) -> list:
    """修复 OpenAI 消息契约：每个 tool_call 都必须有对应的 tool 响应。

    - assistant.tool_calls 后缺失的响应，按顺序补一条“中断”占位结果；
    - 找不到对应调用（或调用已配对）的孤立 tool 消息直接丢弃。
    返回新列表，不修改入参（缺失的 tool_call id 会就地补齐）。
    """
    repaired: list = []
    pending: list[str] = []
    seq = 0

    def flush_pending() -> None:
        nonlocal pending
        for call_id in pending:
            repaired.append({
                "role": "tool",
                "tool_call_id": call_id,
                "content": INTERRUPTED_TOOL_RESULT,
            })
        pending = []

    for message in context:
        role = message.get("role")

        if role == "tool":
            call_id = message.get("tool_call_id")
            if call_id and call_id in pending:
                pending.remove(call_id)
                repaired.append(message)
            else:
                logger.warning(f"会话修复：丢弃孤立 tool 消息 {call_id}")
            continue

        flush_pending()

        if role == "assistant":
            for call in message.get("tool_calls") or []:
                if not call.get("id"):
                    seq += 1
                    call["id"] = f"call_restore_{seq}"
            pending = [
                call["id"]
                for call in message.get("tool_calls") or []
                if call.get("id")
            ]

        repaired.append(message)

    flush_pending()
    return repaired


def _write_session_file(context: list, session_id: str):
    """原子写会话文件：先写临时文件再替换，进程被杀也不会留下半截 JSONL。"""
    session_file = AGENT_SESSION_DIR / f"{session_id}.jsonl"
    temp_file = session_file.with_name(
        f".{session_file.name}.{os.getpid()}.{time.time_ns()}.tmp"
    )

    try:
        #清空覆写（图片 base64 不落盘，替换为文本标记）
        with temp_file.open("w", encoding="utf-8") as f:
            for message in context:
                if message["role"] == "system":
                    continue
                f.write(json.dumps(message_without_images(message), ensure_ascii=False) + "\n")
        os.replace(temp_file, session_file)
    finally:
        if temp_file.exists():
            try:
                temp_file.unlink()
            except OSError:
                pass


def _checkpoint_session(context: list, session_id: str):
    """静默检查点：只落盘，不打印、不清理旧会话，供 AgentLoop 高频调用。"""
    try:
        _write_session_file(context, session_id)
    except Exception as e:
        logger.error(f"会话检查点保存失败：{e}")

#保存会话
def save_session(context: list, session_id: str):
    session_file = AGENT_SESSION_DIR / f"{session_id}.jsonl"

    try:
        _write_session_file(context, session_id)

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

def run_agent(user_text: str | None = None):
    """运行主Agent的入口：用户轮次与 cron 唤醒共用，整轮持 agent_lock。"""
    from src.hooks import hooks_registry
    from src.agents.brain_agent import brain_agent

    is_cron = user_text is None
    with CRON_JOB_MANAGER.agent_lock:
        #队列可能已被上一轮消费，空唤醒直接返回
        if is_cron and not CRON_JOB_MANAGER.has_pending_jobs():
            return

        #cron 唤醒时临时以 Build 运行，结束后恢复原模式
        prev_mode = AGENT_MODE.get()
        if is_cron and AGENT_MODE.is_plan():
            AGENT_MODE.set(AGENT_MODE.BUILD)

        thinking_open = False

        def on_reasoning(token: str):
            nonlocal thinking_open
            if not thinking_open:
                console.emit(
                    typer.style("Thinking...", fg=typer.colors.BRIGHT_BLACK),
                    allow_ansi=True,
                )
                thinking_open = True
            console.emit_reasoning_token("brain", token)

        def on_token(token: str):
            nonlocal thinking_open
            if thinking_open:
                console.flush_reasoning()
                console.emit(_divider())
                thinking_open = False
            console.emit_token("brain", token)

        try:
            brain_agent.run_stream(
                user_text,
                on_token=on_token,
                on_reasoning=on_reasoning,
            )
            console.flush_tokens()
            if thinking_open:
                console.flush_reasoning()
            console.emit(_divider())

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
            if is_cron:
                AGENT_MODE.set(prev_mode)

def _run_chat(session_id: str):
    """运行聊天模式"""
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
    _ = hooks_registry  # 保持 hooks 先于 brain_agent 的导入顺序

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

    #崩溃检查点：AgentLoop 每次追加消息后静默落盘，强杀最多丢最后一条消息
    def _checkpoint() -> None:
        _checkpoint_session(brain_agent.get_context(), session_id)

    brain_agent.set_context_listener(_checkpoint)

    def _save_and_exit() -> None:
        #补齐悬空 tool_call，保证保存下来的文件符合 OpenAI 消息契约
        context = _repair_tool_call_contract(brain_agent.get_context())
        brain_agent.set_context(context)
        save_session(context, session_id)

    def _handle_terminate(_signum, _frame) -> None:
        _save_and_exit()
        typer.echo(typer.style("\n收到终止信号，会话已保存", fg=typer.colors.YELLOW, bold=True))
        raise SystemExit(0)

    #SIGKILL 无法捕获，只能依赖上面的检查点；SIGTERM/SIGHUP 走优雅保存
    for _signal_name in ("SIGTERM", "SIGHUP"):
        if hasattr(signal, _signal_name):
            signal.signal(getattr(signal, _signal_name), _handle_terminate)

    #启动 cron 调度线程；待执行任务只在 REPL 轮次边界处理，避免打断终端输入
    CRON_JOB_MANAGER.start_scheduler()
    typer.echo()

    while True:
        try:
            _run_pending_cron_jobs()
        except KeyboardInterrupt:
            _save_and_exit()
            raise typer.Exit(code=0)
        try:
            question = read_user_message(_input_prompt())
        except (EOFError, KeyboardInterrupt):
            _save_and_exit()
            typer.echo(typer.style("\nBye", fg=typer.colors.BLUE, bold=True))
            raise typer.Exit(code=0)

        text = question.strip()
        cmd = text.lower()

        if cmd in ("/quit", "/exit"):
            typer.echo(typer.style("Bye", fg=typer.colors.BLUE, bold=True))
            with CRON_JOB_MANAGER.agent_lock:
                _save_and_exit()
            logger.info(f"{uname} 已成功保存会话并登出系统")
            raise typer.Exit(code=0)

        if cmd == "/compact":
            with CRON_JOB_MANAGER.agent_lock:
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
                    choice = input("选择思考强度（回车取消）：").strip()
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
                with CRON_JOB_MANAGER.agent_lock:
                    THINKING_STATE.set(option["level"])
                logger.info(f"{uname} 设置思考强度为 {option['level']}")
                typer.echo(typer.style(
                    f"思考强度已设置为：{option['label']}",
                    fg=typer.colors.GREEN, bold=True,
                ))
                break
            continue

        if cmd == "/plan":
            with CRON_JOB_MANAGER.agent_lock:
                AGENT_MODE.set(AGENT_MODE.PLAN)
            logger.info(f"{uname} 进入 Plan 模式")
            typer.echo(typer.style(
                "已进入 Plan 模式（只读规划），输入 /approvals 退出并执行",
                fg=typer.colors.CYAN, bold=True,
            ))
            continue

        if cmd == "/approvals":
            with CRON_JOB_MANAGER.agent_lock:
                AGENT_MODE.set(AGENT_MODE.BUILD)
            logger.info(f"{uname} 进入审批执行模式（Build）")
            typer.echo(typer.style(
                "已进入审批执行模式（Build，全部工具可用，危险操作需人工审批），输入 /plan 进入规划，/yolo 免审批",
                fg=typer.colors.CYAN, bold=True,
            ))
            continue

        if cmd == "/yolo":
            with CRON_JOB_MANAGER.agent_lock:
                AGENT_MODE.set(AGENT_MODE.AUTO)
            logger.info(f"{uname} 进入 YOLO 免审批模式（Auto）")
            typer.echo(typer.style(
                "已进入 YOLO 免审批模式（全部工具可用，所有工具调用不再人工审批，请谨慎使用），输入 /approvals 恢复审批",
                fg=typer.colors.CYAN, bold=True,
            ))
            continue

        if cmd == "/cron":
            _print_cron_jobs()
            continue

        if cmd == "/background":
            _print_background_tasks()
            continue

        if cmd == "/tools":
            _print_agent_tools()
            continue

        if cmd == "/help":
            _print_help()
            continue

        if not text:
            continue

        # 提交后补一条分割线，然后同步执行本轮（执行期间不读输入，HITL 可直接 input()）
        typer.echo(_divider())
        try:
            run_agent(question)
        except KeyboardInterrupt:
            #AgentLoop 中途 Ctrl+C：先落盘再退出，避免整轮对话丢失
            _save_and_exit()
            typer.echo(typer.style("\n已中断，会话已保存", fg=typer.colors.YELLOW, bold=True))
            raise typer.Exit(code=0)

def _run_pending_cron_jobs():
    """在 REPL 轮次边界执行已触发的 cron 任务，避免与终端输入/审批抢 stdin。"""
    if not CRON_JOB_MANAGER.has_pending_jobs():
        return
    try:
        run_agent()
    except Exception as e:
        logger.error(f"处理定时任务队列时出错: {str(e)}")


def _prompt_api_key_with_prefix(prompt: str, prefix_len: int = 3) -> str:
    """
    服务于--setup命令，用于API_KEY敏感内容的前3位明文显示，其余用*遮挡
    读取API_KEY，前缀明文回显，其余字符显示为*（POSIX平台逐字符读取）
    """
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

@app.command()
def daemon(
    host: str = typer.Option("127.0.0.1", "--host", help="监听地址"),
    port: int = typer.Option(8000, "--port", help="监听端口"),
):
    """以 Web 模式前台启动（Ctrl+C 退出）。"""
    from src.web.daemon import run_web

    run_web(host=host, port=port)


if __name__ == "__main__":
    app()
