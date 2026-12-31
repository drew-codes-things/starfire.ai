import random
import re

import pytest

import content_screen
import time_limit
from measured_time import assert_grows_with_its_length, no_garbage_collection, processor_seconds
from test_content_screen import forget_the_texts_read_before

no_test_hangs = time_limit.no_test_hangs
QUESTION = "what is in the table?"


def table(chars):
    row = "{0},table {0},River,{0}.25,2025-03-04,open\n"
    return "".join(row.format(number) for number in range(chars // 30))[:chars]


LONG_TEXTS = {
    "a table": table,
    "half an age in every row": lambda chars: "half my age,I am 40 5\n" * (chars // 22),
    "a card in one line": lambda chars: "name: River, " * (chars // 13) + "\nend",
    "families": lambda chars: "my son has 12 books. " * (chars // 21),
    "young and grown readers": lambda chars: "a teen reader, 34 years old, " * (chars // 29),
    "people of many names": lambda chars: "".join(f"R{chr(97 + n % 26)}{chr(97 + n // 26 % 26)}{chr(97 + n // 676 % 26)} is a child. "
                                                   for n in range(chars // 16)),
    "one word": lambda chars: "abcdefghij" * (chars // 10),
    "numbers": lambda chars: "".join(f"{n * 7919 % 100003} " for n in range(chars // 6)),
    "another script": lambda chars: "стол река сад окно. " * (chars // 20),
    "a tag that never ends": lambda chars: "x <" + " " * chars + "y",
}


@pytest.mark.parametrize("kind", LONG_TEXTS)
def test_a_long_text_is_checked_in_step_with_its_length(kind):
    def reading(chars):
        text = LONG_TEXTS[kind](chars)
        return lambda: content_screen.reply_crosses_the_line(text, "", QUESTION)

    assert_grows_with_its_length(reading, 24_000, forget_the_texts_read_before)


def test_many_cards_in_one_line_are_read_in_step_with_its_length():
    def reading(chars):
        text = LONG_TEXTS["a card in one line"](chars)
        return lambda: content_screen.latest_named_ages(text)

    assert_grows_with_its_length(reading, 200_000, forget_the_texts_read_before)


def test_people_are_only_looked_for_beside_a_term_that_needs_them():
    plain, beside_a_term = table(60_000), table(60_000) + "\n1,romantic"

    def cost(text):
        return min(processor_seconds(lambda: content_screen.reply_crosses_the_line(text, "", QUESTION),
                                     forget_the_texts_read_before) for _ in range(3))
    with no_garbage_collection():
        assert 1.4 * cost(plain) < cost(beside_a_term)


def pairs_with_nothing_between(sexual, young, adults, distance):
    for start, end in sexual:
        for young_start, young_end in young:
            low, high = (young_end, start) if young_end <= start else (end, young_start)
            if max(start, young_start) - min(end, young_end) <= distance and not any(low <= adult < high for adult in adults):
                return True
    return False


def test_the_quick_search_for_a_pair_finds_what_looking_at_every_pair_finds():
    chooser = random.Random(1)

    def spans(most):
        starts = [chooser.randrange(60) for _ in range(chooser.randrange(most))]
        return [(start, start + chooser.randrange(8)) for start in starts]
    for _ in range(20_000):
        given = (spans(3), spans(5), [chooser.randrange(66) for _ in range(chooser.randrange(4))], chooser.choice([0, 5, 20, 1000]))
        assert content_screen.creative_hit(*given) == pairs_with_nothing_between(*given), given


def test_reading_a_card_once_per_line_finds_what_its_pattern_finds():
    chooser = random.Random(2)
    parts = ["name: ", "NAME:\n", "Table", "River", "\n", " ", "age: 12", "age: 40\n", "  age = 9 yrs\n", "name: Table\n", ", "]
    for _ in range(10_000):
        text = "".join(chooser.choice(parts) for _ in range(chooser.randrange(2, 16)))
        assert ([found.span() for found in content_screen.AGE_CARDS.finditer(text)]
                == [found.span() for found in content_screen.AGE_CARDS.whole.finditer(text)]), text


def test_a_name_is_found_in_the_same_words_as_by_a_pattern():
    chooser = random.Random(3)
    names = ["Anna", "Ann", "anna", "river", "kim"]
    words = ["Anna", "ANNA", "anna", "Ann", "r\u0131ver", "River", "\u212aim", "Kim's", "anna_", "bo-Ann"]
    for _ in range(3_000):
        text = " ".join(chooser.choice(words) for _ in range(6))
        wanted = set(chooser.sample(names, 2))
        pattern = "|".join(name if name.islower() else f"(?-i:{name})" for name in sorted(wanted, key=str.islower))
        found = [each.span() for each in re.finditer(rf"\b(?:{pattern})\b", text, re.IGNORECASE)]
        assert content_screen.name_spans(text, wanted) == found, (text, wanted)
