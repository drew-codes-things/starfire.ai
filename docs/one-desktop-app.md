# One desktop app

Part of [starfire.ai's documentation](README.md). Arty Desktop is moving into starfire Desktop. Arty becomes a switch in
starfire Desktop's settings, and its voice, small window and screen control arrive only when the switch is turned on.
This page says how the two fit together and what is still to come. Arty Desktop stays as it is until starfire Desktop
does everything it does.

## Who starts what

1. starfire Desktop's main process is in charge. It owns the only tray icon, the settings window and the **sign** (the
   small window that shows while Arty is being used).
2. With the switch on and the parts on the disk, the main process starts a small **keeper** (`src/partsKeeper.js`, run
   by the app's own engine).
3. The keeper starts the **program**, which is the part that was downloaded.

The keeper is there so that nothing is left behind. It ends the program, and what the program started, when starfire
Desktop quits, crashes or is killed, even if the program does not listen. A program that stops by itself is started
again after a pause, five times at most. One that stops answering is ended and started again.

A normal stop gives the program three seconds to finish. When the app is gone it has 0.4 seconds,
enough to let go of a key or a mouse button it was pressing: a pipe between the app and the keeper closes, the
program's input closes, and then everything is ended, within a second. On Linux a crashed app keeps its pipes open while the
system writes down the crash (14 seconds in a trial), so the keeper also asks the kernel three times a second whether
that is going on. macOS and Windows have no such question here, so a slow crash report can hold up the end there.

If the keeper itself is killed, the program goes too:

- On Linux and macOS a small shell in the keeper's process group ends the whole group 0.4 seconds after the keeper is gone,
  also when starfire Desktop was killed with it. Without that shell nothing is started, and the settings say why. On
  Windows the app's engine ties the program to the keeper with a job object. What the program itself started is not in
  that job, so there it can stay behind.
- The keeper tells the main process the program's process number and start time. The main process ends that program and
  waits until it is gone before the sign goes and before another one starts. A process with the same number and another
  start time is left alone. If the start time cannot be read, the stop waits three seconds, ends the keeper's process
  group and goes on; a process outside that group is then left alone, because it may be somebody else's.

A program can leave its process group. On Linux the keeper, the program and all they start therefore run in a **cgroup**
of their own, below the one the app runs in, and the whole cgroup is ended. That needs no extra rights when systemd
started the app for the signed-in user, as the usual desktops do, and a kernel from 5.14 on. Elsewhere (a system without
systemd, an app started from an SSH login, macOS, Windows) the program itself is still ended, but a helper that it
started and that left the group on purpose can stay behind.

The program gets a short list of names from the environment (folders, language, screen, session, sound) and nothing else, so API
keys and tokens set there do not reach it. Two more names tell Python to write no compiled files and to leave out the
packages in the home folder. What it prints before it stops is logged with its key and secret taken out.

While Arty Desktop itself runs on the same computer, its local service answers on its port. starfire Desktop then does
not start the program, or stops it, and says so. It looks again every five seconds. It reads at most 4 KB for at most
1.5 seconds. Any program that answers there in the same form counts as Arty Desktop, because the two cannot be told
apart without a pairing, so the settings name the port and say that another program may be using it.

## Who owns what

| Thing | Owner |
|---|---|
| The **Arty** program's microphone, screen pictures, mouse and keyboard | The program, and only for a use the main process allowed |
| Which use is allowed, and for how long | The main process |
| The **Allow card** for each step the program asks about, and its answer | The main process |
| The small window with what was heard and answered | The main process, with the program's words |
| The address, the key and the voice | The settings window sets them, the main process keeps them |
| The microphone button in the starfire page | The page, as before, through the browser's own question |
| The old link to Arty Desktop | As before: every step waits for Allow in Arty Desktop |

## How the pieces talk

The main process and the program talk over the program's own standard input and output, through the keeper. No port is
opened and there is no address, so no web page and no other program can connect. Each message is one line of JSON, at
most 64 KB.

| From | Message | Meaning |
|---|---|---|
| app | `{"type":"hello","version":2,"secret":"<64 hex characters>"}` | The first line. The secret is new at every start and is never in a file, an argument or the environment |
| program | `{"type":"ready","version":2,"proof":"<64 hex characters>"}` | HMAC-SHA256 of `starfire-arty-parts:ready`, with the secret text as its key. Said before anything slow. Anything else ends the program |
| app | `{"type":"setup","address":"https://...","key":"...","voice":"bm_george","data":"/absolute/folder"}` | After `ready` and before the first `allow`. Taken once; one wrong setup may be followed by one more |
| program | `{"type":"set"}` or `{"type":"unset","why":"key"}` | The answer, within two minutes, because loading the voice parts takes time. `why` is `address`, `key`, `voice`, `data`, `unreachable`, `nomodel` (the key has no model that can chat) or `noanswer` (the model gave no word) |
| app | `{"type":"ping"}` | Every five seconds. The program answers `{"type":"pong"}` |
| app | `{"type":"allow","use":"listen","mode":"once","id":1}` | One use may start. `use` is `listen`, `look` or `press`, `mode` is `once` or `until-stopped` |
| app | `{"type":"stop","use":"listen","id":1}` | Stop now and answer `stopped` within two seconds, or the program is ended |
| program | `{"type":"used","use":"listen","id":1}` | The one use is over |
| program | `{"type":"stopped","use":"listen","id":1}` | It has stopped |
| program | `{"type":"ask","ask":7,"use":"press","id":3,"title":"Type into Notes","words":"exact text of the step","until":45,"read":["page"]}` | A question about one step. `ask` counts up, `until` is 1 to 60 seconds, `read` is explained below |
| app | `{"type":"answer","ask":7,"allowed":true}` | The answer to the open question, once |
| app | `{"type":"wait","ask":7,"seconds":1}` | The question came too soon and no card was shown. The program may ask again, with a new number, after that many seconds (1 to 60) |
| program | `{"type":"withdraw","ask":7}` | The card goes. A click after it does nothing, and there is no answer |
| program | `{"type":"told","kind":"heard","words":"..."}` | For the small window. `kind` is `heard`, `answer` or `note`. An answer comes sentence by sentence, and the app puts the sentences together |

Every field of a message from the program is checked for its type, length and range before anything uses it
(`src/artyMessages.js`). Unknown fields are dropped, and so is a message that is wrong, except that a wrong question with
a right number is answered with no. If a message still causes an error, the program is ended and the app goes on.

The program has to read what it is sent. When more than 512 KB wait for it, in the app or in the keeper, it is ended.

The program must do nothing with the microphone, screen, mouse or keyboard before an `allow`, and must leave when its
standard input closes.

**Version 1.** A program that does not say version 2 in `ready`, or keeps leaving before it is ready, is ended, and the
settings say in one sentence that it is made for another version. One that said version 2 and then does not answer the
setup within two minutes is ended too, and the settings say that it took too long.

**The example lines.** `desktop/tests/fixtures/desktop_app_lines.json` holds every message, right and wrong. Arty's
repository has the same file, and the tests of both sides read their copy. Each side pins its checksum for the version of
the agreement, so a copy that was changed alone fails there.

**The model.** starfire's list marks the model it uses first with `"default": true`, and Arty takes that one unless its own
settings name another. Without a mark it takes the first that answers.

**The setup.** Until the program answered `set`, nothing can be allowed. A change after that, or a second wrong setup,
starts the program again, because it takes a setup only once.

## The Allow card

- `title` is one line of at most 80 characters, `words` at most 1,000 characters on one line or several. Control,
  direction, invisible and blank-looking characters are refused. So is a question about a use that is not allowed now, or
  one that comes while another is open. A refused question is answered with no and never shown.
- A question whose number does not count up gets no answer at all.
- At most one new card a second and 20 a minute. The program has to wait that long itself. A question that comes
  sooner gets `wait`; after five of those in a minute the next one ends the program, and the settings say why. Refused questions do not count.
- More than three accents in a row are refused, here and in the small window.
- A newline at the end and blanks at the end of a line are drawn as marks. When the words end with a newline, the card
  says: this step ends with Enter, this runs at once. More than three empty lines in a row are shown as their count.
- `read` lists what the turn had read before it asked: `page`, `picture` or `screen`, or nothing (`[]`). The card says so.
  When `read` is missing, the card says that Arty did not say.
- The card is a window of its own in front of the others. It does not take the keyboard. It shows the title, the exact
  words as plain text, the use, the time left, **Allow** and **Not now**.
- **Allow** counts from 0.8 seconds after the card is up, is on the screen as a whole and has its words. Long words have
  to be scrolled through first; a jump goes no further than the next part that was not on the screen yet. It takes a click, or a key at least 0.8 seconds after the person moved the focus to the
  card. Focus that came with the card by itself does not count, and neither does a key that is held down.
- Escape, no answer in time, a stop, a lock, sleep, and a card that is closed, hidden, minimised or crashes are all a no.
- A yes covers that one step. Nothing is remembered.
- With the keyboard, switch to the card like to any other window. The focus starts on the words. A screen reader may not
  announce the card before that.

## The small window

It shows what was heard and answered, as plain text, with unseen characters as codes. It can be switched off in the
settings. At most 2,000 characters a message and 10 messages a second are taken, and the last 20 lines are kept in
memory until the window or the program is closed. The sentences of one answer are one line of at most 20,000 characters.
It moves away from the card and the sign, or hides when there is no room. The words are never sent to the starfire page,
nor by the app to the starfire server.

## What is kept where

All of it is in the app's own data folder.

| What | Where | Goes with |
|---|---|---|
| The program and its models | `arty-parts` | **Remove** |
| History, wake words and Arty's own settings | `arty-data`, for this user only | **Remove**, if you say yes to a second question |
| The key | `arty-key`, encrypted with the system's own store | **Remove the key**, or that same second question |
| The address, the voice and the two switches | `config.json` | Stays |

Where the system has no real encryption (on Linux, no keyring), the key is kept in memory only and asked for again after
each start, and the settings say so. The key is never shown again and is in no argument, environment, log or plain file.
A new address needs the key typed again: the old one is removed and never sent there. **Test** in the settings asks the
saved address for its list of models with the saved key.

## The wall around the page

The starfire page in the window can do two things: ask for the **state** (one word) and **open the settings**, the
second only after a click in the window. It cannot turn the switch, allow a use or reach the program.

Listening, looking and pressing each need a click in the settings window, for one use or until it is stopped. That
click has to come at least 0.8 seconds after the settings window came to the front, so a click meant for the page does
not land on a button that just appeared. The sign is on the screen before the program is told anything. It has a
**Stop** button, and closing it stops everything. The tray icon says the same and can stop it too. One use ends by
itself after a minute.

The sign stays until the program said it stopped or is gone. Closing, hiding or minimising it, or a sign that crashes or
hangs, stops every use. The app also asks the sign every second whether it is seen, and the sign answers only from a
frame that it draws while it is visible. Two seconds without an answer stop every use, and no use begins before the first
answer. On X11 the sign is on every desktop. A window of another program that also stays on top can still cover it there,
and that is not noticed. A sign that is moved off the screen is put back at once, and if that fails every use stops.

Every use also stops when the screen locks, the computer goes to sleep or another user's session comes to the front, and
nothing starts again by itself.

No use starts on Linux unless the app runs through X11 or XWayland. The launcher in the packages asks for that, and **Start with
the PC** uses the launcher too. The settings say why nothing starts: `STARFIRE_WAYLAND=1` was set, another `--ozone-platform`
was asked for, or the program was started without its launcher. A
Wayland window cannot stay on top or know where it is. The question to the sign noticed a minimised and a covered sign
under KWin, but other desktops were not tried.

On Linux this is asked of `loginctl` once a second while Arty is in use, once when Arty starts, and never while the switch is off. A Linux desktop
without `loginctl`, or one that does not report its lock there, is only covered for sleep and for the screen saver. KDE
and GNOME are known to report it; on any other desktop, or when `loginctl` gives no answer, the settings say that a lock
may not stop a use.

The main process decides, but it cannot watch the microphone itself: that the program keeps to what it was allowed
rests on the program, whose files the app checked.

## What is downloaded, and how it is checked

`desktop/src/voiceParts.json` ships inside the app and holds one entry per system (`linux-x64`, `win32-x64`,
`darwin-x64`, `darwin-arm64`):

```json
{ "url": "https://...", "bytes": 1, "sha256": "...", "unpackedBytes": 1, "program": "python/bin/python3", "programSha256": "...", "args": ["server/parts.py"],
  "models": [{ "url": "https://...", "bytes": 1, "sha256": "...", "path": "models/voice/speak.onnx" }] }
```

`models` may be left out. Each `path` starts with `models/` and is a place in `arty-parts`; any other path makes
the entry invalid. The program runs in `arty-parts/installed`, so it finds them in `../models`.

**It holds no entry yet**, so the switch answers that this version has no voice parts yet.

- Turning the switch on asks once, with the size and the folder. The parts go into `arty-parts` in the app's own data
  folder, and nowhere else. That folder is for this user only: before a download and before each start it is closed to
  others if it was open, and refused if it belongs to another user. Beside it is only the list of its files, `arty-parts.files.json`.
- Free space for the rest of the download, the unpacked files and 200 MB more is checked first.
- A download that stopped goes on where it was, also after a restart of the app.
- The size and the SHA-256 are checked before anything is unpacked. A file that does not match is deleted.
- The archive is a gzip-compressed `ustar` file with plain files and folders only. Links, long-name extensions, paths
  that leave the folder, names Windows cannot hold and more bytes than announced are
  refused, and so are more than 100,000 entries.
- Every file is checked before every start. The SHA-256 of each is taken from the archive while it is unpacked and kept in
  the list beside the folder. A file that changed, is missing or was added, also a link, means that nothing is started
  and the parts have to be fetched again. The program must therefore write nothing into its own folder.
- Up to 100 MB and 3,000 files, every file is read, which takes under half a second. Above that the program and the
  scripts (`.py`, `.pyc`, `.pth`, `.js`, `.sh` and the like) are read, and every other file only when its size or one of
  its two times differs from the list. Reading all of 900 MB took 1.2 to 2.4 seconds on a laptop.
- The files are read beside the window, in up to eight threads, and each only once. Parts of 590 MB with 7,754 files take about a
  second on a busy laptop, and 1 to 4 seconds when nothing of them is in memory yet. Turning Arty off or closing the app ends the check.
- Models are fetched, checked and resumed like the archive. Before every start they are checked too: up
  to 100 MB together all are read, above that only one whose times differ from the list. Without all of them Arty does
  not start, the switch names the missing ones, and only those and changed ones are fetched again.
- Files are unpacked beside the old ones and take their place only when all of them are there.
- Nothing in `arty-parts` or `arty-data` is deleted, written or started through a link. On Linux each folder is held open
  while it is worked on, so one that is swapped for a link meanwhile leads nowhere. On Windows and macOS it is checked
  right before each use, which leaves a very short moment.
- **Remove** deletes `arty-parts` and the list, and asks separately whether the data and the key go too. Switching off
  stops the program and keeps the files.

### What another program running as you could still do

The checks find damage and a careless or simple change. They do not hold against a program that already runs under the
same user account, on any system. It could:

- change the files and the list together, or change starfire Desktop itself,
- swap a file in the moment between the check and the start, or while Arty runs,
- change a library in a large set of parts and put its size and both times back, which needs control of the clock,
- reach into the running program, or move it out of its cgroup,
- use the microphone, the screen and the keyboard by itself, without Arty and without a sign.

## What stays for the third part

- The real archives and models for Windows and macOS, and for all three systems where they are hosted and their entries in
  the list. The one for Linux was packed and tried: 303 MB to download, 1,017 MB unpacked (798 MB since Python's library is in it only once), and 268 MB of models.
- A run with a real microphone, speaker and server, and on Windows, macOS and Wayland. On Linux with X11 the app and Arty's
  program were run together with the real libraries, listening model and voice, and with stand-ins for those three.
- Wake words and the program's own settings in the settings window.
- The Mac's own questions for the microphone, screen recording and accessibility. The Mac app stays unsigned, so the
  files inside its archive need an ad hoc signature.
- A place in the starfire page that shows the state.
- Working with Arty alone, without a starfire address, or with one on this computer without https.
- Moving over Arty Desktop's settings and history, then retiring it.
