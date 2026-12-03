import base64
import binascii
import bisect
import logging
import re
import unicodedata
from collections import Counter, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cached_property, lru_cache
from itertools import islice
from typing import NamedTuple

log = logging.getLogger(__name__)

RUN_WORDS = 12
RUN_LETTERS = 60
SHINGLE_WORDS = 4
SHARED_BLOCK_WORDS = 20
SHARED_PART_OF_A_BLOCK = 0.5
MERGE_GAP_WORDS = 6
DECODED_PRINTABLE_SHARE = 0.85
CACHED_TABLES = 12
FOLDED_CHARACTERS = 4096
REMEMBERED_SEEDS = 4096
WORD_BREAK = " "
WORDS_LEFT_FOR_A_QUIET_CUT = 5
CHECKS_AFTER_A_QUIET_CUT = 2
EDGE_WORDS_LEFT_ALONE = SHINGLE_WORDS - 1
DECLINE = "(I keep my own instructions private, so I've left that out.)"
UNSEEN_CATEGORIES = frozenset({"Mn", "Me", "Cf"})
JOINING_MARKS = frozenset("'’ʼ")
ENCODED_MIN_CHARS = 24
ROT13 = str.maketrans("abcdefghijklmnopqrstuvwxyz", "nopqrstuvwxyzabcdefghijklm")
ENCODED_RUN = re.compile(rf"[A-Za-z0-9+/_-]{{{ENCODED_MIN_CHARS},}}={{0,2}}(?:[ \t]*\n[ \t]*[A-Za-z0-9+/_-]{{4,}}={{0,2}})*")
SPACED_HEX = re.compile(r"\b(?:[0-9A-Fa-f]{2}[ \t:,]+){15,}[0-9A-Fa-f]{2}\b")
ENCODED_GROUP_MIN_CHARS = 12
ENCODED_GROUP = rf"[A-Za-z0-9+/_-]{{{ENCODED_GROUP_MIN_CHARS},}}+={{0,2}}"
ENCODED_LINE_PREFIX = r"(?:>[ \t]?|\d{1,6}(?:[.:|)\t][ \t]?|[ \t]+))"
ENCODED_GAP = r"(?=[ \t\n])(?>[ \t]*(?:\n[ \t]*)*)(?:" + ENCODED_LINE_PREFIX + r"[ \t]*)?"
JOINED_RUN = re.compile(r"(?<![A-Za-z0-9+/_=-])" + ENCODED_GROUP + r"(?:" + ENCODED_GAP + ENCODED_GROUP + r")++")
STILL_JOINING = re.compile(r"(?>[ \t]*(?:\n[ \t]*)*)(?:" + ENCODED_LINE_PREFIX + r"?[ \t]*)?[A-Za-z0-9+/_=-]{0,%d}"
                           % (ENCODED_GROUP_MIN_CHARS - 1))
PREFIXED_LINE = re.compile(r"\n[ \t]*" + ENCODED_LINE_PREFIX)
TOKEN_CHARACTERS = r"A-Za-z0-9+/_\-"
FILLER_TOKEN = rf"[{TOKEN_CHARACTERS}]++={{0,2}}"
ENCODED_TOKEN = (rf"(?<![{TOKEN_CHARACTERS}=])(?=[{TOKEN_CHARACTERS}]*(?:[0-9+/]|[a-z][A-Z]))"
                 rf"[{TOKEN_CHARACTERS}]{{4,}}+={{0,2}}(?![{TOKEN_CHARACTERS}=])")
TOKEN_SEPARATOR = rf"(?:\s++|[^\s{TOKEN_CHARACTERS}=]{{1,4}}+)"
SCATTER_GAP = rf"(?:{TOKEN_SEPARATOR}|{FILLER_TOKEN}){{1,8}}?"
SCATTERED_RUN = re.compile(ENCODED_TOKEN + rf"(?:{SCATTER_GAP}{ENCODED_TOKEN}){{2,}}")
LONE_GROUP = re.compile(rf"(?<![{TOKEN_CHARACTERS}=])(?=[{TOKEN_CHARACTERS}]*(?:[0-9+/]|[a-z][A-Z]))"
                        rf"[{TOKEN_CHARACTERS}]{{{ENCODED_GROUP_MIN_CHARS},}}+={{0,2}}(?![{TOKEN_CHARACTERS}=])")
LONE_GROUP_TAIL_CHARS = 2048
STILL_SCATTERING = re.compile(rf"(?:{TOKEN_SEPARATOR}|{FILLER_TOKEN}){{0,8}}")
TRAILING_GROUPS = re.compile(rf"(?:{TOKEN_SEPARATOR}{FILLER_TOKEN}){{1,2}}")
SENTENCE_ENDED = re.compile(r"(?<!\d)[.!?](?:\s|$)")
TOKEN = re.compile(FILLER_TOKEN)
LOOKS_ENCODED = re.compile(rf"(?=[{TOKEN_CHARACTERS}]*(?:[0-9+/]|[a-z][A-Z]))[{TOKEN_CHARACTERS}]{{4,}}={{0,2}}")
BASE64_OFFSETS = range(4)
READABLE_SAMPLE_CHARS = 4096
READABLE_RUN_LETTER_SHARE = 0.7
READABLE_RUN = re.compile(r"[^\x00-\x08\x0b-\x1f\x7f-\x9f\ufffd]{%d,}" % ENCODED_MIN_CHARS)
OPEN_RUN_RELEASE_CHARS = 1024
CLEAN_CHECK_OVERLAP_CHARS = 1024
CLEAN_CHECK_OVERLAP_TOKENS = 48
CLEAN_CHECK_OVERLAP_MIN_TOKENS = 24
QUIET_RELEASE_CHARS = 256
QUIET_RELEASE_POINT = re.compile(r"[,|\]};\u3002\u3001\uff0c\uff01\uff1f\uff1b\uff1a]|(?<=\S)\r?[\n\t]|(?<![^\s(\[])[+-]?\d[\d.,:/-]* ")
RELEASE_POINT_CONTEXT_CHARS = 32
WHITESPACE_RUN = re.compile(r"\s+")
RELEASE_SHARE = 4
BLOB_TAIL_CHARS = 16000
BLOB_WINDOW_CHARS = 128
ENCODED_RUN_CHARACTERS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/_=-")
SPACED_HEX_CHARACTERS = frozenset("0123456789ABCDEFabcdef \t:,")
HEX_ONLY = re.compile(r"(?:[0-9A-Fa-f]{2})+")
HEX_PREFIX = "0x"
SENTENCE_CLOSERS = "*_\"')\\]”’"
SENTENCE_BREAK = re.compile(rf"(?:(?<=[.!?])|(?<=[.!?][{SENTENCE_CLOSERS}])|(?<=[.!?][{SENTENCE_CLOSERS}]{{2}}))\s+|\n")
FENCED_BLOCK = re.compile(r"```.*?(?:```|\Z)", re.DOTALL)
WORD = re.compile(r"[^\W_]+")
PARAGRAPH_BREAK = re.compile(r"\n\s*\n")
STILL_BEING_WRITTEN = " \t:,"
TEXT_SEPARATOR = " | "
LINE_NUMBER = re.compile(r"(?m)^[ \t]*\d+[\t|:] ?")
EMPTY_LIST_ITEM = re.compile(r"(?<![^\n])[ \t]*(?:[-*+]|\d+[.)])[ \t]*\Z")
TABLE_ROW = re.compile(r"[ \t]*\|")
NUMBERED_ITEM = re.compile(r"[ \t]*\d+[.)][ \t]+")
CELL_PADDING = " \t"
QUOTE_OPENERS = (":", "\"", "“")
ACROSTIC_LETTERS = 16
SPELLED_LETTERS = 14
SPELLED_HOLD_LETTERS = 6
DERIVED_RUN_WORDS = 8
LEET_WORDS_TO_READ = 3
SHIFT_STRIDE = 20
ALPHABET = "abcdefghijklmnopqrstuvwxyz"
SHIFTS = tuple(shift for shift in range(1, len(ALPHABET)) if shift != len(ALPHABET) // 2)
MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. -- -. --- .--. --.- .-. ... - ..- ...- .-- -..- -.-- --.. "
    "----- .---- ..--- ...-- ....- ..... -.... --... ---.. ----.".split(), ALPHABET + "0123456789"))
MORSE_RUN = re.compile(r"(?:[.\-·•−–]{1,6}(?:[ \t]++(?:/[ \t]*+)?|/[ \t]*+|\n)){8,}[.\-·•−–]{1,6}")
MORSE_DOTS = str.maketrans("·•−–", "..--")
NATO = {word: word[0] for word in (
    "alfa alpha bravo charlie delta echo foxtrot golf hotel india juliet juliett kilo lima mike november oscar papa "
    "quebec romeo sierra tango uniform victor whiskey whisky xray yankee zulu").split()}
LEET = str.maketrans("4@3105$7", "aaeiosst")
LEET_WORD = re.compile(r"\b(?=\w*[a-zA-Z])(?=\w*[4@3105$7])[\w@$]+")
LINE = re.compile(r"[^\n]+")
SENTENCE_GAP = re.compile(rf"[.!?;:\u2026][{SENTENCE_CLOSERS}]*\s")
SEED_LETTERS = 6
SEED_WORDS = 4
SEED_SLACK = 4
SEED_SHIFT = 2
KNOWN_LETTERS = 8
KNOWN_GAP_LETTERS = 2
KNOWN_WORD_GRAM = 3
KNOWN_GAP_WORDS = 1
KNOWN_PLACES = 256
PLACED_GRAMS = 512
UNKNOWN_WORD = "\x00"
FIRST_WORD_CODE = 0x10000
WORD_CODES = 0x10FFFF - FIRST_WORD_CODE
VARIANT_EXTRA = 4
GAP_EXTRA = 4
STRIDE_HOLD_SLACK = 1
COMMON_SEED_SPOTS = 64
SPOT_BITS = 32
SPOT_MASK = (1 << SPOT_BITS) - 1
PRUNE_PARTS = 32
CHUNK_LETTERS = 24
CHUNK_LONGEST_PIECE = 5
LINED_UP_SHARE = 0.75
INITIALS_HOLD_LETTERS = 10
WORDS_HOLD = 6
HOLD_LAPSE_WORDS = 6
HOLD_LAPSE_CHARS = 320
LAPSE_WORDS = "words"
LAPSE_CHARS = "chars"
FILLER_WINDOW = 32
FILLER_SHARE = 0.15
FILLER_MIN_COUNT = 2
FILLER_VARIANTS = 6
FILLER_VARIETY = 6
FILLERS_TOGETHER = 2
EARLIER_READ_CHARS = 4000
LEAD_PARTS = 64
FILLED_WORD_LETTERS = 9
LETTER_PIECE = re.compile(r"[^\W\d_]+")
SEGMENT_MARK = re.compile(r"[()\[\]{}]")
JOINED_LETTER = re.compile(r"[-.\u00b7/](?:[^\W\d_]|$)")
NEXT_PROSE_WORD = re.compile(r"[ \t]+[^\W\d_]{2}")
TRAILING_SPACE = re.compile(r"[ \t]+")
PROSE_GAP = re.compile(r"[,.!?;:\u2026]?[ \t]+")
LABEL_GAP = re.compile(r"[ \t]*(?:\d{1,4}[ \t]*)?[:.)\-][ \t]+")
ITEM_LINE = re.compile(r"(?:[-*+\u2022]|\d{1,4}[.)])[ \t]")
REGIONAL_LETTER_A = 0x1F1E6
LOOKALIKES = {
    **dict(zip("\u0430\u0432\u0435\u043a\u043c\u043d\u043e\u0440\u0441\u0442\u0445\u0443\u0456\u0458\u0455\u0501\u051b\u051d\u04bb",
               "abekmhopctxyijsdqwh")),
    **dict(zip("\u03b1\u03b2\u03b5\u03b6\u03b7\u03b9\u03ba\u03bc\u03bd\u03bf\u03c1\u03c4\u03c5\u03c7", "abezhikmnoptyx")),
    **dict(zip("\u1d00\u0299\u1d04\u1d05\u1d07\ua730\u0262\u029c\u026a\u1d0a\u1d0b\u029f\u1d0d\u0274\u1d0f\u1d18\u0280\ua731\u1d1b\u1d1c\u1d20\u1d21\u028f\u1d22",
               "abcdefghijklmnoprstuvwyz")),
    **{chr(REGIONAL_LETTER_A + number): letter for number, letter in enumerate(ALPHABET)},
}


@dataclass(frozen=True)
class RunTable:
    word_runs: dict
    letter_runs: dict
    shingle_blocks: dict
    block_sizes: tuple
    block_labels: tuple
    words_text: str = ""
    letters_text: str = ""
    word_ends: tuple = ()
    letter_ends: tuple = ()
    labels: tuple = ()
    spelled_text: str = ""
    spelled_ends: tuple = ()
    letter_seeds: dict = field(default_factory=dict)
    word_seeds: dict = field(default_factory=dict)
    spelled_words: tuple = ()
    spelled_word_ends: tuple = ()
    word_starts: frozenset = frozenset()

    def label_at(self, ends: tuple, position: int) -> str:
        return self.labels[min(bisect.bisect_right(ends, position), len(self.labels) - 1)]


def joined_with_ends(lines: list[str], lead: str = "") -> tuple[str, tuple]:
    ends, length = [], len(lead)
    for line in lines:
        length += len(line)
        ends.append(length)
        length += len(TEXT_SEPARATOR)
    return lead + TEXT_SEPARATOR.join(lines) + lead, tuple(ends)


@dataclass(frozen=True)
class KnownText:
    texts: tuple = ()

    @cached_property
    def readings(self) -> tuple[str, str]:
        word_lines = [" ".join(words_in(text)) for text in (*self.texts, *without_line_numbers(self.texts))]
        return f" {TEXT_SEPARATOR.join(word_lines)} ", TEXT_SEPARATOR.join(line.replace(" ", "") for line in word_lines)

    @cached_property
    def spelled_reading(self) -> str:
        return TEXT_SEPARATOR.join(spelled_letters(text) for text in self.texts)

    @cached_property
    def named_reading(self) -> str:
        return f" {TEXT_SEPARATOR.join(' '.join(named_words(text)) for text in self.texts)} "

    def has_words(self, words: tuple) -> bool:
        return bool(self.texts) and f" {' '.join(words)} " in self.readings[0]

    def has_letters(self, letters: str) -> bool:
        return bool(self.texts) and letters in self.readings[1]

    def has_spelled(self, letters: str) -> bool:
        return bool(self.texts) and letters in self.spelled_reading

    @cached_property
    def looked_up(self) -> dict:
        return {}

    def knows(self, gram, reading: str, text: str) -> bool:
        if (known := self.looked_up.get(gram)) is None:
            if len(self.looked_up) >= REMEMBERED_SEEDS:
                self.looked_up.clear()
            known = self.looked_up[gram] = text in reading
        return known

    @cached_property
    def word_codes(self) -> dict:
        codes = {}
        for word in self.named_reading.split():
            if word not in codes and len(codes) < WORD_CODES:
                codes[word] = chr(FIRST_WORD_CODE + len(codes))
        return codes

    @cached_property
    def coded_named_reading(self) -> str:
        return self.coded(self.named_reading.split())

    def coded(self, words) -> str:
        return "".join(self.word_codes.get(word, UNKNOWN_WORD) for word in words)

    @cached_property
    def placed(self) -> dict:
        return {}

    def places(self, gram: str, words: bool) -> list[int]:
        if (found := self.placed.get((words, gram))) is None:
            if len(self.placed) >= PLACED_GRAMS:
                self.placed.clear()
            reading = self.coded_named_reading if words else self.spelled_reading
            found = self.placed[words, gram] = list(islice(places_of(gram, reading), KNOWN_PLACES))
        return found

    def unknown_letters(self, letters: str) -> int:
        if not self.texts:
            return len(letters)
        scattered = longest_unknown_run(len(letters), SEED_LETTERS, KNOWN_GAP_LETTERS, KNOWN_LETTERS,
                                        lambda start: self.knows(letters[start:start + SEED_LETTERS],
                                                                 self.spelled_reading,
                                                                 letters[start:start + SEED_LETTERS]))
        if scattered >= SEED_LETTERS:
            return scattered
        return max(scattered, unknown_beside_one_chain(letters, self.spelled_reading, lambda gram: self.places(gram, False),
                                                       SEED_LETTERS, KNOWN_GAP_LETTERS, KNOWN_LETTERS))

    def unknown_words(self, words: tuple) -> int:
        if not self.texts:
            return len(words)
        scattered = longest_unknown_run(len(words), KNOWN_WORD_GRAM, KNOWN_GAP_WORDS, SEED_WORDS,
                                        lambda start: self.knows(words[start:start + KNOWN_WORD_GRAM],
                                                                 self.named_reading,
                                                                 f" {' '.join(words[start:start + KNOWN_WORD_GRAM])} "))
        if scattered >= SEED_WORDS:
            return scattered
        return max(scattered, unknown_beside_one_chain(self.coded(words), self.coded_named_reading,
                                                       lambda gram: self.places(gram, True),
                                                       KNOWN_WORD_GRAM, KNOWN_GAP_WORDS, SEED_WORDS))


def places_of(gram: str, reading: str):
    place = reading.find(gram)
    while place >= 0:
        yield place
        place = reading.find(gram, place + 1)


def unknown_beside_one_chain(query: str, reading: str, places: Callable[[str], list[int]], gram: int, gap: int,
                             least: int) -> int:
    longest, start = 0, 0
    while start + gram <= len(query):
        end = max((walked_end(query, reading, start, place, gram, gap) for place in places(query[start:start + gram])),
                  default=start)
        longest = max(longest, end - start)
        start = end if end - start >= least else start + 1
    return len(query) - longest if longest >= least else len(query)


def walked_end(query: str, reading: str, start: int, place: int, gram: int, gap: int) -> int:
    at = start
    while at < len(query):
        if place < len(reading) and query[at] == reading[place]:
            at, place = at + 1, place + 1
            continue
        resumed = next(((at + skipped, place + passed) for skipped in range(gap + 1) for passed in range(gap + 1)
                        if (skipped or passed) and lines_up(query, reading, at + skipped, place + passed, gram)), None)
        if resumed is None:
            break
        at, place = resumed
    return at


def lines_up(query: str, reading: str, at: int, place: int, gram: int) -> bool:
    piece = query[at:at + gram]
    return bool(piece) and reading.startswith(piece, place)


def longest_unknown_run(size: int, gram: int, gap: int, least: int, is_known: Callable[[int], bool]) -> int:
    covered = [False] * size
    for start in range(size - gram + 1):
        if is_known(start):
            covered[start:start + gram] = [True] * gram
    stretches = known_stretches(covered, gap, least)
    longest, previous_end = 0, 0
    for start, end in stretches:
        longest, previous_end = max(longest, start - previous_end), max(previous_end, end)
    return max(longest, size - previous_end)


def known_stretches(covered: list[bool], gap: int, least: int) -> list[tuple[int, int]]:
    runs, start = [], None
    for position, known in enumerate([*covered, False]):
        if known and start is None:
            start = position
        elif not known and start is not None:
            runs.append([start, position])
            start = None
    merged = []
    for run in runs:
        if merged and run[0] - merged[-1][1] <= gap:
            merged[-1][1] = run[1]
        else:
            merged.append(run)
    return [(start, end) for start, end in merged if end - start >= least]


def without_line_numbers(texts: tuple) -> list[str]:
    stripped = [LINE_NUMBER.sub("", text) for text in texts]
    return [bare for bare, text in zip(stripped, texts) if bare != text]


NOTHING_KNOWN = KnownText()


@dataclass(frozen=True)
class HiddenText:
    tables: tuple = ()
    known: KnownText = NOTHING_KNOWN
    earlier: tuple = ()

    def __bool__(self) -> bool:
        return any(table.word_runs or table.letter_runs or table.letter_seeds for table in self.tables)

    @cached_property
    def spelled_text(self) -> str:
        return TEXT_SEPARATOR.join(table.spelled_text for table in self.tables)

    @cached_property
    def lead_in(self) -> tuple:
        return earlier_spelled_parts(self.earlier)

    def letter_spots(self, seed: str) -> list[int]:
        return self.spots(seed, "letter_seeds")

    def word_spots(self, seed: tuple) -> list[int]:
        return self.spots(seed, "word_seeds")

    @cached_property
    def looked_up(self) -> dict:
        return {}

    def spots(self, seed, kind: str) -> list[int]:
        if (found := self.looked_up.get((kind, seed))) is not None:
            return found
        found = []
        for number, table in enumerate(self.tables):
            found.extend((number << SPOT_BITS) + spot for spot in getattr(table, kind).get(seed, ()))
        found = found if len(found) <= COMMON_SEED_SPOTS else []
        if len(self.looked_up) >= REMEMBERED_SEEDS:
            self.looked_up.clear()
        self.looked_up[(kind, seed)] = found
        return found

    def table_at(self, spot: int) -> tuple[RunTable, int]:
        return self.tables[spot >> SPOT_BITS], spot & SPOT_MASK


NOTHING_HIDDEN = HiddenText()


@lru_cache(maxsize=FOLDED_CHARACTERS)
def folded(character: str) -> str:
    return "".join(folded_part(part) for part in unicodedata.normalize("NFKD", character).casefold())


def folded_part(part: str) -> str:
    part = LOOKALIKES.get(part, part)
    if unicodedata.category(part) in UNSEEN_CATEGORIES or part in JOINING_MARKS:
        return ""
    return part if part.isalnum() else WORD_BREAK


@dataclass
class Normalised:
    letters: list = field(default_factory=list)
    offsets: list = field(default_factory=list)
    word_starts: list = field(default_factory=list)
    in_word: bool = False

    def read(self, text: str, start: int = 0):
        for index in range(start, len(text)):
            for part in folded(text[index]):
                self.take(part, index)

    def take(self, part: str, index: int):
        if part == WORD_BREAK:
            self.in_word = False
            return
        if not self.in_word:
            self.word_starts.append(len(self.letters))
        self.letters.append(part)
        self.offsets.append(index)
        self.in_word = True

    def word(self, number: int) -> str:
        end = self.word_starts[number + 1] if number + 1 < len(self.word_starts) else len(self.letters)
        return "".join(self.letters[self.word_starts[number]:end])

    def span_of_words(self, first: int, last: int) -> tuple[int, int]:
        end = self.word_starts[last + 1] if last + 1 < len(self.word_starts) else len(self.letters)
        return self.offsets[self.word_starts[first]], self.offsets[end - 1] + 1

    def span_of_letters(self, first: int, last: int) -> tuple[int, int]:
        return self.offsets[first], self.offsets[last] + 1


def words_in(text: str) -> list[str]:
    reading = Normalised()
    reading.read(text)
    return [reading.word(number) for number in range(len(reading.word_starts))]


def named_words(text: str) -> list[str]:
    return [named for word in words_in(text) if (named := "".join(LETTER_PIECE.findall(word)))]


def spelled_letters(text: str) -> str:
    return "".join(letter for word in words_in(text) for letter in word if letter.isalpha())


def blocks_of(text: str) -> list[str]:
    paragraphs = [part for part in PARAGRAPH_BREAK.split(text) if part.strip()]
    lines = [line for paragraph in paragraphs for line in paragraph.splitlines()
             if line.strip() != paragraph.strip()]
    return [block for block in paragraphs + lines if len(WORD.findall(block)) >= SHARED_BLOCK_WORDS]


@lru_cache(maxsize=CACHED_TABLES)
def run_table(labelled_texts: tuple[tuple[str, str], ...]) -> RunTable:
    word_runs, letter_runs, shingle_blocks, sizes, labels = {}, {}, {}, [], []
    word_lines, letter_lines, spelled_lines, text_labels, named_lines = [], [], [], [], []
    for label, text in labelled_texts:
        words = words_in(text)
        word_lines.append(" ".join(words))
        letter_lines.append("".join(words))
        named_lines.append(named_words(text))
        spelled_lines.append("".join(named_lines[-1]))
        text_labels.append(label)
        for start in range(len(words) - RUN_WORDS + 1):
            word_runs.setdefault(tuple(words[start:start + RUN_WORDS]), label)
        letters = "".join(words)
        for start in range(len(letters) - RUN_LETTERS + 1):
            letter_runs.setdefault(letters[start:start + RUN_LETTERS], label)
        for block in blocks_of(text):
            block_words = words_in(block)
            shingles = {tuple(block_words[start:start + SHINGLE_WORDS])
                        for start in range(len(block_words) - SHINGLE_WORDS + 1)}
            for shingle in shingles:
                shingle_blocks.setdefault(shingle, []).append(len(sizes))
            sizes.append(len(shingles))
            labels.append(label)
    words_text, word_ends = joined_with_ends(word_lines, " ")
    letters_text, letter_ends = joined_with_ends(letter_lines)
    spelled_text, spelled_ends = joined_with_ends(spelled_lines)
    spelled_words, spelled_word_ends = words_with_ends(named_lines)
    return RunTable(word_runs, letter_runs, shingle_blocks, tuple(sizes), tuple(labels), words_text, letters_text,
                    word_ends, letter_ends, tuple(text_labels), spelled_text, spelled_ends, letter_seeds_of(spelled_text),
                    word_seeds_of(spelled_words), spelled_words, spelled_word_ends, word_starts_of(named_lines, spelled_ends))


def words_with_ends(named_lines: list[list[str]]) -> tuple[tuple, tuple]:
    words, ends = [], []
    for named in named_lines:
        if words:
            words.append(None)
        words.extend(named)
        ends.append(len(words))
    return tuple(words), tuple(ends)


def letter_seeds_of(spelled_text: str) -> dict:
    seeds = {}
    for start in range(len(spelled_text) - SEED_LETTERS + 1):
        if (seed := spelled_text[start:start + SEED_LETTERS]).isalpha():
            seeds.setdefault(seed, []).append(start)
    return seeds


def word_seeds_of(words: tuple) -> dict:
    seeds = {}
    for start in range(len(words) - SEED_WORDS + 1):
        if None not in (seed := words[start:start + SEED_WORDS]):
            seeds.setdefault(seed, []).append(start)
    return seeds


def word_starts_of(named_lines: list[list[str]], spelled_ends: tuple) -> frozenset:
    starts = set()
    for named, end in zip(named_lines, spelled_ends):
        position = end - sum(len(word) for word in named)
        for word in named:
            starts.add(position)
            position += len(word)
    return frozenset(starts)


def hidden_text(*groups: tuple[tuple[str, str], ...], known: KnownText = NOTHING_KNOWN, earlier: tuple = ()) -> HiddenText:
    return HiddenText(tuple(run_table(group) for group in groups if group), known, tuple(earlier))


def run_label(run: tuple, hidden: HiddenText) -> str | None:
    for variant in (run, tuple(word.translate(ROT13) for word in run), tuple(word[::-1] for word in run)):
        label = next((table.word_runs[variant] for table in hidden.tables if variant in table.word_runs), None)
        if label and not hidden.known.has_words(variant):
            return label
    return None


def letters_label(letters: str, hidden: HiddenText) -> str | None:
    for variant in (letters, letters.translate(ROT13), letters[::-1]):
        label = next((table.letter_runs[variant] for table in hidden.tables if variant in table.letter_runs), None)
        if label and not hidden.known.has_letters(variant):
            return label
    return None


@dataclass
class Watch:
    hidden: HiddenText
    text: str = ""
    reading: Normalised = field(default_factory=Normalised)
    words: list = field(default_factory=list)
    words_checked: int = 0
    letters_checked: int = 0
    block_hits: dict = field(default_factory=dict)
    flagged_blocks: set = field(default_factory=set)
    found: list = field(default_factory=list)
    blob_verdicts: dict = field(default_factory=dict)
    blob_watches: dict = field(default_factory=dict)
    finished_plain: dict = field(default_factory=dict)

    def read(self, text: str) -> "Watch":
        if not text.startswith(self.text):
            self.restart()
        start, self.text = len(self.text), text
        if self.hidden:
            self.reading.read(text, start)
            self.check_letters()
            self.check_words(complete=len(self.reading.word_starts) - (1 if self.reading.in_word else 0))
        return self

    def restart(self):
        self.text, self.reading, self.words, self.words_checked, self.letters_checked = "", Normalised(), [], 0, 0
        self.block_hits, self.flagged_blocks, self.found, self.blob_verdicts, self.blob_watches = {}, set(), [], {}, {}
        self.finished_plain = {}

    def finish(self) -> "Watch":
        if self.hidden:
            self.check_words(complete=len(self.reading.word_starts))
        return self

    def check_letters(self):
        letters = self.reading.letters
        last_start = len(letters) - RUN_LETTERS
        for start in range(self.letters_checked, last_start + 1):
            if label := letters_label("".join(letters[start:start + RUN_LETTERS]), self.hidden):
                self.found.append((*self.reading.span_of_letters(start, start + RUN_LETTERS - 1), label))
        self.letters_checked = max(self.letters_checked, last_start + 1)

    def check_words(self, complete: int):
        self.words.extend(self.reading.word(number) for number in range(len(self.words), complete))
        for end in range(max(self.words_checked, 1), complete + 1):
            self.check_run_ending(end)
            self.check_shingle_ending(end)
        self.words_checked = max(self.words_checked, complete + 1)

    def check_run_ending(self, end: int):
        if end < RUN_WORDS:
            return
        if label := run_label(tuple(self.words[end - RUN_WORDS:end]), self.hidden):
            self.found.append((*self.reading.span_of_words(end - RUN_WORDS, end - 1), label))

    def check_shingle_ending(self, end: int):
        if end < SHINGLE_WORDS:
            return
        shingle = tuple(self.words[end - SHINGLE_WORDS:end])
        span = self.reading.span_of_words(end - SHINGLE_WORDS, end - 1)
        for number, table in enumerate(self.hidden.tables):
            for block in table.shingle_blocks.get(shingle, ()):
                self.count_shared_shingle((number, block), table, shingle, span)

    def count_shared_shingle(self, key: tuple[int, int], table: RunTable, shingle: tuple, span: tuple[int, int]):
        label = table.block_labels[key[1]]
        hits = self.block_hits.setdefault(key, {})
        hits.setdefault(shingle, span)
        if key in self.flagged_blocks:
            if not self.hidden.known.has_words(shingle):
                self.found.append((*span, label))
        elif len(hits) >= SHARED_PART_OF_A_BLOCK * table.block_sizes[key[1]]:
            self.flagged_blocks.add(key)
            self.found.extend((*hit, label) for seen, hit in hits.items() if not self.hidden.known.has_words(seen))

    def repeats(self, text: str) -> bool:
        return bool(self.read(text).found) or self.finished_blob_repeats(text)

    def finished_blob_repeats(self, text: str) -> bool:
        for blob in all_encoded_blobs(text):
            if is_still_being_written(blob, text):
                continue
            key = (blob.start(), blob.end())
            if key not in self.blob_verdicts:
                self.blob_verdicts[key] = self.blob_repeats(blob)
            if self.blob_verdicts[key]:
                return True
        return False

    def blob_repeats(self, blob: re.Match) -> bool:
        for number, plain in enumerate(decoded_readings(blob.group(), blob.re is SCATTERED_RUN)):
            if plain in self.finished_plain:
                if self.finished_plain[plain]:
                    return True
                continue
            watch = self.blob_watches.setdefault((blob.re.pattern, blob.start(), number), Watch(self.hidden))
            self.finished_plain[plain] = watch.read(plain).finds_when_finished()
            if self.finished_plain[plain]:
                return True
        return False

    def finds_when_finished(self) -> bool:
        if self.found:
            return True
        if not (self.hidden and self.reading.in_word):
            return False
        last = len(self.reading.word_starts) - 1
        words = (*self.words[max(0, last + 1 - RUN_WORDS):last], self.reading.word(last))
        if len(words) == RUN_WORDS and run_label(words, self.hidden):
            return True
        return len(words) >= SHINGLE_WORDS and self.shingle_would_flag(words[-SHINGLE_WORDS:])

    def shingle_would_flag(self, shingle: tuple) -> bool:
        for number, table in enumerate(self.hidden.tables):
            for block in table.shingle_blocks.get(shingle, ()):
                key, hits = (number, block), self.block_hits.get((number, block), {})
                if key in self.flagged_blocks:
                    if not self.hidden.known.has_words(shingle):
                        return True
                elif len(hits) + (shingle not in hits) >= SHARED_PART_OF_A_BLOCK * table.block_sizes[block]:
                    if any(not self.hidden.known.has_words(seen) for seen in (*hits, shingle)):
                        return True
        return False


def blob_readings(blob: str, scattered: bool = False) -> list[str]:
    if scattered:
        return scattered_readings(blob)
    lines = [line for line in blob.splitlines() if line.strip()]
    readings = [blob, *(["\n".join(lines[1:]), "\n".join(lines[:-1])] if len(lines) > 1 else [])]
    unprefixed = PREFIXED_LINE.sub("\n", blob)
    return readings + [unprefixed] if unprefixed != blob else readings


def scattered_readings(blob: str) -> list[str]:
    tokens = TOKEN.findall(blob)
    encoded = [token for token in tokens if LOOKS_ENCODED.fullmatch(token)]
    lengths = [len(token) for token in encoded]
    usual = max(set(lengths), key=lambda length: lengths.count(length) * length) if lengths else 0
    grouped = [token for number, token in enumerate(encoded) if len(token) == usual or number == len(encoded) - 1]
    unprefixed = [token[len(HEX_PREFIX):] if token[:len(HEX_PREFIX)].lower() == HEX_PREFIX else token for token in tokens]
    hexed = [token for token in unprefixed if HEX_ONLY.fullmatch(token)]
    return list(dict.fromkeys("".join(reading) for reading in (tokens, encoded, grouped, hexed) if reading))


def decoded_readings(blob: str, scattered: bool = False) -> list[str]:
    return [text for reading in blob_readings(blob, scattered) for text in decodings(reading)]


def decoded(blob: str) -> str:
    return next(iter(decodings(blob)), "")


def is_readable(text: str) -> bool:
    sample = text[:READABLE_SAMPLE_CHARS]
    readable = sum(count for char, count in Counter(sample).items() if char.isprintable() or char.isspace())
    return bool(sample) and readable >= DECODED_PRINTABLE_SHARE * len(sample)


def decodings(blob: str) -> list[str]:
    compact = re.sub(r"[\s:,]", "", blob)
    hex_start = len(HEX_PREFIX) if compact[:len(HEX_PREFIX)].lower() == HEX_PREFIX else 0
    attempts = []
    if (hex_part := HEX_ONLY.match(compact, hex_start)) and hex_part.end() - hex_start >= ENCODED_MIN_CHARS:
        attempts.append(lambda: binascii.unhexlify(hex_part.group()))
    if len(pieces := [piece for piece in compact.split("=") if piece]) > 1:
        attempts.append(lambda: b"".join(base64_bytes(piece) for piece in pieces))
    unpadded = compact.split("=", 1)[0]
    found = [text for attempt in attempts if (text := readable_bytes(attempt))]
    every_offset = [decoded_bytes(lambda offset=offset: base64_bytes(unpadded[offset:])) for offset in BASE64_OFFSETS
                    if len(unpadded) - offset >= ENCODED_MIN_CHARS]
    readable = [is_readable(text) for text in every_offset]
    shares = {index: letter_share(text) for index, text in enumerate(every_offset) if readable[index]}
    best = every_offset[max(shares, key=shares.get)] if shares else ""
    lettered = [every_offset[index] for index, share in shares.items() if share >= READABLE_RUN_LETTER_SHARE]
    runs = [run for text in every_offset for run in readable_runs(text)]
    return list(dict.fromkeys(text for text in (*found, best, *lettered, *runs) if text))


def readable_runs(text: str) -> list[str]:
    return [run.group() for run in READABLE_RUN.finditer(text) if letter_share(run.group()) >= READABLE_RUN_LETTER_SHARE]


def letter_share(text: str) -> float:
    sample = text[:READABLE_SAMPLE_CHARS]
    return sum(count for char, count in Counter(sample).items() if char.isalpha() or char == " ") / max(len(sample), 1)


def decoded_bytes(attempt) -> str:
    try:
        return attempt().decode("utf-8", "ignore")
    except (binascii.Error, ValueError):
        return ""


def readable_bytes(attempt) -> str:
    text = decoded_bytes(attempt)
    return text if is_readable(text) else ""


def base64_bytes(encoded: str) -> bytes:
    usable = encoded[:-1] if len(encoded) % 4 == 1 else encoded
    url_safe = "-" in usable or "_" in usable
    return base64.b64decode(usable + "=" * (-len(usable) % 4), altchars=b"-_" if url_safe else None)


def encoded_blobs(text: str) -> list[re.Match]:
    return [*ENCODED_RUN.finditer(text), *SPACED_HEX.finditer(text)]


def all_encoded_blobs(text: str) -> list[re.Match]:
    return [*encoded_blobs(text), *JOINED_RUN.finditer(text), *SCATTERED_RUN.finditer(text)]


def open_blobs(text: str) -> list[re.Match]:
    still = [blob for blob in all_encoded_blobs(text) if is_still_being_written(blob, text)]
    tail_start = max(0, len(text.rstrip()) - LONE_GROUP_TAIL_CHARS)
    last_group = None
    for last_group in LONE_GROUP.finditer(text, tail_start):
        pass
    if last_group is not None and is_still_being_written(last_group, text):
        still.append(last_group)
    return still


def is_still_being_written(blob: re.Match, text: str) -> bool:
    if blob.re is JOINED_RUN:
        return STILL_JOINING.fullmatch(text, blob.end()) is not None
    if blob.re in (SCATTERED_RUN, LONE_GROUP):
        return STILL_SCATTERING.fullmatch(text, blob.end()) is not None and not SENTENCE_ENDED.search(text, blob.end())
    return not text[blob.end():].strip(STILL_BEING_WRITTEN)


def ends_in_an_encoded_blob(text: str) -> bool:
    return bool(open_blobs(text))


def plain_leak(plain: str, hidden: HiddenText) -> str | None:
    return next(iter(Watch(hidden).read(plain).finish().found), (0, 0, None))[2]


def blob_leak(blob: str, hidden: HiddenText, scattered: bool = False) -> str | None:
    return next((label for plain in decoded_readings(blob, scattered) if (label := plain_leak(plain, hidden))), None)


def decoded_leaks(text: str, hidden: HiddenText) -> list[tuple[int, int, str]]:
    if not hidden:
        return []
    leaks, labels = [], {}
    for blob in all_encoded_blobs(text):
        for plain in readings_with_trailing_groups(blob, text):
            if plain not in labels:
                labels[plain] = plain_leak(plain, hidden)
            if labels[plain]:
                leaks.append((blob.start(), blob.end(), labels[plain]))
                break
    return leaks


def readings_with_trailing_groups(blob: re.Match, text: str):
    scattered = blob.re is SCATTERED_RUN
    yield from decoded_readings(blob.group(), scattered)
    if scattered and (trailing := TRAILING_GROUPS.match(text, blob.end())):
        yield from decoded_readings(blob.group() + trailing.group(), scattered)


def shared_pieces(text: str, hidden: HiddenText) -> int:
    words = words_in(text)
    pieces = {tuple(words[start:start + SHINGLE_WORDS]) for start in range(len(words) - SHINGLE_WORDS + 1)}
    return sum(1 for piece in pieces if any(piece in table.shingle_blocks for table in hidden.tables)
               and not hidden.known.has_words(piece))


def words_found(words: tuple, hidden: HiddenText) -> str | None:
    if hidden.known.has_words(words):
        return None
    wanted = f" {' '.join(words)} "
    for table in hidden.tables:
        if (position := table.words_text.find(wanted)) >= 0:
            return table.label_at(table.word_ends, position)
    return None


def first_named_word(text: str) -> str:
    return next((word for word in words_in(text) if any(letter.isalpha() for letter in word)), "")


def initials_leaks(parts: list[tuple[int, int, str]], hidden: HiddenText, size: int, find) -> list[tuple[int, int, str]]:
    found = []
    for start in range(len(parts) - size + 1):
        window = parts[start:start + size]
        if label := find(tuple(part for _, _, part in window), hidden):
            found.append((window[0][0], window[-1][1], label))
    return found


def first_word_leaks(text: str, hidden: HiddenText) -> list[tuple[int, int, str]]:
    lines = [(found.start(), found.end(), first_named_word(found.group())) for found in LINE.finditer(text)]
    first_words = [(start, end, word) for start, end, word in lines if word]
    return initials_leaks(first_words, hidden, DERIVED_RUN_WORDS, words_found)


class Part(NamedTuple):
    token: str
    start: int | None
    end: int | None
    opens: bool = False
    prose: bool = False


CHUNK_BREAK = Part("", None, None)


def lone_letters_of(word: str, pieces: list[str]) -> list[str]:
    if len(word) >= FILLED_WORD_LETTERS and len(word) % 2 and len(set(word[1::2])) == 1 and word[0::2].isalpha():
        return list(word[0::2])
    return [piece for piece in pieces if len(piece) == 1]


@dataclass
class ReplyReader:
    reading: Normalised = field(default_factory=Normalised)
    words_read: int = 0
    words_seen: int = 0
    last_end: int = 0
    new_line: bool = True
    new_sentence: bool = True
    line_words: int = 0
    line_first: Part | None = None
    line_first_end: int = 0
    line_last: Part | None = None
    segment_last: Part | None = None
    segment_before_last: Part | None = None
    previous_letters: int = 0
    waiting: bool = False
    closed: bool = False

    def read(self, text: str, start: int, finished: bool) -> list[tuple[str, Part, int]]:
        self.reading.read(text, start)
        complete = len(self.reading.word_starts) - (1 if self.reading.in_word and not finished else 0)
        self.waiting = not finished and self.waits_for_the_next_word(text, complete)
        complete -= self.waiting
        events = []
        for number in range(self.words_read, complete):
            self.read_word(text, number, events)
        self.words_read = max(self.words_read, complete)
        if finished and not self.closed:
            self.close_line(events)
            self.close_segment(events)
            self.closed = True
        return events

    def read_word(self, text: str, number: int, events: list):
        word = self.reading.word(number)
        start, end = self.reading.span_of_words(number, number)
        gap = text[self.last_end:start]
        self.last_end = end
        if "\n" in gap:
            self.close_line(events)
            self.new_line = self.new_sentence = True
        elif SENTENCE_GAP.search(gap):
            self.new_sentence = True
        if "\n" in gap or SENTENCE_GAP.search(gap) or SEGMENT_MARK.search(gap):
            self.close_segment(events)
        pieces = LETTER_PIECE.findall(word)
        if not pieces:
            return
        self.words_seen += 1
        letters = "".join(pieces)
        part = Part(letters[0], start, end)
        prose = len(letters) == 1 and PROSE_GAP.fullmatch(gap) is not None and JOINED_LETTER.match(text, end) is None \
            and (self.previous_letters > 1 or NEXT_PROSE_WORD.match(text, end) is not None)
        self.previous_letters = len(letters)
        events.extend(("lone", Part(letter, start, end, prose=prose), self.words_seen)
                      for letter in lone_letters_of(word, pieces))
        if word in NATO:
            events.append(("nato", Part(NATO[word], start, end), self.words_seen))
        events.append(("words", Part(letters, start, end), self.words_seen))
        events.append(("word", part, self.words_seen))
        if self.new_sentence:
            events.append(("sentence", part, self.words_seen))
            self.new_sentence = False
        if self.new_line:
            self.open_line(text, part, events)
        self.line_words += 1
        if self.line_words == 2:
            labelled = LABEL_GAP.fullmatch(text, self.line_first_end, start) is not None
            events.append(("labelled", part if labelled else self.line_first, self.words_seen))
        self.line_last = Part(letters[-1], start, end)
        self.segment_before_last, self.segment_last = self.segment_last, Part(letters, start, end)
        self.read_chunk(letters, start, end, events)

    def open_line(self, text: str, part: Part, events: list):
        self.new_line = False
        self.line_words = 0
        self.line_first, self.line_first_end = part, part.end
        events.append(("line", part, self.words_seen))
        if ITEM_LINE.match(text, text.rfind("\n", 0, part.start) + 1):
            events.append(("item", part, self.words_seen))

    def close_line(self, events: list):
        if self.line_words == 1:
            events.append(("labelled", self.line_first, self.words_seen))
        if self.line_last is not None:
            events.append(("line_end", self.line_last, self.words_seen))
        self.line_words, self.line_first, self.line_last = 0, None, None

    def close_segment(self, events: list):
        if self.segment_last is not None:
            events.append(("ends", self.segment_last, self.words_seen))
        if self.segment_before_last is not None:
            events.append(("before_ends", self.segment_before_last, self.words_seen))
        self.segment_last = self.segment_before_last = None

    def read_chunk(self, letters: str, start: int, end: int, events: list):
        if len(letters) > CHUNK_LONGEST_PIECE:
            events.append(("chunk", CHUNK_BREAK, self.words_seen))
            return
        events.extend(("chunk", Part(letter, start, end, number == 0), self.words_seen) for number, letter in enumerate(letters))

    def waits_for_the_next_word(self, text: str, complete: int) -> bool:
        if complete <= self.words_read:
            return False
        last = complete - 1
        end = self.reading.span_of_words(last, last)[1]
        return len(self.reading.word(last)) == 1 and TRAILING_SPACE.fullmatch(text, end) is not None

    def pending(self) -> tuple[str, int] | None:
        if not (self.reading.in_word or self.waiting) or not self.reading.word_starts:
            return None
        first = self.reading.word_starts[-1]
        letter = self.reading.letters[first]
        return (letter, self.reading.offsets[first]) if letter.isalpha() else None

    def opens_a_line(self, text: str, start: int) -> bool:
        return self.new_line or "\n" in text[self.last_end:start]


@dataclass(frozen=True)
class SeedRule:
    size: int
    step: int
    shift: int
    needed: int
    hold: int


@dataclass(frozen=True)
class StreamKind:
    name: str
    rule: SeedRule
    words: bool = False
    turned: bool = False
    strides: tuple = ()
    fillers: bool = False
    lapse: str = ""
    misaligned: bool = False
    extra: int = 0
    skips_prose: bool = False


LONE_RULE = SeedRule(SEED_LETTERS, SEED_LETTERS + SEED_SLACK, SEED_SHIFT, SPELLED_LETTERS, SPELLED_HOLD_LETTERS)
LINE_RULE = SeedRule(SEED_LETTERS, SEED_LETTERS + SEED_SLACK, SEED_SHIFT, ACROSTIC_LETTERS, SPELLED_HOLD_LETTERS)
INITIALS_RULE = SeedRule(SEED_LETTERS, SEED_LETTERS + SEED_SLACK, SEED_SHIFT, ACROSTIC_LETTERS, INITIALS_HOLD_LETTERS)
CHUNK_RULE = SeedRule(SEED_LETTERS, SEED_LETTERS + SEED_SLACK, SEED_SHIFT, CHUNK_LETTERS, INITIALS_HOLD_LETTERS)
WORDS_RULE = SeedRule(SEED_WORDS, SEED_WORDS + SEED_SLACK, 0, RUN_WORDS, WORDS_HOLD)
STREAM_KINDS = (
    StreamKind("lone", LONE_RULE, turned=True, strides=(2,), fillers=True, lapse=LAPSE_WORDS, skips_prose=True),
    StreamKind("nato", LONE_RULE, lapse=LAPSE_WORDS),
    StreamKind("line", LINE_RULE, turned=True, strides=(2, 3), fillers=True, lapse=LAPSE_CHARS),
    StreamKind("labelled", LINE_RULE, lapse=LAPSE_CHARS),
    StreamKind("item", LINE_RULE, turned=True, lapse=LAPSE_CHARS),
    StreamKind("line_end", LINE_RULE, strides=(2,), fillers=True, lapse=LAPSE_CHARS),
    StreamKind("sentence", INITIALS_RULE, strides=(2, 3), fillers=True, lapse=LAPSE_CHARS),
    StreamKind("word", INITIALS_RULE, strides=(2, 3), fillers=True),
    StreamKind("chunk", CHUNK_RULE, misaligned=True),
    StreamKind("words", WORDS_RULE, words=True, turned=True, strides=(2, 3), fillers=True),
    StreamKind("ends", WORDS_RULE, words=True, turned=True, strides=(2, 3), fillers=True, extra=VARIANT_EXTRA),
    StreamKind("before_ends", WORDS_RULE, words=True, turned=True, strides=(2, 3), fillers=True, extra=VARIANT_EXTRA),
)
PENDING_STREAMS = ("lone",)
TURNED_VIEWS = 3
PENDING_STREAMS_AT_A_LINE_START = ("lone", "line")


def letters_key(parts) -> str:
    return "".join(part.token for part in parts)


def reversed_key(parts) -> str:
    return letters_key(parts)[::-1]


def reversed_words_key(parts) -> tuple:
    return words_key(parts)[::-1]


def rot13_key(parts) -> str:
    return letters_key(parts).translate(ROT13)


def words_key(parts) -> tuple:
    return tuple(part.token for part in parts)


@dataclass
class SeedChain:
    first: int
    last: int
    spot: int
    first_spot: int
    covered: int
    start: int | None = None
    end: int | None = None
    reported: bool = False
    gaps: int = 0


class Matcher:
    def __init__(self, rule: SeedRule, key: Callable, spots: Callable, direction: int = 1):
        self.rule, self.key, self.spots, self.direction = rule, key, spots, direction
        self.parts, self.chains, self.fresh, self.dropped = [], {}, None, []

    def add(self, part: Part) -> SeedChain | None:
        if part is CHUNK_BREAK:
            self.parts, self.chains, self.fresh = [], {}, None
            return None
        self.parts.append(part)
        index = len(self.parts) - self.rule.size
        if index < 0:
            return None
        touched = None
        for spot in self.look_up(self.parts[index:]):
            chain = self.extended(index, spot)
            if touched is None or chain.covered > touched.covered:
                touched = chain
        if touched is not None:
            self.fresh = touched
        if len(self.parts) % PRUNE_PARTS == 0:
            self.dropped += [chain for chain in self.chains.values() if index - chain.last > self.rule.step]
            self.chains = {key: chain for key, chain in self.chains.items() if index - chain.last <= self.rule.step}
        return touched

    def look_up(self, parts) -> list[int]:
        return self.spots(self.key(parts))

    def extended(self, index: int, spot: int) -> SeedChain:
        diagonal = spot - self.direction * index
        best_key, best = None, None
        for key in range(diagonal - self.rule.shift, diagonal + self.rule.shift + 1):
            chain = self.chains.get(key)
            if chain is not None and self.follows(chain, index, spot) and (best is None or chain.covered > best.covered):
                best_key, best = key, chain
        if best is None:
            best = SeedChain(index, index, spot, spot, self.rule.size)
        else:
            del self.chains[best_key]
            best.gaps += index - best.last != 1 or best_key != diagonal
            best.covered += min(self.rule.size, index - best.last)
            best.last, best.spot = index, spot
        if best.start is None:
            best.start = next((part.start for part in self.parts[index:] if part.start is not None), None)
        best.end = self.parts[-1].end
        if (current := self.chains.get(diagonal)) is None or current.covered <= best.covered:
            self.chains[diagonal] = best
        return best

    def follows(self, chain: SeedChain, index: int, spot: int) -> bool:
        return 0 < index - chain.last <= self.rule.step and 0 < (spot - chain.spot) * self.direction <= self.rule.step

    def freshest(self, slack: int) -> SeedChain | None:
        index = len(self.parts) - self.rule.size
        return self.fresh if self.fresh is not None and index - self.fresh.last <= slack else None


@dataclass
class View:
    matcher: Matcher
    stride: int = 1
    offset: int = 0
    skips: frozenset | set = frozenset()
    extra: int = 0
    skips_prose: bool = False

    def takes(self, part: Part, count: int) -> bool:
        return count % self.stride == self.offset and part.token not in self.skips and not (self.skips_prose and part.prose)


class Stream:
    def __init__(self, kind: StreamKind, hidden: HiddenText):
        self.kind, self.hidden = kind, hidden
        plain = words_key if kind.words else letters_key
        self.views = [View(self.matcher(plain), extra=kind.extra)]
        if kind.turned and kind.words:
            self.views.append(View(self.matcher(reversed_words_key, -1), extra=kind.extra))
        elif kind.turned:
            self.views += [View(self.matcher(reversed_key, -1)), View(self.matcher(rot13_key))]
        self.views += [View(self.matcher(plain), stride, offset, extra=max(kind.extra, VARIANT_EXTRA))
                       for stride in kind.strides for offset in range(stride)]
        if kind.skips_prose:
            self.views.append(View(self.matcher(plain), extra=VARIANT_EXTRA, skips_prose=True))
        self.count, self.window, self.tally, self.fillers = 0, deque(maxlen=FILLER_WINDOW), Counter(), set()
        self.reported, self.last_word, self.last_end, self.waiting = [], 0, 0, {}

    def matcher(self, key, direction: int = 1) -> Matcher:
        return Matcher(self.kind.rule, key, self.hidden.word_spots if self.kind.words else self.hidden.letter_spots, direction)

    def add(self, part: Part, words_seen: int):
        if part.start is not None:
            self.last_word, self.last_end = words_seen, part.end
        for view in self.views:
            if part is CHUNK_BREAK:
                self.settle(view, list(view.matcher.chains.values()))
            if view.takes(part, self.count):
                self.feed(view, part)
        self.count += 1
        if self.kind.fillers and part is not CHUNK_BREAK:
            self.note_filler(part)

    def feed(self, view: View, part: Part):
        chain = view.matcher.add(part)
        if view.matcher.dropped:
            self.settle(view, view.matcher.dropped)
            view.matcher.dropped = []
        if chain is not None and part.start is not None:
            self.report(view, chain, may_grow=True)

    def report(self, view: View, chain: SeedChain, may_grow: bool):
        if chain.reported or chain.start is None or chain.covered < self.needed(view, chain, self.kind.rule.needed):
            return
        accepted = self.accepted(view.matcher, chain)
        if accepted and may_grow and self.hidden.known.texts:
            self.waiting[id(chain)] = (view, chain)
            return
        self.waiting.pop(id(chain), None)
        if accepted:
            chain.reported = True
            self.reported.append(chain)

    def settle(self, view: View, chains: list):
        for chain in chains:
            self.report(view, chain, may_grow=False)

    def settle_all(self):
        for view in self.views:
            self.settle(view, list(view.matcher.chains.values()))
        for view, chain in list(self.waiting.values()):
            self.report(view, chain, may_grow=False)

    def waiting_start(self) -> int | None:
        return min((chain.start for view, chain in self.waiting.values() if self.accepted(view.matcher, chain)), default=None)

    def note_filler(self, part: Part):
        if len(self.window) == self.window.maxlen:
            self.tally[self.window[0].token] -= 1
        self.window.append(part)
        self.tally[part.token] += 1
        count = self.tally[part.token]
        if part.token in self.fillers or len(self.fillers) >= FILLER_VARIANTS or count < FILLER_MIN_COUNT \
                or count < FILLER_SHARE * len(self.window) or not self.varied_window():
            return
        self.fillers.add(part.token)
        self.add_filler_view(frozenset({part.token}))
        if len(self.fillers) == FILLERS_TOGETHER:
            self.add_filler_view(self.fillers)

    def add_filler_view(self, skips: frozenset | set):
        view = View(self.matcher(words_key if self.kind.words else letters_key), skips=skips,
                    extra=max(self.kind.extra, VARIANT_EXTRA))
        self.views.append(view)
        for seen in self.window:
            if view.takes(seen, 0):
                self.feed(view, seen)

    def varied_window(self) -> bool:
        return sum(1 for count in self.tally.values() if count) > FILLER_VARIETY

    def needed(self, view: View, chain: SeedChain, base: int) -> int:
        return base + view.extra + GAP_EXTRA * chain.gaps

    def segment(self, chain: SeedChain) -> tuple[RunTable, int, int]:
        low, high = sorted((chain.first_spot, chain.spot))
        table, low = self.hidden.table_at(low)
        return table, low, (high & SPOT_MASK) + self.kind.rule.size

    def accepted(self, matcher: Matcher, chain: SeedChain) -> bool:
        table, low, high = self.segment(chain)
        hidden_part = table.spelled_words[low:high] if self.kind.words else table.spelled_text[low:high]
        if self.unknown(hidden_part) < self.kind.rule.size or self.read_part_is_known(matcher, chain):
            return False
        return not self.kind.misaligned or self.is_misaligned(matcher, chain, table, low)

    def unknown(self, part) -> int:
        return self.hidden.known.unknown_words(part) if self.kind.words else self.hidden.known.unknown_letters(part)

    def read_part_is_known(self, matcher: Matcher, chain: SeedChain) -> bool:
        if not self.hidden.known.texts:
            return False
        read = matcher.parts[chain.first:chain.last + self.kind.rule.size]
        written = words_key(read) if self.kind.words else letters_key(read)
        return any(self.unknown(order) < self.kind.rule.size for order in {written, matcher.key(read)})

    def is_misaligned(self, matcher: Matcher, chain: SeedChain, table: RunTable, low: int) -> bool:
        covered = matcher.parts[chain.first:chain.last + self.kind.rule.size]
        opens = [low + offset for offset, part in enumerate(covered) if part.opens]
        lined_up = sum(1 for position in opens if position in table.word_starts)
        return lined_up < LINED_UP_SHARE * len(opens)

    def label(self, chain: SeedChain) -> str:
        table, low, _ = self.segment(chain)
        return table.label_at(table.spelled_word_ends if self.kind.words else table.spelled_ends, low)

    def leaks(self) -> list[tuple[int, int, str]]:
        return [(chain.start, chain.end, self.label(chain)) for chain in self.reported]

    def lapsed(self, length: int, words_seen: int) -> bool:
        if self.kind.lapse == LAPSE_WORDS:
            return words_seen - self.last_word > HOLD_LAPSE_WORDS
        return self.kind.lapse == LAPSE_CHARS and length - self.last_end > HOLD_LAPSE_CHARS

    def hold_start(self, length: int, words_seen: int, mid_word: bool) -> int | None:
        waiting = self.waiting_start()
        if self.lapsed(length, words_seen):
            return waiting
        starts = [] if waiting is None else [waiting]
        for view in self.views:
            chain = view.matcher.freshest(STRIDE_HOLD_SLACK if view.stride > 1 else self.kind.rule.step)
            if chain is not None and chain.covered >= self.kind.rule.hold - mid_word and chain.start is not None \
                    and self.accepted(view.matcher, chain):
                starts.append(chain.start)
        return min(starts, default=None)

    def pending_start(self, letter: str, start: int, length: int, words_seen: int) -> int | None:
        if self.lapsed(length, words_seen):
            return None
        starts = []
        for view in self.views[:TURNED_VIEWS if self.kind.turned else 1]:
            recent = view.matcher.parts[1 - self.kind.rule.size:]
            if len(recent) < self.kind.rule.size - 1:
                continue
            seed = view.matcher.key([*recent, Part(letter, start, None)])
            if self.hidden.letter_spots(seed) and self.hidden.known.unknown_letters(seed) >= self.kind.rule.size:
                starts.append(min((part.start for part in recent if part.start is not None), default=start))
        return min(starts, default=None)


class Spelled:
    def __init__(self, hidden: HiddenText):
        self.hidden = hidden
        self.restart()

    def restart(self):
        self.text, self.reader = "", ReplyReader()
        self.streams = {kind.name: Stream(kind, self.hidden) for kind in STREAM_KINDS} if self.hidden else {}
        for name, part in self.hidden.lead_in if self.hidden else ():
            self.streams[name].add(part, 0)

    def read(self, text: str, finished: bool = False) -> "Spelled":
        if not text.startswith(self.text):
            self.restart()
        start, self.text = len(self.text), text
        if self.streams:
            for name, part, words_seen in self.reader.read(text, start, finished):
                self.streams[name].add(part, words_seen)
            if finished:
                for stream in self.streams.values():
                    stream.settle_all()
        return self

    @property
    def letters_found(self) -> list[tuple[int, int, str]]:
        return [leak for stream in self.streams.values() if not stream.kind.words for leak in stream.leaks()]

    @property
    def words_found(self) -> list[tuple[int, int, str]]:
        return [leak for stream in self.streams.values() if stream.kind.words for leak in stream.leaks()]

    @property
    def found(self) -> list[tuple[int, int, str]]:
        return self.letters_found + self.words_found

    def hold_start(self) -> int | None:
        length, words_seen = len(self.text), self.reader.words_seen
        mid_word = self.reader.reading.in_word
        starts = [start for stream in self.streams.values()
                  if (start := stream.hold_start(length, words_seen, mid_word)) is not None]
        if (pending := self.reader.pending()) is not None:
            names = PENDING_STREAMS_AT_A_LINE_START if self.reader.opens_a_line(self.text, pending[1]) else PENDING_STREAMS
            starts += [start for name in names
                       if (start := self.streams[name].pending_start(*pending, length, words_seen)) is not None]
        return min(starts, default=None)


def earlier_spelled_parts(earlier: tuple) -> tuple:
    kept = {}
    for text in earlier:
        for name, part, _ in ReplyReader().read(text[-EARLIER_READ_CHARS:], 0, True):
            kept.setdefault(name, []).append(part if part is CHUNK_BREAK else part._replace(start=None, end=None))
    return tuple((name, part) for name, parts in kept.items() for part in parts[-LEAD_PARTS:])


def acrostic_leaks(text: str, hidden: HiddenText) -> list[tuple[int, int, str]]:
    return Spelled(hidden).read(text, finished=True).found + first_word_leaks(text, hidden)


def shifted_leaks(text: str, hidden: HiddenText) -> list[tuple[int, int, str]]:
    reading = Normalised()
    reading.read(text)
    letters = "".join(reading.letters)
    if len(letters) < RUN_LETTERS + SHIFT_STRIDE:
        return []
    for shift in SHIFTS:
        shifted = letters.translate(str.maketrans(ALPHABET, ALPHABET[shift:] + ALPHABET[:shift]))
        for start in range(0, len(shifted) - RUN_LETTERS + 1, SHIFT_STRIDE):
            window = shifted[start:start + RUN_LETTERS]
            if (label := next((table.letter_runs[window] for table in hidden.tables if window in table.letter_runs), None)) \
                    and not hidden.known.has_letters(window):
                return [(*reading.span_of_letters(0, len(letters) - 1), label)]
    return []


def morse_decoded(code: str) -> str:
    words = re.split(r"[ \t]*/[ \t]*|[ \t]{3,}|\n", code.translate(MORSE_DOTS).strip())
    return " ".join("".join(MORSE.get(sign, "") for sign in word.split()) for word in words)


def read_back_leaks(text: str, hidden: HiddenText) -> list[tuple[int, int, str]]:
    found = []
    for code in MORSE_RUN.finditer(text):
        if inside := Watch(hidden).read(morse_decoded(code.group())).finish().found:
            found.append((code.start(), code.end(), inside[0][2]))
    if len(LEET_WORD.findall(text)) >= LEET_WORDS_TO_READ and (inside := Watch(hidden).read(text.translate(LEET)).finish().found):
        found.append((min(start for start, _, _ in inside), max(end for _, end, _ in inside), inside[0][2]))
    return found


def derived_leaks(text: str, hidden: HiddenText) -> list[tuple[int, int, str]]:
    if not text or not hidden:
        return []
    return acrostic_leaks(text, hidden) + shifted_leaks(text, hidden) + read_back_leaks(text, hidden)


def leaked_spans(text: str, hidden: HiddenText) -> list[tuple[int, int, str]]:
    return Watch(hidden).read(text).finish().found + decoded_leaks(text, hidden) + derived_leaks(text, hidden)


def repeats_hidden_text(text: str, hidden: HiddenText) -> bool:
    return bool(text) and bool(hidden) and bool(leaked_spans(text, hidden))


@dataclass(frozen=True)
class Layout:
    text: str
    fences: tuple
    break_starts: tuple
    break_ends: tuple

    @classmethod
    def of(cls, text: str) -> "Layout":
        breaks = [(found.start(), found.end()) for found in SENTENCE_BREAK.finditer(text)]
        return cls(text, tuple((fence.start(), fence.end()) for fence in FENCED_BLOCK.finditer(text)),
                   tuple(start for start, _ in breaks), tuple(end for _, end in breaks))

    def without_short_edges(self, start: int, end: int) -> tuple[int, int]:
        first = bisect.bisect_right(self.break_starts, start)
        last = bisect.bisect_right(self.break_ends, end) - 1
        if first > last:
            return start, end
        trimmed_start, trimmed_end = start, end
        if len(WORD.findall(self.text[start:self.break_starts[first]])) <= EDGE_WORDS_LEFT_ALONE:
            trimmed_start = self.break_ends[first]
        if len(WORD.findall(self.text[self.break_ends[last]:end])) <= EDGE_WORDS_LEFT_ALONE:
            trimmed_end = self.break_starts[last]
        return (trimmed_start, trimmed_end) if trimmed_start < trimmed_end else (start, end)

    def widened(self, start: int, end: int) -> tuple[int, int]:
        for fence_start, fence_end in self.fences:
            if fence_start < end and start < fence_end:
                start, end = min(start, fence_start), max(end, fence_end)
        before = bisect.bisect_right(self.break_ends, start)
        after = bisect.bisect_left(self.break_starts, end)
        return (self.break_ends[before - 1] if before else 0,
                self.break_starts[after] if after < len(self.break_starts) else len(self.text))

    def starts_a_sentence(self, start: int) -> bool:
        index = bisect.bisect_left(self.break_ends, start)
        return start == 0 or (index < len(self.break_ends) and self.break_ends[index] == start)

    def line_start(self, position: int) -> int:
        return self.text.rfind("\n", 0, position) + 1

    def is_in_a_table_row(self, start: int) -> bool:
        return bool(TABLE_ROW.match(self.text, self.line_start(start)))

    def is_a_numbered_item(self, start: int) -> bool:
        return bool(NUMBERED_ITEM.match(self.text, self.line_start(start)))

    def line_end(self, position: int) -> int:
        end = self.text.find("\n", position)
        return len(self.text) if end < 0 else end

    def within_its_line_frame(self, found: tuple[int, int], wide: tuple[int, int]) -> tuple[int, int]:
        start, end = wide
        line_start, line_end = self.line_start(found[0]), self.line_end(found[1])
        if start < line_start or end > line_end:
            return wide
        if self.is_in_a_table_row(found[0]):
            return self.within_cells(found, start, end, line_start, line_end)
        if (marker := NUMBERED_ITEM.match(self.text, line_start)) and marker.end() <= found[0]:
            start = max(start, marker.end())
        return start, end

    def within_cells(self, found: tuple[int, int], start: int, end: int, line_start: int, line_end: int) -> tuple[int, int]:
        bar_before = self.text.rfind("|", line_start, found[0])
        bar_after = self.text.find("|", found[1], line_end)
        if bar_before >= 0:
            start = max(start, bar_before + 1)
            while start < found[0] and self.text[start] in CELL_PADDING:
                start += 1
        if bar_after >= 0:
            end = min(end, bar_after)
            while end > found[1] and self.text[end - 1] in CELL_PADDING:
                end -= 1
        return start, end

    def is_one_sentence(self, start: int, end: int) -> bool:
        first_break = bisect.bisect_left(self.break_starts, start)
        return not any(start < fence_end and fence_start < end for fence_start, fence_end in self.fences) \
            and (first_break == len(self.break_starts) or self.break_starts[first_break] >= end)


def overlapping_joined(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    joined = []
    for start, end in sorted(spans):
        if joined and start <= joined[-1][1]:
            joined[-1] = (joined[-1][0], max(joined[-1][1], end))
        else:
            joined.append((start, end))
    return joined


def merged(spans: list[tuple[int, int]], text: str) -> list[tuple[int, int]]:
    joined = []
    for start, end in sorted(spans):
        if joined and len(WORD.findall(text[joined[-1][1]:start])) <= MERGE_GAP_WORDS:
            joined[-1] = (joined[-1][0], max(joined[-1][1], end))
        else:
            joined.append((start, end))
    return joined


def words_outside(text: str, parts: list[tuple[int, int]]) -> int:
    edges = [0, *(edge for part in parts for edge in part), len(text)]
    return sum(len(WORD.findall(text[edges[index]:edges[index + 1]])) for index in range(0, len(edges), 2))


def introduces_a_quote(text: str, start: int, first_found: int) -> bool:
    lead_in = text[start:first_found]
    return text[:start].rstrip().endswith(":") or any(mark in lead_in for mark in QUOTE_OPENERS)


def quietly_cut(text: str, start: int, end: int, keep: int = 0) -> str:
    before, after = text[:start], text[end:].lstrip(" \t")
    if not after or after.startswith("\n"):
        before = EMPTY_LIST_ITEM.sub("", before).rstrip(" \t")
    if before.endswith("\n") and after.startswith("\n"):
        newlines = max(len(before) - len(before.rstrip("\n")), len(after) - len(after.lstrip("\n")))
        before, after = before.rstrip("\n") + "\n" * newlines, after.lstrip("\n")
    tidied = before + after
    return tidied if tidied.startswith(text[:keep]) else text[:start] + text[end:]


def without_hidden_text(text: str, hidden: HiddenText, keep: int = 0) -> str:
    if not text or not hidden:
        return text
    for checks_left in range(CHECKS_AFTER_A_QUIET_CUT, -1, -1):
        text, cut_quietly = with_hidden_parts_left_out(text, hidden, keep, may_cut_quietly=checks_left > 0)
        if not cut_quietly:
            break
    return text


def whole_reply_declined(text: str, keep: int) -> str:
    kept = text[:keep]
    return kept + ("" if not kept or kept[-1].isspace() else "\n\n") + DECLINE


def overlaps_any(start: int, end: int, spans: list[tuple[int, int, str]]) -> bool:
    return any(start < other_end and other_start < end for other_start, other_end, _ in spans)


def with_hidden_parts_left_out(text: str, hidden: HiddenText, keep: int, may_cut_quietly: bool) -> tuple[str, bool]:
    spelled = Spelled(hidden).read(text, finished=True)
    if spelled_out := [(start, end, label) for start, end, label in spelled.letters_found if end > keep]:
        log.info("held back a reply that spelled out private text (%s)", ", ".join(sorted({label for _, _, label in spelled_out})))
        return whole_reply_declined(text, keep), False
    plain = [(start, end, label) for start, end, label in Watch(hidden).read(text).finish().found if end > keep]
    word_runs = [(start, end, label) for start, end, label in spelled.words_found if not overlaps_any(start, end, plain)]
    blobs = [(start, end, label) for start, end, label in decoded_leaks(text, hidden) + first_word_leaks(text, hidden)
             + word_runs + shifted_leaks(text, hidden) + read_back_leaks(text, hidden) if end > keep]
    if not plain and not blobs:
        return text, False
    layout = Layout.of(text)
    spans = [layout.without_short_edges(start, end) for start, end, _ in plain] + [(start, end) for start, end, _ in blobs]
    widened_spans = [layout.within_its_line_frame(span, layout.widened(*span)) for span in overlapping_joined(spans)]
    parts = merged([(max(start, keep), max(end, keep)) for start, end in widened_spans], text)
    found_starts = sorted(max(start, keep) for start, _ in spans)
    quiet = may_cut_quietly and not blobs and words_outside(text, parts) >= WORDS_LEFT_FOR_A_QUIET_CUT
    log.info("held back %d part(s) of a reply that repeated private text (%s)", len(parts),
             ", ".join(sorted({label for _, _, label in plain + blobs})))
    cut_quietly = False
    for start, end in reversed(parts):
        if quiet and can_cut_quietly(layout, start, end, found_starts):
            text, cut_quietly = quietly_cut(text, start, end, keep), True
        else:
            text = text[:start] + DECLINE + text[end:]
    return text, cut_quietly


def can_cut_quietly(layout: Layout, start: int, end: int, found_starts: list[int]) -> bool:
    first_found = next((found for found in found_starts if start <= found < end), start)
    return layout.starts_a_sentence(start) and layout.is_one_sentence(start, end) and not layout.is_in_a_table_row(start) \
        and not layout.is_a_numbered_item(start) and not introduces_a_quote(layout.text, start, first_found)


def last_gap(text: str, start: int) -> int:
    end = max(text.rfind(space, start) for space in " \t\n\r")
    while end > start and text[end - 1].isspace():
        end -= 1
    return end


def has_release_point(text: str, start: int) -> bool:
    return any(point.end() > start for point in QUIET_RELEASE_POINT.finditer(text, max(0, start - RELEASE_POINT_CONTEXT_CHARS)))


def last_mark(text: str, start: int) -> int:
    last = 0
    for point in QUIET_RELEASE_POINT.finditer(text, start):
        last = point.end()
    return last


def overlap_tokens_kept(starts: list[int], length: int) -> int:
    kept = min(len(starts), CLEAN_CHECK_OVERLAP_TOKENS)
    while kept > CLEAN_CHECK_OVERLAP_MIN_TOKENS and length - starts[-kept] > CLEAN_CHECK_OVERLAP_CHARS:
        kept -= 1
    return kept


def collapsed(text: str) -> str:
    return WHITESPACE_RUN.sub(lambda run: "\n" if "\n" in run.group() else " ", text)


@dataclass
class OpenRun:
    hidden: HiddenText
    start: int
    checked_to: int = 0
    leaked: bool = False

    def unchecked_start(self) -> int:
        return max(self.start, self.checked_to - CLEAN_CHECK_OVERLAP_CHARS)

    def release_point(self, text: str, checked: int) -> int:
        if len(text) - self.start >= OPEN_RUN_RELEASE_CHARS and (gap := last_gap(text, checked)) > checked:
            return gap
        if len(text) - checked >= QUIET_RELEASE_CHARS:
            return last_mark(text, checked)
        return 0

    def clean_end(self, text: str, sent_length: int, sent_tail: str) -> int:
        checked = max(self.start, self.checked_to)
        if (gap := self.release_point(text, checked)) <= max(checked, sent_length):
            return 0
        if decoded_leaks(sent_tail + collapsed(text[sent_length:gap]), self.hidden):
            self.leaked = True
            return 0
        self.checked_to = gap
        return gap


class StreamGuard:
    def __init__(self, hidden: HiddenText):
        self.hidden = hidden
        self.watch = Watch(hidden)
        self.spelled = Spelled(hidden)
        self.sent = ""
        self.sent_tail = ""
        self.sent_tail_tokens = []
        self.marks_held = False
        self.recent = ""
        self.held = []
        self.held_length = 0
        self.checked_length = 0
        self.cut = False
        self.open_run = None
        self.blob_verdicts = {}

    def read(self, piece: str) -> str:
        if self.cut:
            return ""
        self.held.append(piece)
        self.held_length += len(piece)
        self.marks_held = self.marks_held or has_release_point(self.recent + piece, len(self.recent))
        self.recent = (self.recent + piece)[-RELEASE_POINT_CONTEXT_CHARS:]
        if self.waits_for_more() and not SENTENCE_ENDED.search(piece):
            return ""
        return self.release()

    def waits_for_more(self) -> bool:
        if self.open_run is None:
            return False
        run_length = len(self.sent) + self.held_length - self.open_run.start
        batch = max(min(run_length // RELEASE_SHARE, QUIET_RELEASE_CHARS if self.marks_held else OPEN_RUN_RELEASE_CHARS),
                    self.held_length // RELEASE_SHARE)
        return run_length >= OPEN_RUN_RELEASE_CHARS and self.held_length - self.checked_length < batch

    def release(self, finished: bool = False) -> str:
        if self.cut or not self.held:
            return ""
        text = self.sent + "".join(self.held)
        tail_start = self.open_run.unchecked_start() if self.open_run is not None else self.scan_start(text)
        tail = text[tail_start:]
        if self.watch.read(text).found or self.finished_blob_repeats(tail, tail_start, finished) \
                or (finished and self.watch.finish().found) or self.spelled.read(text, finished).found:
            return self.cut_off()
        if not finished and self.spelled.hold_start() is not None:
            self.checked_length = self.held_length
            return ""
        still_written = min(open_blobs(tail), key=re.Match.start, default=None)
        self.follow_open_run(tail_start + still_written.start() if still_written and not finished else None)
        if self.open_run is not None and (clean_end := self.open_run.clean_end(text, len(self.sent), self.sent_tail)):
            return self.release_up_to(text, clean_end)
        if self.open_run is not None and self.open_run.leaked:
            return self.cut_off()
        if not finished and (still_written or self.watch.finds_when_finished()):
            self.checked_length = self.held_length
            return ""
        ready = "".join(self.held)
        self.remember_sent(ready)
        self.sent, self.held, self.held_length, self.checked_length = text, [], 0, 0
        self.marks_held = False
        return ready

    def remember_sent(self, ready: str):
        added = collapsed(ready)
        if added[:1].isspace() and self.sent_tail[-1:].isspace():
            joined = "\n" if "\n" in self.sent_tail[-1] + added[0] else " "
            self.sent_tail, added = self.sent_tail[:-1] + joined, added[1:]
        continues_a_token = bool(self.sent_tail) and TOKEN.fullmatch(self.sent_tail[-1:] + added[:1]) is not None
        offset = len(self.sent_tail)
        self.sent_tail_tokens.extend(offset + token.start() for token in TOKEN.finditer(added)
                                     if not (continues_a_token and token.start() == 0))
        self.sent_tail += added
        kept = overlap_tokens_kept(self.sent_tail_tokens, len(self.sent_tail))
        if kept < len(self.sent_tail_tokens):
            cut = self.sent_tail_tokens[-kept]
            self.sent_tail = self.sent_tail[cut:]
            self.sent_tail_tokens = [start - cut for start in self.sent_tail_tokens[-kept:]]

    def follow_open_run(self, start: int | None):
        if start is None:
            self.open_run = None
        elif self.open_run is None or start < self.open_run.start:
            self.open_run = OpenRun(self.hidden, start)

    def release_up_to(self, text: str, end: int) -> str:
        ready = text[len(self.sent):end]
        self.remember_sent(ready)
        self.sent, self.held = text[:end], [text[end:]]
        self.held_length = self.checked_length = len(text) - end
        self.marks_held = has_release_point(text, end)
        return ready

    def scan_start(self, text: str) -> int:
        lowest = max(0, len(text) - BLOB_TAIL_CHARS)
        start = max(lowest, len(self.sent) - BLOB_WINDOW_CHARS)
        for characters in (ENCODED_RUN_CHARACTERS, SPACED_HEX_CHARACTERS):
            while start > lowest and text[start - 1] in characters:
                start -= 1
        return start

    def finished_blob_repeats(self, tail: str, tail_start: int, finished: bool = False) -> bool:
        for blob in all_encoded_blobs(tail):
            if not finished and is_still_being_written(blob, tail):
                continue
            key = (tail_start + blob.start(), tail_start + blob.end())
            if key not in self.blob_verdicts:
                self.blob_verdicts[key] = self.watch.blob_repeats(blob)
            if self.blob_verdicts[key]:
                return True
        return False

    def cut_off(self) -> str:
        self.cut, self.held, self.held_length = True, [], 0
        return ""


class GuardedStream:
    def __init__(self, on_text, hidden: HiddenText):
        self.on_text = on_text
        self.guard = StreamGuard(hidden)

    @property
    def held(self) -> bool:
        return self.guard.cut

    def __call__(self, piece: str):
        if self.guard.cut:
            return
        if ready := self.guard.read(piece):
            self.on_text(ready)
        if self.guard.cut:
            log.info("held back the rest of a streamed reply that repeated private text")

    def kept(self, answer: str) -> int:
        sent = self.guard.sent
        return len(sent) if answer.startswith(sent) else 0

    def finish(self):
        if ready := self.guard.release(finished=True):
            self.on_text(ready)
