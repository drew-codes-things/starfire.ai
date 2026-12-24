import re
import re._constants as ops
import re._parser as parser
import sys
from functools import lru_cache

CATEGORIES = {ops.CATEGORY_DIGIT: r"\d", ops.CATEGORY_NOT_DIGIT: r"\D", ops.CATEGORY_SPACE: r"\s",
              ops.CATEGORY_NOT_SPACE: r"\S", ops.CATEGORY_WORD: r"\w", ops.CATEGORY_NOT_WORD: r"\W"}
CHAR, SPLIT, JUMP, BOUNDARY, END, LOOK, MATCH = range(7)


class TooMuchWork(AssertionError):
    pass


class Work:

    def __init__(self, most):
        self.most = most
        self.done = 0

    def add(self, steps):
        self.done += steps
        if self.done > self.most:
            raise TooMuchWork(f"over {self.most} steps of work")


def _is_one_of(kind, value, char):
    if kind is ops.CATEGORY:
        return re.match(CATEGORIES[value], char) is not None
    low, high = value if kind is ops.RANGE else (value, value)
    return low <= ord(char) <= high


def _takes(node, ignores_case):
    kind, value = node
    listed = value if kind is ops.IN else [(ops.LITERAL, value)]
    is_negated = kind is ops.NOT_LITERAL or listed[0][0] is ops.NEGATE
    wanted = [each for each in listed if each[0] is not ops.NEGATE]

    @lru_cache(None)
    def takes(char):
        forms = {char, char.lower(), char.upper()} if ignores_case else {char}
        return any(_is_one_of(*each, form) for each in wanted for form in forms if len(form) == 1) != is_negated

    return takes


class CountedPattern:

    def __init__(self, pattern, work):
        self.work = work
        self.ignores_case = bool(pattern.flags & re.IGNORECASE)
        self.program = self._program_of(parser.parse(pattern.pattern, pattern.flags))

    def _program_of(self, nodes):
        program = []
        self._add_all(program, nodes)
        return [*program, (MATCH, None, None)]

    def _add_all(self, program, nodes):
        for node in nodes:
            self._add(program, node)

    def _add(self, program, node):
        kind, value = node
        if kind in (ops.LITERAL, ops.NOT_LITERAL, ops.IN):
            program.append((CHAR, _takes(node, self.ignores_case), None))
        elif kind is ops.SUBPATTERN:
            self._add_all(program, value[3])
        elif kind is ops.BRANCH:
            self._add_branches(program, value[1])
        elif kind in (ops.MAX_REPEAT, ops.MIN_REPEAT):
            self._add_repeat(program, *value, is_greedy=kind is ops.MAX_REPEAT)
        elif kind is ops.AT and value in (ops.AT_BOUNDARY, ops.AT_END):
            program.append((BOUNDARY if value is ops.AT_BOUNDARY else END, None, None))
        elif kind in (ops.ASSERT, ops.ASSERT_NOT):
            direction, nodes = value
            back = nodes.getwidth()[0] if direction < 0 else 0
            program.append((LOOK, (self._program_of(nodes), back), kind is ops.ASSERT))
        else:
            raise NotImplementedError(f"cannot count the work of {kind}")

    def _add_branches(self, program, branches):
        ends = []
        for branch in branches[:-1]:
            split = len(program)
            program.append(None)
            self._add_all(program, branch)
            ends.append(len(program))
            program.append(None)
            program[split] = (SPLIT, split + 1, len(program))
        self._add_all(program, branches[-1])
        for end in ends:
            program[end] = (JUMP, len(program), None)

    def _add_repeat(self, program, least, most, nodes, is_greedy):
        for _ in range(least):
            self._add_all(program, nodes)
        is_endless = most is ops.MAXREPEAT
        splits = []
        for _ in range(1 if is_endless else most - least):
            splits.append(len(program))
            program.append(None)
            self._add_all(program, nodes)
        if is_endless:
            program.append((JUMP, splits[0], None))
        for split in splits:
            ways = (split + 1, len(program))
            program[split] = (SPLIT, *(ways if is_greedy else ways[::-1]))

    def _end_from(self, program, text, start):
        waiting, steps, end = [(0, start)], 0, None
        while waiting and end is None:
            at, position = waiting.pop()
            while True:
                steps += 1
                kind, first, second = program[at]
                if kind == CHAR:
                    if position >= len(text) or not first(text[position]):
                        break
                    at, position = at + 1, position + 1
                elif kind == SPLIT:
                    waiting.append((second, position))
                    at = first
                elif kind == JUMP:
                    at = first
                elif kind == MATCH:
                    end = position
                    break
                elif not self._holds(kind, first, second, text, position):
                    break
                else:
                    at += 1
            if steps > self.work.most:
                break
        self.work.add(steps)
        return end

    def _holds(self, kind, first, second, text, position):
        if kind == END:
            return position == len(text) or text[position:] == "\n"
        if kind == BOUNDARY:
            sides = [bool(near) and re.match(r"\w", near) is not None
                     for near in (text[max(0, position - 1):position], text[position:position + 1])]
            return sides[0] != sides[1]
        program, back = first
        found = position >= back and self._end_from(program, text, position - back) is not None
        return found == second

    def _spans(self, text):
        at = 0
        while at <= len(text):
            end = self._end_from(self.program, text, at)
            if end is not None:
                yield at, end
            at = end if end is not None and end > at else at + 1

    def _untraced(self, count):
        tracer = sys.gettrace()
        sys.settrace(None)
        try:
            return count()
        finally:
            sys.settrace(tracer)

    def search(self, text):
        return self._untraced(lambda: next((text[start:end] or True for start, end in self._spans(text)), None))

    def findall(self, text):
        return self._untraced(lambda: [text[start:end] for start, end in self._spans(text)])

    def fullmatch(self, text):
        return self._untraced(lambda: self._end_from(self.program, text, 0) == len(text))


def work_of(monkeypatch, module, job, most):
    work = Work(most)

    def count(frame, event, argument):
        work.add(1)
        return count

    with monkeypatch.context() as patched:
        for name, value in vars(module).copy().items():
            if isinstance(value, re.Pattern):
                patched.setattr(module, name, CountedPattern(value, work))
        before = sys.gettrace()
        sys.settrace(count)
        try:
            job()
        finally:
            sys.settrace(before)
    return work.done
