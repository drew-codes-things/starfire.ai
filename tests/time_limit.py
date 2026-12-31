import signal
from contextlib import contextmanager

import pytest

LIMIT_SECONDS = 60
ASK_AGAIN_SECONDS = 2


@pytest.fixture(autouse=True)
def no_test_hangs():
    def too_long(*_):
        raise TimeoutError(f"this test took over {LIMIT_SECONDS} s")

    before = signal.signal(signal.SIGALRM, too_long)
    signal.setitimer(signal.ITIMER_REAL, LIMIT_SECONDS, ASK_AGAIN_SECONDS)
    yield
    signal.setitimer(signal.ITIMER_REAL, 0)
    signal.signal(signal.SIGALRM, before)


@contextmanager
def processor_time_of_at_most(seconds):
    def too_much(*_):
        raise TimeoutError(f"this took over {seconds} s of processor time")

    before = signal.signal(signal.SIGPROF, too_much)
    signal.setitimer(signal.ITIMER_PROF, seconds, ASK_AGAIN_SECONDS)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_PROF, 0)
        signal.signal(signal.SIGPROF, before)
