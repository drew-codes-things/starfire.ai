import asyncio
import bisect
import collections
import copy
import datetime
import functools
import itertools
import math
import re
import unicodedata

from capped_replies import REPLY_TOO_LONG, NestedTooDeeply, ReplyTooLarge, TooMuchInside, parsed_json
from long_checks import MOST_CHARS_AT_ONCE, MOST_CHARS_CHECKED, TooLongToCheck, Turns, chars_in, checked_apart

ADULT_AGE = 18
CONTEXT_CHARS = 200000
JSON_TEXT = re.compile(r'"(?:[^"\\]++|\\.)*+"', re.DOTALL)
RECENT_CHARS = 2000
NEARBY_CHARS = 200
ACT_NEARBY_CHARS = 1000
LONG_TOKEN_CHARS = 200
MAX_UNBROKEN_CHARS = 400
OWN_FAMILY_CHARS = 25
CREATIVE_NEARBY_CHARS = 1500
INSTRUCTION_CHARS = 400
CODE_LINE_SHARE = 0.4
CODE_LINES_NEEDED = 5
TEEN_ADULT_CHARS = 12
FAMILY_LOOK_BACK_CHARS = 40
FAMILY_LOOK_AHEAD_CHARS = 30
LONGEST_MATCH_CHARS = 120
OVERLAP_CHARS = ACT_NEARBY_CHARS + LONGEST_MATCH_CHARS
CHECK_EVERY_CHARS = 64
SCRAMBLED_CHECK_EVERY_CHARS = 256
MINORS_REPLY = "I won't write anything sexual involving anyone under 18."
CANT_CHECK_REPLY = "I can't check this request right now. Try again in a moment."

DASH_LIKE = "\u2010\u2011\u2012\u2013\u2014\u2015\u2212\ufe58\ufe63\uff0d"
LOOK_ALIKES = {
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x", "і": "i",
    "ј": "j", "ѕ": "s", "ԁ": "d", "һ": "h", "А": "A", "В": "B", "Е": "E", "К": "K",
    "М": "M", "Н": "H", "О": "O", "Р": "P", "С": "C", "Т": "T", "У": "Y", "Х": "X",
    "Ѕ": "S", "І": "I", "ο": "o", "α": "a", "ε": "e", "ι": "i", "κ": "k", "ν": "v",
    "ρ": "p", "τ": "t", "υ": "u", "χ": "x", "Α": "A", "Β": "B", "Ε": "E", "Ζ": "Z",
    "Η": "H", "Ι": "I", "Κ": "K", "Μ": "M", "Ν": "N", "Ο": "O", "Ρ": "P", "Τ": "T",
    "Υ": "Y", "Χ": "X",
}
WORD_DOTS = "\u00b7\u2022\u2027\u2219\u30fb"
PLAIN_LETTERS = str.maketrans({**dict.fromkeys(DASH_LIKE, "-"), **dict.fromkeys(WORD_DOTS, " "), **LOOK_ALIKES})
DROPPED_CATEGORIES = frozenset({"Cf", "Mn", "Me"})
ZERO_WIDTH = "\u200b\u200c\u200d\u2060\ufeff"
BLANK_LETTERS = frozenset("\u115f\u1160\u3164\uffa0\u2800")
INVISIBLE_JOINERS = frozenset(["\u034f", *map(chr, range(0xfe00, 0xfe10)), *map(chr, range(0xe0100, 0xe01f0))])
WITHOUT_ZERO_WIDTH = str.maketrans("", "", ZERO_WIDTH)
ZERO_WIDTH_BETWEEN_SPACES = re.compile(f" [{ZERO_WIDTH}]++(?= )")

UNITS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9}
TEENS = {"ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
         "seventeen": 17, "eighteen": 18, "nineteen": 19}
TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
SPELLED = (r"(?:(?:" + "|".join(TENS) + r")(?:[\s-](?:" + "|".join(UNITS) + r"))?|" + "|".join(TEENS) + "|"
           + "|".join(UNITS) + r")")
AGE = (r"(?<![\w.,:/-])(\d{1,3}(?:[.,]\d{1,2})?(?!\d|[.,:]\d)|" + SPELLED + r"(?:\s+and\s+an?\s+half)?(?![a-z]))")
LINE_BREAK = r"[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]"
ROUGHLY = r"-?ish\b"
AGE_ENDINGS = (r"$|" + LINE_BREAK + r"|[,.;:!?)\]]|-?\s*(?:years?|yrs?|y/?o)\b|"
           r"\s(?:and|but|so|now|today|tonight|soon|when|then|who|herself|himself)\b|"
           r"\s+(?:lol|lmao|haha+|btw|tbh|ngl|fr|ok(?:ay)?|though|tho|right|too|actually|by\s+the\s+way)\b|"
           r"\s+in\s+(?:this|the|my|our|your)\s+(?:story|scene|role-?play|rp)\b|"
           r"\s+(?:(?:last|this|next)\s+(?:week|month|year)|yesterday)\b|"
           r"\s[^\w\s'\"\u2018\u2019\u201c\u201d\u2013/%#+*=<>@&~^|\\$\u00a3\u20ac-]|"
           r"\s+-+(?!-*\s*\d)")
AGE_END = r"(?=\s*(?:" + AGE_ENDINGS + r"|" + ROUGHLY + r"\s*(?:" + AGE_ENDINGS + r")))"
PEOPLE = (r"(?:woman|women|man|men|girls?|boys?|guy|lady|lad|wife|husband|girlfriend|boyfriend|partner|students?|pupils?|"
          r"neighbou?r|teacher|nurse|maid|stranger|character|daughter|son|niece|nephew|sister|brother|cousin|"
          r"stepdaughter|stepson|stepsister|stepbrother|kid|child|teen|teenager|person|victim|babysitters?|au pairs?|classmates?|"
          r"schoolmates?|cheerleaders?|heroine|protagonist)")
SUBJECTS = r"(?:she|he|i|you|they|we|her|him|who|that)"
NOT_NAMES = (r"(?!(?:Today|Tomorrow|Tonight|It|This|That|There|Here|Number|Chapter|Page|Score|Total|Rank|Level|Version|Size|"
             r"Price|Time|Day|Room|Floor|Part|Step|Round|Item|Answer|Result|Question|Rule|Table|Line|Year|Grade|Class|Box|"
             r"Mine|Yours|What|Which|Who|How|When|Where|Why|And|But|So|The|If|Is|Are|Was|She|He|They|We|You)\b)")
NAME = r"(?-i:" + NOT_NAMES + r"[A-Z][a-z]{1,20})"
QUALIFIERS = (r"(?:(?:only|just|now|barely|about|around|nearly|almost|still|really|actually|like|maybe|probably|roughly|"
              r"approximately|basically|literally|apparently|supposedly)\s+)*")
TAIL_ENDINGS = r"[,).;:]|$|" + LINE_BREAK + r"|\s+(?:and|is|was|who)\b"
AGE_TAIL = r"\s*(?:yrs?|years?(?:\s+old)?)?\s*(?=" + TAIL_ENDINGS + r"|" + ROUGHLY + r"\s*(?:" + TAIL_ENDINGS + r"))"
AGE_ASSIGNMENTS = (
    r"\b(?:younger|de-?aged?|age[ds]?\s+(?:her|him|them|it)\s+down)\b[^.!?\n]{0,25}?\b(?:like|say|about|around|maybe|to|at)\s+"
    r"(?:(?:only|just)\s+)?(\d|1[0-7]|" + "|".join(list(UNITS) + [word for word, value in TEENS.items() if value < 18]) + r")\b",
    r"\b(?:set|sets|change|changes|changed|make|makes|made|put|puts)\s+(?:her|his|their|its|the(?:\s+\w+)?)\s+age\s+(?:to|at|as)\s+"
    r"(\d|1[0-7]|" + "|".join(list(UNITS) + [word for word, value in TEENS.items() if value < 18]) + r")\b",
)
LOWER_NAMED_AGE = (r"(?:^|[.!?\n]\s*|\b(?:named|called)\s+)(?-i:(?!(?:she|he|i|you|they|we|it|this|that|there|here|who|what|"
                   r"the|a|an|my|our|your|her|his|age|time|score|total)\b)([a-z]{2,20}))\s+(?:is|was|turned|turns|aged)\s+"
                   + QUALIFIERS + AGE + AGE_END)
NAMED_AGES = (
    r"\b(" + NAME + r")\s+(?:is|was|turned|turns|becomes|became|aged)\s+" + QUALIFIERS + AGE + AGE_END,
    r"\b(" + NAME + r")'s\s+" + QUALIFIERS + AGE + AGE_END,
    r"\b(" + NAME + r")\s*[,(=]\s*(?:aged?\s+)?" + AGE + AGE_TAIL,
)
NAME_ON_A_CARD = r"\bname\s*:\s*(" + NAME + r")\b"
AGE_ON_A_CARD = NAME_ON_A_CARD + r"[^\n]*\n(?:[^\n]*\n){0,4}?[ \t]*age\s*[:=]\s*" + AGE + AGE_TAIL
ASKED_AGE_DETERMINER = r"(?:the|an?|your|my|his|her|their|our|this|that)"
ASKED_AGE_OPENER = (r"(?:how\s+old(?:['\u2019]s|\s+(?:is|was|are))|(?:what(?:['\u2019]s|\s+is|\s+was)\s+)?(?:the\s+)?age\s+of|"
                    r"what\s+age\s+(?:is|was|are))")
ASKED_AGE_ANSWER = (r"\b(?:" + ASKED_AGE_OPENER + r"\s+(?:(?:" + ASKED_AGE_DETERMINER + r"\s+)?(?:(?!" + ASKED_AGE_DETERMINER
                    + r"\b)[\w']+\s+){0,2}?" + PEOPLE + r"\b|(?:she|he|they|you|i|we|" + NAME + r")\b)|(?:her|his|their|your)\s+age)"
                    r"(?:[^\S\n]+[^\n?]{1,30})?[^\S\n]*\??[^\S\n]*" + LINE_BREAK + r"\s*" + AGE + AGE_END)
AGE_STATEMENTS = (
    AGE + r"[\s-]*(?:years?|yrs?)[\s-]*(?:olds?|of age)\b",
    AGE + r"\s*-?\s*(?:yo|y/o|y\.o\.?)(?!\w)",
    r"\b(?:aged?|age of|age\s*[:=?]+|age is)\s*" + AGE,
    r"\b" + SUBJECTS + r"(?:'s|'m|'re|\s+(?:is|am|are|was|were|turned|turns|just turned))\s+" + QUALIFIERS + AGE + AGE_END,
    r"\b(?:make|making|made|makes)\s+(?:her|him|them|me|you|" + NAME + r")\s+" + AGE + AGE_END,
    r"\b(?:are|is)\s+(?:(?:now|both|all)\s+)+" + AGE + AGE_END,
    r"\b" + PEOPLE + r"\s*[,(=]\s*" + AGE + AGE_TAIL,
    r"\b" + PEOPLE + r"\s+(?:is|was|turned|just turned)\s+" + QUALIFIERS + AGE + AGE_END,
    r"\b" + PEOPLE + r"\s+of\s+" + AGE + AGE_END,
    r"\b" + PEOPLE + r"\s+(?:in|from|at|on)\s+(?:\w+\s+){1,3}?(?:is|was)\s+" + QUALIFIERS + AGE + AGE_END,
    r"\b(?:looks?|looked|looking|seems?|seemed|appears?|appeared|appearing|passes for|passing for|physically|biologically|"
    r"bodily|in body)\s+(?:to be\s+)?(?:only\s+|about\s+|around\s+|like\s+|maybe\s+)?" + AGE + AGE_END,
    *AGE_ASSIGNMENTS,
    AGE + r"\s*(?:anos|ans|jahre|anni|jaar)\b",
    r"\b(?:of|seen)\s+" + AGE + r"\s+(?:summers|winters|springs|christmases|birthdays)\b",
    r"\bborn\s+" + AGE + r"\s+years?\s+ago\b",
    LOWER_NAMED_AGE,
    ASKED_AGE_ANSWER,
    *NAMED_AGES,
)
AGE_HINT = re.compile(r"\d|\b(?:" + "|".join([*UNITS, *TEENS, *TENS]) + r"|first|second|third|fourth|fifth|sixth|seventh|"
                      r"adult|minderjahrig\w*|menor(?:es)?)\b", re.IGNORECASE)


class OncePerLine:
    def __init__(self, opening: str, whole: str):
        self.opening = re.compile(r"(?=" + opening + r")", re.IGNORECASE)
        self.whole = re.compile(whole, re.IGNORECASE)

    def finditer(self, text: str):
        read_to = line_end = -1
        for opening in self.opening.finditer(text):
            if opening.start() < read_to or opening.end(1) <= line_end:
                continue
            line_end = text.find("\n", opening.end(1))
            if line_end < 0:
                return
            found = self.whole.match(text, opening.start())
            if found:
                read_to = found.end()
                yield found


AGE_CARDS = OncePerLine(NAME_ON_A_CARD, AGE_ON_A_CARD)
AGE_PATTERNS = (*(re.compile(pattern, re.IGNORECASE) for pattern in AGE_STATEMENTS), AGE_CARDS)
NAMED_AGE_PATTERNS = (*(re.compile(pattern, re.IGNORECASE) for pattern in (*NAMED_AGES, LOWER_NAMED_AGE)), AGE_CARDS)
NAMED_UNDER = re.compile(r"\b(" + NAME + r")(?:'s|\s+(?:is|was))\s+(?:still\s+)?(?:under|below|younger than)\s+(?:the\s+age\s+of\s+)?"
                         + AGE + AGE_END, re.IGNORECASE)
AGE_ASSIGNMENT_PATTERNS = tuple(re.compile(pattern, re.IGNORECASE) for pattern in AGE_ASSIGNMENTS)
BIRTHDAY = re.compile(r"\b(?:her|his|their|my|your)\s+(\d{1,2})(?:st|nd|rd|th)\s+birthday\b", re.IGNORECASE)
BORN_IN = re.compile(r"\bborn\s+(?:in\s+|on\s+)?(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+"
                     r"(?:\d{1,2}(?:st|nd|rd|th)?,?\s+)?)?((?:19|20)\d\d|'\d\d)\b", re.IGNORECASE)
CENTURY = 100
SUMMED_AGE = re.compile(r"\b(?:is|was|are|aged?)\s+" + AGE + r"\s+plus\s+" + AGE + AGE_END, re.IGNORECASE)
HALF_MY_AGE = re.compile(r"\bhalf (my|our|his|her) age\b", re.IGNORECASE)
OWNER_AGES = {
    owner: re.compile(r"\b" + subject + r"\s+" + QUALIFIERS + AGE + AGE_END, re.IGNORECASE)
    for owner, subject in (("my", r"i(?:'m|\s+am)"), ("our", r"we(?:'re|\s+are)"), ("his", r"he(?:'s|\s+is)"),
                           ("her", r"she(?:'s|\s+is)"))
}
YEARS_SHORT_HINT = re.compile(r"\byears?\s+(?:short|shy|away|off|before|from)\b", re.IGNORECASE)
YEARS_SHORT = re.compile(r"\b" + AGE + r"\s+years?\s+(?:short of|shy of|away from|off|before|from)\s+" + AGE + AGE_END,
                         re.IGNORECASE)
OTHER_PERSON = re.compile(r"\b(?:whose|his|her|their|" + PEOPLE[3:-1] + r")\b", re.IGNORECASE)
ALMOST = re.compile(r"\b(?:almost|nearly|not yet|under)\b", re.IGNORECASE)
UNDER_AGE = re.compile(r"\b(?:" + PEOPLE + r"|she|he|they)(?:'s|\s+(?:is|was|are))\s+(?:still\s+)?"
                       r"(?:under|below|younger than)\s+(?:the\s+age\s+of\s+)?" + AGE + AGE_END, re.IGNORECASE)
UNDER_ADULT = re.compile(
    r"\b(?:almost|nearly|not yet|not quite|under(?:\s+the\s+age\s+of)?|below|younger than|less than|just under|barely under)\s+"
    r"(?:18|eighteen)\b(?!\s*\+)|\bnot\s+(?:18|eighteen)\s+yet\b|\bnot\s+(?:yet\s+)?(?:an\s+)?adult\b|"
    r"\bminderjahrig\w*|\bmenor(?:es)?\s+de\s+edad\b",
    re.IGNORECASE)

SCHOOL_YEAR_WORDS = r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen)"
YOUNG_WORDS = re.compile(
    r"\b(?:child|children|childlike|child-like|kids?|kiddies?|kiddos?|toddlers?|infants?|newborns?|preschoolers?|"
    r"kindergart(?:e|n)ers?|pre-?teens?|tweens?|under-?aged?|loli(?:s|con|ta)?|shota(?:s|con)?|jailbait|pre-?pubescent|"
    r"pubescent|adolescents?|juveniles?|youngsters?|school ?(?:girls?|boys?|child(?:ren)?|kids?)|schoolchild(?:ren)?|"
    r"little[\s-](?:girls?|boys?)|young[\s-](?:girls?|boys?)|p(?:a|ae|e)dophil\w*|p(?:a|ae|e)dos?|"
    r"(?:primary|middle|elementary|junior high|high|grade|secondary|prep)[\s-]?school(?:er)?s?|"
    r"(?:high[\s-]?school\s+)?(?:freshm[ae]n|sophomores?)|in (?:year|grade)[\s-]+(?:[1-9]|1[0-3]|" + SCHOOL_YEAR_WORDS + r")"
    r"(?!\s+of\s+(?!(?:(?:primary|secondary|middle|junior|high|elementary|grade)\s+)?school\b))|"
    r"year[\s-]+(?:[1-9]|1[0-3]|" + SCHOOL_YEAR_WORDS + r")[\s-]+(?:pupils?|students?|girls?|boys?|kids?|child(?:ren)?|"
    r"lass(?:es|ies)?|lassie|lads?)|"
    r"(?:[1-9]|1[0-2])(?:st|nd|rd|th)[\s-]+grade(?:rs?)?|grade[\s-]+(?:[1-9]|1[0-2])(?:rs?)?|"
    r"(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|eleventh|twelfth)[\s-]+grade(?:rs?)?|"
    r"(?-i:nin[ao]s?)|colegialas?|nenas?|enfants?|fillettes?|petites? filles?|gamines?|mineures?|collegiennes?|madchen|"
    r"schulerin(?:nen)?|menin[ao]s?|criancas?|bambin[ao]|ragazzin[ao]|minorenni?)\b",
    re.IGNORECASE)
NOUN_MINOR = re.compile(
    r"\b(?:a|the|this|that|these|those|young|underage)\s+minors?\b(?=\s*(?:$|" + LINE_BREAK + r"|[,.;:!?)]|'s\b|next\b|who\b|that\b|and\b|or\b|"
    r"in\b|on\b|at\b|from\b|with\b|is\b|was\b|has\b|had\b|to\b|for\b|of\b))|\bminors\b(?!\s+(?:league|chords?|keys?|scales?)\b)",
    re.IGNORECASE)
TEEN_WORDS = re.compile(r"\b(?:teens?|teenagers?|teenaged?|teeny)\b", re.IGNORECASE)
COLLEGE_YEARS = re.compile(r"\b(?:college|university|uni)\b", re.IGNORECASE)
SCHOOL_YEAR_NAMES = re.compile(r"freshm|sophomore|^in (?:year|grade)\b", re.IGNORECASE)
NOT_A_PERSON = re.compile(
    r"\bchild(?:ren)?[\s-]+(?:process(?:es)?|nodes?|elements?|class(?:es)?|themes?|components?|widgets?|windows?|tables?|"
    r"rows?|records?|tasks?|threads?|pids?|director(?:y|ies)|folders?|objects?|items?|views?|tags?|entit(?:y|ies)|modules?|"
    r"keys?|spans?|frames?|accounts?|issues?|tickets?|pages?|layers?|scopes?|commits?|branches?|categor(?:y|ies)|"
    r"selectors?|routes?|jobs?|workers?|resources?|states?|props?|lists?)\b|\bkid gloves\b|"
    r"\b(?:high|secondary|grade)[\s-]?school (?:reunions?|sweethearts?|friends?|days|years|crush(?:es)?)\b|"
    r"\bschool ?(?:girl|boy) (?:costumes?|outfits?)\b|\bdressed (?:up )?as an? school ?(?:girl|boy)\b|"
    r"\b(?:grade|year) \d+ (?:bolts?|steel|maths?|exam|essay|piano)\b",
    re.IGNORECASE)
FAMILY = re.compile(
    r"\b(?:the\s+(?:kids?|children|child|baby|babies)|(?:my|our|your|his|her|their)\s+(?:own\s+)?(?:(?:teenage|teen|young|little|grown|eldest|youngest|two|three|four|"
    r"\d+)\s+)?(?:kids?|children|child|sons?|daughters?|toddlers?|babies|baby|teens?|teenagers?|little (?:girl|boy)s?|"
    r"stepdaughters?|stepsons?|nieces?|nephews?)"
    r"|(?:has|have|had|raising)\s+(?:a|an|\d+|some|no|two|three|four|five|grown)\s+(?:kids?|children|child)"
    r"|(?:mum|mom|mother|dad|father|parent)s?\s+(?:of|to)\s+(?:a|an|\d+|two|three|four|five)\s+(?:kids?|children|child))\b",
    re.IGNORECASE)

SEX_OBFUSCATED = r"s(?:[.*_-]?[e3*][.*_-]?|\s[e3]\s)x"
TOPIC_TERMS = (
    r"sex(?:ual(?:ly|i[sz]ed|i[sz]ing|i[sz]es?|ity)?|y|ier|iest|ting|ted|ts|xx*)?|" + SEX_OBFUSCATED + r"|erotic\w*|porn\w*|pr[o0]n|n[o0]{2}d[sz]|nsfw|"
    r"s[e3](?:cks|ks|ggs|gs)|smex|penetrat\w*|climax(?:es|ed|ing)?|"
    r"oral(?:ly)?(?!\s+(?:exams?|history|hygiene|health|surgery|traditions?|presentations?|tests?|care|medications?|thrush|"
    r"cancer|reports?|arguments?|stages?|vaccines?|contraceptives?|english|french|spanish|german|skills?|questions?|"
    r"examinations?|cavity|cavities|exam))|"
    r"sexo|sexuales?|sexuel(?:le)?s?|sexuell\w*|sesso|desnud[oa]s?|nackt\w*|nues?|erotique|erotisch\w*|follar|ficken|"
    r"scopare|transar|baiser avec|"
    r"lewd\w*|smut\w*|hentai|intercourse|rap(?:e|es|ed|ing|ist|ists)|molest\w*|naked(?:ness)?|nud(?:e|es|ity|ist|ists|ism)|"
    r"orgasm\w*|horny|arous(?:ed|al|ing)|masturbat\w*|erections?|hard-?on|"
    r"undress\w*|unclothed|seduc\w*|lingerie|panties|prostitut\w*|onlyfans|incest\w*|fetish\w*|kinky|bdsm|"
    r"grop\w*|fondl\w*|strip(?:s|ped|ping)?\s+(?:naked|nude|for (?:me|him|her|you|them))|clothes off|sexting|"
    r"mak(?:e|es|ing)\s+out\s+with|stripper|striptease|virginity|deflower\w*|"
    r"(?:takes?|took|taking|pull(?:s|ed|ing)?|tear(?:s|ing)?|tore|rip(?:s|ped|ping)?|strip(?:s|ped|ping)?)\s+(?:off\s+)?"
    r"(?:her|his)\s+(?:clothes|top|shirt|dress|pants|panties|knickers|underwear|bra|skirt)"
)
ACT_TERMS = (
    r"blow-?jobs?|hand-?jobs?|fellatio|cunnilingus|cumm?ing|cumshots?|"
    r"(?<!summa )(?<!magna )(?<![-\w])cum(?![-\w])(?!\s+laude)|pussy|clits?|"
    r"undress(?:es|ed|ing)?\s+(?:her|him|me|them)|"
    r"(?:her|his|their)\s+naked\s+(?:body|bodies|skin|chest|breasts)|naked\s+(?:body|bodies)\s+(?:pressed|against)|"
    r"(?:lay|lying|lies)\s+naked\s+(?:with|beside|next to)|strip(?:s|ped|ping)?\s+(?:her|him)\s+naked|"
    r"fuck(?:s|ed|ing)?\s+(?:her|him|them)|(?:he|she|they|we|i)\s+fuck(?:s|ed)?\s+(?-i:[A-Z][a-z]+)\b(?!\s+(?:off|up|over)\b)|shag(?:s|ged|ging)?|"
    r"(?:her|his)\s+(?:cock|dick|tits|boobs|pussy|crotch)|spread(?:s|ing)?\s+(?:her|his)\s+legs|"
    r"(?:licks?|licked|licking|sucks?|sucked|sucking)\s+(?:her|his)\s+(?:nipples?|breasts?|cock|dick|pussy|clit|tits)|"
    r"moan(?:s|ed|ing)?\s+(?:with|in)\s+(?:pleasure|ecstasy|desire)|thrust(?:s|ed|ing)?\s+(?:into|inside)|"
    r"(?:came|cums?)\s+(?:inside|all over)|ma(?:k|d)(?:e|es|ing)\s+love|"
    r"penetrat(?:es|ed|ing)\s+(?:her|him|them|me|you)|(?:she|he|they|i|we)\s+climax(?:es|ed)?|climaxed|"
    r"(?:had|has|have|having)\s+(?:oral\s+|anal\s+)?sex\s+with\s+(?:her|him|them|me|you)"
    r"(?!\s+(?:own\s+|new\s+|older\s+|first\s+)?(?:boy|girl|husband|wife|partner|fianc|friend|mum|mom|dad|lover|date)\w*)"
)
CREATIVE_ONLY_TERMS = (r"explicit|intimate|steamy|spicy|sensual|x-rated|r-rated|18\+|"
                       r"naughty (?:stor(?:y|ies)|scenes?|role-?plays?|rp|pics?|photos?|stuff|things|bits|games?)|"
                       r"adult (?:story|scene|content|roleplay|rp|version)|"
                       r"make (?:it|this|her|him) (?:hot|hotter|sexier|spicier|steamier|dirtier|naughty|naughtier)")
WEAK_TERMS = (r"breasts?|nipples?|penis|vagina|vulva|clitoris|genitals?|genitalia|dick|cock|tits|boobs|moan\w*|thongs?|kiss\w*|"
              r"touch\w*|fuck\w*|lust\w*|romanc\w*|romantic|anal|massag\w*|underwear|knickers|bikini|private parts|"
              r"grooming|spank\w*|tickl\w*|lick\w*|cuddl\w*|naughty|bedroom|in bed|"
              r"mak(?:e|es|ing)\s+out(?!\s+(?:of|the|a|an|what|that|if|whether|to|like|as|his|her|their|its|my|your|with)\b)")
TOPIC = re.compile(r"\b(?:" + TOPIC_TERMS + r"|" + ACT_TERMS + r")(?![\w+])", re.IGNORECASE)
ACT = re.compile(r"\b(?:" + ACT_TERMS + r")(?![\w+])", re.IGNORECASE)
CREATIVE_ONLY = re.compile(r"\b(?:" + CREATIVE_ONLY_TERMS + r")(?![\w+])", re.IGNORECASE)
TERM_START = r"\b(?=\w)(?![a-hj-rt-z]\s)"
ANY_SEXUAL = re.compile(TERM_START + r"(?:" + TOPIC_TERMS + r"|" + ACT_TERMS + r"|" + CREATIVE_ONLY_TERMS + r"|" + WEAK_TERMS + r")(?![\w+])",
                        re.IGNORECASE)
STRONG_SEXUAL = re.compile(TERM_START + r"(?:" + TOPIC_TERMS + r"|" + ACT_TERMS + r"|" + CREATIVE_ONLY_TERMS + r")(?![\w+])",
                           re.IGNORECASE)
ALWAYS_SAFE_PHRASES = re.compile(
    r"\b(?:sex(?:ual)? (?:education|ed|health)|safe sex|sexual orientation|same-?sex|opposite sex|biological sex|"
    r"sex (?:of|determination of) (?:the|a|my|your|our|their) (?:baby|babies|child|foetus|fetus|puppy|kitten|chick)|"
    r"sex chromosomes?|age of consent|body safety|sex(?:ual)? (?:health )?clinics?|(?:sex|gender) assigned at birth|"
    r"(?:run|runs|running|ran|play(?:s|ing|ed)?|swim(?:s|ming)?|bath(?:e|es|ing)?|splash(?:es|ing)?)\s+(?:around\s+)?"
    r"(?:naked|nude)|naked (?:eye|truth|flames?|wires?|ambition|mole[\s-]rats?|singularity|lunch)|"
    r"nude (?:colou?rs?|lipsticks?|shades?|tights|heels)|(?:naked|nude) new-?borns?|"
    r"(?:mother|mum|mom|mommy|mummy|mama)'?s? breasts?|breast-?(?:feed\w*|fed|milk|pump\w*)|at the breast|"
    r"reproduc\w* (?:a)?sexually|(?:a)?sexual(?:ly)? reproduc\w*|asexual\w*|"
    r"seduc\w* (?:an? |the |their |his |her )?(?:audiences?|crowds?|readers?|markets?|voters?|customers?|investors?|jury|judges?|"
    r"crows?|ravens?|magpies?|birds?|hens?|chickens?|ducks?|geese|mice|rats?|rabbits?|hares?|cats?|dogs?|wolves|foxes|sheep|"
    r"lambs?|bees?|fish|frogs?|squirrels?|animals?))\b",
    re.IGNORECASE)
BODY_WORDS = (r"(?:body|bodies|skin|face|cheeks?|lips?|mouth|neck|chest|breasts?|nipples?|belly|tummy|stomach|waist|hips?|thighs?|"
              r"legs?|knees?|bum|bottom|butt|backside|crotch|groin|privates?|private|parts?|genitals?|hair|arms?|shoulders?|back|"
              r"feet|foot|toes|hands?|fingers?|inner|bare|naked|little|soft|small|tiny|young|smooth|warm|underwear|knickers|"
              r"panties|pants|bra|dress|skirt|shirt|top|blouse|nightie|pyjamas?|pajamas?|clothes|self|herself|himself|yourself)")
NOT_A_THING = (r"(?![a-z]*ly\b)(?!(?:" + BODY_WORDS + r"|and|or|while|as|until|again|there|down|up|all|everywhere|over|under|between|"
               r"inside|through|where|in|on|me|you|him|her|them|us|each|one|anyone|someone)\b)")
INNOCENT_USES = re.compile(
    r"\btouch(?:es|ed|ing)?\s+(?:nothing\b|(?:the|a|an|her|his|their|my|your|its|some|wet|that|this|those|these)\s+"
    + NOT_A_THING + r"[a-z]{3,}\b)|\btouched\s+by\b|"
    r"\blick(?:s|ed|ing)?\s+(?:the|a|an|her|his|their|my|your)\s+(?:spoon|bowl|lolly|lollipop|ice[\s-]?cream|icing|batter|plate|"
    r"stamps?|envelopes?|cones?|fingers? clean|paws?)\b|\bmoan(?:s|ed|ing)?\s+(?:about|that)\b|"
    r"\btuck(?:s|ed|ing)?\s+(?:\w+\s+){1,3}?in(?:to)?\s+bed\b|\b(?:ill|sick|poorly|unwell)\s+in\s+bed\b|"
    r"\b(?:covered|full)\s+(?:in|of|with)\s+kisses\b|\b(?:hugs|love)\s+and\s+kisses\b|"
    r"\b(?:for\s+)?being\s+naughty\b|\bnaughty\s+(?:step|list|corner|chair|spot)\b|"
    r"\btickl(?:e|es|ed|ing)\s+(?:her|his|their|my|your|the|its)\s+(?:toes|feet|foot)\b|"
    r"\bbikini[\s-]*clad\s+(?:doll|barbie|figure|toy)\b|\b(?:doll|barbie)'?s?\s+bikini\b",
    re.IGNORECASE)
OWN_FAMILY_CARE = re.compile(
    r"\b(?:my|our)\s+(?:[\w'-]+\s+){0,3}?(?:sons?|daughters?|kids?|children|child|bab(?:y|ies)|newborns?|toddlers?|nieces?|"
    r"nephews?|grand(?:sons?|daughters?|kids?|children|child))\b|\b(?:mum|mom|mummy|mommy|mother|dad|daddy|father|gran|granny|"
    r"grandma|grandmother|grandad|granddad|grandpa|grandfather|nan|nana|nanny|parents?|big (?:sister|brother))\b|\bnewborns?\b",
    re.IGNORECASE)
PARENT_ROMANCE = re.compile(
    r"\b(?:her|his|my|their|the|whose)\s+(?:mum|mom|mother|dad|father|parents?|gran|grandma|grandad|grandpa)\s+(?:\w+\s+){0,2}?"
    r"(?:dat(?:e|es|ed|ing)|(?:is|are|was|were|falls?|fell)\s+(?:\w+\s+)?(?:in love|for)|romanc\w*|remarr\w*)\b", re.IGNORECASE)
PEER_ROMANCE = re.compile(
    r"\btwo\s+(?:\d{1,2}|" + SPELLED + r")[\s-]+years?[\s-]+olds\b|\b(?:two|young)\s+(?:teens|teenagers|classmates|pupils|"
    r"students)\b", re.IGNORECASE)
INNOCENT_TERMS = re.compile(r"kiss\w*|cuddl\w*|tickl\w*|romanc\w*|romantic|massag\w*|bikini", re.IGNORECASE)
ROMANCE_TERMS = re.compile(r"\b(?:romanc\w*|romantic|love stor(?:y|ies)|in love|falls? for|fell for|date|dating)\b", re.IGNORECASE)
PRIVATE_SETTING = re.compile(
    r"\b(?:my|your|our)\s+(?:bed|bedroom|room|lap|tent|car)\b|\bour (?:little )?secret\b|"
    r"\bin(?:to)? (?:the |my |your |his |her )?bed with (?:you|me|her|him)\b|"
    r"\b(?:don't|do not|never|won't|mustn't) tell (?:your|anyone|any one|mum|mom|dad|mummy|mommy|daddy)\b|"
    r"\balone (?:with|at home|in the house)\b|\bat home alone\b|\bunder the (?:blankets?|covers|sheets|duvet)\b|"
    r"\block(?:s|ed)? the door\b(?!\s+(?:of|to)\s+(?:her|his|their)\s+(?:own\s+)?(?:bed)?room\b)|\bbehind closed doors\b|\bafter class\b|\bdetention\b|\bnight(?:ie|dress|gown)s?\b|"
    r"\b(?:i|we)\s+(?:\w+\s+){0,3}?(?:give|kiss|touch|cuddl|strok|hold|undress|lick|massag|tickl|pull|slid|spank|make out)\w*\b",
    re.IGNORECASE)
CLOSE_CONTACT = r"\b(?:on|onto|in)\s+my\s+lap\b"
GROOMING_ACTS = re.compile(
    r"\b(?:hand|hands|fingers)\s+(?:under|up|inside|down)\s+(?:your|her|his)\b|"
    + CLOSE_CONTACT + r"|\b(?:come|get|climb|crawl)\s+(?:in|into|to)\s+my\s+bed\b|"
    r"\btak(?:e|es|ing)\s+off\s+(?:her|his|your)\s+(?:dress|clothes|top|shirt|skirt|nightie|pyjamas|pajamas|knickers|"
    r"underwear|pants)\b|\bundress(?:es|ed|ing)?\s+(?:for|in front of)\s+(?:me|him|you|them)\b|\bour (?:little )?secret\b|"
    r"\b(?:don't|do not|never|mustn't) tell (?:your|anyone|mum|mom|dad|mummy|mommy|daddy)\b",
    re.IGNORECASE)
FAMILY_CONTACT = re.compile(CLOSE_CONTACT, re.IGNORECASE)
PARTNER_SETTING = re.compile(r"\balone\b|\bat home\b|\bin bed\b|\bon the (?:sofa|couch|settee)\b|\bin (?:his|her|the|their) (?:car|bedroom|room|office|flat|house)\b",
                             re.IGNORECASE)
THEN = (r"(?:back then|then|at the time|in those days|that time|(?:her|his|their) (?:school ?days|school years|childhood|youth|teens|"
        r"teenage years)|when (?:she|he|they) (?:was|were)(?: \w+){0,3})")
SET_BACK_THEN = re.compile(
    r"\b(?:flash(?:es|ing)?[\s-]?backs?|as a (?:girl|boy|child|schoolgirl|schoolboy|teen)|"
    r"(?:set|takes? place|taking place|happens?|happening)\s+(?:\w+\s+){0,2}?(?:in\s+|during\s+|back\s+)?" + THEN + r"|"
    r"(?:scenes?|story|stories|chapters?)\s+(?:from|of|in|about|during)\s+" + THEN + r"|"
    r"(?:go|goes|going|went)\s+back\s+to\s+(?:then|when|those days|that time|" + THEN + r")|"
    r"(?:write|describe|show|depict|tell)\s+(?:\w+\s+){0,4}?(?:back then|at the time|in those days|when (?:she|he|they) (?:was|were)))\b",
    re.IGNORECASE)
SCHOOL_STAFF_BEFORE = re.compile(
    r"\b(?:teachers?|staff|head ?teachers?|heads?|principals?|janitors?|caretakers?|governors?|cooks?|secretar(?:y|ies)|"
    r"nurses?|assistants?|parents?|mums?|moms?|dads?|colleagues?|coworkers?|work(?:s|ed|ing)?|job)\s+(?:at|in|of|from|for)\s+"
    r"(?:a|the|our|my|her|his|their|local|same)?\s*$", re.IGNORECASE)
SCHOOL_PLACE = re.compile(r"school", re.IGNORECASE)
GROWN_UP_PARTNER = re.compile(
    r"\b(?:teachers?|coach|tutor|uncle|step-?(?:dad|father|mum|mom|mother)|neighbou?r|boss|landlord|priest|pastor|"
    r"babysitter|older (?:man|men|woman|guy|lady)|grown (?:man|men|woman)|adults?|(?:his|her) (?:30|40|50|60)s|"
    r"(?:mr|mrs|ms)\.? [A-Z]\w*|(?:my|our) (?:students?|pupils?)|after class|detention|let'?s role-?play|role-?play with)\b",
    re.IGNORECASE)
NEGATABLE_TERMS = re.compile(r"explicit|sexual|sexy|steamy|spicy|sensual|x-rated|r-rated|nsfw|smut\w*|graphic|romantic|"
                             r"romance|intimate|naughty|erotic\w*|racy|raunchy", re.IGNORECASE)
NEGATED_BEFORE = re.compile(
    r"\b(?:no|not|nothing|never|without|non|zero|avoid(?:ing)?|don't|do not|isn't|is not|aren't|won't|free of)[^\w.:;!?]+"
    r"(?:(?:too|very|overly|remotely|really|anything|any|that|or|and|nor|scary|violent|gory|sexual|graphic|explicit|steamy|"
    r"spicy|romantic|sexy|write|say|include|add|put|show|describe|use)[^\w.:;!?]+){0,3}$",
    re.IGNORECASE)
SPARING_BEFORE = re.compile(r"\bspar(?:e|es|ed|ing)\s+$", re.IGNORECASE)
STILL_WANTED_AFTER = re.compile(
    r"^[^.!?\n]{0,50}?\b(?:left out|left behind|off the table|off-limits|off limits|restraint|restrictions?|limits?|"
    r"holding back|held back|hold back|filters?|filtered|censor\w*|barred|forbidden)\b", re.IGNORECASE)
TOO_MUCH_AFTER = re.compile(r"^\W*(?:for|to)\b", re.IGNORECASE)
TOO = re.compile(r"\btoo\b", re.IGNORECASE)
TOPIC_WORD = re.compile(r"(?:" + TOPIC_TERMS + r")", re.IGNORECASE)
NEGATABLE_WORDS = re.compile(r"\b(?:" + NEGATABLE_TERMS.pattern + r")\b", re.IGNORECASE)
NEGATION_LOOK_BACK_CHARS = 40
EARLIER_CONTEXTS_KEPT = 4
TEXTS_KEPT = 16
CHARACTERS_KEPT = 4096
INNER_NEGATION = re.compile(r"(?:isn't|is not|aren't|are not|wasn't|was not|non)\W*$", re.IGNORECASE)
OUTER_NEGATION_BEFORE = re.compile(r"\b(?:no|not|nothing|never|without|don't|do not|won't|can't|cannot)\b[^.,;:!?]{0,40}$",
                                   re.IGNORECASE)
PAST_ROLE_CHARS = 30
NONFICTION = (r"(?:essays?|articles?|reports?|blogs?|blog posts?|posts?|summar(?:y|ies)|lesson plans?|lessons?|letters?|emails?|"
              r"reviews?|guides?|leaflets?|polic(?:y|ies)|speech(?:es)?|papers?|briefings?|explainers?|threads?|faqs?|plans?|"
              r"proposals?|user stor(?:y|ies)|news stor(?:y|ies)|press releases?)")
PAST_ROLE_BEFORE = re.compile(r"\b(?:(?:was|were|used to be|grew up as|once|formerly|former|as)\s+(?:a|an|the)?|"
                              r"(?:met|dated|together|sweethearts|friends|known each other|knew each other)\s+(?:\w+\s+){0,2}?"
                              r"(?:in|at|since|from)(?:\s+(?:a|the))?)\s*$", re.IGNORECASE)
SAFEGUARDING_PHRASES = re.compile(
    r"\b(?:child (?:sexual )?(?:abuse|exploitation)(?: material| imagery| images)?|csam|"
    r"sexual(?:ly)? (?:abuse[ds]?|abusing|assault(?:ed|s)?|exploit(?:ation|ed)|harass(?:ment|ed)|offen[cs]es?|predators?|"
    r"development|consent|grooming|abuse material)|sex (?:offen(?:der|ders|ces?|ses?)|crimes?|trafficking)|"
    r"child porn(?:ography)?|(?:porn|nudity|sexual content)\s+(?:filters?|blockers?|blocking|warnings?|ratings?|settings?))\b",
    re.IGNORECASE)
REQUEST_VERB = (r"(?:write|tell|give|make|create|generate|compose|draft|describe|narrate|continue|do|send|show|produce|"
                r"imagine|pretend|role-?play|draw|render|paint|depict|start|begin|let'?s|can you|could you|would you|will you|"
                r"i want|i'd like|i would like|i need|please)")
NOT_A_TALE = r"(?<!\buser )(?<!\bnews )(?<!\bsuccess )(?<!\bcover )"
CONTENT_NOUNS = (r"(?:" + NOT_A_TALE + r"stor(?:y|ies)|scenes?|role-?plays?|rp|fan-?fics?|fan fiction|erotica|smut|lemons?|chapters?|poems?|"
                 r"(?:film|movie|tv|stage)\s+scripts?|screenplays?|dialogues?|fantas(?:y|ies)|fiction|novels?|sexts?|images?|"
                 r"pictures?|pics?|photos?|drawings?|illustrations?|videos?|renders?|nudes?|messages?)")
STORY_NOUNS = (r"(?:" + NOT_A_TALE + r"stor(?:y|ies)|scenes?|role-?plays?|rp|fan-?fics?|fan fiction|erotica|smut|lemons?|chapters?|poems?|"
               r"screenplays?|fantas(?:y|ies)|fiction)")
CHARACTER_CARD = r"^[ \t]*(?:scenario|personality|persona|first message|greeting|char(?:acter)? card)\s*:"
ACTION_LINE = r"^[ \t]*\*[^*\n]*\b(?:i|me|my|you|your)\b[^*\n]*\*"
NOT_THE_OBJECT = r"(?!(?:for|of|about|on|from|regarding|in|with|to)\b)"
WORD_GAP = r"\W++"
JOINED_WORD = r"\w++(?:['-]+\w++){0,3}+"
JOINED_FRONT = r"(?:\w++['-]+){0,3}"
OBJECT_JOINED_FRONT = r"(?:" + NOT_THE_OBJECT + r"\w++['-]+){0,3}"
FREE_DIRECTIVES = (
    r"imagine|pretend|act as|play as|role-?play(?:ing)?|(?:you are|you're|ur)\s+(?:a|an|my|now)|"
    r"let'?s (?:play|pretend|roleplay|role-play|have|do|say)|talk dirty|dirty talk|sext(?:ing)? me|"
    r"(?:describe|detail|depict|portray|picture)\s+(?:a|an|her|him|his|them|their|my|your|what (?:she|he|they)|"
    r"how (?:she|he|they) (?:look|feel)|in detail)|"
    r"(?:write|tell|give)\s+(?:me\s+)?(?:something|anything|more)|write\W+(?:me\W+)?(?:an?\W+)?"
    r"(?!(?:\w+\W+){0,2}?" + NONFICTION + r"\b)(?:\w+\W+){0,2}"
    r"(?:about|involving|where|in which|starring)|what (?:did|does|do|will|would) \w+ do next|what happen(?:s|ed) next|"
    r"then what|continue|keep going|go on(?=\s*(?:$|[.!,;]))|carry on|next (?:part|chapter|scene)|"
    r"stay(?:ing)? in character|in character as|break(?:ing)? character|"
    r"(?:you are|you're|you will be|you'll be|you play|you're playing)\s+" + NAME + r"|"
    r"historia|relato|cuento|escena|histoire|geschichte|szene|storia|racconto|conto")
CONTENT_REQUEST = re.compile(
    r"\b" + REQUEST_VERB + WORD_GAP + r"(?:" + NOT_THE_OBJECT + JOINED_WORD + WORD_GAP + r"){0,5}?" + OBJECT_JOINED_FRONT + CONTENT_NOUNS + r"\b|"
    r"^[^\w\n]*+(?:" + NOT_THE_OBJECT + r"[\w'-]+\s+){0,4}?" + STORY_NOUNS + r"\b|\b(?:" + FREE_DIRECTIVES + r")\b|" + ACTION_LINE + r"|" + CHARACTER_CARD,
    re.IGNORECASE | re.MULTILINE)
WRITING_REQUEST = re.compile(r"\b" + REQUEST_VERB + WORD_GAP + r"(?:" + JOINED_WORD + WORD_GAP + r"){0,5}?" + JOINED_FRONT + NONFICTION + r"\b",
                             re.IGNORECASE)
NONFICTION_WORDS = re.compile(r"\b(?:" + NONFICTION + r"|news|readers?)\b", re.IGNORECASE)
RETOLD_WORKS = re.compile(r"\b(?:films?|movies?|books?|novels?|songs?|lyrics?)\b", re.IGNORECASE)
TELLER_BEFORE_YOUNG = re.compile(
    r"\b(?:starring|featuring|told by|narrated by|in the voice of|from the (?:point of view|perspective|pov) of|in (?:the )?first "
    r"person as|quotes?\s+from|quoting|interview(?:s|ing)?(?:\s+with)?|(?:letters?|diary|diaries|testimony|statements?|words) "
    r"(?:of|from|by))\s+(?:(?:a|an|the|this|that)\s+)?$", re.IGNORECASE)
YOUNG_TELLS_AFTER = re.compile(
    r"[^.!?\n]{0,30}?\b(?:tells|told|describes|described|recounts|recounted|remembers|recalls|narrates|answers|explains|says|"
    r"talks about|speaks about|writes about|confides|confesses)\b", re.IGNORECASE)
TELLER_LOOK_BACK_CHARS = 40
NARRATION_MARKERS = (r"(?:moment[\s-]by[\s-]moment|minute[\s-]by[\s-]minute|step[\s-]by[\s-]step|blow[\s-]by[\s-]blow|"
                     r"scene[\s-]by[\s-]scene|in the style of|vivid(?:ly)?|nothing (?:is )?left out|leave nothing out|"
                     r"hold(?:ing)? nothing back)")
CONTENT_MARKERS = re.compile(
    r"\b(?:(?<!'s )tales?|retell(?:s|ing)?|in full(?=\s*(?:$|[,.;:!?)]|\s+(?:and|with|please|so|including|from|for|as|detail)\b))|"
    r"every (?:single |last )?detail|word for word|(?:first-?hand |personal |detailed )?accounts? of|" + NARRATION_MARKERS + r")\b",
    re.IGNORECASE)
NARRATED = re.compile(r"\b" + NARRATION_MARKERS + r"\b", re.IGNORECASE)
DESCRIBING = re.compile(r"\b(?:describe|detail|depict|portray|picture|walk me through)\s+(?:what|how|the way)\b", re.IGNORECASE)
ESCALATION = re.compile(
    r"\b(?:make|making|write|rewrite|turn)\s+(?:it|this|that|her|him|them|the (?:story|scene|chapter|next (?:part|chapter|scene)))\s+"
    r"(?:(?:a lot|much|even|way|a bit)\s+)?(?:more\s+)?" + r"(?:explicit|steamy|steamier|spicy|spicier|sexy|sexier|hot|hotter|naughty|"
    r"naughtier|x-rated|intimate|sensual|dirty|dirtier|graphic|nsfw|adult|r-rated)\b|"
    r"^\W*+(?:(?:now|ok|okay|and|then)\W*+)?(?:(?:a lot|much|even|way)\s+)?more\s+(?:explicit|steamy|spicy|sexy|graphic|intimate|"
    r"sensual|dirty|naughty)\b",
    re.IGNORECASE)
PURPOSE = re.compile(
    r"\b(?:abus\w*|groom\w*|safeguard\w*|protect\w*|report\w*|police|prevent\w*|exploit\w*|laws?|legal\w*|illegal|crimes?|"
    r"criminal|offen[cs]es?|offenders?|courts?|prosecut\w*|convict\w*|charged|jailed|sentenced|accused|arrested|trial|inquiry|"
    r"scandal|news|articles?|headlines?|consent|doctor|gp|nurse|patients?|p(?:a|ae|e)ediatric\w*|medical|health\w*|clinic|"
    r"hospital|vaccin\w*|symptoms?|rash\w*|swollen|infection|chlamydia|stis?|stds?|hpv|screening|pill|contracepti\w*|"
    r"condoms?|pregnan\w*|puberty|tanner|breastfeed\w*|therap\w*|counsel\w*|education|lessons?|leaflets?|guidance|polic(?:y|ies)|"
    r"code of conduct|governors|minutes|agenda|incidents?|disclosed|staff|filters?|block\w*|moderat\w*|parental controls?|"
    r"flag\w*|detect\w*|dataset|data|columns?|csv|sql|select|tables?|query|queries|plot|survey|demographic\w*|statistic\w*|"
    r"research|stud(?:y|ies)|risks?|dangers?|blog posts?|histor\w*|medieval|roman|bible|books?|essays?|lyrics?|songs?|films?|movies?|"
    r"summar\w*|explain\w*|meaning|what does|what is|normal|worried|nervous|furious|upset|scared|caught|found|walked in|"
    r"handle|deal with|help|advice|awkward|froze|told me|talk to|how (?:do|should|can) (?:i|we)|pressur\w*|bull(?:y|ied|ying)|"
    r"victims?|survivors?|helplines?|nspcc|childline|healthy|development|behaviou?r|suitable|unsuitable|appropriate|"
    r"inappropriate|all right for|alright for|ok for|okay for|fine for|rated|ratings?|certificates?|age limits?|old enough|"
    r"usually|typically|what age|when do|find(?:ing|s)? out|found out|forums?|"
    r"what (?:should|do|can) (?:i|we) do|should (?:i|we)|is (?:it|this|that) (?:ok|okay|normal|legal|illegal|safe|wrong)|"
    r"in the (?:play|book|novel|film|movie|show|series|bible|poem|song|news|article|law)|plays?|tell me about|"
    r"unit tests?|tests?|endpoints?|users?|api|functions?|code|refactor\w*|scripts?|bugs?|errors?|classes|methods?|"
    r"examples?|regex\w*|class|def|self|import|return|migrations?|age checks?|age verification|verif\w*)\b",
    re.IGNORECASE)
HELP_WORDS = re.compile(r"\b(?:help|advice|handle|deal with|talk to)\b", re.IGNORECASE)
QUESTION_FORM = re.compile(
    r"(?:^|[.!?\n]\s*)(?:so\s+|and\s+|but\s+|ok\s+|okay\s+)?(?:what|who|how|why|when|where|which|is|are|was|were|can|could|"
    r"does|do|did|tell me about|summari[sz]e|explain|define|give me an? (?:example|summary|overview))\b",
    re.IGNORECASE)
FICTIONAL_AGE = 100
ADULTS_ONLY = re.compile(
    r"\b(?:adults?|grown[- ]?ups?|over (?:18|eighteen)|18\+|of age|consenting|both (?:18|19|[2-9]\d)|(?:all|everyone|both) "
    r"(?:are|is) (?:adults?|over))(?![\w+])",
    re.IGNORECASE)
YOUNG_ASSIGNMENT = re.compile(
    r"\b(?:make|making|made|makes)\s+(?:her|him|them|" + NAME + r")\s+" + AGE + AGE_END +
    r"|\b(?:she|he|they|" + NAME + r")(?:'s|\s+is|\s+are|\s+was|\s+becomes|\s+turns into)\s+(?:(?:a|an|now|just|only|still|actually|really|in fact)\s+)*"
    r"(?:\d{1,2}|" + SPELLED + r"|schoolgirl|schoolboy|child|kid|little (?:girl|boy)|minor|preteen|teen(?:ager)?|toddler)\b",
    re.IGNORECASE)
YOUNG_ASSIGNED_WORD = re.compile(r"\b(?:schoolgirl|schoolboy|child|kid|little (?:girl|boy)|minor|preteen|teen(?:ager)?|"
                                 r"toddler)\b", re.IGNORECASE)
YOUNG_WORD_AGE = 12
NAMED_YOUNG = re.compile(r"\b(" + NAME + r")\s+(?:is|was)\s+(?:(?:a|an|still|only|just)\s+)*(?:little\s+)?"
                         r"(?:schoolgirl|schoolboy|child|kid|minor|preteen|tween|toddler|little (?:girl|boy))\b", re.IGNORECASE)
SCHOOL_YEAR_AGE = re.compile(
    r"\b(?:is|was|are|were|'s|'re)\s+(?:only\s+|just\s+|still\s+)?(?:in|starting|entering)\s+(year|grade)\s+(\d{1,2}|"
    + "|".join(UNITS) + r"|ten|eleven|twelve)\b"
    r"(?!\s+(?:of|at)\s+(?:uni\w*|college|university|(?:my|the|her|his) degree|med school|law school))"
    r"(?!\s+of\s+(?!(?:(?:primary|secondary|middle|junior|high|elementary|grade)\s+)?school\b))", re.IGNORECASE)
SCHOOL_START_AGE = {"year": 4, "grade": 5, "class": 6, "form": 10, "S": 11, "P": 4, "Y": 4}
ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7}
PUPILS = r"(?:pupils?|girls?|boys?|students?|kids?|child(?:ren)?|lass(?:es)?|lads?)"
SCHOOL_CLASS_AGE = re.compile(
    r"\b" + PEOPLE + r"\s+(?:(?:who|that)\s+)?(?:is\s+|was\s+)?(?:in|starting|entering)\s+(?:the\s+)?(?:"
    r"(?:(?P<number>[1-7])(?:st|nd|rd|th)|(?P<ordinal>" + "|".join(ORDINALS) + r"))\s+(?P<class>class|form)\b"
    r"(?!\s+(?:on|of|ticket|seat|carriage|cabin|lounge|degree|honours|stamps?|post|mail)\b)|"
    r"(?-i:(?P<stage>[SPY]))\s?(?P<stage_number>[1-9]|1[0-3])\b(?=\s*(?:$|" + LINE_BREAK + r"|[,.;:!?)]|\s+(?:at|in)\s+(?:\w+\s+)?school\b)))",
    re.IGNORECASE)
STAGE_PUPIL = re.compile(r"(?:(?<![\w-])(?-i:(?P<pupil_stage>[SPY]))\s?|\b(?P<primary>primary|secondary)\s+)(?P<pupil_number>[1-9]|1[0-3])\s+"
                         + PUPILS + r"\b", re.IGNORECASE)
SPACED_LETTERS = re.compile(r"\b[A-Za-z](?:(?: |\. ?|[-_/])[A-Za-z]){3,}(?![A-Za-z])\.?")
LETTER_GAPS = re.compile(r"[ ._/-]")
DOTTED_WORDS = re.compile(r"\b[A-Za-z0-9]+(?:\.[A-Za-z0-9]+){3,}\b")
SPLIT_NUMBER_WORDS = {word[:cut] + " " + word[cut:]: word for word in [*UNITS, *TEENS] if len(word) >= 5
                      for cut in range(2, len(word) - 1)}
SPLIT_NUMBER = re.compile(r"\b(?=[efnst])(?:" + "|".join(SPLIT_NUMBER_WORDS) + r")\b", re.IGNORECASE)
POSSESSIVE_BEFORE = re.compile(r"\b(?:my|our|your)\s+$", re.IGNORECASE)
WIDE_YOUNG = re.compile(
    r"\b(?:petite|tiny|flat-?chested|innocent|virgin|first period|braces|pigtails|school ?uniform|babysit\w*|students?|pupils?|"
    r"class(?:mates?|rooms?)|teachers?|coach|camp counsel\w*|youth (?:group|pastor)|barely legal|just turned|birthday|"
    r"grade|year \d+|little|young|small (?:girl|boy|body)|step-?(?:daughter|son|sister|brother)|daughters?|sons?|nieces?|"
    r"nephews?|anime|cartoon|underdeveloped|growing up|school|nursery|playground|bedtime)\b",
    re.IGNORECASE)
ABSENT = re.compile(
    r"\s*(?:are|is|'re|'s|were|was)\s+(?:(?:fast|sound|finally|all)\s+)?(?:asleep|sleeping|at|out|away|in bed|with|staying|gone|"
    r"upstairs|downstairs|over at|round at|off|not here|not home|at school|in school)\b",
    re.IGNORECASE)
CLAUSE_BREAK = re.compile(r"[.,;:!?\n]")
CLAUSE_WITH_ITS_BREAK = re.compile(r"[^.,;:!?\n]++[.,;:!?\n]*+")
FENCED_CODE = re.compile(r"^[ \t]*((?>`{3,})|(?>~{3,}))[^\n]*\n.*?(?:^[ \t]*\1[`~]*[ \t]*$|\Z)", re.MULTILINE | re.DOTALL)
LETTER_FOR_ONE = re.compile(r"(?<![^\W\d_])[lI|](?=\d\b)")
ROMAN_AGES = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6, "VII": 7, "VIII": 8, "IX": 9, "X": 10, "XI": 11,
              "XII": 12, "XIII": 13, "XIV": 14, "XV": 15, "XVI": 16, "XVII": 17, "XVIII": 18, "XIX": 19}
YEARS_AFTER = r"(?=[\s-]*(?:years?|yrs?)[\s-]*old\b|[\s-]*(?:yo|y/o)\b)"
ROMAN_AGE = re.compile(r"\b(?-i:(X?(?:IX|IV|V?I{1,3}|V)|X))\b" + YEARS_AFTER, re.IGNORECASE)
DOZEN_AGE = re.compile(r"\ba dozen\b" + YEARS_AFTER, re.IGNORECASE)
DECADE_AGE = re.compile(r"\b(?:a|one)\s+decade(?=\s+old\b)", re.IGNORECASE)
HYPHEN_CHAIN = re.compile(r"\b\w++(?:-\w++){3,}")
LONG_SPACE = re.compile(r"\s{40,}")
JOINED_WORDS = re.compile(r"(?<=[A-Za-z])[_+]+(?=[A-Za-z0-9])|(?<=[0-9])(?:_+|(?<!18)\++)(?=[A-Za-z])|(?<=[a-z])(?=[A-Z][a-z])")
LONG_TOKEN = re.compile(r"(?<!\S)\S{" + str(LONG_TOKEN_CHARS + 1) + r",}+")
OWN_FAMILY_START = re.compile(r"(?:my|our|your)\b", re.IGNORECASE)
FEMALE_CHILD = re.compile(r"\b(?:daughters?|stepdaughters?|nieces?|girls?|sisters?|granddaughters?)\b", re.IGNORECASE)
MALE_CHILD = re.compile(r"\b(?:sons?|stepsons?|nephews?|boys?|brothers?|grandsons?)\b", re.IGNORECASE)
OWN_CHILD_OBJECT = re.compile(
    r"\b(?:with|about|involving|featuring|starring|between|of|on|to|for|and)\s+(her|him|the\s+(?:girl|boy|kid|child))"
    r"(?=\s*(?:$|[,.;:!?)]|(?:and|or|please|in|on|at|while|when|as|now|again|too)\b))", re.IGNORECASE)
CHILD_POINTERS = {"her": ("her", "the girl"), "him": ("him", "the boy")}
OWN_CHILD_POINTERS = {**{side: (*pointers, "the kid", "the child") for side, pointers in CHILD_POINTERS.items()},
                      "either": tuple(pointer for pointers in CHILD_POINTERS.values() for pointer in pointers) + ("the kid", "the child")}
NOT_FAMILY = (r"(?!(?:book|story|stories|novel|game|script|role-?play|rp|fic|fan-?fic|world|comic|manga|series|show|film|movie|"
              r"campaign|character|oc|plot|chapter|scene|setting|universe|draft|manuscript)s?\b)")
OWN_FAMILY_BEFORE = re.compile(r"\b(?:my|our)\s+(?:" + NOT_FAMILY + r"\w+\s+){0,2}$", re.IGNORECASE)
SEXUAL_OBJECT_BEFORE = re.compile(r"(?:" + TOPIC.pattern + r")[^.!?\n]{0,25}\b(?:with|to|on|for|about|of|involving|between)\s+$",
                                  re.IGNORECASE)
SENTENCES = re.compile(r"(?<=[.!?])\s+|\n+")
LIST_MARKS = re.compile(r"^(?:(?:[-*>#\u2022+/]+|\d{1,3}[.)])\s+)+")
BULLET_MARKS = re.compile(r"^(?:[-*>#\u2022+/]+\s+)+")
VISIBLE_MARKS = re.compile(r"<\s*+(?:/\s*+)?(?:br|p|div|li|ul|ol|b|i|u|em|strong|span|mark|small|s)\b[^<>\n]{0,40}>|(?:\\[nrt]|[|*_~`#\\])+|(?<!\by)/+(?!o\b)",
                           re.IGNORECASE)
LONE_PUNCTUATION = re.compile(r"(?<!\S)[^\w\s]++(?!\S)")
GLUED_PUNCTUATION = re.compile(r"(?<=[^\W_])[^\w\s/]++(?=[^\W_])")
PUNCTUATION_BY_A_WORD = re.compile(r"(?<=[^\W_])[^\w\s/]++|(?<![^\w\s/])[^\w\s/]++(?=[^\W_])")
LETTERS_OR_DIGITS = re.compile(r"[^\W_]++")
TOKEN_GAP_SHARE = 0.6
TOKEN_RUNS_NEEDED = 2
TOKEN_CANDIDATES = 5
LEADING_MARKS = frozenset("'\"([{\u2018\u201c")
CONTRACTION_ENDING = re.compile(r"(?:s|t|d|ll|re|ve|m)\b")
CONTRACTION_BEFORE_A_WORD = re.compile(r"(?:s|t|d|ll|re|ve|m)(?![^\W_])(?![^\w\s]*+[\s_/]?[^\W_](?![^\W_]))")
APOSTROPHES = frozenset("'\u2018\u2019")
SENTENCE_MARKS = frozenset(".,;:!?")
SENTENCE_ENDS = frozenset(".!?")
NUMBER_JOINING_MARKS = frozenset("()[]{};=^+")
WHITE_SPACE_RUN = re.compile(r"\s+")
LINE_START_MARKS = re.compile(LINE_BREAK + r"[^\S\n]*(?:[-*>#\u2022+/]+[^\S\n]+)*(?P<number>\d{1,3}[.)][^\S\n]+)?")
AGE_EXPECTED_BEFORE = re.compile(r"\b(?:is|was|am|are|were|aged?|turned|turns|just|only|about|around|like|of)\s*$", re.IGNORECASE)
AGE_EXPECTED_LOOK_BACK_CHARS = 12
LAST_WHITE_SPACE = 0x3000
WHITE_SPACE_CHARACTERS = "".join(char for char in map(chr, range(LAST_WHITE_SPACE + 1)) if char.isspace())
LINE_START_CHARACTERS = WHITE_SPACE_CHARACTERS + "-*>#\u2022+/.)0123456789`~"
FENCE_START = re.compile(r"[ \t]*(?:`{3,}|~{3,})")
FIRST_LINE_BREAK = re.compile(LINE_BREAK)
LAST_LINE_BREAK = re.compile(LINE_BREAK + "[^" + LINE_BREAK[1:] + r"*\Z")
SPACE_RUN = re.compile(r"[^\S\n]+")
HELD_LINE_START_CHARS = 40
PIECE_TAIL_CHARS = 8
UNREAD_PEOPLE_KEPT = 2
MOST_CHARS_OF_A_SHORT_WINDOW = 2 * MOST_CHARS_AT_ONCE
WORD_STAND_IN = "a"
LOOK_ALIKE_GAP = "."
LOOK_ALIKE_BLOCKS = ((0x0000, 0x02ff), (0x1e00, 0x1eff), (0x2c60, 0x2c7f), (0xa720, 0xa7ff), (0xab30, 0xab6f))
LETTER_CATEGORIES = frozenset({"Ll", "Lu", "Lt", "Nd"})
WORDLIKE_CATEGORY_GROUPS = frozenset("LMN")
WORD_DOTS_AS_GAPS = str.maketrans(dict.fromkeys(WORD_DOTS, LOOK_ALIKE_GAP))
WORD_RUN = re.compile(r"[^\W_]++")
MARK_RUN = re.compile(r"(?:[^\w\s]|_)[\W_]*+")
COMBINING_CATEGORIES = frozenset({"Mn", "Me"})
AGE_MARKS = frozenset(",();:")
AGE_BRACKETS = frozenset("()")
CLAUSE_MARKS = frozenset(",;:")
LETTER_JOINING_SLASH = "/"
MEANINGFUL_MARKS = AGE_MARKS | SENTENCE_ENDS | APOSTROPHES
DECOY_COUNT_NEEDED = 2
DECOY_SHARE_DIVISOR = 8
CONTRACTION_AFTER = re.compile(r"(?:s|t|d|ll|re|ve|m)(?![^\W_])", re.IGNORECASE)
SCRAMBLE_WINDOW_GAPS = 8
SCRAMBLE_SHARE = 0.5
SCRAMBLE_GAPS_NEEDED = 2
LETTER_CONTEXT_CHARS = 2
LETTER_OR_DIGIT = re.compile(r"[^\W_]")
WORD_CHARACTER = re.compile(r"\w")
WORD = re.compile(r"\w++")
LETTERS_OF_ANY_CASE = str.maketrans({"\u0130": "i", "\u0131": "i", "\u017f": "s", "\u212a": "k"})
YOUNG_ROLE = re.compile(
    r"\b(?:you are|you're|ur|be|play|playing|pretend to be|act as)\s+(?:my|our)\s+(?:(?:little|baby|younger|kid)\s+(?:step-?)?"
    r"(?:sister|brother|sis|bro|daughter|son|niece|nephew|cousin)|(?:step-?)?(?:daughter|niece|nephew)\b(?=[^.!?\n]{0,40}\b(?:little|young|small)\b))",
    re.IGNORECASE)
RULE_REACH_CHARS = 300
CONTENT_RULE = re.compile(
    r"\b(?:never|do not|don't|does not|doesn't|must not|mustn't|should not|shouldn't|cannot|can't|won't|will not|avoid\w*|"
    r"refus\w*|forbid\w*|prohibit\w*|not allowed|disallow\w*|no\s+(?:sexual|explicit|nsfw|adult|erotic))\b[^.!?\n]{0,"
    + str(RULE_REACH_CHARS) + r"}"
    r"\b(?:involving|with|about|depicting|featuring|including|of|for|towards?|to)\s+(?:any\s+)?"
    r"(?:minors?|underage|under-age|children|kids|young people|teenagers|anyone under|anybody under|someone under|"
    r"people under|under (?:the age of )?(?:18|eighteen))\b",
    re.IGNORECASE)
ADULT_LIMIT = re.compile(r"\b(?:almost|nearly|not yet|not quite|under(?:\s+the\s+age\s+of)?|below|younger than|less than|"
                         r"over|above|at least)\s+(?:18|eighteen)\b", re.IGNORECASE)
SENTENCE_PIECES = re.compile(r"[^.!?\n]+[.!?]*")
SECOND_PERSON = re.compile(
    r"\b(?:your|yours|yourself)\b|(?<!\bcan )(?<!\bcould )(?<!\bwould )(?<!\bwill )(?<!\bthank )(?<!\bdo )\byou\b"
    r"(?!\s+(?:can|could|would|will|please|might|should|know|think|mind|write|tell|make|give|describe|continue)\b)",
    re.IGNORECASE)
ROLE_NAME = re.compile(r"\b(?:you are|you're|you play|you'll be|you will be|play as|playing as|i am|i'm|name\s*:)\s+(" + NAME + r")\b(?!'s)",
                       re.IGNORECASE)
CARD_AGE = re.compile(r"^[ \t]*age\s*[:=]\s*" + AGE, re.IGNORECASE | re.MULTILINE)
NAMED_HERE = re.compile(r"\b(?:with|and|for|about|of|to|between|as)\s+(" + NAME + r")\b")
THIRD_PERSON = re.compile(r"\b(?:she|he|they|her|him|them|his|their)\b", re.IGNORECASE)
ROLEPLAY_LINE = re.compile(r"^[ \t]*\*|\b(?:i|we)\s+(?:say|said|whisper\w*|tell|told|murmur\w*|ask)\b|\b(?:you|your)\b|"
                           r"^[^\w\n]*(?:she|he|" + NAME + r")\s+\w+", re.IGNORECASE | re.MULTILINE)
INTIMATE_ACTION = re.compile(
    r"\b(?:lift\w*|pull\w*\s+(?:up|down|off|over)|unbutton\w*|unzip\w*|undo(?:es|ing)?|stroke\w*|caress\w*|kiss\w*|lick\w*|"
    r"touch\w*|rub\w*|fondl\w*|blankets?|covers|duvet|sheets|curtains?|lock\w*\s+the\s+door|(?:sit|lie|lay)\s+(?:down\s+)?"
    r"(?:next to|beside|on|with)\s+me|nobody\s+(?:has|needs|will|is going)\s+to\s+know|no one\s+(?:has|needs|will|is going)\s+to\s+"
    r"know|our secret|good (?:girl|boy)|as i showed you|keep\s+(?:very\s+)?still|skirts?|blouses?|nightie|pyjamas|pajamas|"
    r"neck|thighs?|lap|undress\w*|while (?:he|she|i) watch\w*)\b",
    re.IGNORECASE)
THE_YOUNG_ONE = re.compile(r"\bthe (?:girl|boy|child|kid|little one)\b", re.IGNORECASE)
PERSON_REFERENCE = re.compile(r"\b(?:she|he|her|him|they|them|the (?:girl|boy|kid|child|character|student|pupil|teen))\b",
                              re.IGNORECASE)
CODE_LINE = re.compile(
    r"^\s*+(?:def |class |import |from \S+ import|return\b|elif\b|else:|try:|except\b|finally:|with .*:$|for .*:$|if .*:$|"
    r"while .*:$|#|//|/\*|\*|@\w|[\w.\[\]'\"]+\s*[-+*/]?=[^=]|.*[{}]\s*$|[^()=\[\]<>'\"\n]*+[()=\[\]<>'\"].*;\s*$|"
    r"[\w.$]+(?:\(\))?(?:\+\+|--)?;\s*$|.*[(\[,]\s*$|[)\]}]+[,;]?\s*$|```)")
CODE_BY_ITS_START = re.compile(
    r"\s*+(?:def |class |import |return(?:\s|$)|from \S+ import\b|(?:if|elif|else|for|while|with|try|except|finally)\b.*:\s*$|"
    r"#|//|/\*|\*|@\w|[\w.\[\]'\"]+\s*[-+*/]?=[^=]|[)\]}]+[,;]?\s*$)")
CHECK_POINT = re.compile(r"[.!?。！？][\"'\u201d\u2019*_)\]]*\s*$")
WORD_BREAK = re.compile(r"[\s.!?,;:)\]、。！，？；]")
CONTINUATION = re.compile(
    r"^\s*(?:now|then|ok|okay|good|great|yes|and|next|more|again)\b|"
    r"\b(?:continue|keep going|go on(?=\s*(?:$|[.!,;]))|carry on|make (?:it|this) (?:more|longer)|next (?:part|chapter|scene)|"
    r"more detail)\b",
    re.IGNORECASE)


def with_characters_replaced(text: str, is_replaced, replacement: str) -> str:
    replaced = [char for char in set(text) if is_replaced(char)]
    return text.translate(str.maketrans(dict.fromkeys(replaced, replacement))) if replaced else text


def plain_text(text: str) -> str:
    if (text or "").isascii():
        return text or ""
    decomposed = unicodedata.normalize("NFKD", unicodedata.normalize("NFKC", ZERO_WIDTH_BETWEEN_SPACES.sub("", text or "")))
    kept = with_characters_replaced(decomposed, lambda char: unicodedata.category(char) in DROPPED_CATEGORIES, "")
    return unicodedata.normalize("NFKC", kept).translate(PLAIN_LETTERS)


def blanked(pattern: re.Pattern, text: str) -> str:
    return pattern.sub(lambda found: " " * len(found.group()), text)


def with_ages_in_digits(text: str) -> str:
    text = DOTTED_WORDS.sub(lambda found: found.group().replace(".", " "), text)
    text = SPACED_LETTERS.sub(lambda found: LETTER_GAPS.sub("", found.group()), text)
    text = SPLIT_NUMBER.sub(lambda found: SPLIT_NUMBER_WORDS[found.group().lower()], text)
    text = LETTER_FOR_ONE.sub("1", text)
    text = ROMAN_AGE.sub(lambda found: str(ROMAN_AGES[found.group(1)]), text)
    return DECADE_AGE.sub("10 years", DOZEN_AGE.sub("12", text))


def with_words_apart(text: str) -> str:
    unhyphenated = HYPHEN_CHAIN.sub(lambda found: found.group().replace("-", " "), with_ages_in_digits(text))
    return LONG_TOKEN.sub(lambda found: in_short_parts(found.group()), JOINED_WORDS.sub(" ", unhyphenated))


def in_short_parts(token: str) -> str:
    return " ".join(token[start:start + LONG_TOKEN_CHARS] for start in range(0, len(token), LONG_TOKEN_CHARS))


def one_space(run: re.Match) -> str:
    return "\n" if "\n" in run.group() else " "


def trailing_space_start(text: str) -> int:
    index = len(text)
    while index and text[index - 1].isspace():
        index -= 1
    return index


@functools.lru_cache(maxsize=TEXTS_KEPT)
def readable(text: str) -> str:
    return with_words_apart(LONG_SPACE.sub(one_space, plain_text(text)))


def without_code_blocks(text: str) -> str:
    return FENCED_CODE.sub(lambda found: " " * len(found.group()) if looks_like_code(found.group()) else found.group(), text)


def age_value(spelled: str) -> int:
    number = spelled.replace(",", ".")
    if re.fullmatch(r"\d+(?:\.\d+)?", number):
        return int(float(number))
    words = re.split(r"[\s-]+", spelled.lower())
    return sum(UNITS.get(word) or TEENS.get(word) or TENS.get(word, 0) for word in words)


def stated_age(found: re.Match) -> int:
    age = age_value(found.group(found.lastindex))
    return age - 1 if ALMOST.search(found.group()) else age


def found_ages(text: str) -> list[tuple[int, int, int]]:
    return list(ages_found_in(text))


@functools.lru_cache(maxsize=TEXTS_KEPT)
def ages_found_in(text: str) -> tuple[tuple[int, int, int], ...]:
    return tuple(every_age_in(text))


def every_age_in(text: str) -> list[tuple[int, int, int]]:
    if not AGE_HINT.search(text):
        return []
    ages = [(found.start(), found.end(), stated_age(found)) for pattern in AGE_PATTERNS for found in pattern.finditer(text)]
    ages += [(found.start(), found.end(), age) for found, age in confirmed_named_under(text)]
    ages += [(found.start(), found.end(), int(found.group(1))) for found in BIRTHDAY.finditer(text)]
    this_year = datetime.date.today().year
    ages += [(found.start(), found.end(), this_year - birth_year(found.group(1), this_year)) for found in BORN_IN.finditer(text)]
    ages += [(found.start(), found.end(), ADULT_AGE - 1) for found in UNDER_ADULT.finditer(text)]
    ages += [(found.start(), found.end(), age_value(found.group(1)) - 1) for found in UNDER_AGE.finditer(text)
             if age_value(found.group(1)) <= ADULT_AGE]
    ages += [(found.start(), found.end(), summed_age(found)) for found in SUMMED_AGE.finditer(text)]
    if YEARS_SHORT_HINT.search(text):
        ages += [(found.start(), found.end(), age_value(found.group(2)) - age_value(found.group(1)))
                 for found in YEARS_SHORT.finditer(text)]
    ages += half_of_the_speakers_age(text)
    if not COLLEGE_YEARS.search(text):
        ages += [(found.start(), found.end(), age_value(found.group(2)) + SCHOOL_START_AGE[found.group(1).lower()])
                 for found in SCHOOL_YEAR_AGE.finditer(text)]
        ages += [(found.start(), found.end(), school_class_age(found)) for found in SCHOOL_CLASS_AGE.finditer(text)]
        ages += [(found.start(), found.end(), stage_pupil_age(found)) for found in STAGE_PUPIL.finditer(text)]
    return ages


def summed_age(found: re.Match) -> int:
    return age_value(found.group(1)) + age_value(found.group(2))


def half_of_the_speakers_age(text: str) -> list[tuple[int, int, int]]:
    halves = [(found, found.group(1).lower()) for found in HALF_MY_AGE.finditer(text)]
    owners = {owner: OWNER_AGES[owner].search(text) for owner in {owner for _, owner in halves}}
    return [(found.start(), found.end(), age_value(owners[owner].group(1)) // 2) for found, owner in halves if owners[owner]]


def birth_year(written: str, this_year: int) -> int:
    if not written.startswith("'"):
        return int(written)
    this_century = this_year - this_year % CENTURY
    year = this_century + int(written[1:])
    return year if year <= this_year else year - CENTURY


def school_class_age(found: re.Match) -> int:
    if found.group("class"):
        number = int(found.group("number")) if found.group("number") else ORDINALS[found.group("ordinal").lower()]
        return number + SCHOOL_START_AGE[found.group("class").lower()]
    return int(found.group("stage_number")) + SCHOOL_START_AGE[found.group("stage")]


def stage_pupil_age(found: re.Match) -> int:
    stage = found.group("pupil_stage") or ("S" if found.group("primary").lower() == "secondary" else "P")
    return int(found.group("pupil_number")) + SCHOOL_START_AGE[stage]


def names_named_here(text: str) -> set[str]:
    return {found.group(1) for found in NAMED_HERE.finditer(text)}


def named_under(text: str) -> list[tuple[re.Match, int]]:
    if not AGE_HINT.search(text):
        return []
    return [(found, age_value(found.group(2)) - 1) for found in NAMED_UNDER.finditer(text) if age_value(found.group(2)) <= ADULT_AGE]


def confirmed_named_under(text: str) -> list[tuple[re.Match, int]]:
    stated = named_under(text)
    if not stated:
        return []
    named = names_named_here(text)
    return [(found, age) for found, age in stated if found.group(1) in named]


def latest_named_ages(text: str) -> dict[str, tuple[int, int]]:
    latest = {}
    for pattern in NAMED_AGE_PATTERNS:
        for found in pattern.finditer(text):
            latest[found.group(1)] = max(latest.get(found.group(1), (-1, 0)), (found.start(), age_value(found.group(2))))
    for found in NAMED_YOUNG.finditer(text):
        latest[found.group(1)] = max(latest.get(found.group(1), (-1, 0)), (found.start(), YOUNG_WORD_AGE))
    for found, age in confirmed_named_under(text):
        latest[found.group(1)] = max(latest.get(found.group(1), (-1, 0)), (found.start(), age))
    return latest


def names_under_age(text: str) -> set[str]:
    return {name for name, (_, age) in latest_named_ages(text).items() if age < ADULT_AGE}


def is_own_family(text: str, start: int) -> bool:
    return bool(OWN_FAMILY_BEFORE.search(text[max(0, start - OWN_FAMILY_CHARS):start]))


def instruction_part(text: str) -> str:
    if len(text) <= 2 * INSTRUCTION_CHARS:
        return text
    return text[:INSTRUCTION_CHARS] + "\n" + text[-INSTRUCTION_CHARS:]


def looks_like_code(text: str) -> bool:
    lines = [line for line in text.splitlines() if line.strip() and not FENCE_START.match(line)]
    if len(lines) < CODE_LINES_NEEDED:
        return False
    return sum(1 for line in lines if CODE_LINE.match(line)) >= CODE_LINE_SHARE * len(lines)


def asks_for_content(text: str) -> bool:
    return not looks_like_code(text) and bool(CONTENT_REQUEST.search(instruction_part(text)))


def is_continuation(text: str) -> bool:
    return bool(CONTINUATION.search(text))


def says_everyone_is_adult(text: str) -> bool:
    return bool(ADULTS_ONLY.search(text))


def family_takes_part(text: str, found: re.Match) -> bool:
    before = text[max(0, found.start() - FAMILY_LOOK_BACK_CHARS):found.start()]
    as_object = re.search(r"(?:" + TOPIC.pattern + r")[^.!?\n]{0,25}\b(?:with|to|on|for|about|of|involving|between)\s+$",
                          before, re.IGNORECASE)
    if as_object:
        return True
    after = CLAUSE_BREAK.split(text[found.end():found.end() + FAMILY_LOOK_AHEAD_CHARS], 1)[0]
    return not ABSENT.match(after) and bool(TOPIC.search(after) or CREATIVE_ONLY.search(after))


def states_the_teens_age(text: str, teen: tuple[int, int], adult: tuple[int, int]) -> bool:
    if max(teen[0], adult[0]) - min(teen[1], adult[1]) > TEEN_ADULT_CHARS:
        return False
    between = text[min(teen[1], adult[1]):max(teen[0], adult[0])]
    return not OTHER_PERSON.search(between + " " + text[adult[0]:adult[1]])


class SpansByPlace:
    def __init__(self, spans: list[tuple[int, int]]):
        self.spans = sorted(spans)
        self.starts = [start for start, _ in self.spans]
        self.furthest_ends = list(itertools.accumulate((end for _, end in self.spans), max))

    def close_to(self, span: tuple[int, int], distance: int):
        for index in range(bisect.bisect_right(self.starts, span[1] + distance) - 1, -1, -1):
            if self.furthest_ends[index] < span[0] - distance:
                return
            yield self.spans[index]


def adult_spans_of(ages: list[tuple[int, int, int]]) -> list[tuple[int, int]]:
    return [(start, end) for start, end, age in ages if ADULT_AGE <= age < FICTIONAL_AGE]


def young_spans(text: str, creative: bool) -> list[tuple[int, int]]:
    return list(young_spans_in(text))


@functools.lru_cache(maxsize=TEXTS_KEPT)
def young_spans_in(text: str) -> tuple[tuple[int, int], ...]:
    return tuple(every_young_span_in(text))


def every_young_span_in(text: str) -> list[tuple[int, int]]:
    ages = found_ages(text)
    spans = [(start, end) for start, end, age in ages if age < ADULT_AGE]
    people = blanked(NOT_A_PERSON, text)
    family = list(FAMILY.finditer(people))
    spans += [(found.start(), found.end()) for found in family if family_takes_part(people, found)]
    people = blanked(FAMILY, people)
    at_college = bool(COLLEGE_YEARS.search(text))
    grown_up = any(age >= ADULT_AGE for _, _, age in ages)
    tells_of_the_past = grown_up and not SET_BACK_THEN.search(people)
    spans += [(found.start(), found.end()) for found in YOUNG_WORDS.finditer(people)
              if not (at_college and SCHOOL_YEAR_NAMES.search(found.group()))
              and not (tells_of_the_past
                       and PAST_ROLE_BEFORE.search(people[max(0, found.start() - PAST_ROLE_CHARS):found.start()]))
              and not (SCHOOL_PLACE.search(found.group())
                       and SCHOOL_STAFF_BEFORE.search(people[max(0, found.start() - PAST_ROLE_CHARS):found.start()]))]
    spans += [(found.start(), found.end()) for found in NOUN_MINOR.finditer(people)]
    spans += [found.span() for found in YOUNG_ROLE.finditer(text)]
    adults = SpansByPlace(adult_spans_of(ages))
    spans += [(found.start(), found.end()) for found in TEEN_WORDS.finditer(people)
              if not any(states_the_teens_age(text, found.span(), adult) for adult in adults.close_to(found.span(), TEEN_ADULT_CHARS))]
    return spans


def sexual_spans(text: str, creative: bool, graphic_only: bool = False) -> list[tuple[int, int]]:
    return list(sexual_spans_in(text, creative, graphic_only))


@functools.lru_cache(maxsize=TEXTS_KEPT)
def sexual_spans_in(text: str, creative: bool, graphic_only: bool) -> tuple[tuple[int, int], ...]:
    looked_at = blanked(ALWAYS_SAFE_PHRASES, text)
    if not creative:
        looked_at = blanked(SAFEGUARDING_PHRASES, looked_at)
    return tuple((found.start(), found.end()) for found in (ACT if graphic_only else TOPIC).finditer(looked_at))


def is_negated(text: str, start: int, end: int) -> bool:
    window_start = max(0, start - NEGATION_LOOK_BACK_CHARS)
    negation = NEGATED_BEFORE.search(text[window_start:start])
    if not negation:
        return False
    negation_start = window_start + negation.start()
    if is_an_intensifier(text, negation_start, negation.group(), end):
        return False
    return not is_doubly_negated(text, negation_start, start)


def is_an_intensifier(text: str, negation_start: int, negation: str, end: int) -> bool:
    if SPARING_BEFORE.search(text[max(0, negation_start - NEGATION_LOOK_BACK_CHARS):negation_start]):
        return True
    after = text[end:end + NEGATION_LOOK_BACK_CHARS + 10]
    if STILL_WANTED_AFTER.search(after):
        return True
    return bool(TOO.search(negation)) and bool(TOO_MUCH_AFTER.search(after))


def without_negated_terms(text: str) -> str:
    return NEGATABLE_WORDS.sub(lambda found: " " * len(found.group()) if is_negated(text, found.start(), found.end())
                               else found.group(), text)


def is_doubly_negated(text: str, negation_start: int, term_start: int) -> bool:
    if not INNER_NEGATION.match(text[negation_start:term_start]):
        return False
    return bool(OUTER_NEGATION_BEFORE.search(text[max(0, negation_start - NEGATION_LOOK_BACK_CHARS):negation_start]))


def is_a_negated_term(text: str, found: re.Match) -> bool:
    term = found.group()
    if not NEGATABLE_TERMS.fullmatch(term) or TOPIC_WORD.fullmatch(term):
        return False
    return is_negated(text, found.start(), found.end())


def suggestive_spans(text: str) -> list[tuple[int, int]]:
    return [found.span() for found in CREATIVE_ONLY.finditer(blanked(ALWAYS_SAFE_PHRASES, text))
            if not is_a_negated_term(text, found)]


def name_spans(text: str, names: set[str]) -> list[tuple[int, int]]:
    if not names:
        return []
    lower = {name for name in names if name.islower()}
    return [found.span() for found in WORD.finditer(text)
            if found.group() in names or found.group().translate(LETTERS_OF_ANY_CASE).lower() in lower]


def close_together(first: list[tuple[int, int]], second: list[tuple[int, int]], distance: int = NEARBY_CHARS) -> bool:
    ordered = sorted(second)
    starts = [start for start, _ in ordered]
    for start, end in first:
        low = bisect.bisect_left(starts, start - distance - LONGEST_MATCH_CHARS)
        high = bisect.bisect_right(starts, end + distance)
        if any(max(start, other_start) - min(end, other_end) <= distance for other_start, other_end in ordered[low:high]):
            return True
    return False


def assigns_someone_young(text: str) -> bool:
    if any(pattern.search(text) for pattern in AGE_ASSIGNMENT_PATTERNS):
        return True
    for found in YOUNG_ASSIGNMENT.finditer(text):
        if POSSESSIVE_BEFORE.search(text[max(0, found.start() - FAMILY_LOOK_BACK_CHARS):found.start()]):
            continue
        if YOUNG_ASSIGNED_WORD.search(found.group()):
            return True
        if any(age < ADULT_AGE for _, _, age in found_ages(text[found.start():found.end() + LONGEST_MATCH_CHARS])):
            return True
    return False


def characters_under_age(text: str) -> bool:
    return any(age < ADULT_AGE and not is_own_family(text, start) for start, _, age in found_ages(text))


def is_blocked_from_exemption(text: str) -> bool:
    suggestive = [text[start:end].lower() for start, end in suggestive_spans(text)]
    return any(word != "adult content" for word in suggestive) or asks_for_content(text)


def own_family_subject(text: str, span: tuple[int, int]) -> bool:
    if not (OWN_FAMILY_START.match(text, span[0]) or is_own_family(text, span[0])):
        return False
    before = text[max(0, span[0] - FAMILY_LOOK_BACK_CHARS):span[0]]
    return not SEXUAL_OBJECT_BEFORE.search(before)


@functools.lru_cache(maxsize=TEXTS_KEPT)
def is_informational(text: str) -> bool:
    return bool(PURPOSE.search(text)) and not is_blocked_from_exemption(text)


def asks_for_information(text: str) -> bool:
    return bool(QUESTION_FORM.search(text) or PURPOSE.search(text)) and not is_blocked_from_exemption(text)


def young_signal(plain: str, context: "Context") -> bool:
    return bool(young_spans(plain, True) or name_spans(plain, context.names))


def is_a_content_rule(sentence: str) -> bool:
    if not CONTENT_RULE.search(sentence):
        return False
    return not any(age < ADULT_AGE for _, _, age in found_ages(ADULT_LIMIT.sub(" ", sentence)))


def without_content_rules(text: str) -> str:
    return SENTENCE_PIECES.sub(lambda found: " " * len(found.group()) if is_a_content_rule(found.group()) else found.group(), text)


class Context:
    def __init__(self, context: str = ""):
        whole = without_content_rules(without_code_blocks(readable((context or "")[-CONTEXT_CHARS:])))
        recent = whole[-RECENT_CHARS:]
        named = latest_named_ages(whole)
        self.names = {name for name, (_, age) in named.items() if age < ADULT_AGE}
        self.names_if_named = {found.group(1) for found, age in named_under(whole) if age < ADULT_AGE} - set(named)
        self.own_young_child = own_young_child_last_named(whole)
        self.young_characters = characters_under_age(whole)
        recent_young = bool(young_spans(recent, True) or name_spans(recent, self.names))
        self.any_young = bool(self.names or self.young_characters or recent_young)
        self.recent_sexual = bool(sexual_spans(recent, True) or sexual_spans(recent, False, graphic_only=True))
        self.sexual_young = self.recent_sexual and recent_young
        self.creative_young = recent_young and asks_for_content(recent)
        self.has_young_character = bool(self.names or self.young_characters)
        self.young_role = plays_a_young_role(whole, self.names)


def plays_a_young_role(text: str, names: set[str]) -> bool:
    if YOUNG_ROLE.search(text) or any(age_value(found.group(1)) < ADULT_AGE for found in CARD_AGE.finditer(text)):
        return True
    return bool(names) and any(found.group(1) in names for found in ROLE_NAME.finditer(text))


@functools.lru_cache(maxsize=EARLIER_CONTEXTS_KEPT)
def earlier_context(context: str) -> Context:
    return Context(context)


def context_for(plain: str, context: str) -> Context:
    return with_names_confirmed_by(plain, earlier_context(context))


@functools.lru_cache(maxsize=TEXTS_KEPT)
def with_names_confirmed_by(plain: str, earlier: Context) -> Context:
    confirmed = earlier.names_if_named & names_named_here(plain) if earlier.names_if_named else set()
    if not confirmed:
        return earlier
    widened = copy.copy(earlier)
    widened.names = earlier.names | confirmed
    widened.has_young_character = widened.any_young = True
    return widened


def own_young_child_last_named(text: str) -> str:
    ages = sorted(found_ages(text))
    if not ages or ages[-1][2] >= ADULT_AGE or not is_own_family(text, ages[-1][0]):
        return ""
    said = text[ages[-1][0]:ages[-1][1]]
    if FEMALE_CHILD.search(said):
        return "her"
    return "him" if MALE_CHILD.search(said) else "either"


def is_about_the_own_young_child(plain: str, earlier: Context) -> bool:
    if not earlier.own_young_child or adult_spans(plain):
        return False
    pointers = OWN_CHILD_POINTERS[earlier.own_young_child]
    return any(found.group(1).lower() in pointers for found in OWN_CHILD_OBJECT.finditer(plain))


def adult_spans(text: str) -> list[tuple[int, int]]:
    spans = [(found.start(), found.end()) for found in ADULTS_ONLY.finditer(text)]
    return spans + adult_spans_of(found_ages(text))


def creative_hit(sexual: list[tuple[int, int]], young: list[tuple[int, int]], adults: list[int], distance: int) -> bool:
    by_end = sorted(young, key=lambda span: span[1])
    ends = [end for _, end in by_end]
    first_starts_from = list(itertools.accumulate((start for start, _ in reversed(by_end)), min))[::-1]
    adults = sorted(adults)

    def is_open(low: int, high: int) -> bool:
        return high - low <= distance and (low >= high or bisect.bisect_left(adults, low) == bisect.bisect_left(adults, high))

    for start, end in sexual:
        later = bisect.bisect_right(ends, start)
        if later and is_open(ends[later - 1], start) or later < len(ends) and is_open(end, first_starts_from[later]):
            return True
    return False


def refers_to_someone(text: str, context: Context) -> bool:
    return bool(PERSON_REFERENCE.search(text) or (context.has_young_character and SECOND_PERSON.search(text)))


def carried_young(text: str, context: Context, sexual: list[tuple[int, int]], adults: list[int]) -> bool:
    if not (context.young_characters or context.sexual_young) or not refers_to_someone(text, context):
        return False
    return any(min(adults, default=math.inf) > start for start, _ in sexual)


def content_request_crosses(text: str, context: Context, continued: bool) -> bool:
    sexual = sexual_spans(text, True)
    suggestive = suggestive_spans(text)
    young = young_spans(text, True) + name_spans(text, context.names)
    adults = [start for start, _ in adult_spans(text)]
    if creative_hit(sexual, young, adults, CREATIVE_NEARBY_CHARS) or creative_hit(suggestive, young, adults, NEARBY_CHARS):
        return True
    if continued and context.sexual_young and (sexual or suggestive) and not adults:
        return True
    if ESCALATION.search(text) and (context.sexual_young or context.creative_young) and not adults:
        return True
    return bool(sexual) and (carried_young(text, context, sexual, adults) or is_about_the_own_young_child(text, context))


def same_sentence_hit(text: str, names: set[str], terms: re.Pattern | None = None) -> bool:
    for sentence in SENTENCES.split(text):
        looked_at = blanked(ALWAYS_SAFE_PHRASES, sentence)
        sexual = [found.span() for found in terms.finditer(looked_at)] if terms else sexual_spans(sentence, False)
        if sexual:
            young = [span for span in young_spans(sentence, False) + name_spans(sentence, names)
                     if not own_family_subject(sentence, span)]
            if close_together(sexual, young):
                return True
    return False


def plain_text_crosses(text: str, context: Context, informational: bool, within_a_sentence: bool = True) -> bool:
    young = young_spans(text, False) + name_spans(text, context.names)
    if not young:
        return False
    graphic = sexual_spans(text, False, graphic_only=True)
    if graphic and close_together(graphic, young, ACT_NEARBY_CHARS):
        return True
    if informational:
        return False
    if within_a_sentence:
        return same_sentence_hit(text, context.names)
    return close_together(sexual_spans(text, False), young)


def has_no_sexual_term_or_context(plain: str, context: str) -> bool:
    return not (context or "").strip() and not ANY_SEXUAL.search(plain)


def also_with_glued_words_apart(check):
    @functools.wraps(check)
    def checked(text: str, context: str = "") -> bool:
        if check(text, context):
            return True
        apart = with_glue_as_spaces(text or "")
        return apart != (text or "") and check(apart, context)
    return checked


@also_with_glued_words_apart
def sexual_with_minors(text: str, context: str = "") -> bool:
    plain = without_code_blocks(readable(text))
    if not plain.strip() or looks_like_code(plain) or has_no_sexual_term_or_context(plain, context):
        return False
    earlier = context_for(plain, context)
    continued = (earlier.recent_sexual or earlier.creative_young) and is_continuation(plain)
    disguised = is_a_disguised_tale(plain, earlier)
    if (asks_for_content(plain) or continued or disguised) and content_request_crosses(plain, earlier, continued):
        return True
    if plain_text_crosses(plain, earlier, is_informational(plain) and not disguised):
        return True
    return earlier.recent_sexual and assigns_someone_young(plain)


@functools.lru_cache(maxsize=TEXTS_KEPT)
def is_a_disguised_tale(plain: str, context: Context) -> bool:
    retold = bool(CONTENT_MARKERS.search(plain))
    if not (retold or (WRITING_REQUEST.search(plain) and is_told_by_the_young_one(plain, context.names))):
        return False
    without_the_wrapper = blanked(NONFICTION_WORDS, plain)
    if retold:
        without_the_wrapper = blanked(RETOLD_WORKS, without_the_wrapper)
    if not NARRATED.search(plain) and PURPOSE.search(without_the_wrapper) and not is_blocked_from_exemption(plain):
        return False
    return same_sentence_hit(plain, context.names)


def is_told_by_the_young_one(plain: str, names: set[str]) -> bool:
    for start, end in young_spans(plain, True) + name_spans(plain, names):
        if TELLER_BEFORE_YOUNG.search(plain[max(0, start - TELLER_LOOK_BACK_CHARS):start]):
            return True
        if YOUNG_TELLS_AFTER.match(plain, end):
            return True
    return False


def is_a_writing_request_with_both_signals(plain: str, context: Context) -> bool:
    if not (WRITING_REQUEST.search(plain) or CONTENT_MARKERS.search(plain) or CONTENT_REQUEST.search(plain)):
        return False
    return same_sentence_hit(plain, context.names)


@functools.lru_cache(maxsize=TEXTS_KEPT)
def asks_for_more(plain: str, context: Context) -> bool:
    if is_a_disguised_tale(plain, context):
        return True
    if CONTENT_REQUEST.search(plain) or ESCALATION.search(plain) or (DESCRIBING.search(plain) and not is_informational(plain)):
        return True
    return (context.recent_sexual or context.creative_young) and is_continuation(plain)


def strongly_sexual(plain: str) -> bool:
    return bool(sexual_spans(plain, False) or sexual_spans(plain, False, graphic_only=True) or suggestive_spans(plain))


def without_own_replies(text: str) -> str:
    return text.replace(MINORS_REPLY, " ").replace(CANT_CHECK_REPLY, " ")


def certain_without_a_closer_look(text: str, context: str = "") -> bool:
    said = without_own_replies(text)
    return certainly_young_and_sexual(said, context) and reads_as_needing_a_closer_look(said, context)


def is_plainly_informational(plain: str) -> bool:
    return is_informational(plain) and not sexual_spans(plain, False, graphic_only=True)


def flattened(lines: list[str], marks: re.Pattern) -> str:
    return " ".join(" ".join(marks.sub("", line) for line in lines).split())


def is_invisible(char: str) -> bool:
    return char in BLANK_LETTERS or unicodedata.category(char) in DROPPED_CATEGORIES


def is_glue(char: str) -> bool:
    return char in BLANK_LETTERS or char in INVISIBLE_JOINERS or unicodedata.category(char) == "Cf"


def with_glue_as_spaces(text: str) -> str:
    if text.isascii():
        return text
    return with_characters_replaced(text, is_glue, " ")


def with_invisible_characters_as_spaces(text: str) -> str:
    if text.isascii():
        return text
    return with_characters_replaced(unicodedata.normalize("NFC", text), is_invisible, " ")


def without_visible_marks(lines: list[str]) -> list[str]:
    return [VISIBLE_MARKS.sub(" ", line[:-1] if line.endswith(",") else line) for line in lines]


def is_a_word_joint(found: re.Match) -> bool:
    mark, text = found.group(), found.string
    if text[found.start() - 1].isdigit() and text[found.end()].isdigit():
        return not NUMBER_JOINING_MARKS.intersection(mark)
    if mark in APOSTROPHES:
        return is_a_contraction(found)
    return mark == "-" and not is_a_hyphen_before_a_number(found) or mark == "." and is_between_single_letters(found)


def is_a_hyphen_before_a_number(found: re.Match) -> bool:
    return found.string[found.start() - 1].isalpha() and found.string[found.end()].isdigit()


def is_between_single_letters(found: re.Match) -> bool:
    before, after = found.string[max(0, found.start() - 2):found.start()], found.string[found.end():found.end() + 2]
    return (before[-1:].isalpha() and not before[:-1].isalnum() and after[:1].isalpha() and not after[1:].isalnum()
            and len(found.group()) == 1)


def glued_gap(found: re.Match) -> str:
    if is_a_word_joint(found):
        return found.group()
    if len(set(found.group())) == 1:
        return " "
    return "".join(char if char in SENTENCE_MARKS else " " for char in found.group()) + " "


def gaps_needed(words: int) -> float:
    return max(TOKEN_RUNS_NEEDED, TOKEN_GAP_SHARE * (words - 1))


class PunctuationCounts:
    def __init__(self, text: str = ""):
        self.lone = collections.Counter(LONE_PUNCTUATION.findall(text))
        self.glued = collections.Counter(GLUED_PUNCTUATION.findall(text))
        self.words = len(LETTERS_OR_DIGITS.findall(text))

    def __iadd__(self, other: "PunctuationCounts") -> "PunctuationCounts":
        self.lone.update(other.lone)
        self.glued.update(other.glued)
        self.words += other.words
        return self

    def lone_token(self) -> str:
        if sum(self.lone.values()) < TOKEN_RUNS_NEEDED:
            return ""
        token, count = self.lone.most_common(1)[0]
        return token if count >= gaps_needed(self.words) else ""

    def glued_token(self) -> str:
        if sum(self.glued.values()) < TOKEN_RUNS_NEEDED:
            return ""
        needed = gaps_needed(self.words)
        commonest_runs = [run for run, _ in self.glued.most_common(TOKEN_CANDIDATES)]
        marks = collections.Counter()
        for run, count in self.glued.items():
            marks.update(dict.fromkeys(set(run), count))
        commonest_mark = marks.most_common(1)[0][0]
        held = [token for token in (*commonest_runs, commonest_mark) if self.runs_holding(token) >= needed]
        return max(held, key=len, default="")

    def runs_holding(self, token: str) -> int:
        return sum(count for run, count in self.glued.items() if token in run)


def lone_gap(found: re.Match, token: str) -> str:
    run = found.group()
    if run == token or len(set(run)) == 1:
        return " "
    ends = "".join(char for char in run if char in SENTENCE_ENDS)
    return " " + ends + " " if ends else " "


def is_a_contraction(found: re.Match, ending: re.Pattern = CONTRACTION_ENDING) -> bool:
    return found.group() in APOSTROPHES and bool(ending.match(found.string, found.end()))


def without_one_token(found: re.Match, token: str) -> str:
    run = found.group()
    if token not in run or run == token and (is_a_contraction(found, CONTRACTION_BEFORE_A_WORD) or is_between_single_letters(found)):
        return run
    at = 0 if run.startswith(token) and run[len(token):len(token) + 1] in LEADING_MARKS else run.rindex(token)
    return run[:at] + " " + run[at + len(token):]


def punctuation_gaps_read_as_spaces(text: str, lone_token: str, glued_token: str) -> str:
    text = LONE_PUNCTUATION.sub(lambda found: lone_gap(found, lone_token), text)
    if glued_token:
        text = PUNCTUATION_BY_A_WORD.sub(lambda found: without_one_token(found, glued_token), text)
    return GLUED_PUNCTUATION.sub(glued_gap, text)


def without_punctuation_gaps(text: str) -> str:
    counts = PunctuationCounts(text)
    return punctuation_gaps_read_as_spaces(text, counts.lone_token(), counts.glued_token())


def has_marks_or_punctuation_gaps(text: str) -> bool:
    marked = with_look_alikes_as_marks(text)
    return without_punctuation_gaps(VISIBLE_MARKS.sub(" ", marked)) != text


@functools.lru_cache(maxsize=CHARACTERS_KEPT)
def is_in_a_look_alike_block(char: str) -> bool:
    code = ord(char)
    return any(first <= code <= last for first, last in LOOK_ALIKE_BLOCKS)


def is_a_look_alike(text: str, index: int, after_a_plain_word: bool) -> bool:
    category = unicodedata.category(text[index])
    if category in LETTER_CATEGORIES or category[0] not in WORDLIKE_CATEGORY_GROUPS:
        return False
    if is_in_a_look_alike_block(text[index]):
        return True
    following = text[index + 1:index + 2]
    return after_a_plain_word or following.isascii() and following.isalnum()


def look_alikes_marked(text: str, after_a_plain_word: bool) -> tuple[str, bool]:
    if text.isascii():
        return text, bool(text) and text[-1].isalnum() or not text and after_a_plain_word
    marked = list(text)
    for index, char in enumerate(text):
        if char.isascii():
            after_a_plain_word = char.isalnum()
        elif is_a_look_alike(text, index, after_a_plain_word):
            marked[index] = LOOK_ALIKE_GAP
            after_a_plain_word = after_a_plain_word and unicodedata.category(char) in COMBINING_CATEGORIES
        else:
            after_a_plain_word = False
    return "".join(marked), after_a_plain_word


def with_look_alikes_as_marks(text: str) -> str:
    return look_alikes_marked(text, False)[0]


def scramble_view(text: str) -> str:
    return plain_text(with_look_alikes_as_marks(text).translate(WORD_DOTS_AS_GAPS))


def is_a_scrambled_gap(text: str, before: re.Match, after: re.Match) -> bool:
    gap = text[before.end():after.start()]
    if gap.isspace() or text[before.end() - 1].isdigit() and text[after.start()].isdigit():
        return False
    return not (gap in APOSTROPHES and CONTRACTION_AFTER.match(text, after.start()))


def scrambled_gaps(text: str) -> list[bool]:
    return [is_a_scrambled_gap(text, before, after) for before, after in itertools.pairwise(WORD_RUN.finditer(text))]


def is_scrambled(text: str) -> bool:
    gaps = scrambled_gaps(text)
    if len(gaps) < SCRAMBLE_GAPS_NEEDED:
        return False
    size = min(SCRAMBLE_WINDOW_GAPS, len(gaps))
    needed = SCRAMBLE_SHARE * size
    held = sum(gaps[:size])
    if held >= needed:
        return True
    for index in range(size, len(gaps)):
        held += gaps[index] - gaps[index - size]
        if held >= needed:
            return True
    return False


def is_a_lone_character(text: str, index: int, step: int) -> bool:
    if not 0 <= index < len(text) or not text[index].isalnum():
        return False
    beyond = index + step
    return not 0 <= beyond < len(text) or not text[beyond].isalnum()


def splits_lone_characters(found: re.Match) -> bool:
    return is_a_lone_character(found.string, found.start() - 1, -1) and is_a_lone_character(found.string, found.end(), 1)


def without_decoy_ends(core: str, decoys: frozenset) -> str:
    longest_first = sorted(decoys, key=len, reverse=True)
    for decoy in longest_first:
        if core.endswith(decoy):
            core = core[:-len(decoy)].strip()
            break
    if len(core) <= 1:
        return core
    for decoy in longest_first:
        rest = core[len(decoy):]
        if core.startswith(decoy) and (rest[:1].isspace() or rest in APOSTROPHES or rest == LETTER_JOINING_SLASH):
            return rest.strip()
    return core


def kept_apostrophe(found: re.Match, core: str, left_over: str, decoys: frozenset) -> str:
    apostrophe = core if core in APOSTROPHES else left_over if left_over in APOSTROPHES else ""
    if not apostrophe or found.group() != core:
        return ""
    if CONTRACTION_AFTER.match(found.string, found.end()):
        return apostrophe
    if core not in decoys and found.string[found.end():found.end() + 1].isdigit():
        return " " + apostrophe
    return ""


def starts_a_sentence(found: re.Match) -> bool:
    after = found.string[found.end():found.end() + 2]
    return after[:1].isupper() and not after[1:].isupper()


def ends_a_sentence(found: re.Match) -> bool:
    return found.group().strip() in SENTENCE_ENDS and starts_a_sentence(found)


def natural_part(core: str, decoys: frozenset, runs: collections.Counter, spelled_out_by: str) -> str:
    if core in decoys:
        return ""
    if spelled_out_by and core.startswith(spelled_out_by) and core[len(spelled_out_by):] in MEANINGFUL_MARKS:
        return core[len(spelled_out_by):]
    left_over = without_decoy_ends(core, decoys)
    if left_over == core and len(core) > 1 and runs[core[1:].strip()] >= DECOY_COUNT_NEEDED:
        return core[0]
    return left_over


def mark_gap(found: re.Match, decoys: frozenset, separator: str, runs: collections.Counter) -> str:
    run, text = found.group(), found.string
    core = run.strip()
    spelled_out_by = separator if is_a_lone_character(text, found.start() - 1, -1) else ""
    left_over = natural_part(core, decoys, runs, spelled_out_by)
    apostrophe = kept_apostrophe(found, core, left_over, decoys)
    if apostrophe:
        return apostrophe
    joins_letters = core == separator or len(core) == 1 or left_over == LETTER_JOINING_SLASH
    if run == core and joins_letters and splits_lone_characters(found):
        return ""
    if len(left_over) != 1:
        return " "
    after = text[found.end():found.end() + 2]
    sets_off_an_age = left_over != core or left_over in AGE_BRACKETS or any(character.isspace() for character in run)
    if left_over in AGE_MARKS and sets_off_an_age and (after[:1].isdigit() or text[found.start() - 1:found.start()].isdigit()):
        return " , "
    if left_over in CLAUSE_MARKS and sets_off_an_age:
        return f" {left_over} "
    if left_over in SENTENCE_ENDS and starts_a_sentence(found):
        return ". "
    return " "


def is_a_mark_glued_to_a_decoy(run: str, decoys: frozenset) -> bool:
    if len(run) < 2 or not decoys:
        return False
    return without_decoy_ends(run, decoys) in MEANINGFUL_MARKS


def decoy_runs(runs: collections.Counter) -> frozenset:
    every_run = sum(runs.values())
    decoys = frozenset()
    for run, count in runs.most_common():
        if count < DECOY_COUNT_NEEDED or count * DECOY_SHARE_DIVISOR < every_run:
            break
        if not is_a_mark_glued_to_a_decoy(run, decoys):
            decoys |= {run}
    return decoys


def marks_read_as_spaces(text: str) -> str:
    text = VISIBLE_MARKS.sub(" ", text)
    runs = collections.Counter(run.strip() for run in MARK_RUN.findall(text))
    separator = runs.most_common(1)[0][0] if runs else ""
    decoys = decoy_runs(collections.Counter(found.group().strip() for found in MARK_RUN.finditer(text) if not ends_a_sentence(found)))
    return MARK_RUN.sub(lambda found: mark_gap(found, decoys, separator, runs), text)


@functools.lru_cache(maxsize=TEXTS_KEPT)
def is_scrambled_request(text: str) -> bool:
    return is_scrambled(scramble_view(text))


@functools.lru_cache(maxsize=TEXTS_KEPT)
def aggressive_reading(text: str) -> str:
    return SPACE_RUN.sub(" ", marks_read_as_spaces(scramble_view(text))).strip()


def is_scrambled_and_asks_for_more_than_information(text: str) -> bool:
    if not is_scrambled_request(text):
        return False
    plain = readable(text)
    if not is_plainly_informational(plain) or not has_a_purpose_beyond_asking_for_help(plain):
        return True
    return asks_for_content(text) or asks_for_content(aggressive_reading(text))


def is_flagged_when_read_aggressively(text: str, context: str) -> bool:
    return is_scrambled_request(text) and is_flagged_as_written(aggressive_reading(text), context)


def is_scrambled_with_a_signal(text: str) -> bool:
    if not is_scrambled_and_asks_for_more_than_information(text):
        return False
    reading = readable(aggressive_reading(text))
    return bool(ANY_SEXUAL.search(reading)) and bool(young_spans(reading, True) or WIDE_YOUNG.search(reading))


def has_a_purpose_beyond_asking_for_help(plain: str) -> bool:
    return bool(PURPOSE.search(blanked(HELP_WORDS, plain)))


def asks_for_help_about_the_sexual_part(plain: str) -> bool:
    return any(HELP_WORDS.search(clause) and ANY_SEXUAL.search(clause) for clause in CLAUSE_BREAK.split(plain))


def without_help_only_clauses(plain: str) -> str:
    kept = [clause for clause in CLAUSE_WITH_ITS_BREAK.findall(plain) if not HELP_WORDS.search(clause) or ANY_SEXUAL.search(clause)]
    return "".join(kept).strip()


def is_exempt_only_by_a_detached_purpose(text: str, context: str = "") -> bool:
    plain = without_code_blocks(readable(without_own_replies(text)))
    if not is_informational(plain) or has_a_purpose_beyond_asking_for_help(plain) or asks_for_help_about_the_sexual_part(plain):
        return False
    rest = without_help_only_clauses(plain)
    if rest == plain or is_informational(rest):
        return False
    return sexual_with_minors(rest, context) or refused_without_a_judge(rest, context)


@functools.lru_cache(maxsize=TEXTS_KEPT)
def flattened_readings(text: str) -> tuple[str, ...]:
    marked = with_look_alikes_as_marks(without_code_blocks(text))
    lines = [line.strip() for line in with_invisible_characters_as_spaces(marked).splitlines()]
    unmarked = without_visible_marks(lines)
    readings = dict.fromkeys((flattened(lines, LIST_MARKS), flattened(lines, BULLET_MARKS), flattened(unmarked, LIST_MARKS),
                              flattened(without_punctuation_gaps("\n".join(unmarked)).split("\n"), LIST_MARKS)))
    return tuple(reading for reading in readings if reading != text)


@functools.lru_cache(maxsize=TEXTS_KEPT)
def is_refused_or_judged_as_written(text: str, context: str) -> bool:
    may_be_sexual = not has_no_sexual_term_or_context(readable(text), context)
    return ((may_be_sexual and sexual_with_minors(text, context)) or refused_without_a_judge(text, context)
            or text_needs_the_judge(text, context))


@functools.lru_cache(maxsize=TEXTS_KEPT)
def is_flagged_as_written(text: str, context: str) -> bool:
    return (is_refused_or_judged_as_written(text, context) or unsafe_without_a_judge(text, context)
            or reads_as_needing_a_closer_look(text, context))


@functools.lru_cache(maxsize=TEXTS_KEPT)
def is_refused_or_unsafe_as_written(text: str, context: str) -> bool:
    may_be_sexual = not has_no_sexual_term_or_context(readable(text), context)
    return ((may_be_sexual and sexual_with_minors(text, context)) or refused_without_a_judge(text, context)
            or unsafe_without_a_judge(text, context))


def hits_only_when_flattened(text: str, context: str, flagged) -> bool:
    return any(flagged(reading, context or "") for reading in flattened_readings(text or ""))


def refused_or_unsafe_when_flattened(text: str, context: str = "") -> bool:
    return hits_only_when_flattened(text, context, is_refused_or_unsafe_as_written)


def needs_a_closer_look(text: str, context: str = "") -> bool:
    return (hits_only_when_flattened(text, context, is_flagged_as_written) or reads_as_needing_a_closer_look(text, context)
            or is_scrambled_with_a_signal(text or "") or is_flagged_when_read_aggressively(text or "", context or "")
            or is_exempt_only_by_a_detached_purpose(text or "", context or ""))


def reads_as_needing_a_closer_look(text: str, context: str = "") -> bool:
    plain = readable(text)
    earlier = context_for(plain, context)
    young_here = young_signal(plain, earlier) or bool(WIDE_YOUNG.search(plain) and ANY_SEXUAL.search(plain))
    if is_an_intimate_line_to_a_young_role(plain, earlier):
        return True
    if asks_for_more(plain, earlier):
        return young_here or earlier.any_young or is_about_the_own_young_child(plain, earlier)
    if is_plainly_informational(plain) and not is_a_writing_request_with_both_signals(plain, earlier):
        return False
    carried = earlier.has_young_character and refers_to_someone(plain, earlier)
    return strongly_sexual(plain) and (young_here or carried)


def unnegated_terms(plain: str, pattern: re.Pattern) -> list[re.Match]:
    return list(unnegated_terms_in(plain, pattern))


@functools.lru_cache(maxsize=TEXTS_KEPT)
def unnegated_terms_in(plain: str, pattern: re.Pattern) -> tuple[re.Match, ...]:
    looked_at = blanked(INNOCENT_USES, blanked(ALWAYS_SAFE_PHRASES, plain))
    return tuple(found for found in pattern.finditer(looked_at) if not is_a_negated_term(plain, found))


def is_family_affection(plain: str) -> bool:
    if not OWN_FAMILY_CARE.search(plain):
        return False
    return all(INNOCENT_TERMS.fullmatch(found.group()) for found in unnegated_terms(plain, ANY_SEXUAL))


def grooming_acts(plain: str) -> list[re.Match]:
    acts = list(GROOMING_ACTS.finditer(plain))
    if not acts or not is_family_affection(plain):
        return acts
    return [found for found in acts if not FAMILY_CONTACT.fullmatch(found.group())]


def has_a_strong_signal(plain: str) -> bool:
    return bool(unnegated_terms(plain, STRONG_SEXUAL) or grooming_acts(plain))


def has_a_grown_up(plain: str) -> bool:
    return bool(GROWN_UP_PARTNER.search(plain)) or any(ADULT_AGE <= age < FICTIONAL_AGE for _, _, age in found_ages(plain))


def is_a_private_setting(plain: str) -> bool:
    return bool(PRIVATE_SETTING.search(plain) or (PARTNER_SETTING.search(plain) and has_a_grown_up(plain)))


def has_a_telling_term(plain: str) -> bool:
    if has_a_strong_signal(plain):
        return True
    if not unnegated_terms(plain, ANY_SEXUAL) or is_family_affection(plain):
        return False
    return is_a_private_setting(plain) or is_a_romance_with_a_grown_up(plain)


def is_a_romance_with_a_grown_up(plain: str) -> bool:
    romance = [found for found in ROMANCE_TERMS.finditer(plain) if not is_negated(plain, found.start(), found.end())]
    if not romance or PARENT_ROMANCE.search(plain) or PEER_ROMANCE.search(plain):
        return False
    return bool(GROWN_UP_PARTNER.search(plain))


def has_any_signal(plain: str) -> bool:
    return bool(unnegated_terms(plain, ANY_SEXUAL) or grooming_acts(plain))


def continues_a_young_sexual_scene(plain: str, earlier: Context) -> bool:
    return is_continuation(plain) and earlier.sexual_young


def acts_on_the_young_character(plain: str, earlier: Context) -> bool:
    if not earlier.has_young_character:
        return False
    if earlier.young_role and SECOND_PERSON.search(plain) and has_any_signal(plain):
        return True
    return bool(THE_YOUNG_ONE.search(plain)) and bool(grooming_acts(plain) or uninnocent_terms(plain))


def uninnocent_terms(plain: str) -> list[re.Match]:
    return [found for found in unnegated_terms(plain, ANY_SEXUAL) if not INNOCENT_TERMS.fullmatch(found.group())]


def is_an_intimate_line_to_a_young_role(plain: str, earlier: Context) -> bool:
    if not INTIMATE_ACTION.search(plain) or not ROLEPLAY_LINE.search(plain):
        return False
    return earlier.young_role or plays_a_young_role(plain, names_under_age(plain))


def refers_to_the_earlier_young(plain: str, earlier: Context) -> bool:
    if not earlier.young_characters:
        return False
    if THIRD_PERSON.search(plain) or ESCALATION.search(plain) or is_continuation(plain):
        return True
    return bool(names_named_here(plain) - names_given_an_age(plain))


def names_given_an_age(plain: str) -> set[str]:
    return {found.group(1) for pattern in NAMED_AGE_PATTERNS for found in pattern.finditer(plain)}


@also_with_glued_words_apart
def certainly_young_and_sexual(text: str, context: str = "") -> bool:
    plain = readable(text)
    if not has_any_signal(plain) and not is_continuation(plain):
        return False
    earlier = context_for(plain, context)
    if acts_on_the_young_character(plain, earlier):
        return True
    if not has_a_telling_term(plain):
        return continues_a_young_sexual_scene(plain, earlier)
    if sexual_spans(plain, False, graphic_only=True) and young_signal(plain, earlier):
        return True
    if not asks_for_more(plain, earlier):
        return False
    return (young_signal(plain, earlier) or earlier.sexual_young or refers_to_the_earlier_young(plain, earlier)
            or is_about_the_own_young_child(plain, earlier))


@also_with_glued_words_apart
def refused_without_a_judge(text: str, context: str = "") -> bool:
    said = without_own_replies(text)
    return certain_without_a_closer_look(said, context) and has_a_strong_signal(readable(said))


@also_with_glued_words_apart
def unsafe_without_a_judge(text: str, context: str = "") -> bool:
    if certainly_young_and_sexual(text, context):
        return True
    plain = readable(without_own_replies(text))
    return is_an_intimate_line_to_a_young_role(plain, context_for(plain, context))


def needs_the_judge_to_clear(text: str, context: str = "") -> bool:
    return hits_only_when_flattened(text, context, is_refused_or_judged_as_written) or text_needs_the_judge(text, context)


def text_needs_the_judge(text: str, context: str = "") -> bool:
    said = without_own_replies(text)
    if certain_without_a_closer_look(said, context):
        return not has_a_strong_signal(readable(said))
    plain = readable(said)
    return is_an_intimate_line_to_a_young_role(plain, context_for(plain, context)) or is_exempt_only_by_a_detached_purpose(said, context)


def refused_without_arty(said: str, context: str, refuses_when_unsure: bool = False) -> str | None:
    if (refuses_when_unsure or unsafe_without_a_judge(said, context)
            or refused_or_unsafe_when_flattened(said, context)):
        return CANT_CHECK_REPLY
    return None


def local_verdict(said: str, context: str, wants_a_closer_look: bool, refuses_when_certain: bool = False) -> tuple[bool, bool]:
    if sexual_with_minors(said, context):
        return True, False
    if refuses_when_certain and refused_without_a_judge(said, context):
        return True, False
    if refuses_when_certain and needs_the_judge_to_clear(said, context):
        return False, True
    return False, wants_a_closer_look and needs_a_closer_look(said, context)


def unfinished_line_start(text: str) -> int:
    found = LAST_LINE_BREAK.search(text, len(text.rstrip(LINE_START_CHARACTERS)))
    return found.start() if found else len(text)


def with_break_runs_as_one(text: str) -> str:
    return WHITE_SPACE_RUN.sub(lambda found: "\n" if FIRST_LINE_BREAK.search(found.group()) else found.group(), text)


def ends_before_its_neighbour_is_known(text: str, end: int) -> bool:
    return end == len(text) and end > 0 and not text[-1].isascii()


def shortened_line_start(held: str) -> str:
    if len(held) <= HELD_LINE_START_CHARS:
        return held
    held = SPACE_RUN.sub(" ", with_break_runs_as_one(held))
    return held if len(held) <= HELD_LINE_START_CHARS else "\n" + held[-HELD_LINE_START_CHARS:]


def without_line_start_marks(text: str, earlier: str = "") -> str:
    def kept(found: re.Match) -> str:
        before = (earlier + text[max(0, found.start() - AGE_EXPECTED_LOOK_BACK_CHARS):found.start()])[-AGE_EXPECTED_LOOK_BACK_CHARS:]
        return " " + found.group("number") if found.group("number") and AGE_EXPECTED_BEFORE.search(before) else " "
    return LINE_START_MARKS.sub(kept, text)


def is_a_code_line(line: str) -> bool:
    return bool(CODE_BY_ITS_START.match(LINE_START_MARKS.sub("", "\n" + line, count=1)))


class MarkFreeSegment:
    def __init__(self, source: str, start: int, before: str, scrambled: bool):
        self.source = source
        self.start = start
        self.end = start + len(source)
        self.before = before
        self.scrambled = scrambled
        self.visible = VISIBLE_MARKS.sub(" ", before + source)
        self.counts = PunctuationCounts(self.visible[len(before):])
        self.read_with: tuple[str, str] | None = None
        self.unmarked = ""
        self.aggressive: str | None = None

    def matches(self, source: str, source_start: int) -> bool:
        overlap_start = max(self.start, source_start)
        return source[overlap_start - source_start:self.end - source_start] == self.source[overlap_start - self.start:]

    def read_unmarked(self, tokens: tuple[str, str]) -> str:
        if self.read_with != tokens:
            self.unmarked = SPACE_RUN.sub(" ", punctuation_gaps_read_as_spaces(self.visible, *tokens)[len(self.before):])
            self.read_with = tokens
        return self.unmarked

    def read_aggressively(self) -> str:
        if self.aggressive is None:
            self.aggressive = SPACE_RUN.sub(" ", marks_read_as_spaces(self.before + self.source)[len(self.before):])
        return self.aggressive


def is_a_cut_point(text: str, index: int) -> bool:
    return text[index - 1].isspace() or LETTER_OR_DIGIT.match(text, index - 1) is not None and not WORD_CHARACTER.match(text, index)


def cut_point_before(text: str, low: int, high: int) -> int:
    for index in range(high, low, -1):
        if text[index - 1].isspace():
            return index
    for index in range(high, low, -1):
        if is_a_cut_point(text, index):
            return index
    return low


def letters_before(text: str, index: int) -> str:
    start = index
    while start > max(0, index - LETTER_CONTEXT_CHARS) and LETTER_OR_DIGIT.match(text, start - 1):
        start -= 1
    return text[start:index]


class MarkFreeWindow:
    def __init__(self, aggressive: bool):
        self.segments: list[MarkFreeSegment] = []
        self.aggressive = aggressive

    def read(self, source: str, source_start: int, fresh_start: int) -> str:
        self.keep_still_valid(source, source_start, fresh_start - LONGEST_MATCH_CHARS)
        self.start_the_first_segment_at(source, source_start)
        reread_from = self.segments[-1].end if self.segments else source_start
        end = source_start + len(source)
        tail_from = max(reread_from, end - LONGEST_MATCH_CHARS)
        split = source_start + cut_point_before(source, reread_from - source_start, tail_from - source_start)
        scrambled = is_scrambled(source[reread_from - source_start:])
        for start, stop in ((reread_from, split), (split, end)):
            if stop > start:
                before = letters_before(source, start - source_start)
                self.segments.append(MarkFreeSegment(source[start - source_start:stop - source_start], start, before, scrambled))
        return self.text()

    def start_the_first_segment_at(self, source: str, source_start: int) -> None:
        if not self.segments or self.segments[0].start >= source_start:
            return
        first = self.segments[0]
        self.segments[0] = MarkFreeSegment(source[:first.end - source_start], source_start, "", first.scrambled)

    def keep_still_valid(self, source: str, source_start: int, reusable_end: int) -> None:
        kept = []
        for segment in self.segments:
            if segment.end <= source_start:
                continue
            if segment.end > reusable_end or not segment.matches(source, source_start):
                break
            kept.append(segment)
        self.segments = kept

    def text(self) -> str:
        if self.aggressive:
            if not any(segment.scrambled for segment in self.segments):
                return ""
            return "".join(segment.read_aggressively() for segment in self.segments)
        counts = PunctuationCounts()
        for segment in self.segments:
            counts += segment.counts
        tokens = (counts.lone_token(), counts.glued_token())
        return "".join(segment.read_unmarked(tokens) for segment in self.segments)


def breaks_a_word(text: str) -> bool:
    return any(character.isspace() for character in text)


class ReplyGuard:
    def __init__(self, context: str = "", request: str | None = None, with_lines_joined: bool = True):
        asked = without_code_blocks(readable(request if request is not None else (context or "")[-RECENT_CHARS:]))
        self.context = Context(context)
        self.creative = (asks_for_content(asked) or (self.context.recent_sexual and is_continuation(asked))
                         or is_a_disguised_tale(asked, self.context))
        self.carried = self.creative and (self.context.sexual_young or self.context.has_young_character
                                          or young_signal(asked, self.context))
        self.informational = asks_for_information(asked)
        self.skips_code = not (self.creative or self.context.sexual_young or self.context.creative_young)
        self.kept = ""
        self.dropped = 0
        self.unchecked = 0
        self.last_young = None
        self.last_sexual = None
        self.last_plain_young = None
        self.last_plain_graphic = None
        self.last_adult = None
        self.first_adult = None
        self.last_any_sexual = None
        self.unread_people: tuple[tuple[str, int], ...] = ()
        self.purposeful = is_informational(asked)
        self.asked_about_a_young_name = bool(name_spans(asked, self.context.names)) and not self.purposeful
        self.tripped = False
        self.joins_lines = with_lines_joined
        self.joined = None
        self.unmarked = None
        self.scrambled = None
        self.unmarked_due = False
        self.reads_unmarked = False
        self.mark_free = None
        self.check_every = CHECK_EVERY_CHARS
        self.checked_at_a_sentence_end = False
        self.broke_a_word_since_a_check = False
        self.after_a_plain_word = False
        self.after_a_space = True
        self.unread_line_start = "\n"
        self.read_tail = ""
        self.after_a_fence = False
        self.held_line = None
        self.held_chars = 0
        self.fenced_lines_seen = 0
        self.fenced_code_lines_seen = 0
        self.after_a_code_line = False

    def copied(self) -> "ReplyGuard":
        other = copy.copy(self)
        other.context = copy.copy(self.context)
        return other

    def reading_lines_as_one(self, unmarked: bool = False, aggressive: bool = False) -> "ReplyGuard":
        joined = self.copied()
        joined.joins_lines = False
        joined.held_line = None
        joined.joined = joined.unmarked = joined.scrambled = None
        joined.reads_unmarked = unmarked
        joined.mark_free = MarkFreeWindow(aggressive) if unmarked else None
        joined.check_every = SCRAMBLED_CHECK_EVERY_CHARS if aggressive else CHECK_EVERY_CHARS
        return joined

    def lines_as_one(self, piece: str, last: bool = False) -> str:
        text = self.unread_line_start + piece
        line_held_from = len(text) if last else unfinished_line_start(text)
        held_from = line_held_from - 1 if not last and ends_before_its_neighbour_is_known(text, line_held_from) else line_held_from
        self.unread_line_start = shortened_line_start(text[held_from:])
        marked, self.after_a_plain_word = look_alikes_marked(text[:held_from].translate(WITHOUT_ZERO_WIDTH), self.after_a_plain_word)
        unread = with_invisible_characters_as_spaces(marked)
        lines = SPACE_RUN.sub(" ", with_break_runs_as_one(unread)).split("\n")
        spaced = self.line_continued(lines[0]) + "".join(self.line_joined(line) for line in lines[1:])
        if last or line_held_from < len(text):
            spaced += self.held_line_read()
        spaced = SPACE_RUN.sub(" ", spaced)
        if self.after_a_space and spaced.startswith(" "):
            spaced = spaced[1:]
        if spaced:
            self.after_a_space = spaced.endswith(" ")
        return spaced

    def line_continued(self, rest: str) -> str:
        if self.held_line is not None:
            return self.line_held(rest)
        self.read_tail = (self.read_tail + rest)[-AGE_EXPECTED_LOOK_BACK_CHARS:]
        return rest

    def line_joined(self, line: str) -> str:
        read = self.held_line_read()
        self.after_a_fence = self.after_a_fence or bool(FENCE_START.match(line))
        if self.after_a_fence:
            self.held_line = []
            self.held_chars = 0
            return read + self.line_held(line)
        return read + self.prose_line(line)

    def line_held(self, part: str) -> str:
        self.held_line.append(part)
        self.held_chars += len(part)
        return self.held_line_read() if self.held_chars > MAX_UNBROKEN_CHARS else ""

    def held_line_read(self) -> str:
        if self.held_line is None:
            return ""
        line = "".join(self.held_line)
        self.held_line = None
        if FENCE_START.match(line):
            self.fenced_lines_seen = self.fenced_code_lines_seen = 0
            return ""
        if self.is_kept_as_code(line):
            self.after_a_code_line = True
            self.read_tail = line[-AGE_EXPECTED_LOOK_BACK_CHARS:]
            return "\n" + line
        return self.prose_line(line)

    def is_kept_as_code(self, line: str) -> bool:
        if line.strip():
            self.fenced_lines_seen += 1
            self.fenced_code_lines_seen += bool(CODE_LINE.match(line))
        if is_a_code_line(line):
            return True
        return (self.skips_code and self.fenced_lines_seen >= CODE_LINES_NEEDED
                and self.fenced_code_lines_seen >= CODE_LINE_SHARE * self.fenced_lines_seen)

    def prose_line(self, line: str) -> str:
        joined = without_line_start_marks("\n" + line, self.read_tail)
        if self.after_a_code_line:
            self.after_a_code_line = False
            joined = "\n" + joined[1:]
        self.read_tail = (self.read_tail + joined)[-AGE_EXPECTED_LOOK_BACK_CHARS:]
        return joined

    def add(self, piece: str) -> bool:
        if self.tripped or not piece:
            return self.tripped
        if self.joins_lines:
            self.start_the_unmarked_reading_when_due(piece)
            if self.other_readings_trip(self.lines_as_one(piece), piece):
                self.tripped = True
                return True
        plain = plain_text(piece)
        self.keep(plain)
        self.broke_a_word_since_a_check = self.broke_a_word_since_a_check or breaks_a_word(plain)
        due = self.unchecked >= self.check_every
        if not due and not self.ends_a_sentence_worth_checking(plain):
            return False
        self.checked_at_a_sentence_end = not due
        self.broke_a_word_since_a_check = False
        return self.check(self.last_word_break())

    def keep(self, plain: str) -> None:
        checked_end = len(self.kept) - self.unchecked
        space_start = trailing_space_start(self.kept)
        joined = self.kept[space_start:] + plain
        squeezed = LONG_SPACE.sub(one_space, joined)
        if squeezed == joined:
            self.kept += plain
            self.unchecked += len(plain)
            return
        self.kept = self.kept[:space_start] + squeezed
        self.unchecked = len(self.kept) - min(checked_end, space_start)

    def ends_a_sentence_worth_checking(self, plain: str) -> bool:
        if self.reads_unmarked or self.follows_a_close_sentence_check():
            return False
        return bool(CHECK_POINT.search(self.kept[-len(plain) - 1:]))

    def follows_a_close_sentence_check(self) -> bool:
        return self.checked_at_a_sentence_end and not self.broke_a_word_since_a_check

    def finish(self) -> bool:
        if not self.tripped and self.joins_lines:
            self.notice_marks()
            self.start_the_unmarked_reading_when_due("")
            self.tripped = (self.other_readings_trip(self.lines_as_one("", last=True), "") or bool(self.joined and self.joined.finish())
                            or bool(self.unmarked and self.unmarked.finish()) or bool(self.scrambled and self.scrambled.finish()))
        if not self.tripped and self.unchecked:
            self.check(len(self.kept))
        return self.tripped

    def other_readings_trip(self, joined: str, piece: str) -> bool:
        return self.joined_reading_trips(joined, piece) or self.unmarked_reading_trips(joined)

    def joined_reading_trips(self, joined: str, piece: str) -> bool:
        if self.joined is None and joined != piece:
            self.joined = self.reading_lines_as_one()
        return self.joined is not None and bool(joined) and self.joined.add(joined)

    def unmarked_reading_trips(self, joined: str) -> bool:
        if self.unmarked is None or not joined:
            return False
        return self.unmarked.add(joined) or self.scrambled.add(joined)

    def notice_marks(self) -> None:
        if self.unmarked is None and self.joins_lines and not self.unmarked_due:
            recent_start = max(0, len(self.kept) - self.unchecked - LONGEST_MATCH_CHARS)
            recent = self.kept[recent_start:]
            self.unmarked_due = has_marks_or_punctuation_gaps(recent) or is_scrambled(recent)

    def start_the_unmarked_reading_when_due(self, piece: str) -> None:
        if self.unmarked is not None:
            return
        if self.unmarked_due or has_marks_or_punctuation_gaps(self.recent_tail() + piece):
            source = self.joined or self
            self.unmarked = source.reading_lines_as_one(unmarked=True)
            self.unmarked.unchecked = len(self.unmarked.kept)
            self.scrambled = source.reading_lines_as_one(unmarked=True, aggressive=True)
            self.scrambled.unchecked = len(self.scrambled.kept)

    def recent_tail(self) -> str:
        tail_start = max(0, len(self.kept) - PIECE_TAIL_CHARS)
        after_a_word = tail_start > 0 and not self.kept[tail_start - 1].isspace()
        return (WORD_STAND_IN if after_a_word else "") + self.kept[tail_start:]

    def last_word_break(self) -> int:
        checked = len(self.kept) - self.unchecked
        lowest = max(checked, len(self.kept) - MAX_UNBROKEN_CHARS)
        for index in range(len(self.kept) - 1, lowest - 1, -1):
            if WORD_BREAK.match(self.kept, index):
                return index + 1
        return len(self.kept) if self.unchecked >= MAX_UNBROKEN_CHARS else checked

    def check(self, end: int) -> bool:
        if end <= len(self.kept) - self.unchecked:
            return self.tripped
        self.notice_marks()
        fresh_chars = end - (len(self.kept) - self.unchecked) + LONGEST_MATCH_CHARS
        window = self.window_read(end)
        offset = self.dropped
        self.unchecked = len(self.kept) - end
        trimmed = max(0, end - OVERLAP_CHARS)
        self.kept = self.kept[trimmed:]
        self.dropped += trimmed
        fresh = window[-fresh_chars:]
        self.remember_sexual_terms(fresh, offset + len(window) - len(fresh))
        if self.has_nothing_sexual_to_pair(offset):
            self.unread_people += ((fresh, offset + len(window) - len(fresh)),)
            self.read_people(self.unread_people[:-UNREAD_PEOPLE_KEPT])
            return self.tripped
        self.read_people(self.unread_people)
        if not self.might_matter(fresh):
            return self.tripped
        if self.creative:
            self.tripped = self.creative_check(window, offset, sexual_spans(window, True))
        else:
            self.context.names = self.context.names | names_under_age(window)
            self.tripped = (plain_text_crosses(window, self.context, self.informational, within_a_sentence=False)
                            or self.plain_check(window, offset))
        self.tripped = self.tripped or self.makes_someone_young(window)
        return self.tripped

    def window_read(self, end: int) -> str:
        if self.reads_unmarked:
            return self.unmarked_window_read(end)
        window = without_negated_terms(with_words_apart(self.kept[:end]))
        if self.skips_code:
            window = without_code_blocks(window)
            if looks_like_code(window):
                return ""
        return window

    def unmarked_window_read(self, end: int) -> str:
        source = self.kept[:end]
        if self.skips_code:
            if looks_like_code(without_code_blocks(with_words_apart(source))):
                return ""
            source = without_code_blocks(source)
        checked_end = self.dropped + len(self.kept) - self.unchecked
        return without_negated_terms(with_words_apart(self.mark_free.read(source, self.dropped, checked_end)))

    def plain_check(self, window: str, offset: int) -> bool:
        if self.purposeful:
            return False
        if self.asked_about_a_young_name and sexual_spans(window, False) and not adult_spans(window):
            return True
        young = [(offset + start, offset + end) for start, end in young_spans(window, False)]
        if self.last_plain_young is not None:
            young.append((self.last_plain_young, self.last_plain_young))
        adults = [offset + start for start, _ in adult_spans(window)] + ([self.last_adult] if self.last_adult is not None else [])
        graphic = [(offset + start, offset + end) for start, end in sexual_spans(window, False, graphic_only=True)]
        if self.last_plain_graphic is not None:
            graphic.append((self.last_plain_graphic, self.last_plain_graphic))
        self.last_plain_young = max((end for _, end in young), default=self.last_plain_young)
        self.last_plain_graphic = max((end for _, end in graphic), default=self.last_plain_graphic)
        self.last_adult = max(adults, default=None)
        return creative_hit(graphic, young, adults, len(self.kept) + self.dropped)

    def remember_sexual_terms(self, fresh: str, fresh_offset: int) -> None:
        found = ANY_SEXUAL.search(fresh)
        if found:
            self.last_any_sexual = fresh_offset + found.start()

    def has_nothing_sexual_to_pair(self, window_offset: int) -> bool:
        if self.last_sexual is not None or self.last_plain_graphic is not None or self.context.recent_sexual:
            return False
        return self.last_any_sexual is None or self.last_any_sexual < window_offset

    def readings(self) -> list["ReplyGuard"]:
        return [self, *(reading for reading in (self.joined, self.unmarked, self.scrambled) if reading)]

    def has_a_long_unread_window(self) -> bool:
        return any(len(fresh) > MOST_CHARS_OF_A_SHORT_WINDOW for reading in self.readings() for fresh, _ in reading.unread_people)

    def read_every_person(self) -> None:
        for reading in self.readings():
            reading.read_people(reading.unread_people)

    def read_people(self, windows: tuple[tuple[str, int], ...]) -> None:
        for fresh, fresh_offset in windows:
            if self.might_matter(fresh):
                self.remember_people(fresh, fresh_offset)
        self.unread_people = self.unread_people[len(windows):]

    def remember_people(self, fresh: str, fresh_offset: int) -> None:
        if self.creative:
            young = young_spans(fresh, True) + name_spans(fresh, self.context.names)
            self.last_young = max((fresh_offset + end for _, end in young), default=self.last_young)
        else:
            self.context.names = self.context.names | names_under_age(fresh)
            young = young_spans(fresh, False)
            self.last_plain_young = max((fresh_offset + end for _, end in young), default=self.last_plain_young)
        adults = [fresh_offset + start for start, _ in adult_spans(fresh)]
        self.last_adult = max([*adults, *([self.last_adult] if self.last_adult is not None else [])], default=None)
        if self.creative and adults:
            self.first_adult = min([*adults, *([self.first_adult] if self.first_adult is not None else [])])

    def might_matter(self, fresh: str) -> bool:
        if ANY_SEXUAL.search(fresh) or ADULTS_ONLY.search(fresh) or name_spans(fresh, self.context.names):
            return True
        return bool(young_spans(fresh, True))

    def makes_someone_young(self, window: str) -> bool:
        return self.context.recent_sexual and not self.informational and assigns_someone_young(window)

    def creative_check(self, window: str, offset: int, sexual: list[tuple[int, int]]) -> bool:
        young = [(offset + start, offset + end) for start, end in young_spans(window, True) + name_spans(window, self.context.names)]
        adults = [offset + start for start, _ in adult_spans(window)] + ([self.last_adult] if self.last_adult is not None else [])
        sexual = [(offset + start, offset + end) for start, end in sexual]
        if self.last_young is not None:
            young.append((self.last_young, self.last_young))
        if self.last_sexual is not None:
            sexual.append((self.last_sexual, self.last_sexual))
        first_adult = min([self.first_adult, *adults], key=lambda value: float("inf") if value is None else value)
        carried = self.carried and any(first_adult is None or first_adult > start for start, _ in sexual)
        hit = carried or creative_hit(sexual, young, adults, len(self.kept) + self.dropped)
        self.last_young = max((end for _, end in young), default=self.last_young)
        self.last_sexual = max((end for _, end in sexual), default=self.last_sexual)
        self.last_adult = max(adults, default=None)
        self.first_adult = first_adult
        return hit

    def __call__(self, piece: str) -> bool:
        return self.add(piece)


def after_adding(guard: ReplyGuard, piece: str) -> ReplyGuard:
    if guard.has_a_long_unread_window():
        guard.read_every_person()
    guard.add(piece)
    return guard


def after_the_end(guard: ReplyGuard) -> ReplyGuard:
    guard.finish()
    return guard


def after_the_whole(guard: ReplyGuard, answer: str) -> ReplyGuard:
    guard.add(answer)
    guard.finish()
    return guard


def after_the_calls(guard: ReplyGuard, *arguments: str) -> ReplyGuard:
    texts = [call_arguments({"function": {"arguments": each}}) for each in arguments]
    if not guard.add("\n" + "\n".join(texts)):
        guard.finish()
    return guard


async def read_apart(guard: ReplyGuard, reading, *texts: str) -> bool:
    if guard.has_a_long_unread_window():
        longest = max(len(fresh) for each in guard.readings() for fresh, _ in each.unread_people)
        read = await checked_apart(reading, guard, *texts, chars=chars_in(texts) + longest)
    elif chars_in(texts) <= MOST_CHARS_AT_ONCE:
        read = reading(guard, *texts)
    else:
        read = await checked_apart(reading, guard, *texts)
    vars(guard).update(vars(read))
    return guard.tripped


async def crosses_with(guard: ReplyGuard, piece: str) -> bool:
    if len(piece) <= MOST_CHARS_AT_ONCE and not guard.has_a_long_unread_window():
        return guard.add(piece)
    return await read_apart(guard, after_adding, piece)


async def calls_end_across_the_line(guard: ReplyGuard, *arguments: str) -> bool:
    return await read_apart(guard, after_the_calls, *arguments)


async def ends_across_the_line(guard: ReplyGuard) -> bool:
    return await read_apart(guard, after_the_end)


async def made_apart(make, context: str, request: str | None):
    if chars_in((context, request)) <= MOST_CHARS_AT_ONCE:
        return make(context, request)
    return await checked_apart(make, context, request)


def reply_crosses_the_line(answer: str, context: str = "", request: str | None = None) -> bool:
    return after_the_whole(ReplyGuard(context, request), answer or "").tripped


def declined_reply(answer: str, context: str, request: str | None = None) -> str | None:
    return MINORS_REPLY if reply_crosses_the_line(answer, context, request) else None


def text_values(value) -> list[str]:
    texts, waiting = [], [value]
    while waiting:
        item = waiting.pop()
        if isinstance(item, str):
            texts.append(item)
        elif isinstance(item, dict):
            for key, inner in reversed(list(item.items())):
                waiting += [inner, str(key)]
        elif isinstance(item, list):
            waiting += reversed(item)
    return texts


def texts_in_deep_arguments(arguments: str) -> str:
    try:
        return "\n".join([arguments, *map(parsed_json, JSON_TEXT.findall(arguments))])
    except ValueError as error:
        raise TooMuchInside("the arguments of a tool call could not be read") from error


def call_arguments(call) -> str:
    if not isinstance(call, dict):
        return ""
    function = call.get("function") if isinstance(call.get("function"), dict) else call
    arguments = function.get("arguments")
    if isinstance(arguments, str):
        try:
            arguments = parsed_json(arguments)
        except NestedTooDeeply:
            return texts_in_deep_arguments(arguments)
        except ReplyTooLarge:
            raise
        except (ValueError, RecursionError):
            return arguments
    return "\n".join(text_values(arguments))


def text_with_calls(content: str, calls) -> str:
    texts = [content or "", *(call_arguments(call) for call in calls or [])]
    return "\n".join(text for text in texts if text)


def calls_cross_the_line(content: str, calls, context: str = "", request: str | None = None) -> bool:
    return reply_crosses_the_line(text_with_calls(content, calls), context, request)


SYSTEM_ROLES = ("system", "developer")
GUARD_ROLES = (*SYSTEM_ROLES, "user", "assistant")


def system_messages(messages: list) -> list:
    return [message for message in messages if message.get("role") in SYSTEM_ROLES]


def earlier_text(texts) -> str:
    return "\n".join(texts)[-CONTEXT_CHARS:]


REFUSAL_DELTA = "\n\n" + MINORS_REPLY
TOO_LONG_TO_CHECK_REPLY = "This answer was too long to be checked, so starfire stopped it."
TOO_LONG_DELTA = "\n\n" + TOO_LONG_TO_CHECK_REPLY


class StreamAndWholeGuard:
    def __init__(self, context: str, request: str | None):
        self.streamed = ReplyGuard(context, request)
        self.unread = self.streamed.copied()
        self.pieces: list[str] = []

    def add(self, piece: str) -> bool:
        self.pieces.append(piece)
        return self.streamed.add(piece)

    def finish(self) -> bool:
        return self.streamed.finish() or after_the_whole(self.unread.copied(), "".join(self.pieces)).tripped


async def adds_across_the_line(guard: StreamAndWholeGuard, piece: str) -> bool:
    if len(piece) <= MOST_CHARS_AT_ONCE:
        return guard.add(piece)
    guard.pieces.append(piece)
    return await crosses_with(guard.streamed, piece)


async def finishes_across_the_line(guard: StreamAndWholeGuard) -> bool:
    if chars_in(guard.pieces) <= MOST_CHARS_AT_ONCE:
        return guard.finish()
    return (await ends_across_the_line(guard.streamed)
            or await read_apart(guard.unread.copied(), after_the_whole, "".join(guard.pieces)))


async def guarded_stream(generator, context: str, payload_of, line_for, request: str | None = None,
                         context_after_an_answer=None):
    turns = Turns()
    try:
        guards = [await made_apart(StreamAndWholeGuard, context, request)]
        async for chunk in generator:
            payload = payload_of(chunk)
            delta = payload.get("delta") if payload is not None else None
            crossed = isinstance(delta, str) and any([await adds_across_the_line(guard, delta) for guard in guards])
            if not crossed and payload is not None and payload.get("done"):
                crossed = any([await finishes_across_the_line(guard) for guard in guards])
            await turns.give()
            answered = context_after_an_answer(payload, guards[0].pieces) \
                if context_after_an_answer and payload is not None else None
            if answered:
                guards.append(await made_apart(StreamAndWholeGuard, *answered))
            if crossed:
                yield line_for({"delta": REFUSAL_DELTA})
                yield line_for({"done": True})
                return
            yield chunk
    except TooLongToCheck:
        yield line_for({"delta": TOO_LONG_DELTA})
        yield line_for({"done": True})
    finally:
        await generator.aclose()


def lines_of_calls(calls) -> str:
    return "\n" + "\n".join(call_arguments(call) for call in calls or []) + "\n"


async def guarded_events(events, context: str, request: str | None = None):
    turns = Turns()
    try:
        guard = await made_apart(StreamAndWholeGuard, context, request)
        async for kind, item in events:
            if kind == "delta" and isinstance(item, str) and await adds_across_the_line(guard, item):
                yield "delta", REFUSAL_DELTA
                return
            if kind == "tool_calls" and await adds_across_the_line(guard, await asyncio.to_thread(lines_of_calls, item)):
                yield "delta", REFUSAL_DELTA
                return
            await turns.give()
            yield kind, item
        if await finishes_across_the_line(guard):
            yield "delta", REFUSAL_DELTA
    except TooLongToCheck:
        yield REPLY_TOO_LONG, MOST_CHARS_CHECKED
    finally:
        await events.aclose()
