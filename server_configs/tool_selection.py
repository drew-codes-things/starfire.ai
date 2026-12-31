from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field

from atomic_io import atomic_write_json, holds_file_lock, read_json_store

SETTINGS_FILE = "tool_selection.json"
LOADER_NAME = "load_tools"
MCP_TOOL_PREFIX = "mcp__"
CORE_TOOLS = ("search_web", "manage_memory")
MCP_NAMES_SHOWN = 8
MCP_NAME_CHARS = 64
MAX_FREE_LOADING_ROUNDS = 3
MOST_WORDS_READ = 50_000
TURNS_A_LOADED_GROUP_STAYS = 2


@dataclass(frozen=True)
class Group:
    name: str
    purpose: str
    tools: tuple[str, ...]
    asked_by: tuple[str, ...]


def _group(name: str, purpose: str, tools: tuple[str, ...], *asked_by: str) -> Group:
    return Group(name, purpose, tools, asked_by)


WEB_ADDRESS = r"https?://|\bwww\.|\b[\w-]{1,63}\.(com|org|net|io|dev|co\.uk|edu|gov)\b"
CODE_FILE_NAME = (r"\.(py|js|mjs|ts|tsx|jsx|go|rs|java|kt|c|h|cpp|hpp|cs|rb|php|sh|ps1|sql|html|css|json|ya?ml|toml|"
                  r"ini|cfg|conf|env|log)\b")

OPEN_A_THING = r"\bopen\b(?! (issues?|prs?|pull requests?|tickets?|questions?|items?|source)\b)"

WHAT_THEY_WROTE = r"\b(did|have|had) i (ever )?(write|written|wrote|jot\w*|note)\b|\bi (wrote|jotted)\b"
SPACE_ON_A_DISK = (r"\b(free|disk|storage) space\b|\bspace\b.{0,30}\b(left|free)\b|"
                   r"\b(out|low) (of|on) (disk )?space\b")

GROUPS = (
    _group("documents", "search the user's uploaded documents", ("search_documents",),
           r"\bdoc(s|uments?)?\b", r"\bupload(s|ed)?\b", r"\bmy (files?|papers|pdfs?|library|knowledge)\b",
           r"\bknowledge\b", r"\bpdfs?\b", r"\b(contract|manual|handbook|lease|policy|warranty|invoice|receipt|"
           r"syllabus|transcript|minutes)s?\b", r"\baccording to\b",
           r"\b(paperwork|agreement|tenancy|insurance)\b",
           r"\b(i (gave|sent|shared with) you|attached)\b", WHAT_THEY_WROTE),
    _group("notes", "notes, to-do lists and checklists", ("manage_notes",),
           r"\bnotes?\b", r"\bto[ -]?dos?\b", r"\bcheck ?lists?\b", r"\b(shopping|grocery|groceries|packing|wish|"
           r"bucket|reading) ?(list)?\b", r"\b(my|the|a) (\w+ )?list\b", r"\bjot\b", r"\bwrite (this|that|it) down\b",
           r"\bremind(er)?s?\b", r"\b(don'?t|do not) (let me )?forget\b", r"\bdue\b", r"\btick (it |that )?off\b",
           r"\bcross (it |that )?off\b",
           r"\bwr(ite|ote|itten)\b.{0,80}\bdown\b",
           r"\b(diary|journal|note to self)\b", WHAT_THEY_WROTE),
    _group("tasks", "scheduled and repeating tasks", ("manage_tasks",),
           r"\bremind(er)?s?\b", r"\bschedul\w*", r"\bevery ?(day|morning|evening|night|week|month|hour|weekday|"
           r"monday|tuesday|wednesday|thursday|friday|saturday|sunday|\d+ ?(minutes?|hours?|days?))\b",
           r"\b(daily|weekly|monthly|hourly|nightly|recurring|cron|automat\w*)\b", r"\beach (day|morning|week)\b",
           r"\btasks?\b", r"\b(tomorrow|tonight|next week|later|monday|friday)\b.{0,80}\b(at \d|send|check|tell|ping)\b",
           r"\bat \d{1,2}(:\d\d)? ?([ap]\.?m\b)", r"\bin \d+ (minutes?|hours?|days?)\b", r"\b(alarm|timer)\b",
           r"\b(nudge|ping|wake) me\b",
           r"\bnext (week|month|year)\b"),
    _group("email", "read, search and send email", ("manage_email",),
           r"\be-?mail\w*", r"\b(g?mail|inbox|outlook|unread|newsletters?|spam)\b", r"[\w.+-]{1,64}@[\w-]{1,63}\.\w+",
           r"\breply (to|back)\b", r"\bwrite (back )?to\b", r"\bsend\b.{0,80}\bto\b", r"\bmessage from\b",
           r"\b(did|has|have) \w+ (written|write|replied|reply|answered|answer|got back|get back|sent|send)\b",
           r"\bheard (back )?from\b", r"\b(anything|something|news) from\b",
           r"\bmessag(e|es|ed|ing)\b",
           r"\b(unsubscribe|archive)\b",
           r"\b(tell|text|ask) (?-i:[A-Z])\w+\b",
           r"\bshoot \w+ a\b",
           r"\bdrop \w+ a (line|note)\b"),
    _group("research", "research a question across many web pages and write a cited report", ("deep_research",),
           r"\bresearch\w*", r"\binvestigat\w+", r"\bdeep[ -]dive\b", r"\bin[ -]depth\b", r"\bthorough\w*",
           r"\breport (on|about)\b", r"\blook into\b", r"\bsources\b", r"\bliterature\b",
           r"\bcomprehensive\b", r"\bpros and cons\b", r"https?://",
           r"\b(dig into|evidence|study|analy[sz]e|analysis|compare)\b"),
    _group("images", "find a picture on the web or make a new one", ("generate_image", "find_image"),
           r"\b(images?|pictures?|photos?|pics?|photograph\w*|drawing|painting|artwork|illustrat\w+|logo|wallpaper|"
           r"icon|avatar|poster|meme|sketch|portrait|banner|thumbnail|diagram|infographic)s?\b",
           r"\b(draw|paint)\b", r"\b(what|how) (does|do) .{1,80} look( like)?\b", r"\bshow me (a|an|some|what)\b",
           r"\bsee what\b.{0,80}\b(is|are)\b",
           r"\bbirthday card\b"),
    _group("audio", "turn text into spoken audio", ("generate_audio",),
           r"\b(audio|speech|voice|mp3|wav|tts|narrat\w+|podcast|voiceover)\b", r"\btext[ -]to[ -]speech\b",
           r"\b(read|say|speak)\b.{0,80}\b(aloud|out loud|out)\b", r"\bread (it|this|that) to me\b",
           r"\bpronounc\w+", r"\bspoken\b",
           r"\b(record|recording)\b"),
    _group("video", "make a video", ("generate_video",),
           r"\b(video|animation|animate[ds]?|movie|gif|footage|timelapse)s?\b", r"\b(short|video) clip\b",
           r"\bclips?\b"),
    _group("export", "make a downloadable file (pdf, docx, md, txt)", ("generate_document",),
           r"\b(pdf|docx|markdown|download\w*|export\w*|printable|spreadsheet)\b", r"\bword (doc(ument)?|file)\b",
           r"\.(md|txt|docx|pdf)\b", r"\bas a (file|document|doc)\b", r"\b(save|put|turn|make|create|generate|give)\b"
           r".{0,80}\b(a |the |into )(\w+ )?(file|document|handout)\b", r"\b(cv|resume|cover letter|flyer)\b"),
    _group("code", "edit files and run shell commands on the server", ("edit_file", "run_shell"),
           CODE_FILE_NAME, r"\b(files?|folders?|director(y|ies)|shell|terminal|command( line)?|script|execute|"
           r"install\w*|server|code|codebase|repo(sitory)?|git|disk|process(es)?|logs?|port|compile|build|tests?|bug|"
           r"npm|pip|docker|bash|powershell|python|node|config|cpu|ram|memory usage|uptime|service|restart)\b",
           r"\brun\b", r"\bedit\b", r"\brefactor\w*",
           r"\b(drive|storage|nginx|database|website is)\b",
           r"\bis \w+ (still )?(up|running|down)\b", SPACE_ON_A_DISK),
    _group("github", "GitHub issues, pull requests and repositories through gh", ("github_cli",),
           r"\bgit ?hub\b", r"\bgh\b", r"\bpull requests?\b", r"\bprs?\b", r"\bissues?\b", r"\brepo(sitor(y|ies))?s?\b",
           r"\b(commits?|releases?|merge[ds]?|branch(es)?|fork(ed)?|ci|workflow runs?|milestones?)\b",
           r"\b(star(red|s)?|tickets?|tracker|my project)\b"),
    _group("screen", "look at what is on the user's screen", ("look_at_screen",),
           r"\bscreen ?(shot)?s?\b", r"\b(monitor|display|window)\b", r"\blook(ing)? at\b",
           r"\b(can|do) you see\b", r"\bsee (this|that|what)\b", r"\bwhat am i\b", r"\bon my (pc|computer|desktop)\b",
           r"\b(popup|pop[ -]up)\b",
           r"\b(check|read) what\b.{0,80}\bsays\b",
           r"\bshowing\b"),
    _group("browser", "open a web page in the user's browser", ("open_in_browser",),
           WEB_ADDRESS, r"\b(browser|firefox|chrome|edge|safari|brave|opera|vivaldi|youtube|tab|website|webpage|"
           r"link|url)\b", OPEN_A_THING, r"\bpull up\b", r"\bgo to\b", r"\bbring up\b",
           r"\bsite\b"),
    _group("control", "open apps, click and type on the user's PC", ("control_my_pc",),
           r"\b(click|scroll|press|launch|mouse|keyboard|desktop|taskbar)\w*", OPEN_A_THING, r"\bclose\b",
           r"\bdrag(s|ged|ging)?\b",
           r"\btype\b", r"\bswitch to\b", r"\bon my (pc|computer|machine|laptop)\b", r"\bcontrol\b",
           r"\b(discord|spotify|steam|notepad|explorer|slack|obs|calculator|vs ?code|blender|unity)\b",
           r"\b(play|pause|skip|mute|volume)\b", r"\bapps?\b", r"\bstart (up )?(the |my )?\w+$",
           r"\b(minimi[sz]e|maximi[sz]e|fill (in|out))\b",
           r"\bturn (it|that|the \w+) (up|down)\b",
           r"\bbring\b.{0,80}\b(front|up)\b"),
)

_RULES = {group.name: re.compile("|".join(group.asked_by), re.IGNORECASE | re.MULTILINE) for group in GROUPS}

ATTACHMENT_GROUPS = {"image": "images", "audio": "audio", "video": "video"}
FILE_OPENING_START = '<file name="'
FILE_OPENING = re.compile(FILE_OPENING_START + r'([^"\n]*)">\n')
FILE_CLOSING = "\n</file>"

ENGLISH_WORDS = frozenset("""
about add after again all also and animate any anything
are around ask back be because been before being best better but buy bye call cannot check clear click close continue cool copy could create date day delete did does done down draw edit
even ever every explain export fine find first fix for from fun get give go good got great had has have hello hi
morning evening goodnight help her here hey him his how if into it its just keep know last launch let like list look make many mean more most move much
must mute my need new next nice not now off ok okay one only open our out over pause pay perfect play please press put
rather read really remember remind remove rename reply research right run same save say schedule scroll search see send
set she should show some something sorry start stop summarize sure take tell than thank thanks that the their them then
there these they thing think this those time today tomorrow tonight too translate try turn two type up us use very want
way we weather week well were what when where which who why will with without work would write wrong yes yesterday yet
you your yep yeah nope thx pls
""".split())
FOREIGN_WORDS = frozenset("""
ab aber abre auch auf aus avec bei bir bitte bonjour com como con dan dans das de del dem den der des dit een eine
einen einem el ella en est et eu fur gracias hallo het hola ich ik il ist je kan le les los maar mais maila med mein
meine meu mi mij mit mon moi nao nicht och og ou oui par para pas pero por pour que quoi sie sil som sont sur tu uma una
und une van voor voce wie wil wyslij zijn zu jest nie czy che ciao grazie sono mio mia oggi domani heute morgen
aujourd demain hoy manana
""".split())
WEB_OR_MAIL = re.compile(r"(https?://|www\.)\S+|[\w.+-]{1,64}@[\w-]{1,63}\.\w+|\b[\w-]{1,63}\.(com|org|net|io|dev|uk|edu|gov)\b")
WORD = re.compile(r"[^\W\d_]+")


SMALL_TALK = re.compile(
    r"^\W*(hi|hello|hey|thanks?|thank you|ok(ay)?|yes|yeah|yep|no|nope|sure|great|cool|nice|good|perfect|lovely|"
    r"sorry|bye|continue|go on|please continue|remember|search (the web|online|for)|look up|explain|define|describe|"
    r"translate|tell me (a|about|how|why|what)|can you (explain|help me (think|understand|decide))|"
    r"help me (think|understand|decide)|give me (a|an|some) (recipe|idea|example|suggestion|joke|tip)|"
    r"write (me )?(a|an) (poem|story|joke|haiku|limerick))\b", re.IGNORECASE)
GENERAL_QUESTION = re.compile(r"^\W*(what|who|why|how|when|where|which|is|are|was|were|does|do you|can a|should)\b",
                              re.IGNORECASE)
ABOUT_THEIR_OWN_THINGS = re.compile(r"\b(i|my|mine|our|we|here|this)\b", re.IGNORECASE)
REFERS_BACK = re.compile(r"\b(it|that|them|those|these|this|one|again|also|too|same|another)\b", re.IGNORECASE)


def _is_just_talk(text: str) -> bool:
    if SMALL_TALK.search(text):
        return True
    return bool(GENERAL_QUESTION.search(text)) and not ABOUT_THEIR_OWN_THINGS.search(text)


def is_unsure_of_the_language(text: str) -> bool:
    words = [word.lower() for word in WORD.findall(WEB_OR_MAIL.sub(" ", text))]
    if not words:
        return False
    if any(not word.isascii() for word in words):
        return True
    return bool(FOREIGN_WORDS.intersection(words)) or not ENGLISH_WORDS.intersection(words)


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


GENERIC_MCP_WORDS = frozenset("""
get set list read write create update delete add remove search find open close run call make new the and for from with
all by of to in on info data item items file files tool tools server mcp api name names id ids value text query send
""".split())


def _mcp_words(label: str, tool_names: list[str]) -> set[str]:
    words = {word for source in (label, *tool_names) for word in re.split(r"[\W_]+", source.lower())}
    return {word for word in words if len(word) > 2 and word not in GENERIC_MCP_WORDS}


def _names_any_of(words: set[str], text: str) -> bool:
    return any(re.search(rf"\b{re.escape(word.rstrip('s'))}s?\b", text, re.IGNORECASE) for word in words)


def _reads_web_pages(tool_names: list[str]) -> bool:
    return any(part in name.lower() for name in tool_names for part in ("fetch", "browse", "url", "navigate", "scrape"))


@dataclass
class Request:
    words: list[str] = field(default_factory=list)
    attachment_kinds: set[str] = field(default_factory=set)
    used: set[str] = field(default_factory=set)
    switched_on: set[str] = field(default_factory=set)
    mcp_labels: dict[str, str] = field(default_factory=dict)
    ran: set[str] = field(default_factory=set)
    turn_key: str = ""
    kept: set[str] = field(default_factory=set)
    loaded_by_model: set[str] = field(default_factory=set)


def user_words(messages: list[dict]) -> list[str]:
    return [message["content"] for message in messages
            if message.get("role") == "user" and isinstance(message.get("content"), str)]


def turn_keys(messages: list[dict], answered: frozenset[tuple[str, str]] = frozenset()) -> list[str]:
    keys, reply_before = [], ""
    for message in messages:
        content = message.get("content")
        if message.get("role") == "assistant":
            reply_before = content
        elif message.get("role") == "user" and isinstance(content, str) and (reply_before, content) not in answered:
            keys.append(hashlib.sha256(json.dumps([reply_before, content]).encode()).hexdigest())
    return keys


def _name_of(schema: dict) -> str:
    return schema["function"]["name"]


def _server_of(tool_name: str) -> str:
    return tool_name.split("__", 2)[1]


def _shown(name: str) -> str:
    spaced = " ".join(name.split())
    return "".join(character for character in spaced if character.isprintable())[:MCP_NAME_CHARS]


def _mcp_groups(schemas: list[dict], labels: dict[str, str]) -> list[Group]:
    by_server: dict[str, list[str]] = {}
    for schema in schemas:
        name = _name_of(schema)
        if name.startswith(MCP_TOOL_PREFIX):
            by_server.setdefault(_server_of(name), []).append(name)
    groups, taken = [], set()
    for server_id in sorted(by_server):
        label = _shown(labels.get(server_id) or server_id)
        key = "mcp_" + (_slug(label) or _slug(server_id))
        while key in taken:
            key = f"{key}_{_slug(server_id)}"
        taken.add(key)
        short_names = [_shown(name.split("__", 2)[2]) for name in by_server[server_id]]
        shown = ", ".join(short_names[:MCP_NAMES_SHOWN]) + (", ..." if len(short_names) > MCP_NAMES_SHOWN else "")
        groups.append(Group(key, f"MCP server {label}: {shown}", tuple(by_server[server_id]), ()))
    return groups


def _mcp_is_asked_for(group: Group, request: Request, text: str) -> bool:
    server_id = _server_of(group.tools[0])
    short_names = [name.split("__", 2)[2] for name in group.tools]
    if re.search(WEB_ADDRESS, text, re.IGNORECASE) and _reads_web_pages(short_names):
        return True
    return _names_any_of(_mcp_words(request.mcp_labels.get(server_id, ""), short_names), text)


def _named_in(groups: list[Group], request: Request, text: str) -> set[str]:
    return {group.name for group in groups
            if (_mcp_is_asked_for(group, request, text) if group.name.startswith("mcp_")
                else _RULES[group.name].search(text))}


def split_attached_files(content: str) -> tuple[str, list[str]]:
    typed, file_names, read_to = [], [], 0
    for opening in FILE_OPENING.finditer(content):
        next_opening = content.find(FILE_OPENING_START, opening.end())
        closing = content.find(FILE_CLOSING, opening.end(), next_opening if next_opening >= 0 else len(content))
        if closing >= 0:
            typed.append(content[read_to:opening.start()])
            file_names.append(opening.group(1))
            read_to = closing + len(FILE_CLOSING)
    typed.append(content[read_to:])
    return " ".join(typed), file_names


def _asked_by_words(groups: list[Group], request: Request, messages: list[tuple[str, list[str]]]) -> set[str]:
    everything = {group.name for group in groups}
    if sum(len(typed) for typed, _ in messages) > MOST_WORDS_READ:
        return everything
    asked: set[str] = set()
    has_context = bool(request.used)
    for typed, file_names in messages:
        if is_unsure_of_the_language(typed):
            return everything
        named = _named_in(groups, request, typed)
        follows_on = has_context and REFERS_BACK.search(typed)
        if typed.strip() and not (named or file_names or follows_on or _is_just_talk(typed)):
            return everything
        has_context = has_context or bool(named)
        asked |= named
    return asked


def _asked_groups(groups: list[Group], request: Request) -> set[str]:
    messages = [split_attached_files(words) for words in request.words]
    file_names = [name for _, names in messages for name in names]
    asked = _asked_by_words(groups, request, messages)
    asked |= {ATTACHMENT_GROUPS[kind] for kind in request.attachment_kinds if kind in ATTACHMENT_GROUPS}
    if file_names:
        asked.add("export")
    if any(re.search(CODE_FILE_NAME, name, re.IGNORECASE) for name in file_names):
        asked.add("code")
    wanted_tools = request.used | request.switched_on
    for group in groups:
        switched_on_server = group.name.startswith("mcp_") and _server_of(group.tools[0]) in request.switched_on
        if switched_on_server or group.name in request.kept or wanted_tools.intersection(group.tools):
            asked.add(group.name)
    return asked


def _loader(left_out: list[Group]) -> dict:
    listed = "; ".join(f"{group.name} ({group.purpose})" for group in left_out)
    return {"type": "function", "function": {
        "name": LOADER_NAME,
        "description": ("Get more of the tools this chat may use; they are ready in this same reply. Not loaded yet: "
                        f"{listed}. Call this before saying you cannot do something."),
        "parameters": {"type": "object",
                       "properties": {"groups": {"type": "array",
                                                 "items": {"type": "string",
                                                           "enum": [group.name for group in left_out]}}},
                       "required": ["groups"]},
    }}


def _requested_names(arguments) -> list[str]:
    groups = arguments.get("groups") if isinstance(arguments, dict) else None
    if isinstance(groups, str):
        groups = [groups]
    return [name for name in groups if isinstance(name, str)] if isinstance(groups, list) else []


class Selection:

    def __init__(self, schemas: list[dict], request: Request):
        self.request = request
        self.full = list(schemas)
        self._by_name = {_name_of(schema): schema for schema in schemas}
        builtin = [Group(g.name, g.purpose, tuple(name for name in g.tools if name in self._by_name), g.asked_by)
                   for g in GROUPS]
        self.groups = [group for group in builtin if group.tools] + _mcp_groups(schemas, request.mcp_labels)
        self.loaded = _asked_groups(self.groups, request)

    def _left_out(self) -> list[Group]:
        return [group for group in self.groups if group.name not in self.loaded]

    def _ordered(self, groups: list[Group]) -> list[dict]:
        grouped = {name for group in self.groups for name in group.tools}
        first = [name for name in CORE_TOOLS if name in self._by_name]
        always = first + sorted(name for name in self._by_name if name not in grouped and name not in first)
        return [self._by_name[name] for name in always + [name for group in groups for name in group.tools]]

    def tools(self) -> list[dict]:
        left_out = self._left_out()
        if left_out:
            chosen = self._ordered([group for group in self.groups if group.name in self.loaded])
            chosen.append(_loader(left_out))
            if len(json.dumps(chosen)) < len(json.dumps(self.full)):
                return chosen
        return self._ordered(self.groups)

    def _new_names(self, arguments) -> set[str]:
        left_out = {group.name for group in self._left_out()}
        return left_out.intersection(_requested_names(arguments))

    def would_only_load(self, calls: list[dict]) -> bool:
        return all(call["name"] == LOADER_NAME for call in calls) \
            and any(self._new_names(call["arguments"]) for call in calls)

    def load(self, arguments) -> str:
        requested = _requested_names(arguments)
        known = {group.name for group in self.groups}
        unknown = [name for name in requested if name not in known]
        new = self._new_names(arguments)
        self.loaded |= new
        self.request.loaded_by_model |= new
        if not requested or unknown:
            available = ", ".join(group.name for group in self._left_out()) or "none"
            return (f"error: name groups from this list: {available}"
                    + (f"; loaded {', '.join(sorted(new))}" if new else ""))
        ready = [name for group in self.groups if group.name in requested for name in group.tools]
        return f"loaded. These tools are ready now: {', '.join(ready)}"

    def load_everything(self) -> None:
        self.loaded = {group.name for group in self.groups}

    def note_used(self, tool_name: str) -> None:
        if tool_name not in self._by_name:
            return
        self.request.ran.add(tool_name)
        self.loaded |= {group.name for group in self.groups if tool_name in group.tools}


class ToolSelectionStore:

    def __init__(self, data_dir: str):
        self.path = os.path.join(data_dir, SETTINGS_FILE)

    def only_needed(self) -> bool:
        raw = read_json_store(self.path, dict) or {}
        return raw.get("only_needed") is not False

    @holds_file_lock()
    def set_only_needed(self, only_needed: bool) -> bool:
        atomic_write_json(self.path, {"only_needed": only_needed})
        return only_needed
