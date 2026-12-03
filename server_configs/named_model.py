import re
from dataclasses import dataclass

SCREEN_LOOK = re.compile(r"<screen>", re.IGNORECASE)
APP_INSERTED_TEXT = (
    re.compile(r"<file\b[^<>]*>(?:.*</file\s*>|.*$)", re.DOTALL | re.IGNORECASE),
    re.compile(r"<context\b[^<>]*>(?:.*</context\s*>|.*$)", re.DOTALL | re.IGNORECASE),
    re.compile(r"<screen\b[^<>]*>(?:.*</screen\s*>|.*$)", re.DOTALL | re.IGNORECASE),
)
QUOTED_TEXT = (
    re.compile(r"```.*?(?:```|$)", re.DOTALL),
    re.compile(r"`[^`\n]*`"),
    re.compile("\"[^\"\n]*\"|“[^“”\n]*”|‘[^‘’\n]*’"),
    re.compile(r"^[ \t]*>.*$", re.MULTILINE),
)
INSERTED_TEXT = APP_INSERTED_TEXT + QUOTED_TEXT
SENTENCE_BREAK = re.compile(r" (?<=[.!?] )|\n")
LEAD_IN = r"(?:(?:please|ok|okay|now|so|right|and|then|hey|arty|can you|could you|would you)[,\s]+)*"
NAME_ENDING_WORDS = "to|for|from now on|instead|and|please|thanks|thank you|now|again"
ANY_ENDING = re.compile(rf"\s*$|\s*[,;:.!?](?:\s|$)|\s+(?:{NAME_ENDING_WORDS})\b", re.IGNORECASE)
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
TRAILING_MARKS = ",;:.!?"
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
NO_MODEL_WORD = frozenset()
REPLY_VERBS = frozenset("answer reply respond".split())
WRITING_VERBS = frozenset("write rewrite draft summarise summarize explain translate proofread".split())
TASK_VERBS = frozenset("help fix check tell do read debug continue".split())
PLAIN_ORDER_CHARS = 300
FOR_THIS = r"for this(?: question| one| chat| message)?"
PLAIN_ORDER_WORDS = (rf"please|thanks|thank you|now|again|instead|for now|from now on|{FOR_THIS}|"
                     r"for the rest of (?:this|the) (?:chat|conversation)")
WORD_BREAK = r"(?:\s*,\s*|\s+)"
PLAIN_WORDS = rf"(?:{WORD_BREAK}(?:{PLAIN_ORDER_WORDS})\b)"
MESSAGE_END = r"\s*[.!?]*\s*$"
ORDER_END = rf"{PLAIN_WORDS}*{MESSAGE_END}"
ENDING_OBJECT = rf"(?:that|it)\b{ORDER_END}"
REPLY_JOB = rf"(?:{'|'.join(sorted(REPLY_VERBS))})\b(?:{ORDER_END}|\s*:|\s+(?:this|me)\b|\s+{ENDING_OBJECT})"
REVIEW_JOB = rf"review\s+(?:(?:this|my)\b|the code\b|{ENDING_OBJECT})"
WRITING_JOB = rf"(?:{'|'.join(sorted(WRITING_VERBS))})\b(?!\s+to\s+(?!me\b))"
TASK_JOB = rf"(?:{'|'.join(sorted(TASK_VERBS))})\b(?:{ORDER_END}|\s+this\b|\s+{ENDING_OBJECT})"
HELP_ME = (rf"help\s+me\b(?:{ORDER_END}|\s+with\s+(?:this\b|{ENDING_OBJECT})"
           rf"|\s+(?:to\s+)?(?:{REPLY_JOB}|{REVIEW_JOB}|{WRITING_JOB}|{TASK_JOB}))")
TELL_ME = r"tell\s+me\b(?!\s+(?:if|when|whether)\b)"
JOB_BODY = rf"(?:{HELP_ME}|{TELL_ME}|{REPLY_JOB}|{REVIEW_JOB}|{WRITING_JOB}|{TASK_JOB})"
JOB_START = r"(?:\s+(?:to|and)\s+|\s*,\s*(?:and\s+)?)"
ONE_QUESTION_AFTER = r"(?:\s*[.!]+\s+|\s*\n\s*)(?:[^.!?\n]|[.!?](?!\s))+\?\s*$"
ORDER_BEFORE_A_QUESTION = re.compile(rf"{PLAIN_WORDS}*\s*[.!]*\s*", re.IGNORECASE)
SENTENCE_ENDS = tuple(f"{mark} " for mark in ".!?")
PLAIN_ORDER_ENDING = re.compile(
    rf"{PLAIN_WORDS}*{WORD_BREAK}{FOR_THIS}\s*:\s*\S|{PLAIN_WORDS}+\s*:\s*{JOB_BODY}"
    rf"|{PLAIN_WORDS}*(?:{MESSAGE_END}|{JOB_START}{JOB_BODY}|{ONE_QUESTION_AFTER})", re.IGNORECASE)
COURTESY_SENTENCE = re.compile(
    r"(?:thanks|thank you|cheers|ok|okay|great|cool|nice|right|sorry|hi|hello|hey)(?: (?:so much|a lot|arty))?[\s,.!]*",
    re.IGNORECASE)
QUESTION_END = re.compile(r"\?[\s\"'”’)*_]*$")
WHICH = re.compile(r"\bwhich\b", re.IGNORECASE)
WHAT_OR_WHERE = re.compile(r"\b(?:what|where)\b", re.IGNORECASE)
SHOULD_I = re.compile(r"\bshould i\b", re.IGNORECASE)
APOSTROPHES = str.maketrans({"‘": "'", "’": "'"})
ANSWER_OPENING_MARKS = " -*•+`\"'“”(["
ANSWER_CLOSING_MARKS = " *`\"'“”)],;:.!?"
ALIAS_FORM = re.compile(r"^[a-z0-9][a-z0-9.:_-]*(?: [a-z0-9][a-z0-9.:_-]*)*$")
SIZE = re.compile(r"^\d+(?:\.\d+)?b$", re.IGNORECASE)
TAGGED_SIZE = re.compile(r"^[\w.-]+:(\d+(?:\.\d+)?b)$", re.IGNORECASE)
WHOLE_ID, LABEL, ALIAS = 3, 2, 1
WHICH_ONE = "Which one did you mean: {options}?"
WHICH_ONE_OPENING = WHICH_ONE.split("{", 1)[0]
MOST_ASKS_AGAIN = 3
NAME_PART = re.compile(r"[a-z0-9]+(?:\.[a-z0-9]+)*")
ANSWER_FILLER = ARTICLES | MODEL_WORDS | frozenset("i mean meant please thanks thank you just ok okay oh sorry yes on".split())
NAME_FILLER = frozenset("latest only required".split())
MOST_EDITS = 1
MOST_EDITS_IN_A_LONG_WORD = 2
LONG_WORD_LETTERS = 10
SHORTEST_RESPELT_WORD = 4
LONGEST_RESPELT_WORD = 40
NO_ACCESS = "That model isn't available to you."


@dataclass(frozen=True)
class Candidate:
    id: str
    model: str
    label: str
    also_called: tuple = ()
    where: str = ""
    aliases: tuple = ()
    exact_names_only: bool = False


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
    plain_orders: frozenset = frozenset()


@dataclass(frozen=True)
class Name:
    key: str
    rank: int
    model_words: frozenset = NO_MODEL_WORD
    everyday: bool = False

    def is_said_as(self, key: str, model_word: str) -> bool:
        return self.key == key and (not self.model_words or model_word in self.model_words)

    @property
    def is_one_word_short_name(self) -> bool:
        return self.rank < WHOLE_ID and " " not in self.key


def without_blocks(text: str, blocks: tuple) -> str:
    for inserted in blocks:
        text = inserted.sub(" ", text)
    return text


def plain_spacing(text: str) -> str:
    lines = (" ".join(line.split()) for line in text.split("\n"))
    return "\n".join(line for line in lines if line)


def typed_part(text: str) -> str:
    return plain_spacing(without_blocks(text, INSERTED_TEXT))


def without_trailing_marks(text: str) -> str:
    return text.rstrip(TRAILING_MARKS)


def without_app_inserts(text: str) -> str:
    return without_blocks(text, APP_INSERTED_TEXT)


def all_sentences(text: str) -> list[str]:
    return [sentence.strip() for sentence in SENTENCE_BREAK.split(plain_spacing(text or "")) if sentence.strip()]


def first_and_last(said: list[str]) -> list[str]:
    return list(dict.fromkeys(said[:1] + said[-1:]))


def follows_a_courtesy(said: list[str]) -> bool:
    return len(said) == 2 and bool(COURTESY_SENTENCE.fullmatch(said[0]))


def phrase_ends(rest: str) -> list[int]:
    ends = []
    for word in list(WORD.finditer(rest))[:MOST_NAME_WORDS]:
        marks = len(word.group()) - len(without_trailing_marks(word.group()))
        ends += [word.end()] + ([word.end() - marks] if marks else [])
    return sorted({end for end in ends if end > 0}, reverse=True)


def fits_the_order_window(after_the_name: str) -> bool:
    examined = after_the_name[:PLAIN_ORDER_CHARS]
    found = PLAIN_ORDER_ENDING.match(examined)
    was_cut = len(after_the_name) > PLAIN_ORDER_CHARS
    return bool(found) and not (was_cut and found.end() == len(examined))


def is_one_question(text: str) -> bool:
    question = text.strip()
    return question.endswith("?") and "\n" not in question and not any(end in question for end in SENTENCE_ENDS)


def is_an_order_then_one_question(rest_of_the_sentence: str, rest_of_message: str) -> bool:
    return (len(rest_of_the_sentence) <= PLAIN_ORDER_CHARS and bool(ORDER_BEFORE_A_QUESTION.fullmatch(rest_of_the_sentence))
            and is_one_question(rest_of_message))


def is_a_plain_order(rest_of_the_sentence: str, rest_of_message: str) -> bool:
    return (fits_the_order_window(rest_of_the_sentence + rest_of_message)
            or is_an_order_then_one_question(rest_of_the_sentence, rest_of_message))


def instruction_in(sentence: str, one_word_aliases: bool = True, rest_of_message: str | None = None) -> Instruction | None:
    for form, persist, ending in FORMS:
        if not (opened := form.match(sentence)):
            continue
        rest = sentence[opened.end():]
        ends = [end for end in phrase_ends(rest) if ending.match(rest, end)]
        if not ends:
            continue
        plain_orders = frozenset(rest[:end] for end in ends
                                 if rest_of_message is not None and is_a_plain_order(rest[end:], rest_of_message))
        return Instruction(tuple(rest[:end] for end in ends), persist or bool(STAYS.search(sentence)), one_word_aliases,
                           plain_orders)
    return None


def is_longer_than_a_short_line(typed: str) -> bool:
    return "\n" in typed or len(typed) > SHORT_LINE_CHARS


def instructions_in(text: str, answering_arty: bool = False) -> list[Instruction]:
    if SCREEN_LOOK.search(text or ""):
        return []
    typed = typed_part(text or "").strip()
    said = all_sentences(typed)
    pasted = is_longer_than_a_short_line(typed)
    found = []
    after_a_courtesy = follows_a_courtesy(said)
    for index, sentence in enumerate(first_and_last(said)):
        leads_the_message = (index == 0 or after_a_courtesy) and not answering_arty
        rest_of_message = (typed[len(sentence):] if index == 0 else "") if leads_the_message else None
        if instruction := instruction_in(sentence, index == 0 or not pasted, rest_of_message):
            found.append(instruction)
    return found


def key_of(phrase: str) -> tuple[str, str]:
    words = without_trailing_marks(phrase.strip()).lower().split()
    while words and words[0] in ARTICLES:
        words.pop(0)
    model_word = words.pop() if words and words[-1] in MODEL_WORDS else ""
    return " ".join(words), model_word


def alias_key(alias) -> str:
    return without_trailing_marks(" ".join(str(alias).lower().split()))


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
    everyday_words = NO_MODEL_WORD if answering else ANY_MODEL_WORD
    everyday = [Name(word, ALIAS, everyday_words, everyday=True) for word in candidate.also_called]
    return names + size_aliases(label) + everyday + [Name(alias, ALIAS) for alias in candidate.aliases]


def is_an_everyday_one_in_passing(name: Name, model_word: str, plain_order: bool) -> bool:
    return name.everyday and model_word == "one" and not plain_order


def rank_for(key: str, model_word: str, candidate: Candidate, answering: bool = False,
             one_word_aliases: bool = True, plain_order: bool = True) -> int:
    return max((name.rank for name in names_of(candidate, answering) if name.is_said_as(key, model_word)
                and (one_word_aliases or not name.is_one_word_short_name)
                and not is_an_everyday_one_in_passing(name, model_word, plain_order)), default=0)


def best_of(key: str, model_word: str, candidates: list[Candidate], answering: bool = False,
            one_word_aliases: bool = True, plain_order: bool = True) -> list[Candidate]:
    ranked = [(rank_for(key, model_word, candidate, answering, one_word_aliases, plain_order), candidate)
              for candidate in candidates]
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
        one_word, plain = instruction.one_word_aliases, phrase in instruction.plain_orders
        if found := only_preferred(best_of(key, model_word, visible, one_word_aliases=one_word, plain_order=plain), prefer):
            return found, False
        if best_of(key, model_word, locked, one_word_aliases=one_word, plain_order=plain):
            return [], True
    return [], False


def answer_for(instruction: Instruction, visible: list[Candidate], locked: list[Candidate], prefer=None) -> Asked | None:
    found, out_of_reach = matches_for(instruction, visible, locked, prefer)
    if len(found) == 1:
        return Asked(found[0], persist=instruction.persist)
    if found:
        return Asked(reply=WHICH_ONE.format(options=listed(shown_names(found))))
    return Asked(reply=NO_ACCESS) if out_of_reach else None


def plain_answer(reply: str) -> str:
    said = " ".join(without_app_inserts(reply).translate(APOSTROPHES).lower().split())
    return said.lstrip(ANSWER_OPENING_MARKS).rstrip(ANSWER_CLOSING_MARKS)


def exact_names_of(candidate: Candidate) -> set[str]:
    return {plain_answer(candidate.model), plain_answer(candidate.label),
            plain_answer(f"{candidate.label} on {candidate.where}")}


def name_parts_of(candidate: Candidate) -> set[str]:
    named = (candidate.model, candidate.label, candidate.where, *candidate.aliases)
    return {part for name in named for part in NAME_PART.findall(name.translate(APOSTROPHES).lower())
            if part not in NAME_FILLER}


def answer_words(reply: str) -> list[str]:
    words = [word for word in NAME_PART.findall(plain_answer(reply)) if word not in ANSWER_FILLER]
    return words if len(words) <= MOST_NAME_WORDS else []


def may_be_respelt(word: str) -> bool:
    return word.isalpha() and SHORTEST_RESPELT_WORD <= len(word) <= LONGEST_RESPELT_WORD


def edits_between(said: str, name: str) -> int:
    before, previous = None, list(range(len(name) + 1))
    for row, said_letter in enumerate(said, 1):
        current = [row]
        for column, name_letter in enumerate(name, 1):
            cost = min(previous[column] + 1, current[column - 1] + 1, previous[column - 1] + (said_letter != name_letter))
            if before and row > 1 and column > 1 and said_letter == name[column - 2] and said[row - 2] == name_letter:
                cost = min(cost, before[column - 2] + 1)
            current.append(cost)
        before, previous = previous, current
    return previous[-1]


def most_edits_for(word: str) -> int:
    return MOST_EDITS_IN_A_LONG_WORD if len(word) >= LONG_WORD_LETTERS else MOST_EDITS


def is_respelling_of(word: str, part: str) -> bool:
    allowed = most_edits_for(word)
    return (may_be_respelt(word) and may_be_respelt(part) and part[0] == word[0]
            and abs(len(part) - len(word)) <= allowed and edits_between(word, part) <= allowed)


def needs_an_exact_name(candidate: Candidate, parts: set[str], exact_name_words=()) -> bool:
    return candidate.exact_names_only or not parts.isdisjoint(str(word).lower() for word in exact_name_words)


def is_close_spelling(word: str, parts: set[str]) -> bool:
    return may_be_respelt(word) and any(is_respelling_of(word, part) for part in parts)


def close_to(reply: str, offered: list[Candidate], exact_name_words=()) -> list[Candidate]:
    if not (words := answer_words(reply)):
        return []
    parts = [(candidate, name_parts_of(candidate)) for candidate in offered]
    holding_every_word = [candidate for candidate, names in parts if set(words) <= names]
    if holding_every_word:
        return holding_every_word
    respelt = [(candidate, names) for candidate, names in parts
               if all(word in names or is_close_spelling(word, names) for word in words)]
    if len(respelt) == 1 and needs_an_exact_name(*respelt[0], exact_name_words):
        return offered
    return [candidate for candidate, _ in respelt]


def picked_from(reply: str, offered: list[Candidate], exact_name_words=()) -> list[Candidate]:
    said = " ".join(without_trailing_marks(typed_part(reply).strip()).lower().split())
    exact = plain_answer(reply)
    by_name = [candidate for candidate in offered if exact in exact_names_of(candidate)]
    return (by_name or best_of(*key_of(said), offered, answering=True)
            or close_to(reply, offered, exact_name_words))


def user_and_assistant(messages: list[dict]) -> list[dict]:
    return [message for message in messages if message.get("role") in ("user", "assistant")]


def answers_which_one(said: list[dict], at: int, text_of) -> bool:
    return (at >= 2 and [message.get("role") for message in said[at - 2:at + 1]] == ["user", "assistant", "user"]
            and text_of(said[at - 1]).startswith(WHICH_ONE_OPENING))


def which_one_question(messages: list[dict], text_of) -> str:
    said = user_and_assistant(messages)
    return text_of(said[-2]) if answers_which_one(said, len(said) - 1, text_of) else ""


def which_one_rounds(said: list[dict], text_of) -> list[tuple[dict, list[dict]]]:
    rounds, at = [], len(said) - 1
    while len(rounds) <= MOST_ASKS_AGAIN and answers_which_one(said, at, text_of):
        at -= 2
        rounds.append((said[at], said[at + 2::2]))
    return rounds


def is_a_tool_step(message: dict) -> bool:
    return message.get("role") == "tool" or (message.get("role") == "assistant" and bool(message.get("tool_calls")))


def latest_request_at(messages: list[dict]) -> int | None:
    for index in range(len(messages) - 1, -1, -1):
        if messages[index].get("role") == "user":
            return index
        if not is_a_tool_step(messages[index]):
            return None
    return None


def latest_request(messages: list[dict]) -> dict | None:
    at = latest_request_at(messages)
    return None if at is None else messages[at]


def asks_what_or_where_i_should(asked: str) -> bool:
    opening = WHAT_OR_WHERE.search(asked)
    return bool(opening and SHOULD_I.search(asked, opening.end()))


def offers_a_choice(question: str, request: str) -> bool:
    asked = (all_sentences(question) or [""])[-1].lower()
    said = set(re.findall(r"[a-z]+", typed_part(request).lower()))
    return (bool(WHICH.search(asked)) or asks_what_or_where_i_should(asked)
            or any(re.search(rf"\b{name}\b", asked) for name in EVERYDAY_NAMES & said))


def is_answering_arty(messages: list[dict], text_of) -> bool:
    at = latest_request_at(messages)
    said = [message for message in messages[:at or 0]
            if message.get("role") in ("user", "assistant") and not is_a_tool_step(message)]
    if not said or said[-1].get("role") != "assistant":
        return False
    reply = text_of(said[-1]).strip()
    return (bool(QUESTION_END.search(reply)) and not reply.startswith(WHICH_ONE_OPENING)
            and offers_a_choice(reply, text_of(messages[at])))


def may_name_a_model(messages: list[dict], text_of) -> bool:
    if not (request := latest_request(messages)):
        return False
    return bool(instructions_in(text_of(request), is_answering_arty(messages, text_of))
                or which_one_question(messages, text_of))


def narrowed_by(answers: list[dict], tied: list[Candidate], text_of, exact_name_words=()) -> list[Candidate]:
    offered = tied
    for answer in answers:
        if len(offered) < 2:
            return []
        offered = picked_from(text_of(answer), offered, exact_name_words)
    return offered


def choice_after(instruction: Instruction, answers: list[dict], visible: list[Candidate], text_of, prefer,
                 exact_name_words=()) -> Asked | None:
    tied, _ = matches_for(instruction, visible, [], prefer)
    if len(tied) < 2 or not (found := narrowed_by(answers, tied, text_of, exact_name_words)):
        return None
    if len(found) == 1:
        return Asked(found[0], persist=instruction.persist)
    if len(answers) > MOST_ASKS_AGAIN:
        return None
    return Asked(reply=WHICH_ONE.format(options=listed(shown_names(found))))


def answered_choice(messages: list[dict], visible: list[Candidate], text_of, prefer=None,
                    exact_name_words=()) -> Asked | None:
    for request, answers in which_one_rounds(user_and_assistant(messages), text_of):
        for instruction in instructions_in(text_of(request)):
            if chosen := choice_after(instruction, answers, visible, text_of, prefer, exact_name_words):
                return chosen
    return None


def asked_model(messages: list[dict], visible: list[Candidate], locked: list[Candidate], text_of,
                prefer=None, exact_name_words=()) -> Asked | None:
    if not (request := latest_request(messages)):
        return None
    if chosen := answered_choice(messages, visible, text_of, prefer, exact_name_words):
        return chosen
    for instruction in instructions_in(text_of(request), is_answering_arty(messages, text_of)):
        if asked := answer_for(instruction, visible, locked, prefer):
            return asked
    return None
