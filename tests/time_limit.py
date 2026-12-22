import signal

import pytest

LIMIT_SECONDS = 30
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
