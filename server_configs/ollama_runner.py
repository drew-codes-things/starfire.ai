from config import config
from main_model import main_model

SHIFTS_CONTEXT = False


def fixed_context(model: str) -> int:
    main = main_model()
    is_the_main = bool(main) and model == main
    own = config.num_ctx_for(model)
    return own if is_the_main and own > 0 else 0


def runner_options(model: str, options: dict | None) -> dict:
    own_window = config.num_ctx_for(model)
    window = {"num_ctx": own_window} if own_window else {}
    chosen = {**window, **(options or {})}
    fixed = fixed_context(model)
    return {**chosen, "num_ctx": fixed} if fixed else chosen


def for_runner(payload: dict) -> dict:
    options = runner_options(payload.get("model", ""), payload.get("options"))
    return {**payload, **({"options": options} if options else {}), "shift": SHIFTS_CONTEXT}
