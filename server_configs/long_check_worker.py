import json
import os
import queue
import signal
import sys
import threading

sys.path[:] = [os.path.dirname(os.path.abspath(__file__)), *json.loads(sys.argv[1])]

import content_screen
import long_checks


def stop_after(processor_seconds: float) -> None:
    if hasattr(signal, "ITIMER_PROF"):
        signal.setitimer(signal.ITIMER_PROF, processor_seconds)


def answered(check, given: tuple) -> tuple:
    try:
        return check(*given), None
    except Exception as error:
        return None, error


def forget_the_texts() -> None:
    for kept in vars(content_screen).values():
        if hasattr(kept, "cache_clear"):
            kept.cache_clear()


def take_jobs_while_the_server_lives(jobs: queue.SimpleQueue) -> None:
    try:
        while True:
            jobs.put(long_checks.next_message(sys.stdin.buffer))
    finally:
        os._exit(0)


if __name__ == "__main__":
    jobs = queue.SimpleQueue()
    threading.Thread(target=take_jobs_while_the_server_lives, args=[jobs], daemon=True).start()
    while True:
        *job, most_processor_seconds = jobs.get()
        stop_after(most_processor_seconds)
        answer = long_checks.framed(answered(*job))
        stop_after(0)
        sys.stdout.buffer.write(answer)
        sys.stdout.buffer.flush()
        del job, answer
        forget_the_texts()
