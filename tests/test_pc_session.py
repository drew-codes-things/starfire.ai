import asyncio
import os
import sys

import pytest
from fastapi import HTTPException

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import arty_devices
import pc_session
import routes
import test_auto_model_routes
from chat_stream import _sse_line

app = test_auto_model_routes.app
endpoint = test_auto_model_routes.endpoint
model_server = test_auto_model_routes.model_server

PC_MODEL = "pc-only-model:latest"
HOLDER = "starfire-chat-1"


class FakeClock:
    def __init__(self):
        self.now = 500.0

    def __call__(self) -> float:
        return self.now


class FakeArty:
    def __init__(self, leased=True, failure=None, outcomes=()):
        self.leased = leased
        self.failure = failure
        self.outcomes = list(outcomes)
        self.told = []

    async def __call__(self, holder, state, model):
        self.told.append(state)
        outcome = self.outcomes.pop(0) if self.outcomes else self.failure
        if isinstance(outcome, Exception):
            raise outcome
        return self.leased if outcome is None else outcome


@pytest.fixture(autouse=True)
def arty_is_set_up(monkeypatch):
    monkeypatch.setattr(arty_devices, "missing_setup", lambda: "")


SILENCE = "silence"
TICK = 0.01


def reply_of(events, clock=None, every=0.0):
    async def chunks():
        for event in events:
            if clock is not None:
                clock.now += every
            if event == SILENCE:
                clock.now += pc_session.RENEW_EVERY_SECONDS
                await asyncio.sleep(TICK * 10)
                continue
            yield _sse_line(event)
    return chunks()


def held(events, arty, clock=None, every=0.0, stop_after=None):
    clock = clock or FakeClock()
    renewals = pc_session.Renewals(HOLDER, PC_MODEL, tell=arty, clock=clock)

    async def run():
        seen = []
        stream = pc_session.holding_the_pc_session(reply_of(events, clock, every), HOLDER, PC_MODEL, renewals,
                                                   tick_seconds=TICK)
        async for chunk in stream:
            seen.append(chunk)
            if stop_after is not None and len(seen) >= stop_after:
                await stream.aclose()
                break
        return seen
    return asyncio.run(run())


def test_a_reply_renews_while_it_writes_and_holds_between_replies_when_done():
    arty = FakeArty()
    events = [{"delta": "Hello "}, {"delta": "there."}, {"usage": {"eval_count": 3}}, {"done": True}]
    seen = held(events, arty)
    assert seen == [_sse_line(event) for event in events]
    assert arty.told == [pc_session.READING, pc_session.REPLYING, pc_session.BETWEEN_REPLIES]


def test_renewals_while_writing_come_at_most_every_ten_seconds():
    arty = FakeArty()
    held([{"delta": "a"}] * 7 + [{"done": True}], arty, every=pc_session.RENEW_EVERY_SECONDS / 2)
    assert arty.told == [pc_session.READING] + [pc_session.REPLYING] * 4 + [pc_session.BETWEEN_REPLIES]


def test_a_tool_step_renews_for_reading_again():
    arty = FakeArty()
    held([{"delta": "Let me look."}, {"tool_start": "web_search"}, {"tool_result": {"name": "web_search", "result": "x"}},
          {"delta": "Found it."}, {"done": True}], arty)
    assert arty.told == [pc_session.READING, pc_session.REPLYING, pc_session.READING, pc_session.REPLYING,
                         pc_session.BETWEEN_REPLIES]


def test_a_reply_that_breaks_off_ends_the_session_at_once():
    arty = FakeArty()
    held([{"delta": "Half "}, {"error": "the reply broke off"}], arty)
    assert arty.told[-1] == pc_session.ENDED


def test_a_reply_stopped_part_way_ends_the_session():
    arty = FakeArty()
    held([{"delta": "Half "}, {"delta": "more "}, {"done": True}], arty, stop_after=1)
    assert arty.told == [pc_session.READING, pc_session.REPLYING, pc_session.ENDED]


def test_a_reply_on_a_server_model_is_not_renewed_again():
    arty = FakeArty(leased=False)
    seen = held([{"delta": "Hi."}, {"done": True}], arty)
    assert len(seen) == 2
    assert arty.told == [pc_session.READING]


def test_when_arty_does_not_answer_the_reply_still_streams_and_its_end_is_still_sent():
    arty = FakeArty(failure=HTTPException(502, "Arty isn't answering"))
    seen = held([{"delta": "Hi."}, {"done": True}], arty)
    assert len(seen) == 2
    assert pc_session.READING in arty.told and pc_session.BETWEEN_REPLIES in arty.told


def test_a_fault_while_telling_arty_never_breaks_the_reply():
    arty = FakeArty(failure=AttributeError("no connection"))
    assert len(held([{"delta": "Hi."}, {"done": True}], arty)) == 2
    assert arty.told[0] == pc_session.READING


def test_a_refusal_from_arty_stops_the_renewals_for_this_reply():
    for status in (400, 404, 409):
        arty = FakeArty(failure=HTTPException(status, "that PC model session was started with another key"))
        events = [{"delta": "a"}, {"delta": "b"}, {"delta": "c"}, {"done": True}]
        assert len(held(events, arty, every=pc_session.LONGEST_RETRY_SECONDS + 1)) == 4
        assert arty.told == [pc_session.READING], status


def test_too_many_requests_is_tried_again_like_an_outage():
    arty = FakeArty(outcomes=[HTTPException(429, "slow down")])
    held([{"delta": "a"}, {"done": True}], arty, every=pc_session.FIRST_RETRY_SECONDS + 1)
    assert arty.told == [pc_session.READING, pc_session.REPLYING, pc_session.BETWEEN_REPLIES]


def test_after_a_failed_renewal_it_tries_again_once_the_wait_is_over():
    arty = FakeArty(outcomes=[True, HTTPException(502, "Arty is restarting")])
    events = [{"delta": "a"}, {"delta": "b"}, {"delta": "c"}, {"delta": "d"}, {"done": True}]
    held(events, arty, every=pc_session.FIRST_RETRY_SECONDS / 2 + 0.1)
    assert arty.told == [pc_session.READING, pc_session.REPLYING, pc_session.REPLYING, pc_session.BETWEEN_REPLIES]


def test_failed_renewals_wait_longer_each_time():
    clock = FakeClock()
    renewals = pc_session.Renewals(HOLDER, PC_MODEL, tell=FakeArty(failure=TimeoutError()), clock=clock)
    waits = []
    for _ in range(8):
        asyncio.run(renewals.note(pc_session.REPLYING))
        waits.append(renewals.retry_at - clock.now)
        clock.now = renewals.retry_at
    assert waits[:3] == [pc_session.FIRST_RETRY_SECONDS, pc_session.FIRST_RETRY_SECONDS * 2,
                         pc_session.FIRST_RETRY_SECONDS * 4]
    assert waits[-1] == pc_session.LONGEST_RETRY_SECONDS
    assert renewals.leased


def test_a_long_silent_stretch_is_renewed_on_a_timer():
    arty = FakeArty()
    held([{"delta": "Let me think."}, SILENCE, SILENCE, SILENCE, {"delta": "Done."}, {"done": True}], arty)
    assert arty.told[:2] == [pc_session.READING, pc_session.REPLYING]
    assert arty.told[2:5] == [pc_session.READING] * 3
    assert arty.told[-1] == pc_session.BETWEEN_REPLIES


def test_after_arty_restarts_the_next_renewal_takes_the_session_again():
    arty = FakeArty(outcomes=[True, True, ConnectionError("Arty restarted")])
    held([{"delta": "a"}, SILENCE, SILENCE, SILENCE, {"done": True}], arty)
    assert arty.told[2] == pc_session.READING
    assert arty.told.count(pc_session.READING) >= 3
    assert arty.told[-1] == pc_session.BETWEEN_REPLIES


def test_with_arty_not_set_up_nothing_is_sent(monkeypatch):
    monkeypatch.setattr(arty_devices, "missing_setup", lambda: arty_devices.NO_ADDRESS)
    arty = FakeArty()
    assert len(held([{"delta": "Hi."}, {"done": True}], arty)) == 2
    assert arty.told == []


def test_the_brain_is_told_the_holder_state_and_model(monkeypatch):
    asked = []

    async def ask_brain(method, path, json_body=None, timeout=None, passed_on=frozenset(), **_):
        asked.append((method, path, json_body, timeout))
        assert {400, 404, 409} <= passed_on and 502 not in passed_on
        return {"leased": True, "seconds": 30}

    monkeypatch.setattr(arty_devices, "ask_brain", ask_brain)
    assert asyncio.run(pc_session.tell_arty(HOLDER, pc_session.REPLYING, PC_MODEL)) is True
    asyncio.run(pc_session.tell_arty(HOLDER, pc_session.ENDED, PC_MODEL))
    assert asked == [("POST", "/v1/pc-session", {"holder": HOLDER, "state": "replying", "model": PC_MODEL},
                      pc_session.RENEW_TIMEOUT_SECONDS),
                     ("POST", "/v1/pc-session", {"holder": HOLDER, "state": "ended"}, pc_session.RENEW_TIMEOUT_SECONDS)]


def test_every_reply_holds_its_session_under_a_name_nobody_can_guess():
    made = {pc_session.new_holder() for _ in range(50)}
    assert len(made) == 50
    for holder in made:
        assert holder.startswith(pc_session.HOLDER_PREFIX)
        assert len(holder) == len(pc_session.HOLDER_PREFIX) + pc_session.HOLDER_RANDOM_BYTES * 2
        assert len(holder) <= 100


def test_lines_that_are_not_events_change_nothing():
    assert pc_session.event_of(b": keep-alive\n\n") == {}
    assert pc_session.event_of(b"data: not json\n\n") == {}
    assert pc_session.event_of(b"data: [1, 2]\n\n") == {}
    assert pc_session.state_after({"model_choice": {"model": PC_MODEL}}) is None


def chat_on(app, endpoint, model, monkeypatch):
    told = []

    async def tell(holder, state, model_name):
        told.append((holder, state, model_name))
        return True

    async def fake_stream(base_url, api_key, model_name, messages, system, options, **extra):
        yield _sse_line({"delta": "ok"})
        yield _sse_line({"done": True})

    async def listed(connection, model_name):
        return None

    monkeypatch.setattr(pc_session, "tell_arty", tell)
    monkeypatch.setattr(routes, "stream_chat", fake_stream)
    monkeypatch.setattr(routes, "_require_listed_model", listed)
    client = test_auto_model_routes.login(app, "admin@example.com")
    response = client.post("/api/chat_stream", json={"endpoint_id": endpoint.id, "model": model,
                                                      "messages": [{"role": "user", "content": "hi"}]})
    assert response.status_code == 200, response.text
    assert [event.get("delta") for event in test_auto_model_routes.events(response) if "delta" in event] == ["ok"]
    return told


def test_a_reply_from_the_local_engine_holds_a_pc_model_session(app, model_server, monkeypatch):
    engine = routes.endpoints.add("http://192.168.0.10:11434", kind="local")
    told = chat_on(app, engine, PC_MODEL, monkeypatch)
    assert [state for _, state, _ in told] == [pc_session.READING, pc_session.REPLYING, pc_session.BETWEEN_REPLIES]
    assert {model for _, _, model in told} == {PC_MODEL}
    assert told[0][0].startswith(pc_session.HOLDER_PREFIX)


def test_a_reply_through_another_connection_holds_no_pc_model_session(app, endpoint, model_server, monkeypatch):
    assert chat_on(app, endpoint, "general:latest", monkeypatch) == []
