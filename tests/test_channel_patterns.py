import re
import time
from re import _compiler, _parser

import pytest

import channel_routes
import channel_store
import channel_talk
import chat_questions

LONGEST = channel_routes.MAX_MESSAGE_CHARS
STEPS_PER_CHARACTER = 150
SECONDS = 0.2
CHARACTERS_AN_ASSERTION_MAY_READ = 4
ONE_CHARACTER = (_parser.LITERAL, _parser.NOT_LITERAL, _parser.ANY, _parser.IN)
LOOKS_AROUND = (_parser.ASSERT, _parser.ASSERT_NOT)
REPEATS = (_parser.MAX_REPEAT, _parser.MIN_REPEAT)
UNITS = ["\n", " ", "\t", ">", "@", "_", "[", "]", "(", ")", "`", "```", " \n", "\n ", "\n>", "`\n", "@helper", "a_", "@a"]


class TooMuchWork(AssertionError):
    pass


class CountedSearch:

    def __init__(self, pattern, text):
        self.pattern, self.text = pattern, text
        self.steps, self.limit = 0, STEPS_PER_CHARACTER * len(text)
        self.tree = _parser.parse(pattern.pattern, pattern.flags)
        self.compiled = {}

    def step(self):
        self.steps += 1
        if self.steps > self.limit:
            raise TooMuchWork(f"{self.pattern.pattern} took over {self.limit} steps")

    def matches_here(self, node, at):
        self.step()
        if id(node) not in self.compiled:
            alone = _parser.SubPattern(self.tree.state, [node])
            self.compiled[id(node)] = _compiler.compile(alone, self.pattern.flags)
        return self.compiled[id(node)].match(self.text, at)

    def ends(self, nodes, index, at):
        if index == len(nodes):
            yield at
            return
        node = nodes[index]
        kind, held = node
        if kind in REPEATS:
            yield from self.ends_of_repeat(nodes, index, at)
        elif kind is _parser.SUBPATTERN:
            for end in self.ends(held[-1], 0, at):
                yield from self.ends(nodes, index + 1, end)
        elif kind is _parser.BRANCH:
            for choice in held[1]:
                for end in self.ends(choice, 0, at):
                    yield from self.ends(nodes, index + 1, end)
        else:
            assert kind in (*ONE_CHARACTER, *LOOKS_AROUND, _parser.AT), f"cannot count {kind}"
            assert kind not in LOOKS_AROUND or held[1].getwidth()[1] <= CHARACTERS_AN_ASSERTION_MAY_READ
            found = self.matches_here(node, at)
            if found:
                yield from self.ends(nodes, index + 1, found.end())

    def ends_of_repeat(self, nodes, index, at):
        kind, (least, most, repeated) = nodes[index]
        is_greedy = kind is _parser.MAX_REPEAT
        if len(repeated) != 1 or repeated[0][0] not in ONE_CHARACTER:
            assert (least, most, is_greedy) == (0, 1, True), "cannot count a repeated group"
            for end in self.ends(repeated, 0, at):
                yield from self.ends(nodes, index + 1, end)
            yield from self.ends(nodes, index + 1, at)
            return
        reached = at
        while is_greedy and reached - at < most and self.matches_here(repeated[0], reached):
            reached += 1
        if is_greedy:
            for end in range(reached, at + least - 1, -1):
                self.step()
                yield from self.ends(nodes, index + 1, end)
            return
        assert least == 0, "cannot count a lazy repeat with a minimum"
        while True:
            yield from self.ends(nodes, index + 1, reached)
            if reached - at == most or not self.matches_here(repeated[0], reached):
                return
            reached += 1

    def spans(self):
        found, at = [], 0
        while at <= len(self.text):
            end = next(self.ends(self.tree, 0, at), None)
            if end is not None:
                found.append((at, end))
            at = end if end is not None and end > at else at + 1
        return found


def patterns():
    modules = (channel_talk, channel_routes, channel_store, chat_questions)
    held = {value.pattern: value for module in modules for value in vars(module).values() if isinstance(value, re.Pattern)}
    return [*held.values(), channel_talk.address_of("helper"), channel_talk.address_of("a" * 40)]


def worst(unit, length=LONGEST):
    return ("a" + unit * length)[:length - 1] + "b"


def test_the_counted_search_finds_what_the_real_one_finds():
    for pattern in patterns():
        for unit in UNITS:
            text = worst(unit, 300) + "\n > @helper `x` a-b_\n@helper"
            real = [match.span() for match in pattern.finditer(text)]
            assert CountedSearch(pattern, text).spans() == real, (pattern.pattern, unit)


def test_a_pattern_that_goes_back_over_lines_is_noticed():
    with pytest.raises(TooMuchWork):
        CountedSearch(re.compile(r"^\s*>", re.MULTILINE), worst("\n", 4_000)).spans()


@pytest.mark.parametrize("unit", UNITS)
def test_no_pattern_of_the_channels_works_long_on_the_longest_message(unit):
    text = worst(unit)
    for pattern in patterns():
        CountedSearch(pattern, text).spans()
    started = time.thread_time()
    channel_talk.addresses(text, "helper")
    channel_talk.MODEL_NAME.fullmatch(text)
    channel_talk.quoted(text)
    channel_talk.one_line(text)
    assert time.thread_time() - started < SECONDS
