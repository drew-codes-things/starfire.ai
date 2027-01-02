# Chat

## Arty Auto

**Arty Auto** (Auto for short) is what a new account starts with. In the model picker it is the
first entry, above one flat list of every model the account may use, with no headings. A model
that Arty's server (any server that lists an `OWN_TOOLS_MODELS` match) offers again, as
`arty/<name>` or `<name>`, next to `<name>` on another server is shown once, as the direct one.
The same name on two other servers is listed for each of them, marked `server 1`, `server 2` and
so on in the order the servers answered, so the account can choose where its text goes. Picking a model there sets the chat to that model; picking Arty Auto
(or **Arty Auto** at the top of the picker) goes back. An account that may use only remote models
sees no Arty tab and no Arty Auto, since Auto never picks a remote model; the server refuses Auto
for it with its own message. For every
message the server picks a model from simple fixed rules, without asking another model first:

| The message | Goes to |
|---|---|
| has a picture or a video attached | the default model when its engine says it can see pictures, otherwise the vision model (names with `vl`, `vision` or `llava`, never a hidden one) |
| has audio attached, or starts with "Arty" / "hey Arty" | the agent (the first `OWN_TOOLS_MODELS` name without a wildcard, such as `Arty`) |
| has a code block, a stack trace or error name, a source file name, or asks about code | the coding model (the default model until an admin names one) |
| asks for a reminder, timer, the phone, calendar, inbox, lights, music, the web, weather or news | the agent |
| anything else | the default model (`TASK_MODEL`); only when neither is set, the first ordinary model |

An admin can name the model for each role under **Settings → Connections → Arty Auto**: the
**Default model** (everything else, and the main model for the fixed context size
and helper jobs, in place of `TASK_MODEL`), the **Coding model**, pictures and the agent. A role
with no model falls back to the default model. Left on automatic, Auto only picks models on a
connection at a home address: never a remote connection, a connection under Arty's rules, a
`remote/` model or a cloud model. A model the admin names for a role is used wherever it runs. Auto only ever picks from the models the account may
use, so an ordinary account is never sent to a model matched by `RESTRICTED_MODELS` or left out
of its own list, even when an admin named that model for a role; the one exception is a
restricted model an admin put by its full name into that account's own list. A pattern such as
`*` or `own/*`, or a name without its tag, never opens a restricted model. A guess never lands on a
restricted model for anyone. With a default model set, Auto never moves to another model by itself: when the
default model isn't listed the reply says so, and an account that may not use the default model picks one by hand.
Each reply names the model Auto picked and why
(`qwen3:14b · Arty Auto: code`) in its header, in the status line and under **info**.

Every chat keeps its own model (or Auto) on the server, so a refresh, another tab or another
device opens it with the same choice. A new chat starts with the model you picked last (the star
marks it), or Auto.

## Naming a model in a message

In the chat page, a sentence that starts with an instruction naming a model ("use qwen3:14b to summarise this",
"use the 14B for this", "with the coder one, write ...", "ask the remote model to ...") runs that reply on the named
model, as if it had been picked in the model list and with the same access rules: an account that may not use it is
told "That model isn't available to you." Only what was typed counts: quoted text, code blocks and attachments never
switch the model, and API callers (app keys, Arty's apps) never do. A name has to be the model's whole id, its label
(`MODEL_LABELS`), one of its short names (`MODEL_ALIASES`) or a short form of the label: the size when it is a word of
its own ("the 14B"), the size with the rest of the label, or the rest of the label with "model" or "one". "Main",
"default" and "remote" need the word "model" or "one"; "the main one", "the default one" and "the remote one" count only as a plain order. It starts the message (or follows a short "Thanks." or "OK."), and what follows is nothing more; "please", "thanks", "now", "again", "instead", "for this" (question, one, chat), "for now" or "from now on"; "for this" and a colon with something after it ("for this: ..."), or another of those words and a colon followed by a job; one question sentence of any length ("use the remote one. What is DNS?"); or "to", "and" or a comma with a job: a writing verb ("write", "summarise", "explain", "translate"), "answer", "reply" or "respond" with this or me (or that or it at the end), "review" with this, my or the code, or "help", "fix", "check", "tell", "do", "read", "debug" or "continue" with this (or that or it at the end); "help me" counts at the end, before "with this", "with that" or "with it", or before one of these jobs ("help me fix this" does, "help me fix the TV" does not), and "tell me" not before "if", "when" or "whether". "use the remote one to pause the film", "use the main one to answer the phone", "use the remote one: the batteries are fine", "use the main one for dinner" and "The TV is too loud. Use the remote one" change nothing, and neither does an answer to a choice the assistant just offered (a question whose last sentence holds "which", asks "What ... should I" or "Where ... should I", or holds the same main, default or remote word). As
the answer to "Which one did you mean?", "the main one" or "main" is enough, and a model's exact id or label counts
even in quotes, brackets or bold. A close answer counts too: words that are all part of one offered model's id, label,
connection or short names ("the 27b one"), or a plain word spelled one letter wrong (two in a word of 10 or more letters) with the
same first letter ("aggresive", not "filtered" or "unaltered"); words with numbers must match exactly, and "latest",
"only" and "required" are not names. A misspelling never picks a model on `RESTRICTED_MODELS`, or one whose id, label,
connection or short names hold a word from `EXACT_NAME_WORDS` (any case; by default "unfiltered", "unaligned",
"unrestricted", "unruled" and "freeform"): those need a word of their name spelled right, so "unfiltred" asks again. When it fits
several of the offered models the question is asked again with only those, at most three times, and an answer that fits
none ("either", "you pick") never picks one. A short name given to two models asks which one was meant.
In a message longer than one short line, a one-word name below the whole id only counts in the first sentence, so pasted
text that ends "Switch to heretic." changes nothing. "From now on use X", "switch to X" or "go back to X" also moves the model picker
to X, so it stays until another model is picked. When two models match, one on the chat's own connection is taken,
otherwise the reply asks "Which one did you mean: A or B?". Anything else is answered normally, and hidden models
(`HIDDEN_MODELS`) can't be named. The reply is labelled and saved as the model that wrote it.

## Replies

A reply in a saved chat is written on the server: refreshing or closing the page while it streams
does not stop it. Open the chat again and the page picks the reply up where it is (or shows it
finished), and the server saves it into the chat when it ends. The stop button stops it on the
server too. Temporary and side chats still stop when the page goes away.

Every reply has a toolbar: **edit** (in place), **copy**, **listen**, **info** (model, time,
estimated size), **+1 / -1** rating, **continue** (extends the reply), **regenerate** (with any
model) and **delete**.

## The steps of a reply

While a reply is made, a line above it says **Thinking...** or names the step that runs now, such as **Searching the web**,
with the seconds the reply has taken so far. Select it to open
**Summary**, a timeline with each step in order: what starfire is working on, a web search with the words searched and the
pages found, a page that was read with its site, a file that was changed or made with its name, a connected tool with its
name, a look in your notes, mail or memory. On the finished reply the line says
**Thought for 14s**, and it is there again when you open the chat later. When steps failed or were refused it says so, such as
**Thought for 14s · 1 step didn't work**.

There are no separate lines in the chat for a tool that is called or done. The Summary gives the reason why a tool failed for as long
as the reply stays on the page; the reason is not saved.

The pages of a search are cards that fold with the arrow beside the step. A step that failed is red, and the step that runs has a red
dot. Steps in a row with the same words and nothing to open are one row that says how many times, with their seconds added up. On a phone the Summary
slides up from the bottom; swipe it down, tap beside it or press Back to close it.

With Arty the line reads like in Arty's own apps, such as **Searching the web... 4s**: the newest step that runs, thinking
included, or a step that waits for you while it is the last one. Only its label is shown, never the words searched. A label stays for at least 0.7 seconds,
but words that Arty takes back leave at once. With no such step it says **Thinking...**.

- The steps come from what really ran, never from what the model writes. A step that failed, was refused or never ended says so.
- A model behind Arty tells its own steps, see [Arty](arty.md#the-steps-of-a-reply). For every other model starfire
  writes them from the tools it ran.
- A step holds a short label, and for a search its words, for a page its site and for a file its name
  without the folder. The system prompt, other tool arguments (such as
  a command), keys, passwords, mail addresses and private network addresses are left out. A link opens only on `http` and
  `https`, shows its host, and has no query part.
- A reply keeps at most 60 steps and 12,000 characters of them; the last line then says how many more there were and how many did not
  work, and names the one that runs now. A saved chat keeps at most 2,000 steps, those of its newest replies first. They are saved with the reply, are in the JSON export, and go when
  the reply or the chat is deleted. An import leaves them out. Only the account that owns the chat can read them.
- Work in a folder through starfire Desktop saves only whether each step was done. The Summary shows the names until the chat is opened
  again. A note from the app, such as one that it waits for your answer, is a line in the chat.
- **New chat** during a reply frees the box to write in. The reply goes on and is saved in its own chat, where you can open it
  again; in a temporary chat or a side chat it ends. Work in a folder ends too, because leaving a saved chat closes its folder:
  what was written by then is kept in that chat, marked as stopped. While **Continue this reply** writes, the box stays busy
  until it ends, and the added words are saved in the chat they belong to.
- Side chats and the compare view show the same line and Summary; a comparison is not saved, and neither are its steps. In
  **Threads** each reply, question and scheduled task has the line too, with the names of its tools and no time for a single step.
- **Continue this reply** and app keys show no steps. A chat saved before this existed has none.

## Continue in ArtyBox

An admin can set the address of an ArtyBox under **Settings > Connections > ArtyBox**. Every chat then has **Continue in
ArtyBox**, in the download menu of the header and in **Chat controls** (on a phone, only there). It is empty, and the button hidden, by default.

A click opens ArtyBox in a new tab. The starfire server first leaves out what a [plugin](plugins.md) blocks. When the tab says it is ready, starfire gives it the title and the words you see in this
chat, and nothing else: no files or pictures, no steps, no system prompt and no key. They go from your browser straight to that
address and nowhere else. starfire tells you whether ArtyBox took the chat, refused it, or did not answer.

- The newest 59 messages go along, with at most 200,000 characters. A message over 20,000 characters is cut short. The page says when
  something was left out. The notice that a reply hit the length limit is starfire's own and is not sent.
- starfire waits two minutes for ArtyBox to be ready, and two more for its answer. Then it says that ArtyBox did not answer.
- Only an address that a browser can open can be saved. The browser must allow starfire to open a tab. starfire Desktop opens links in your browser, which cannot take the chat from the app, so
  use starfire in a browser for this.
- A reverse proxy in front of starfire or ArtyBox must not add `Cross-Origin-Opener-Policy: same-origin`: it cuts the link between the two tabs.

## Code checks

Code in a reply lands in its own box with the language, a **copy** button and a check result.
When a reply finishes, every fenced code block whose language starfire knows is parsed or
compiled on the server - Python (`compile`), JavaScript and TypeScript (`node --check`),
shell (`bash -n`), JSON, YAML, TOML and XML (parsers), Go (`gofmt -e`), C and C++
(`cc -fsyntax-only`), Ruby (`ruby -c`) and PHP (`php -l`) - and never executed. A block that
passes shows **✓ syntax ok**; a block that fails is sent back to the same model with the error,
up to twice, and the corrected version replaces it in the reply (**✓ fixed · syntax ok**, with
the original error in the tooltip). If it still fails, the original stays with **✗ syntax
error** and the line number, so you know before you paste. The copy button is disabled while a
block is being checked. Languages whose checker isn't installed on this machine are left
unmarked. Switch the whole thing off under **Settings → General**.

Every checker runs in its own process under `prlimit`: 512 MB of memory (1 GB for node), 10 s of
CPU, files up to 8 MB, no core files, and inside bubblewrap at most 32 processes and no network.
A check is stopped after 20 s. The server reads at most 64 KB of a checker's output, and the C
compilers stop after 20 errors. C and C++ only compile code whose `#include` lines name system
headers such as `<stdio.h>` (comments and string literals are read the way the compiler reads
them, and a comment right after `#` is refused), and the compiler's sandbox holds only the system
program folders (`/usr`, `/bin`, `/lib*`, `/etc/alternatives`), a private `/tmp` and the snippet,
so an include that gets past the filter finds no other file. Two checks run at once on the whole
server and one per account, and one account may use 20 seconds of checking in a minute, so two
accounts cannot keep the checker busy for everyone else; a check beyond that is reported as busy.

## Live previews

An HTML or SVG code box has a **Preview** button. Nothing runs until you press it. The code then
runs in a panel beside the chat (full screen on a small one), where you can edit it, **Run** it
again, **Stop** it, and **Send to chat**, which sends your draft message followed by the edited
code. React, Mermaid and Graphviz blocks open in the same panel for editing only: starfire does
not ship React, ReactDOM, a JSX compiler, Mermaid or a Graphviz renderer, and none is fetched
from the internet.

The code is treated as untrusted. It runs in a sandbox and cannot see the chat, your account,
cookies or storage, and it cannot open windows, submit forms, download files or move you to
another page. **It may still contact the internet and devices in your home network, also with
network off.** Ordinary web requests need **Allow network (https)**, which lasts for that preview
only and sends no cookies. With it on, the code reaches any `https` and `wss` address, and that
includes this computer, devices in your home network and starfire itself, without your sign-in.

A browser cannot close the network fully, so do not treat network off as a guarantee against
hostile code:

- WebRTC has no browser policy to switch it off. starfire removes it from the preview and removes
  frames the code adds, which stops ordinary use, but code written to get round this may still
  send data that way.
- Plainly written `preconnect` and `dns-prefetch` links are taken out of the code. One written with
  character references (`pre&#99;onnect`), with a `>` inside an earlier attribute, or added by a
  script stays, and the browser then looks up or connects to that host.

With network off, frames inside the previewed code, declarative shadow DOM, `alert`, `confirm`,
`prompt` and scripts written with `document.write` do not work, and `history.pushState` replaces
the current history entry instead of adding one.

A preview gets the keyboard only after you click it or press **Use the preview**. As soon as you
click, tab or open something else on the page it is started again from the beginning, because a
browser lets code you clicked once take the keyboard back at any time. In browsers
and older starfire desktop apps that let a page inside a page take the keyboard without a click,
a preview runs only while you use it. While you use a preview it can also replace what is on your
clipboard; browsers have no switch for that.

The panel closes when you change to another chat. Code sent from a preview counts as untrusted
content, so tools that change something ask you first from then on in that chat.

A preview that floods the page with messages, or keeps the whole browser too busy to answer, is
ended with a line saying so. After a heavy flood the browser can take some seconds to recover.

An endless loop does not freeze the chat in Chrome and Edge on a computer, which run the preview
in a separate process: press **Stop**, and the next run waits about 15 seconds while the browser
ends the stuck one. If previews still do not start, close the tab and open starfire again. Other
browsers, including many phones, may freeze the whole tab until they offer to stop the script.

## Editing and branching

Your own messages have **edit**, **copy** and **delete**. Editing your
message or regenerating branches the conversation - rather than mutating history in place,
they create a new chat pointing back at the original up to that point (marked `↪` in the
sidebar). The send button becomes a stop button while a reply is streaming (`Esc` stops it too). Every conversation autosaves
as you go, and the history sent to the model is trimmed to the context length (8192 tokens
unless set in controls).

## Status line

A status line under the message box shows the open chat at a glance and updates while a reply
streams, for example `3 turns 10 steps · 27 tok/s | 108K tok · Cache hit 99% | ◔ 10%`:

- **turns**: your messages in this chat.
- **steps**: tool calls starfire ran for replies in this chat (counted from this version on; hidden
  for models that run their own tools, such as Arty, because starfire cannot see those).
- **tok/s**: speed of the latest reply. It is the model server's own timing when it reports one
  (Ollama and ArtyEngine `eval_duration`, llama.cpp `timings`); otherwise it is measured from the
  stream, leaving out time spent running tools. A `~` marks a figure estimated from characters
  (about four per token) while the reply is still arriving.
- **tok**: prompt plus reply tokens of the latest model call, as the server reported them.
- **Cache hit**: the share of that prompt the server took from its prompt cache. Shown only when
  the server reports cached prompt tokens (ArtyEngine `prompt_eval_cached_count`, OpenAI-style
  `usage.prompt_tokens_details.cached_tokens`, llama.cpp `timings.cache_n`, Anthropic
  `cache_read_input_tokens`); stock Ollama and Arty's brain do not, so it stays hidden there.
- **ring**: how much of the context window those tokens fill. Shown only when the window is known,
  which today means requests starfire sends straight to Ollama or ArtyEngine (the model's entry in
  `TASK_NUM_CTX_BY_MODEL`, else `TASK_NUM_CTX`, or the chat's own context length).

Anything the server did not report is left out rather than guessed. On a narrow screen the
items drop off in this order: cache, steps, turns, speed, tokens; the ring stays. The figures are
kept with each reply, so an old chat shows them again when opened. To get usage from
OpenAI-style servers starfire asks for it (`stream_options.include_usage`); a server that
refuses that option is asked again without it.

## Tool support warning

If a model likely doesn't support tool-calling (or is small enough - under ~3B parameters -
to be unreliable about *when* to use a tool rather than just answering directly), a banner
warns you before you enable tools for it, and the backend withholds the tools list from that
model's requests either way. A model on a server you added is careful until it passed a short check; the
banner says that in one line. See [tool levels](tools.md#tool-levels-for-local-models).

## Titles, tags and follow-ups

New chats get a title and up to three tags, and each reply can be followed by three suggested
follow-up questions you can click to send (all three can be switched off in Settings → General).
These small jobs go to the chat's own model unless `TASK_MODEL` is set, in which case they go
straight to that Ollama model instead. That keeps them out of an assistant's history and tool
loop (Arty's brain, for example): point it at the model the assistant already has loaded, with
`TASK_NUM_CTX` (or that model's entry in `TASK_NUM_CTX_BY_MODEL`) matching its context size, so
Ollama doesn't load a second copy. Qwen3 models
are asked not to think for these (Ollama's `think: false`). Every request starfire sends
straight to Ollama (chats, these small jobs and the model warm-up) asks for the model's own size
in `TASK_NUM_CTX_BY_MODEL`, else `TASK_NUM_CTX`, as its context size, unless the chat sets its own
context length, and turns context shift off
(`shift: false`), as Arty's brain does, so Ollama keeps the model it already has loaded.

## Saved chats

Chats are saved automatically after each exchange. Settings → Chats exports every chat as
JSON, without the messages that a [plugin](plugins.md) blocked, imports a starfire export or an Open WebUI chat export,
archives all chats, lists tags,
and has a delete-all (you type "delete all" to confirm). A conversation you haven't sent a
message in yet is also kept as a local draft (browser `localStorage`) so a crash or an
offline moment before the first backend save doesn't lose it.

## Temporary and side chats

A temporary chat (the switch in the header) and a side chat (`/side` or `/btw`) are not saved: they are in no list, search, export or
thread, and are gone when you start a new chat, open another one, close the side chat, reload or close the page. A reply that
still runs ends then too. This is what stays behind and why:

| What | Stays | Why |
|---|---|---|
| The messages, the steps, ratings, follow-ups, what you typed | no | They are only in the open page, not in the browser's storage, cache, address or history. No title or tags are made |
| Pictures, audio and video you attach | until the chat is closed, or a day after its last message | The model has to read them. The server removes them when the page closes the chat, or a day after the last message when the page could not say so (a crash, no connection). When you go on later, the chat says once which files are gone and answers without them |
| Pictures, sound, video and documents made by a tool | the same | They are shown in the chat. Download what you want to keep |
| A file that something you keep points to: a saved chat, a note, memory, Knowledge, a project, a scheduled task, a channel (messages, topic, name), the shared memory server | yes | It is then kept like any other file |
| A PDF you attach | no | It is read and not added to Knowledge |
| A file attached before you switched to a temporary chat | a picture, audio or video as above; a PDF stays in Knowledge | The PDF was added before the chat was temporary |
| Memory, notes and scheduled tasks | only after your yes | A tool that wants to save, change or remove something there asks first with a card. `remember:` does nothing here |
| Sent mail, changed files, commands that ran, what a connected tool did | yes | You asked for it, under the same approvals as in a saved chat |
| A file change that waits for your answer | until you answer or the server restarts | Otherwise a reload would lose a change you asked for |
| Chat controls and the chosen model | yes | They are your settings, without words of the chat. A system prompt you enter there is your default for new chats |
| Usage figures | the model, the number of requests and tokens | Costs and limits count every request |
| The server's log and the `model.error` webhook | the model and the kind of error | What a model server answered can quote the chat, so it is left out. An unexpected fault of starfire itself is logged in full, because it has to be repaired |
| Marks of a [plugin](plugins.md) that blocks a message | no | A side chat follows the marks of the chat it was opened from and adds none |
| A backup made while the chat was open | files attached or made until then | A backup copies all files of the accounts |
| The model server, Arty, the search site, a read page, a connected tool | what they keep themselves | They receive the words or addresses, and starfire cannot remove them there |

## Threads

**Threads** in the sidebar lists handed-off work for your account: replies the server is writing in saved chats,
scheduled task runs and questions sent between chats. Each shows its tool steps, any command or file edit waiting for
your approval (in full, with hidden characters spelled out) and **Stop**. An approval covers that one request only and
stops working once it is answered, times out or its work is stopped. A request that has just appeared or moved takes
no answer for a second, so a key press or click meant for something else cannot approve it.

Stop cancels the running tool and any task it started; where a tool had already sent something away (mail, `gh`, an MCP
server, a picture job, the desktop) it says that it may still finish. Without the sandbox, Stop also ends the programs
the running command moved into the background, and says so when it cannot or when an earlier command left one behind; a
program that detached and also cleared its environment or changed user cannot be found. A stopped reply is saved with
what was written so far and marked as stopped. Progress is kept across reloads and restarts, and work a restart cut off
shows as lost.

Temporary and side chats are not listed; stopping a reply there cancels its running tool too, but without the warning
about what may still finish. Deleting a chat stops its running work and removes its replies, questions and answers from
the list.

### Asking another chat

In **Threads**, ask a second saved chat a question from the chat you have open. The asked chat's model reads that chat's
text (not its attachments, and without tools) and answers. The asked chat is not changed. The answer shows as quoted
text and joins the asking chat only when you add it; a chat holding quoted text asks before any later change is made by
a tool. An added answer stays when an older copy of the chat is saved from another page, and can be added again after you
delete it. The question and the chat's text pass the same checks as a normal message to that model. Turning the account
off, or taking away its right to chat or to read chats, stops a waiting question.

Chats only ask and answer each other inside the same [project](#projects), or when both are outside every project. If
either chat has moved since the question, its answer cannot be added any more; ask again.

A chat cannot ask itself or a chat that already depends on its answers, answers pass on at most 3 chats deep,
questions are limited to 4000 characters, answers to 8000, and 6 questions a minute. Models that bring their own tools
and memory, such as Arty, do not answer these questions.

## Prompts

Workspace → Prompts stores reusable prompts under a `/command`. Typing `/command` in the chat
box inserts it, filling in `{{CURRENT_DATE}}`, `{{CURRENT_TIME}}`, `{{CURRENT_WEEKDAY}}` and
`{{CLIPBOARD}}`.

## Compare

The **compare** button (header) opens a side-by-side view: one prompt, sent to as many
model/endpoint columns as you add, streamed in parallel. Useful for actually seeing how two
models answer the same thing rather than guessing.

## Presets

Workspace → Models (presets) saves the current (model + system prompt + enabled tools) as a named preset
you can reapply with one click, instead of reconfiguring the header and toggles every time.

## Usage

Settings → Usage shows estimated token counts and cost, today and all-time, broken down by
model. Token counts are estimated (~4 chars/token) and cost is looked up from a small static
price table for known hosted models - not a substitute for your provider's own billing page,
but enough to see where usage is trending. Ollama/local models always show $0.

Admins also have **Settings → Analytics**: replies, tokens and errors of all accounts together, per model and per day (UTC)
for the last 7, 30 or 90 days, without message text or account names. Replies and tokens come from the same estimates as the
Usage tab, which keeps the latest 5000 entries of each account and loses them when the account is deleted; automations and
app keys are not in them. Errors are counted from this version on and do include automations and app keys, so a model
can show errors without replies. Failed calls to a model that no connection lists, and to any model beyond the first 200 of a
day, are counted together as "(other models)".

## Projects

Use **+** next to **Projects** in the sidebar (or the command palette) to group chats. A project has instructions
that are added to every one of its chats, its own files and its own memory. Open a project's options menu to start
a chat in it, edit those three things or delete it. A chat's options menu moves it in or out, and says first what
happens to its memory.

What stays inside the project:

- `remember: ...` and the memory tool save to the project. To save to your account from a project chat, type
  `remember for my account: ...`; if the model asks to do it, you get an approval card.
- Files you add in the project's panel, and PDFs you attach in one of its chats, are kept with the project. Other
  chats cannot search or mention them. They count towards the account's document storage limit.
- A [source number](memory-knowledge-notes.md#source-numbers) for one of those files opens it from the project, also
  after the chat has moved out, until the file or the project is deleted.
- Project chats can still read your account memory and Knowledge documents.
- Scheduled tasks run outside every project.

What is not covered:

- Models that keep their own memory (Arty) are refused in project chats, and the bundled MCP Memory server is
  left out of them. Auto skips those models too, and says so when no other model is available. Other MCP servers you
  enable receive whatever the model sends them.
- Notes, scheduled tasks and generated files that a tool creates from a project chat belong to your account.
- Other attached files do not become project files. A text file is read into the message it is attached to and stays
  in that chat only. Images, audio and video are stored with your account and expire after 30 days.

Deleting a project asks whether to keep its chats or delete them too. Its files and memory are removed either way.
Kept chats keep their messages, including anything they quoted from those files or that memory. Questions between the
project's chats are stopped and removed from **Threads** in both cases.

A chat cannot be moved, and its project cannot be deleted, while a reply is being checked or written. If a project is
changed in two tabs, the save based on the older version is refused and nothing is overwritten.

If the project list cannot be read, the damaged file is kept next to it as `projects.json.unreadable-<date>-<time>` and
the chats in those projects are not answered until an admin puts it back or you move them out from their menu.
