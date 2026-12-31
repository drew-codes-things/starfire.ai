import time

import content_screen

SECONDS_ASLEEP = 60


def texts_kept(_text: str) -> int:
    return content_screen.readable.cache_info().currsize


def sleeping_verdict(*_given) -> tuple[bool, bool]:
    time.sleep(SECONDS_ASLEEP)
    return False, False
