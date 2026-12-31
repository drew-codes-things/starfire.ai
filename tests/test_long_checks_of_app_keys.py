import json
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

import long_checks
import screen_checks
import test_app_keys
import time_limit
import user_data
import worker_jobs
from test_app_keys import ask, make_key, user_id
from test_long_checks import END, text_event, whole_answer
from test_screen_speed import table

no_test_hangs = time_limit.no_test_hangs
admin = test_app_keys.admin
app = test_app_keys.app
clock = test_app_keys.clock
remote_a = test_app_keys.remote_a
servers = test_app_keys.servers

LONG = long_checks.LONG_CHARS + 1
IN_A_WORKER = long_checks.MOST_CHARS_IN_A_THREAD + 1
TICK_SECONDS = 0.002
OLLAMA_MODEL = "local-ollama:8b"


def checks_known():
    with long_checks._queue.lock:
        return list(long_checks._queue.running), list(long_checks._queue.waiting)


def wait_for_checks(number):
    while sum(map(len, checks_known())) < number:
        time.sleep(TICK_SECONDS)
    return checks_known()


def test_a_key_does_not_wait_for_the_long_text_of_the_key_of_somebody_else(app, admin, remote_a, monkeypatch):
    monkeypatch.setattr(screen_checks, "local_verdict", worker_jobs.sleeping_verdict)
    keys = [make_key(admin, email)["key"] for email in ("sam@example.com", "admin@example.com")]
    asked = [{"role": "user", "content": "a" * LONG}]
    with ThreadPoolExecutor(len(keys)) as apps:
        answers = []
        try:
            for number, key in enumerate(keys, 1):
                answers.append(apps.submit(ask, app, key, messages=asked))
                running, waiting = wait_for_checks(number)
            assert (len(running), len(waiting)) == (2, 0)
        finally:
            while not all(answer.done() for answer in answers):
                for check in checks_known()[0]:
                    check.stop()
                time.sleep(TICK_SECONDS)


def model_server(answer, accounts):
    async def pieces():
        for piece in (answer[:-1], answer[-1:]):
            accounts.append(user_data.current_user_id.get())
            yield piece
    return httpx.Response(200, content=pieces(), headers={"content-type": "text/event-stream"})


def ollama_answer(text):
    return b"".join(json.dumps(line).encode() + b"\n" for line in (
        {"message": {"role": "assistant", "content": text}}, {"message": {"content": ""}, "done": True}))


WAYS_AN_APP_IS_ANSWERED = {
    "passed on whole": ("remote-model-a", False, whole_answer),
    "passed on as a stream": ("remote-model-a", True, lambda text: text_event(text) + END),
    "translated whole": (OLLAMA_MODEL, False, ollama_answer),
    "translated as a stream": (OLLAMA_MODEL, True, ollama_answer),
}


@pytest.mark.parametrize("way", WAYS_AN_APP_IS_ANSWERED)
def test_only_the_checks_of_an_app_run_as_the_owner_of_its_key(app, admin, remote_a, servers, monkeypatch, way):
    model, stream, answer = WAYS_AN_APP_IS_ANSWERED[way]
    added = admin.post("/api/model-endpoints", json={"base_url": "http://127.0.0.1:11434", "kind": "local", "label": "Ollama"})
    assert added.status_code == 200, added.text
    key, members, accounts, add = make_key(admin)["key"], [], [], long_checks._queue.add
    monkeypatch.setattr(long_checks._queue, "add", lambda check: members.append(check.member) or add(check))
    listed = servers.answer
    monkeypatch.setattr(servers, "answer", lambda request: model_server(answer(table(IN_A_WORKER)), accounts)
                        if "chat" in request.url.path else listed(request))
    answered = ask(app, key, model, stream, messages=[{"role": "user", "content": table(IN_A_WORKER)}])
    assert answered.status_code == 200 and "River" in answered.text
    assert len(members) >= 2 and set(members) == {user_id("sam@example.com")}
    assert accounts == [None, None]
