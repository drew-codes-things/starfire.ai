import os
import sys
import time
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import measured_time
from measured_time import GROWTH, answers_within, assert_costs_less, assert_grows_with_its_length, growth_of, slowness
from time_limit import processor_time_of_at_most


@pytest.fixture
def clock(monkeypatch):
    class Clock:
        now = 0.0

        def spend(self, seconds):
            self.now += seconds

        def read(self):
            return self.now

    made = Clock()
    monkeypatch.setattr(measured_time, "time", SimpleNamespace(process_time=made.read, monotonic=made.read))
    return made


@pytest.fixture
def machine(clock, monkeypatch):
    speed = SimpleNamespace(slower=1.0)

    def fixed_work():
        clock.spend(0.02 * speed.slower)

    monkeypatch.setitem(measured_time.USUAL_SECONDS, fixed_work, 0.02)
    speed.work = fixed_work
    return speed


def work_that_takes(clock, seconds_for):
    return lambda size: lambda: clock.spend(seconds_for(size))


@pytest.mark.parametrize("seconds_for", [lambda size: 1.0, lambda size: size / 1000, lambda size: 1 + size / 1000,
                                         lambda size: size * size.bit_length() / 1000],
                         ids=["constant", "linear", "linear on top of a fixed part", "sorting"])
def test_work_in_step_with_its_length_passes(clock, seconds_for):
    assert_grows_with_its_length(work_that_takes(clock, seconds_for), 100_000)


@pytest.mark.parametrize("seconds_for", [lambda size: size ** 2 / 1e6, lambda size: size ** 3 / 1e9,
                                         lambda size: size / 1000 + size ** 2 / 8e7],
                         ids=["quadratic", "cubic", "quadratic beside a linear part"])
def test_work_that_grows_faster_than_its_length_fails(clock, seconds_for):
    with pytest.raises(AssertionError, match=f"{GROWTH} times the text"):
        assert_grows_with_its_length(work_that_takes(clock, seconds_for), 100_000)


def test_real_work_is_told_apart():
    def scan(size):
        return lambda: sum(range(size * 100))

    def scan_again_for_each(size):
        return lambda: [sum(range(size)) for _ in range(size)]

    assert_grows_with_its_length(scan, 4000)
    with pytest.raises(AssertionError):
        assert_grows_with_its_length(scan_again_for_each, 1600)


def test_one_disturbed_measurement_does_not_fail_linear_work(clock):
    disturbances = iter([10.0])
    assert growth_of(lambda: clock.spend(1), lambda: clock.spend(4 + next(disturbances, 0))) == 4


def test_work_that_costs_more_than_the_other_fails(clock):
    cheap, dear = (lambda: clock.spend(1)), (lambda: clock.spend(2))
    assert_costs_less(cheap, than=dear)
    with pytest.raises(AssertionError, match="processor seconds"):
        assert_costs_less(dear, than=cheap)


def test_what_was_kept_from_the_run_before_is_dropped_before_each_run(clock):
    kept = set()

    def read(name, seconds):
        clock.spend(0 if name in kept else seconds)
        kept.add(name)

    assert growth_of(lambda: read("small", 1), lambda: read("large", 16), kept.clear) == 16


@pytest.mark.parametrize("slower, seconds, is_in_time", [
    (0.1, 1.9, True), (0.1, 2.1, False), (1, 1.9, True), (1, 2.1, False), (5, 9.9, True), (5, 10.1, False),
    (1000, 47, True), (1000, 49, False)])
def test_a_limit_follows_the_machine_but_never_drops_and_never_reaches_the_hold(clock, machine, slower, seconds, is_in_time):
    machine.slower = slower
    outcome = []
    try:
        with answers_within(2, instead_of=60, work=machine.work):
            clock.spend(seconds)
        outcome.append(True)
    except AssertionError:
        outcome.append(False)
    assert outcome == [is_in_time]


def test_a_machine_that_becomes_slow_during_the_wait_counts_as_slow(clock, machine):
    with answers_within(2, work=machine.work):
        clock.spend(5)
        machine.slower = 3


@pytest.mark.parametrize("work", measured_time.USUAL_SECONDS)
def test_the_fixed_work_runs_on_this_machine(work):
    assert slowness(work) >= 1


def test_work_that_never_ends_is_stopped_after_its_processor_time():
    with pytest.raises(TimeoutError), processor_time_of_at_most(0.2):
        while True:
            pass


def test_waiting_costs_no_processor_time():
    with processor_time_of_at_most(0.2):
        time.sleep(0.5)
