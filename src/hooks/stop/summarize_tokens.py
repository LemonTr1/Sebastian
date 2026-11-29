from src.hooks.hooks_registry import get_hooks_registry
import typer
from datetime import datetime
from src.utils import ui_redraw
from src.utils.tokens_caculator import get_total_session_tokens

def summarize_tokens():
    now = datetime.now().strftime("%H:%M:%S")
    ui_redraw.emit(
        typer.style(
            f"[tokens: {get_total_session_tokens().accumulate_token()}]    [time: {now}]",
            fg=typer.colors.BRIGHT_BLACK,
        ),
        allow_ansi=True,
    )
    #清理
    get_total_session_tokens().clear()
    return None

#注册工具
get_hooks_registry().register_hook("Stop", summarize_tokens)
