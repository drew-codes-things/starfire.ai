import asyncio
import gc
import math
import subprocess
import sys
import time
from contextlib import contextmanager

GROWTH = 4
MOST_GROWTH = 1.5 * GROWTH
TRIES = 3
LEAST_SAMPLE_SECONDS = 0.01
HELD_SECONDS = 60
SHARE_OF_THE_HOLD = 0.8
HAND_OVERS = 100
SUMMED_NUMBERS = 1_000_000


def nothing_to_prepare():
    pass


def processor_seconds(job, prepare=nothing_to_prepare) -> float:
    spent, runs = 0.0, 0
    while spent < LEAST_SAMPLE_SECONDS:
        prepare()
        started = time.process_time()
        job()
        spent += time.process_time() - started
        runs += 1
    return spent / runs


@contextmanager
def no_garbage_collection():
    was_on = gc.isenabled()
    gc.collect()
    gc.disable()
    try:
        yield
    finally:
        if was_on:
            gc.enable()


def growth_of(small, large, prepare=nothing_to_prepare, most=MOST_GROWTH) -> float:
    lowest = math.inf
    with no_garbage_collection():
        for _ in range(TRIES):
            quickest_small = min(processor_seconds(small, prepare) for _ in range(TRIES))
            lowest = min(lowest, processor_seconds(large, prepare) / quickest_small)
            if lowest < most:
                break
    return lowest


def assert_grows_with_its_length(job_of, size, prepare=nothing_to_prepare):
    grown = growth_of(job_of(size // GROWTH), job_of(size), prepare)
    assert grown < MOST_GROWTH, f"{GROWTH} times the text took {grown:.1f} times the processor time"


def assert_costs_less(job, than):
    with no_garbage_collection():
        costs = [(processor_seconds(job), processor_seconds(than)) for _ in range(TRIES)]
    assert any(cost < other for cost, other in costs), f"processor seconds of the two: {costs}"


def handing_work_over():
    async def hand_over():
        for _ in range(HAND_OVERS):
            await asyncio.to_thread(sum, range(SUMMED_NUMBERS // HAND_OVERS))

    asyncio.run(hand_over())


def starting_a_program():
    subprocess.run([sys.executable, "-c", f"sum(range({SUMMED_NUMBERS}))"], check=True, stdin=subprocess.DEVNULL)


USUAL_SECONDS = {handing_work_over: 0.025, starting_a_program: 0.04}


def slowness(work=handing_work_over) -> float:
    started = time.monotonic()
    work()
    return max(1.0, (time.monotonic() - started) / USUAL_SECONDS[work])


def allowed_seconds(seconds, slower, instead_of=HELD_SECONDS) -> float:
    return max(seconds, min(seconds * slower, instead_of * SHARE_OF_THE_HOLD))


@contextmanager
def answers_within(seconds, instead_of=HELD_SECONDS, work=handing_work_over):
    before = slowness(work)
    started = time.monotonic()
    yield
    took = time.monotonic() - started
    allowed = allowed_seconds(seconds, max(before, slowness(work)), instead_of)
    assert took < allowed, f"took {took:.2f} s of the {allowed:.2f} s allowed on this machine"
