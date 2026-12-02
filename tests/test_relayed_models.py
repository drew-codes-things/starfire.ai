import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server_configs"))

from connection_health import models_in_answer

ENGINE = SimpleNamespace(id="engine1", provider="ollama")
OPENAI = SimpleNamespace(id="remote1", provider="openai")


def test_an_engine_connection_does_not_list_the_remote_copies_it_publishes():
    answer = {"models": [{"name": "qwen3:14b"}, {"name": "remote/starfire/qwen3-14b"},
                         {"name": "remote/remote-a/some-model"}, {"name": "hf.co/owner/Qwen3.6-35B-A3B-GGUF:UD-IQ4_XS"}]}
    ids = [model["id"] for model in models_in_answer(ENGINE, answer)]
    assert ids == ["qwen3:14b", "hf.co/owner/Qwen3.6-35B-A3B-GGUF:UD-IQ4_XS"]


def test_a_gateway_connection_keeps_a_model_whose_name_starts_with_remote():
    answer = {"data": [{"id": "remote/model"}, {"id": "plain"}]}
    ids = [model["id"] for model in models_in_answer(OPENAI, answer)]
    assert ids == ["remote/model", "plain"]


def test_names_that_only_look_like_remote_copies_stay_listed_on_an_engine_connection():
    near_misses = ["remote:latest", "remote-control:7b", "hf.co/remote/x:Q4"]
    answer = {"models": [{"name": name} for name in near_misses + ["remote/starfire/qwen3-14b"]]}
    ids = [model["id"] for model in models_in_answer(ENGINE, answer)]
    assert ids == near_misses


def test_the_engine_s_label_comes_with_its_models_and_odd_labels_are_left_out():
    answer = {"models": [{"name": "qwen3-14b-q4:latest", "label": "Qwen3 14B Q4"}, {"name": "plain:1b"},
                         {"name": "odd:1b", "label": ["x"]}, {"name": "long:1b", "label": "x" * 1000}]}
    labels = {model["id"]: model.get("label") for model in models_in_answer(ENGINE, answer)}
    assert labels == {"qwen3-14b-q4:latest": "Qwen3 14B Q4", "plain:1b": None, "odd:1b": None, "long:1b": None}


def test_a_label_the_brain_lists_comes_with_its_model():
    answer = {"data": [{"id": "arty/qwen3-14b-q4:latest", "label": "Qwen3 14B Q4"}, {"id": "Arty"},
                       {"id": "arty/plain:1b", "model": "plain:1b", "label": "plain:1b"}]}
    labels = {model["id"]: model.get("label") for model in models_in_answer(OPENAI, answer)}
    assert labels == {"arty/qwen3-14b-q4:latest": "Qwen3 14B Q4", "Arty": None, "arty/plain:1b": None}


def test_a_model_the_server_flags_as_restricted_keeps_the_flag_and_odd_flags_are_left_out():
    engine = {"models": [{"name": "odd-8b-ara-q4km:latest", "restricted": True}, {"name": "plain:1b", "restricted": False},
                         {"name": "text:1b", "restricted": "yes"}]}
    gateway = {"data": [{"id": "arty/odd-8b-ara-q4km:latest", "restricted": True}, {"id": "Arty"}]}
    assert {m["id"]: m.get("restricted") for m in models_in_answer(ENGINE, engine)} == \
        {"odd-8b-ara-q4km:latest": True, "plain:1b": None, "text:1b": None}
    assert {m["id"]: m.get("restricted") for m in models_in_answer(OPENAI, gateway)} == \
        {"arty/odd-8b-ara-q4km:latest": True, "Arty": None}
