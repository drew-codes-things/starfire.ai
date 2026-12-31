from __future__ import annotations

import re
from dataclasses import dataclass

_KNOWN_NON_TOOL_OLLAMA_PATTERNS = [
    "llama2", "tinyllama", "orca-mini", "phi:", "phi2", "vicuna", "wizard-vicuna",
    "gemma:2b", "gemma:7b", "codellama",
]

_MIN_RELIABLE_TOOL_PARAMS_B = 3.0
_FULL_TOOLSET_MIN_PARAMS_B = 12.0

NONE, CAREFUL, BASIC, FULL = "none", "careful", "basic", "full"
TOOL_TIERS = (NONE, CAREFUL, BASIC, FULL)

TOOLS_THAT_ONLY_LOOK_UP = ("search_web", "search_documents", "find_image")
CAREFUL_TIER_TOOLS = [*TOOLS_THAT_ONLY_LOOK_UP, "manage_memory", "manage_notes"]
BASIC_TIER_TOOLS = [
    "search_web", "search_documents", "manage_memory", "manage_notes",
    "find_image", "generate_image", "manage_tasks", "look_at_screen", "open_in_browser",
]
BASIC_TIER_MAX_TOOLS = 8

_PARAM_SIZE_RE = re.compile(r"(\d+(?:\.\d+)?)b(?![a-z0-9])")
_SMALL_PARAM_SIZE_RE = re.compile(r"(?<![\d.])(\d{3})m(?![a-z0-9])")
_MILLIONS_PER_BILLION = 1000

NOT_CHECKED_NOTE = ("{model} has not passed starfire's check yet, so it only looks things up, and anything it wants to change "
                    "waits for your approval.")
CHECKED_CAREFUL_NOTE = ("{model} did not pass all of starfire's check, so it only looks things up, and anything it wants to "
                        "change waits for your approval.")
CHAT_ONLY_NOTE = "{model} is too weak for tools by starfire's check, so it can only chat here."

@dataclass(frozen=True)
class ModelFacts:
    provider: str
    name: str
    has_own_tools: bool = False
    on_a_trusted_connection: bool = False
    params_b: float | None = None
    measured: str | None = None
    needs_no_other_check: bool = False

def _param_size_billions(model_id: str) -> float | None:
    name = (model_id or "").lower()
    match = _PARAM_SIZE_RE.search(name)
    if match:
        return float(match.group(1))
    small = _SMALL_PARAM_SIZE_RE.search(name)
    return float(small.group(1)) / _MILLIONS_PER_BILLION if small else None

def _known_sizes(facts: ModelFacts) -> list[float]:
    if facts.on_a_trusted_connection and facts.provider != "ollama":
        return []
    return [size for size in (facts.params_b, _param_size_billions(facts.name)) if size is not None]

def _tier_of_size(size_b: float) -> str:
    if size_b < _MIN_RELIABLE_TOOL_PARAMS_B:
        return NONE
    return BASIC if size_b < _FULL_TOOLSET_MIN_PARAMS_B else FULL

def _is_known_not_to_use_tools(facts: ModelFacts) -> bool:
    return facts.provider == "ollama" and any(pattern in facts.name.lower() for pattern in _KNOWN_NON_TOOL_OLLAMA_PATTERNS)

def tier_before_a_check(facts: ModelFacts) -> str | None:
    if _is_known_not_to_use_tools(facts):
        return NONE
    return min(map(_tier_of_size, _known_sizes(facts)), key=TOOL_TIERS.index, default=None)

def tool_tier(facts: ModelFacts) -> str:
    if facts.has_own_tools:
        return FULL
    earned = facts.measured or (FULL if facts.on_a_trusted_connection else CAREFUL)
    return min(tier_before_a_check(facts) or earned, earned, key=TOOL_TIERS.index)

def tools_for_tier(tier: str, enabled_builtin_tools: set[str]) -> set[str]:
    if tier == NONE:
        return set()
    if tier == CAREFUL:
        return enabled_builtin_tools & set(CAREFUL_TIER_TOOLS)
    if tier == BASIC:
        return {name for name in enabled_builtin_tools if name in BASIC_TIER_TOOLS}
    return set(enabled_builtin_tools)

def mcp_servers_for_tier(tier: str, server_ids: list[str]) -> list[str]:
    return [] if tier in (NONE, CAREFUL) else list(server_ids)

def tool_cap_for_tier(tier: str) -> int | None:
    return BASIC_TIER_MAX_TOOLS if tier == BASIC else None

def tier_description(tier: str) -> str:
    if tier == NONE:
        return "no tools (model is too small, did not pass the check or is known not to support tool-calling)"
    if tier == CAREFUL:
        return ("careful (not checked, or not passed): " + ", ".join(CAREFUL_TIER_TOOLS)
                + ", and every change waits for approval")
    if tier == BASIC:
        return (f"basic tool set (model under {_FULL_TOOLSET_MIN_PARAMS_B:g}B, also after a good check): "
                + ", ".join(BASIC_TIER_TOOLS) + f", at most {BASIC_TIER_MAX_TOOLS} tools in total")
    return "full tool set"

def note_for_a_member(facts: ModelFacts) -> str:
    tier = tool_tier(facts)
    if tier == NONE and facts.measured == NONE and tier_before_a_check(facts) != NONE:
        return CHAT_ONLY_NOTE.format(model=facts.name)
    if tier == CAREFUL:
        return (CHECKED_CAREFUL_NOTE if facts.measured else NOT_CHECKED_NOTE).format(model=facts.name)
    return ""
