import json
import re
import signal
import sys
import time

HARD_STOP_SECONDS = 5
READY = "ready"


def answer(job: dict) -> dict:
    try:
        pattern = re.compile(job["pattern"])
    except (re.error, OverflowError, RecursionError) as error:
        return {"broken": str(error)}
    text = job["text"]
    if job["replacement"] is None:
        return {"found": any(pattern.search(line) for line in job.get("lines", [text]))}
    replaced = pattern.sub(lambda match: job["replacement"] if match.group() else "", text)
    return {"text": replaced} if len(replaced) <= job["max_chars"] else {"too_long": True}


def stop_after(seconds: int) -> None:
    if hasattr(signal, "alarm"):
        signal.alarm(seconds)


def say(message) -> None:
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


if __name__ == "__main__":
    say(READY)
    for line in sys.stdin:
        stop_after(HARD_STOP_SECONDS)
        started = time.process_time()
        said = answer(json.loads(line))
        stop_after(0)
        say({**said, "seconds": time.process_time() - started})
