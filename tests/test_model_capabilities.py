import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))

import model_capabilities as caps


def tier(provider, name, **known):
    return caps.tool_tier(caps.ModelFacts(provider, name, **known))


def test_tiers_follow_parameter_count_for_ollama():
    def passed(provider, name):
        return tier(provider, name, measured="full")
    assert passed("ollama", "qwen2.5:1.5b") == "none"
    assert passed("ollama", "llama3.2:3b") == "basic"
    assert passed("ollama", "qwen2.5-coder:7b") == "basic"
    assert passed("ollama", "qwen3:14b") == "full"
    assert passed("ollama", "gemma3:27b") == "full"
    assert passed("ollama", "codellama:34b") == "none"


def test_a_size_is_only_a_claim_until_the_check_has_passed_but_it_still_lowers():
    assert tier("ollama", "qwen2.5:1.5b") == "none"
    assert tier("ollama", "codellama:34b") == "none"
    for name in ("llama3.2:3b", "qwen2.5-coder:7b", "qwen3:14b", "gemma3:27b", "huge-400b"):
        assert tier("ollama", name) == tier("openai", name) == "careful"
    assert tier("openai", "house", params_b=70.0) == "careful" and tier("openai", "house-70b", params_b=0.8) == "none"


def test_each_level_gives_only_what_the_next_one_gives_too():
    everything = {*caps.CAREFUL_TIER_TOOLS, *caps.BASIC_TIER_TOOLS, "run_shell", "deep_research", "manage_email"}
    given = [caps.tools_for_tier(level, everything) for level in caps.TOOL_TIERS]
    assert all(lower < higher for lower, higher in zip(given, given[1:]))


@pytest.mark.parametrize("provider", ["ollama", "openai", "anthropic", ""])
def test_a_model_nothing_is_known_about_is_careful_whatever_its_connection_calls_itself(provider):
    assert tier(provider, "mystery-model") == "careful"


def test_official_hosted_connections_always_get_everything():
    assert tier("openai", "gpt-4o-mini", on_a_trusted_connection=True) == "full"
    assert tier("anthropic", "claude-3-haiku", on_a_trusted_connection=True) == "full"
    assert tier("openai", "small-1b", on_a_trusted_connection=True) == "full"


def test_a_model_on_an_added_address_follows_its_size_like_a_local_one():
    assert tier("openai", "tiny-0.8b-instruct") == "none"
    assert tier("openai", "some-7b-instruct", measured="full") == "basic"
    assert tier("openai", "some-27b-instruct", measured="full") == "full"
    assert tier("openai", "smollm-360m") == "none"


def test_the_servers_own_parameter_count_counts_before_the_name():
    assert tier("ollama", "house-model", params_b=0.8) == "none"
    assert tier("ollama", "house-model", params_b=8.0, measured="full") == "basic"
    assert tier("ollama", "house-model", params_b=27.0, measured="full") == "full"
    assert tier("ollama", "house-model-70b", params_b=0.8) == "none"


@pytest.mark.parametrize("measured", ["none", "careful"])
def test_a_size_never_raises_a_model_above_what_was_measured(measured):
    assert tier("ollama", "big-70b", measured=measured) == measured
    assert tier("ollama", "house-model", params_b=70.0, measured=measured) == measured
    assert tier("openai", "gpt-4o", on_a_trusted_connection=True, measured=measured) == measured


def test_a_passed_check_lifts_an_unknown_model_but_not_a_small_one():
    assert tier("ollama", "mystery-model", measured="full") == "full"
    assert tier("ollama", "small-7b", measured="full") == "basic"
    assert tier("ollama", "tiny-1b", measured="full") == "none"


def test_a_model_with_its_own_tools_keeps_everything():
    assert tier("ollama", "Arty", has_own_tools=True, measured="none") == "full"


def test_basic_tier_keeps_only_simple_tools_and_caps_the_count():
    enabled = {"search_web", "run_shell", "manage_email", "manage_notes", "deep_research", "find_image"}
    assert caps.tools_for_tier("basic", enabled) == {"search_web", "manage_notes", "find_image"}
    assert caps.tools_for_tier("full", enabled) == enabled
    assert caps.tools_for_tier("none", enabled) == set()
    assert caps.tool_cap_for_tier("basic") == caps.BASIC_TIER_MAX_TOOLS
    assert caps.tool_cap_for_tier("full") is None
    assert "basic tool set" in caps.tier_description("basic") and "after a good check" in caps.tier_description("basic")


def test_a_careful_model_gets_no_tool_that_runs_sends_or_reaches_out_and_no_connected_server():
    enabled = {"search_web", "run_shell", "run_python", "manage_email", "manage_notes", "look_at_screen", "open_in_browser",
               "control_my_pc", "manage_tasks", "manage_files", "generate_image"}
    assert caps.tools_for_tier("careful", enabled) == {"search_web", "manage_notes"}
    assert caps.mcp_servers_for_tier("careful", ["files"]) == [] == caps.mcp_servers_for_tier("none", ["files"])
    assert caps.mcp_servers_for_tier("basic", ["files"]) == ["files"] == caps.mcp_servers_for_tier("full", ["files"])


def test_the_banner_line_is_one_plain_line_for_the_careful_and_the_failed_only():
    careful = caps.note_for_a_member(caps.ModelFacts("ollama", "house"))
    half_passed = caps.note_for_a_member(caps.ModelFacts("ollama", "house", measured="careful"))
    failed = caps.note_for_a_member(caps.ModelFacts("ollama", "house", measured="none"))
    assert "has not passed" in careful and "did not pass all" in half_passed and "only chat" in failed
    assert all(note.startswith("house ") and "\n" not in note for note in (careful, half_passed, failed))
    for known in ({"params_b": 7.0, "measured": "full"}, {"params_b": 1.0}, {"measured": "full"}, {"on_a_trusted_connection": True}):
        assert caps.note_for_a_member(caps.ModelFacts("ollama", "house", **known)) == ""
