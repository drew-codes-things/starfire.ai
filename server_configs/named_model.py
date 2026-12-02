import re
from dataclasses import dataclass

SCREEN_LOOK = re.compile(r"<screen>", re.IGNORECASE)
APP_INSERTED_TEXT = (
    re.compile(r"<file\b[^>]*>(?:.*</file\s*>|.*$)", re.DOTALL | re.IGNORECASE),
    re.compile(r"<context\b[^>]*>(?:.*</context\s*>|.*$)", re.DOTALL | re.IGNORECASE),
    re.compile(r"<screen\b[^>]*>(?:.*</screen\s*>|.*$)", re.DOTALL | re.IGNORECASE),
)
QUOTED_TEXT = (
    re.compile(r"```.*?(?:```|$)", re.DOTALL),
    re.compile(r"`[^`\n]*`"),
    re.compile("\"[^\"\n]*\"|“[^”\n]*”|‘[^’\n]*’"),
    re.compile(r"^[ \t]*>.*$", re.MULTILINE),
)
INSERTED_TEXT = APP_INSERTED_TEXT + QUOTED_TEXT
SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+|\s*\n\s*")
LEAD_IN = r"(?:(?:please|ok|okay|now|so|right|and|then|hey|arty|can you|could you|would you)[,\s]+)*"
ANY_ENDING = re.compile(r"\s*$|\s*[,;:.!?](?:\s|$)|\s+(?:to|for|from now on|instead|and|please)\b", re.IGNORECASE)
TO_ENDING = re.compile(r"\s+to\b", re.IGNORECASE)
COMMA_ENDING = re.compile(r"\s*[,:](?:\s|$)")
FORMS = (
    (re.compile(rf"{LEAD_IN}from now on,?\s+(?:use|go with|stick with)\s+", re.IGNORECASE), True, ANY_ENDING),
    (re.compile(rf"{LEAD_IN}(?:switch|change|swap)(?:\s+back|\s+over)?\s+to\s+", re.IGNORECASE), True, ANY_ENDING),
    (re.compile(rf"{LEAD_IN}go back to\s+", re.IGNORECASE), True, ANY_ENDING),
    (re.compile(rf"{LEAD_IN}(?:use|stick with)\s+", re.IGNORECASE), False, ANY_ENDING),
    (re.compile(rf"{LEAD_IN}ask\s+", re.IGNORECASE), False, TO_ENDING),
    (re.compile(rf"{LEAD_IN}with\s+", re.IGNORECASE), False, COMMA_ENDING),
)
STAYS = re.compile(r"\bfrom now on\b|\bfor the rest of (?:this|the) (?:chat|conversation)\b", re.IGNORECASE)
WORD = re.compile(r"\S+")
TRAILING_MARKS = re.compile(r"[,;:.!?]+$")
MOST_NAME_WORDS = 8
SHORT_LINE_CHARS = 120
ARTICLES = {"the", "a", "an", "my", "your", "our", "that", "this"}
MODEL_WORDS = {"model", "one", "llm"}
EVERYDAY_NAMES = {"main", "default", "remote"}
EVERYDAY_WORDS = frozenset(
    "it its ok okay yes no not me you him her us we they them this that these those here there now then and or but so "
    "all any some none up go do to in on at of for with from by is be am are was i my your his their please thanks hi "
    "hello hey same other next last again back more less also just".split())
ANY_MODEL_WORD = frozenset(MODEL_WORDS)
MODEL_WORD_NOT_ONE = frozenset({"model", "llm"})
NO_MODEL_WORD = frozenset()
ALIAS_FORM = re.compile(r"^[a-z0-9][a-z0-9.:_-]*(?: [a-z0-9][a-z0-9.:_-]*)*$")
SIZE = re.compile(r"^\d+(?:\.\d+)?b$", re.IGNORECASE)
TAGGED_SIZE = re.compile(r"^[\w.-]+:(\d+(?:\.\d+)?b)$", re.IGNORECASE)
WHOLE_ID, LABEL, ALIAS = 3, 2, 1
WHICH_ONE = "Which one did you mean: {options}?"
NO_ACCESS = "That model isn't available to you."


@dataclass(frozen=True)
class Candidate:
    id: str
    model: str
    label: str
    also_called: tuple = ()
    where: str = ""
    aliases: tuple = ()


@dataclass(frozen=True)
class Asked:
    candidate: Candidate | None = None
    reply: str = ""
    persist: bool = False


@dataclass(frozen=True)
class Instruction:
    phrases: tuple
    persist: bool
    one_word_aliases: bool = True


@dataclass(frozen=True)
class Name:
    key: str
    rank: int
    model_words: frozenset = NO_MODEL_WORD

    def is_said_as(self, key: str, model_word: str) -> bool:
        return self.key == key and (not self.model_words or model_word in self.model_words)

    @property
    def is_one_word_alias(self) -> bool:
        return self.rank == ALIAS and " " not in self.key


def without_blocks(text: str, blocks: tuple) -> str:
    for inserted in blocks:
        text = inserted.sub(" ", text)
    return text


def typed_part(text: str) -> str:
    return without_blocks(text, INSERTED_TEXT)


def without_app_inserts(text: str) -> str:
    return without_blocks(text, APP_INSERTED_TEXT)


def sentences_of(text: str) -> list[str]:
    said = [sentence.strip() for sentence in SENTENCE_BREAK.split(typed_part(text or "")) if sentence.strip()]
    return list(dict.fromkeys(said[:1] + said[-1:]))


def phrase_ends(rest: str) -> list[int]:
    ends = []
    for word in list(WORD.finditer(rest))[:MOST_NAME_WORDS]:
        marks = TRAILING_MARKS.search(word.group())
        ends += [word.end()] + ([word.end() - len(marks.group())] if marks else [])
    return sorted({end for end in ends if end > 0}, reverse=True)


def instruction_in(sentence: str, one_word_aliases: bool = True) -> Instruction | None:
    for form, persist, ending in FORMS:
        if not (opened := form.match(sentence)):
            continue
        rest = sentence[opened.end():]
        phrases = tuple(rest[:end] for end in phrase_ends(rest) if ending.match(rest, end))
        if phrases:
            return Instruction(phrases, persist or bool(STAYS.search(sentence)), one_word_aliases)
    return None


def is_longer_than_a_short_line(text: str) -> bool:
    typed = typed_part(text or "").strip()
    return "\n" in typed or len(typed) > SHORT_LINE_CHARS


def instructions_in(text: str) -> list[Instruction]:
    if SCREEN_LOOK.search(text or ""):
        return []
    pasted = is_longer_than_a_short_line(text)
    return [found for index, sentence in enumerate(sentences_of(text))
            if (found := instruction_in(sentence, one_word_aliases=index == 0 or not pasted))]


def key_of(phrase: str) -> tuple[str, str]:
    words = TRAILING_MARKS.sub("", phrase.strip()).lower().split()
    while words and words[0] in ARTICLES:
        words.pop(0)
    model_word = words.pop() if words and words[-1] in MODEL_WORDS else ""
    return " ".join(words), model_word


def alias_key(alias) -> str:
    return TRAILING_MARKS.sub("", " ".join(str(alias).lower().split()))


def is_usable_alias(alias) -> bool:
    key = alias_key(alias)
    words = key.split()
    return (isinstance(alias, str) and bool(ALIAS_FORM.match(key)) and key not in EVERYDAY_NAMES
            and key not in EVERYDAY_WORDS and words[0] not in ARTICLES and words[-1] not in MODEL_WORDS)


def alias_lists(setting) -> tuple[dict[str, tuple], list[str]]:
    if setting is None:
        return {}, []
    if not isinstance(setting, dict):
        return {}, [str(setting)]
    kept, refused = {}, []
    for model, aliases in setting.items():
        if not isinstance(aliases, list):
            refused.append(alias_key(aliases))
            continue
        refused += [alias_key(alias) for alias in aliases if not is_usable_alias(alias)]
        if usable := tuple(dict.fromkeys(alias_key(alias) for alias in aliases if is_usable_alias(alias))):
            kept[str(model)] = usable
    return kept, refused


def size_aliases(label: str) -> list[Name]:
    if tagged := TAGGED_SIZE.match(label):
        return [Name(tagged[1], ALIAS)]
    words = label.split()
    at = next((index for index, word in enumerate(words) if SIZE.match(word)), None)
    if at is None:
        return []
    aliases = [Name(" ".join(words[at:]), ALIAS)]
    return aliases + ([Name(" ".join(words[at + 1:]), ALIAS, ANY_MODEL_WORD)] if words[at + 1:] else [])


def names_of(candidate: Candidate, answering: bool = False) -> list[Name]:
    model = candidate.model.lower()
    label = " ".join(candidate.label.lower().split())
    names = [Name(model, WHOLE_ID)] + ([Name(label, LABEL)] if label != model else [])
    everyday_words = NO_MODEL_WORD if answering else MODEL_WORD_NOT_ONE
    everyday = [Name(word, ALIAS, everyday_words) for word in candidate.also_called]
    return names + size_aliases(label) + everyday + [Name(alias, ALIAS) for alias in candidate.aliases]


def rank_for(key: str, model_word: str, candidate: Candidate, answering: bool = False,
             one_word_aliases: bool = True) -> int:
    return max((name.rank for name in names_of(candidate, answering) if name.is_said_as(key, model_word)
                and (one_word_aliases or not name.is_one_word_alias)), default=0)


def best_of(key: str, model_word: str, candidates: list[Candidate], answering: bool = False,
            one_word_aliases: bool = True) -> list[Candidate]:
    ranked = [(rank_for(key, model_word, candidate, answering, one_word_aliases), candidate) for candidate in candidates]
    top = max((rank for rank, _ in ranked), default=0)
    return [candidate for rank, candidate in ranked if top and rank == top]


def listed(names: list[str]) -> str:
    names = list(dict.fromkeys(names))
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} or {names[-1]}"


def shown_names(candidates: list[Candidate]) -> list[str]:
    labels = [candidate.label for candidate in candidates]
    return [f"{candidate.label} on {candidate.where}" if candidate.where and labels.count(candidate.label) > 1
            else candidate.label for candidate in candidates]


def only_preferred(found: list[Candidate], prefer) -> list[Candidate]:
    preferred = [candidate for candidate in found if prefer(candidate)] if prefer else []
    return preferred if len(preferred) == 1 else found


def matches_for(instruction: Instruction, visible: list[Candidate], locked: list[Candidate],
                prefer=None) -> tuple[list[Candidate], bool]:
    for phrase in instruction.phrases:
        key, model_word = key_of(phrase)
        if not key:
            continue
        one_word = instruction.one_word_aliases
        if found := only_preferred(best_of(key, model_word, visible, one_word_aliases=one_word), prefer):
            return found, False
        if best_of(key, model_word, locked, one_word_aliases=one_word):
            return [], True
    return [], False


def answer_for(instruction: Instruction, visible: list[Candidate], locked: list[Candidate], prefer=None) -> Asked | None:
    found, out_of_reach = matches_for(instruction, visible, locked, prefer)
    if len(found) == 1:
        return Asked(found[0], persist=instruction.persist)
    if found:
        return Asked(reply=WHICH_ONE.format(options=listed(shown_names(found))))
    return Asked(reply=NO_ACCESS) if out_of_reach else None


def picked_from(reply: str, offered: list[Candidate]) -> list[Candidate]:
    said = " ".join(TRAILING_MARKS.sub("", typed_part(reply).strip()).lower().split())
    by_place = [candidate for candidate in offered if said == f"{candidate.label} on {candidate.where}".lower()]
    return by_place or best_of(*key_of(said), offered, answering=True)


def which_one_question(messages: list[dict], text_of) -> str:
    said = [message for message in messages if message.get("role") in ("user", "assistant")]
    if len(said) < 3 or [message.get("role") for message in said[-3:]] != ["user", "assistant", "user"]:
        return ""
    question = text_of(said[-2])
    return question if question.startswith(WHICH_ONE.split("{", 1)[0]) else ""


def is_a_tool_step(message: dict) -> bool:
    return message.get("role") == "tool" or (message.get("role") == "assistant" and bool(message.get("tool_calls")))


def latest_request(messages: list[dict]) -> dict | None:
    for message in reversed(messages):
        if message.get("role") == "user":
            return message
        if not is_a_tool_step(message):
            return None
    return None


def may_name_a_model(messages: list[dict], text_of) -> bool:
    if not (request := latest_request(messages)):
        return False
    return bool(instructions_in(text_of(request)) or which_one_question(messages, text_of))


def answered_choice(messages: list[dict], visible: list[Candidate], text_of, prefer=None) -> Asked | None:
    if not which_one_question(messages, text_of):
        return None
    said = [message for message in messages if message.get("role") in ("user", "assistant")]
    for instruction in instructions_in(text_of(said[-3])):
        tied, _ = matches_for(instruction, visible, [], prefer)
        if len(tied) > 1 and len(found := picked_from(text_of(said[-1]), tied)) == 1:
            return Asked(found[0], persist=instruction.persist)
    return None


def asked_model(messages: list[dict], visible: list[Candidate], locked: list[Candidate], text_of,
                prefer=None) -> Asked | None:
    if not (request := latest_request(messages)):
        return None
    if chosen := answered_choice(messages, visible, text_of, prefer):
        return chosen
    for instruction in instructions_in(text_of(request)):
        if asked := answer_for(instruction, visible, locked, prefer):
            return asked
    return None
