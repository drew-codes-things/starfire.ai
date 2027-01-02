<div align="center">

# starfire Desktop

**starfire.ai in its own window on your Linux PC, Windows PC or Mac, with a tray icon, a quick-ask shortcut and desktop notifications.**

[![Electron](https://img.shields.io/badge/electron-44-47848F?style=flat-square&logo=electron&logoColor=white)](https://www.electronjs.org/)
[![Linux](https://img.shields.io/badge/linux-.deb%20%7C%20AppImage-FCC624?style=flat-square&logo=linux&logoColor=black)](https://github.com/drew-codes-things/starfire.ai/releases)
[![License](https://img.shields.io/badge/license-Apache%202.0-blue?style=flat-square)](../LICENSE)

</div>

---

## Overview

starfire Desktop is a small Electron shell around your own starfire. It does not bundle a server and it holds no
address of its own: the first time it runs it asks where your starfire lives, checks that the address answers like
starfire (`GET /api/health`), and keeps it in its config. Everything you do in the window is the normal starfire web app,
so a new starfire release shows up in the app without updating it.

---

## Set up starfire Desktop

You need a starfire server that is already running somewhere you can reach (see the main [README](../README.md#quick-start)),
and its address, for example `https://starfire.example.com`. The app is only a window onto that server: it does not
contain one.

### 1. Install

**Debian, Ubuntu and relatives (.deb, recommended on Linux)**

```bash
sudo apt install ./starfire_1.3.0_amd64.deb
```

Run it from the folder that holds the file. This installs starfire under `/opt/starfire`, a `starfire` command, a menu
entry (Network) and the icon. Start it from the menu or with `starfire`.

**Any Linux (AppImage)**

```bash
sudo apt install libfuse2t64     # only needed once, on Debian 13 and recent Ubuntu; older releases call it libfuse2
chmod +x starfire-1.3.0-x86_64.AppImage
./starfire-1.3.0-x86_64.AppImage
```

To get a menu entry, copy the file to `~/Applications/starfire.AppImage` and add
`~/.local/share/applications/starfire.desktop` with `Exec` set to that path, `Icon=starfire` and
`StartupWMClass=starfire`.

**Windows**

Run `starfire-Setup-1.3.0.exe`. It installs for your user only (no administrator rights), lets you pick the folder and
starts starfire when it finishes. The installer is not signed, so Windows SmartScreen warns first: choose **More info**,
then **Run anyway**.

**macOS**

Releases up to 1.2.0 have no Mac download. From 1.3.0 the Mac app is built on GitHub's Mac machines by the
`desktop build` workflow, once for each kind of processor:

| Your Mac | Disk image | Zip of the same app |
|---|---|---|
| Intel | `starfire-1.3.0-x64.dmg` | `starfire-1.3.0-x64-mac.zip` |
| Apple processor (M1 and later) | `starfire-1.3.0-arm64.dmg` | `starfire-1.3.0-arm64-mac.zip` |

Take the file from the desktop release if it is attached there, or build it yourself on a Mac (see [Build](#build)).
The Mac builds have not been tried on a real Mac yet. The build for Apple processors has not been tried on a real one.

Open the disk image and drag starfire to Applications. The app is not notarised, because that needs a paid Apple
developer account, so macOS blocks it the first time:

1. Open starfire once from Applications. When macOS refuses, close the message.
2. On macOS 15 or later, open **System Settings > Privacy & Security**, scroll to the message about starfire and choose
   **Open Anyway**, then confirm with your password.
3. On macOS 14 or earlier, right-click **starfire** in Applications, choose **Open**, then **Open** again.
4. If macOS says the app is damaged or neither way is offered, run this in Terminal and open it again:
   `xattr -dr com.apple.quarantine /Applications/starfire.app`

Never turn Gatekeeper off for this. The tray icon is in the menu bar, and clicking the Dock icon brings the window
back. starfire asks for the microphone the first time you use the voice button in chat, and not before. The app
carries only an ad hoc signature, so macOS may ask again after an update.

The `.deb`, the AppImage and the Windows installer are attached to the desktop release on the
[starfire.ai releases page](https://github.com/drew-codes-things/starfire.ai/releases), or you can build them yourself
(see [Build](#build)).

### 2. First start: tell it where your starfire is

The first time the app runs it shows **Welcome to starfire** and asks for **Your starfire address**.

1. Type the address of your server. Leaving out `https://` is fine, the app adds it, or `http://` for a home address with
   the box of step 3 ticked. Include a port if your server uses one, for example `https://starfire.example.com:8443`.
2. Press **Connect**. The app asks the server for `/api/health` and only saves an address that answers like starfire.
   On success it says `Connected to starfire <version>` and opens the main window.
3. If the server is on your own computer or home network and has no https, for example `http://10.0.0.5:8080`, tick
   **This runs on my own computer or home network without https** first. The tick box is accepted only for `localhost`,
   `.local` names and private addresses (192.168.x.x, 10.x.x.x, 172.16-31.x.x, link-local). Any address on the public
   internet must be https.

The address is saved in the app's config file, so this question is asked once. Change it later in **Settings**, under
**Address**.

### 3. Sign in

The main window now shows your server's own sign-in page. Sign in with your starfire email and password. The window has
its own session, so it stays signed in across restarts until your server's session lifetime ends (30 days by default for
a starfire server).

**A brand-new server** has no accounts yet, so the first page is the setup page instead. The setup code on it is not
something the app can tell you: starfire prints a one-time code in its own log when it starts with no account, in a line
like `no account yet: open /setup.html and enter the setup code ...`. Read it where the server runs (the terminal for
`python server.py`, `docker compose logs` for Docker, `journalctl -u <service>` for a service), type it into the setup
page, then choose your name, email and a password of at least 10 characters. That first account is the admin. The code
changes every time the server restarts and stops existing once the account is made. Five wrong codes from one address lock
that address out of setup for 15 minutes.

### 4. Settings worth knowing

Open Settings from the tray icon menu or the **starfire** menu (press Alt if the menu bar is hidden). Everything is saved the moment you change it.

| Setting | What it does |
|---|---|
| Quick ask shortcut | Default **Ctrl+Shift+Space**. Opens a small always-on-top window; type a question and press Enter and a new chat is started in the main window. Press **Change**, then the new keys; Esc cancels. A shortcut another program already holds is refused and the old one keeps working. |
| Start with the PC | Off by default. Starts starfire hidden in the tray when you log in. |
| Notify when a reply finishes | On by default. Only fires when the starfire window is hidden, minimised or in the background. Click the notification to open the window. |
| Closing the window keeps starfire in the tray | On by default, so closing the window does not quit the app. Turn it off to quit when the window closes (do this on a desktop with no system tray). Use the tray menu's **Quit** to exit fully. |
| Address | Shows the server address; **Change** reopens the address screen. |
| Arty on this computer | Off by default, and **this version has no voice parts to fetch yet**, so turning it on says so and stays off. Later it fetches Arty's voice, small window and screen control after asking once with the size and the folder, and then asks for an address, an app key and a voice. See [One desktop app](../docs/one-desktop-app.md). |
| Link to Arty Desktop | See [Link starfire Desktop with Arty Desktop](#5-link-starfire-desktop-with-arty-desktop-optional). |

Starting starfire again while it is running does not open a second copy: it brings the existing window forward.

### 5. Link starfire Desktop with Arty Desktop (optional)

The link lets the chat in starfire Desktop ask Arty Desktop, running on the same PC, to look at your screen. Nothing
reaches anything beyond this PC: the app only talks to `127.0.0.1`.

With Arty Desktop 1.6.0 or newer running as you, the link is made by itself (see **Linking by itself** below) and you can
skip these steps. Otherwise, or as the fallback, you need Arty Desktop 1.5.8 or newer on the same PC, started and
running. Then:

1. In starfire Desktop open **Settings** and switch **Link to Arty Desktop** on. The light reads **Not paired** (or
   **Arty Desktop is not running** if Arty Desktop is not up yet, in which case start it).
2. In Arty Desktop open the tray menu, choose **Link starfire...** and make a code. It is 6 digits, works once and
   expires after two minutes. Five wrong tries use it up.
3. Type the 6 digits into the box that appeared under **Pair with Arty Desktop** (a space in the middle is fine) and press
   **Pair**. Nothing sends the code itself: both apps prove they know it and work out the shared token on their own.
4. The light turns **Connected** and the row says **Linked to Arty Desktop**. If it says computer control is off in
   Arty Desktop, turn on its computer control (the HANDS setting) or every step will be refused.
5. Optional check: press **Try it**. Arty Desktop shows an Allow card for a step that lists the open windows. Allow it and
   starfire shows what Arty answered.

To end the link, press **Unpair** (it forgets the pairing on both sides) or switch the link off. If you unlink inside
Arty Desktop, Unpair in starfire as well and pair again later.

**Linking by itself.** With Arty Desktop 1.6.0 or newer running as the same user on the same PC, there is nothing to do:
with **Link to Arty Desktop by itself** on (the default), starfire Desktop links on its own and switches **Link to Arty
Desktop** on when it does. It never does this if you switched **Link to Arty Desktop** off yourself, or switched linking
by itself off; in either case it does not contact Arty Desktop at all. While nothing is linked, Arty Desktop leaves a private offer file in its own data folder (`~/.config/Arty/.arty_link_offer` on Linux,
`%APPDATA%\Arty\.arty_link_offer` on Windows, `~/Library/Application Support/Arty/.arty_link_offer` on macOS). starfire
Desktop reads it only when it is a plain file (not a link) of at most 64 bytes holding exactly 32 lowercase hex
characters, and on Linux and macOS only when it belongs to you and no one else can read or write it. It then pairs
exactly as with a code, using the offer instead of the 6 digits: Arty Desktop must prove it holds the same offer before
starfire sends its own proof, and the offer itself never crosses the wire. It tries when it starts and then at most every
30 seconds while unlinked, never while a link exists. The row then says **Linked to Arty Desktop (it linked by itself)**.
**Unpair** also switches linking by itself off, so it does not link straight back; switch it on again when you want it.
The code above stays as the fallback, for example when the two apps run as different users.

Any program running as the same user could already read Arty Desktop's own files, including its link token, so the
offer file adds no new trust. Web pages and other users on the PC still get nothing.

### 6. "Look at my ..." and the Allow card

With the link **Connected**, an **admin** account can write things like "look at my discord", "look at my screen" or
"what is on my browser" in a chat opened in starfire Desktop. The chat then looks at your screen:

1. The chat shows **Looking at Discord on your PC...** and then **Waiting for you to allow it in Arty**.
2. Arty Desktop shows an **Allow card**. When it can find that app's window it names the window's real title and says only
   that window is captured by itself; otherwise it says plainly that the whole screen would be sent.
3. Nothing is captured until you press **Allow**. **Not now**, no answer within two minutes, or Stop, counts as no.
4. After Allow, the chat shows **Looked at Discord** with a small thumbnail (click it to enlarge) and the model answers
   from the picture. Use a model that can read images. The picture is part of that chat message and is not kept anywhere
   else on the server.

If something stops it, the chat says so on its own line and the model is told to say it could not look instead of
guessing: you said no, Arty Desktop is not running or the link is off, computer control is off, no window matches the
name, several windows match (ask again with the window's full title), the window changed after you were asked, or the
window is one that is never looked at. The tool is not offered in an ordinary browser, to non-admin accounts, or in
scheduled tasks. On Wayland, windows of apps that are not X11 apps may not be found by name, so the card can say the
whole screen would be sent.

### 6a. Capabilities and "open this page"

When the link is **Connected** to Arty Desktop 1.6.0 or newer, it tells starfire Desktop what it can do, and Settings shows a **Capabilities**
panel with each one marked available or not available: **Look at your screen**, **Open pages in your browsers** (with
the names of the browsers connected to Arty, such as Firefox), **Arty's own browser**, **Use your mouse and keyboard**
and **Quiz helper**. Only capabilities starfire Desktop knows are shown; anything else Arty sends, or anything that does
not have the expected shape, is dropped rather than shown. The list refreshes with the link light.

With **Open pages in your browsers** available, an **admin** can say "open example.org/docs in Firefox" in a chat in
starfire Desktop and the model calls the `open_in_browser` tool:

1. The chat shows **Opening https://example.org/docs in Firefox on your PC...** and then **Waiting for you to allow it in
   Arty**.
2. Arty Desktop shows its own **Allow card** naming the browser and the exact address. Nothing is opened until you press
   **Allow**; no answer in about two minutes counts as no.
3. After Allow the chat shows **Opened https://example.org/docs in Firefox** and the model is told which tab it opened.

Nothing from the page comes back: the model never sees the page's text or a picture of it, and is told not to describe
it. Only `http://` and `https://` addresses of at most 2000 characters with no spaces or hidden characters are accepted,
and the browser must be empty (Arty uses the connected one) or one of Chrome, Edge, Brave, Opera, Vivaldi, Chromium
or Firefox (a second copy is named like "Firefox 2"). starfire checks this on the server and starfire Desktop checks it
again before anything reaches Arty Desktop. If it does not open, the chat says why on its own line (you said no,
nobody answered, no browser is connected, several are and none was named, Arty is not running) and the model is told to
say it could not open it. Like looking at the screen, the tool is offered only to an admin in starfire Desktop when Arty
says the capability is available, never in an ordinary browser, and never in scheduled tasks.

### 6b. Control your PC

With **Use your mouse and keyboard** available (in Arty Desktop, computer control and screen control are both on), an
**admin** chatting with a **local** model in starfire Desktop can say "open my Discord and open the chat with skype". The
model calls the `control_my_pc` tool, one step at a time, with Arty Desktop's own steps:

| Step | Arty Desktop tool | What it takes |
|---|---|---|
| `apps` | `computer_apps` | nothing: lists the open windows and which is in front |
| `open` | `computer_open` | `app`, the app's name only (at most 80 characters): no `/`, `\`, `~` or `:` and no leading `.`, so no file paths or web addresses |
| `click` | `computer_click` | `target` (what to click, at most 80 characters, Arty's own limit) or `x` and `y`; `button` left or right; `double` |
| `drag` | `computer_drag` | `from_target` (what to drag, at most 80 characters) or `from_x` and `from_y`; `to_target` (where to let go, at most 80 characters) or `to_x` and `to_y`; `to_app`, the app or whole window title it ends in when that is another window (at most 80 characters); `moves_window` when the drag moves the window itself, never together with `to_app`. An Arty Desktop without this tool refuses the step, and the chat says that it does not know it |
| `type` | `computer_type` | `text` on one line (at most 500 characters); sent only when Arty Desktop would type it exactly as written (starfire works this out the way Arty does), so a written-out `\n`, entities such as `&#10;`, `&amp;` or `&vert;`, and text whose literal form Arty would change, such as `?a=1&timestamp=2` (Arty reads `&times` as ×), can't be typed through the link, while `C:\Users\name\notes.txt` and `R&D; budget` go as written; `app`, the app it must go into |
| `key` | `computer_key` | `keys`, such as `ctrl+k` or `return` (at most 40 characters) |
| `scroll` | `computer_scroll` | `direction` up, down, left or right; `amount` 1 to 50 |
| `screenshot` | the look described above | `app`, or empty for the whole screen |

1. The chat shows **Asking Arty to open Discord on your PC...** and then **Waiting for you to allow it in Arty**.
2. Arty Desktop shows its Allow card with the whole step. Nothing happens until you press **Allow**; no answer in about
   two minutes counts as no. Each step has its own card: steps are never allowed together. Pressing **Stop** in the
   chat drops a step that has not reached Arty yet; a card already showing in Arty stays until you answer it there.
3. After Allow the chat shows **Arty answered (open Discord): ...** with Arty's own words, and the model gets what
   Arty Desktop answered, which may say the step did not work, marked as text that may come from your screen. To see
   the result it takes a screenshot, which is a look with its own card.

Once anything from outside has entered the reply (a web page, a document, an email, a screenshot, or a step's own
result, which can carry window titles), starfire shows its own approval card before each step, and Arty's card still
follows. A reply may take at most 8 steps; then the model says what was done and you can say continue. If a step does
not happen, the chat says why on its own line (you said no, nobody answered, controlling the PC is off in Arty, Arty was
busy, Arty is not running, the link is off) and the model is told to say so. When starfire Desktop never answers, loses
the connection to Arty after sending a step, or reports a problem it cannot name, the chat says it could not tell
whether Arty did it, and the model is told the step may or may not have happened and to check with a screenshot. Only a
refused connection counts as Arty Desktop not running.

The steps and their values are checked three times: by starfire's server before anything is staged, by starfire Desktop
before it proves Arty Desktop and sends the link token, and by Arty Desktop, which refuses anything its card cannot show
in full. Sending a message for you (`computer_send_message`), commands and files are not among the steps, and `open`
refuses anything that looks like a path or an address; an app's name such as `poweroff` is passed on, and Arty's card
shows it before anything runs. The tool is offered only when the page says the capability is available, to an active admin, on a local model
(a connection at a home address that is not under Arty's rules, never a `remote/` model, and never a cloud model whose
name ends in `-cloud` or contains `:cloud`) with the full tool set;
never in an ordinary browser, never to remote or ruled connections, never on `/v1` app keys, and never in
scheduled tasks, helpers or the email AI.

When an admin chats in starfire Desktop and the tool is not offered, the model is told why in one line so it can say "I
can't control your PC right now because ..." and what to change: starfire Desktop is not linked to Arty Desktop, Arty
Desktop is not running, screen control is off in Arty Desktop, this starfire Desktop is too old, the model is on a
remote connection, or the model is too small for the tool. With the link off or unpaired, the app tells the
starfire page only that (`starfireDesktopUnlinked`), with nothing to call. Ruled connections, `/v1` and ordinary
accounts get no note.

### 6c. Work on a folder on this computer

Any account can let a chat work on one folder of this computer. The model you picked in starfire does the thinking, and
[ArtyCode](https://github.com/drew-codes-things/ArtyCode) on this computer does the work and keeps its own rules. It does
not need the link to Arty Desktop.

1. Install ArtyCode yourself. starfire Desktop never downloads or installs it: when it is missing, a window offers to
   open its install page, to show the command, or to only look at the files.
2. In a chat, open the **+** menu and choose **Work on a folder on this computer**. Pick the folder in the system's own
   dialog. A whole drive, your home folder, a network share and folders that keep keys are refused.
3. With an online model a warning says that file contents go to it over the internet. It starts on **Cancel**, and it
   comes back when you switch to another online model or connection while the folder is open.
4. While ArtyCode starts, the chat shows **Opening the folder…** above the message box. Once it runs, a window says whether there is a sandbox, that a command you allow can read files such as `.env`, and
   that the starfire server can read the ordinary files. The folder opens only when you agree. It starts on **Cancel**.
5. Ask. A chip shows the folder. **Look only** on the chip keeps the model from changing files or running commands.
6. When the model wants to change a file or run a command, a window of the desktop app shows the whole change or the exact
   command, with characters that cannot be seen as marked codes. Nothing happens until you press **Allow once**. **Don't
   allow**, Esc, closing that window and **Stop** all mean no.

What to know:

- **Rules.** ArtyCode's deny rules win, also after you pressed Allow. A command always needs your Allow, even one
  ArtyCode would run without asking. When ArtyCode has allow rules or hooks saved, on this computer or in the folder, the app
  asks about every change first, because ArtyCode may not; ArtyCode can then ask a second time. In that case a change must fit
  the file exactly, and notebooks cannot be changed, because the result could not be shown.
- **What you see is what is written.** Only one change to the same file is taken from one reply. A change is refused when the
  file is no longer the one it was worked out from. New notebook cells and line ends that the window could not show are refused too.
- **Naming a file with `@`** does not attach it. The model gets the words as typed and can open the file itself, under the same
  checks as any other file.
- **Sandbox.** ArtyCode is asked to run commands in its sandbox: only the folder can be written and there is no network.
  Where the system has no sandbox, ArtyCode runs the command without one: it can then read, change and delete files outside
  the folder. The window that opens the folder and every question about a command say so, also when ArtyCode did not confirm
  its sandbox.
- **Secrets.** Files are recognised by their name (`.env`, private keys, `credentials`, `.npmrc` and the
  like). The model's file tools do not read or change them, and search lines from them are left out of what the model gets.
  A secret inside a file with an ordinary name, or under a second name made with a hard link, is not noticed, and a command
  you allow can read any file it can reach, with or without a sandbox.
- **Checks after a change.** ArtyCode can run a linter, a type checker or a hook by itself after a change. What it prints is
  left out of what the model gets, because it can quote a file that keeps secrets. The model can ask to run the check as a
  command, which needs your Allow.
- **Notes for ArtyCode.** ArtyCode gives `ARTY.md` and `AGENTS.md` to the model by itself, without a question, and the first
  line or description of each skill in `.arty/skills`. When one of them is a link that leads out of the folder or to a file that keeps
  secrets, the folder is not opened, and the message says what is wrong. A skill may have any name, and a link to a
  Markdown file in `.arty` in the same folder is fine. This is checked again before everything sent to the model, and for a folder below when
  a file in it is used. A program on this computer that puts such a link there and takes it away again between two checks
  is not noticed.
- **Limits.** The steps of an answer count as one reply, up to 12 in a row; a longer answer uses another reply for every 13
  requests. At the limit of a minute the chat says how long it waits, goes on by itself, and Stop ends the wait. At the limit of
  a day it does not wait and says when it goes on.
- **One chat, one folder.** ArtyCode keeps its own memory of the work, so it does not see what was said before the folder
  was opened, nor the chat's system prompt. Pictures cannot be sent to it, and **Regenerate** and **Continue** answer
  without the folder.
- **When it closes.** The folder closes, and ArtyCode is stopped, when you open another chat, reload, close the window (also
  to the tray), change the address or quit. If ArtyCode crashes or stops answering, a window says so and names a change
  that may not have been made. Files are swapped in whole, so none is left half written.
- **Arty models** can be used for this by admins only, as with app keys that bring their own tools.

### 7. Update

- The starfire web app updates with your server: when the server is updated, the app shows the new version the next time
  you open or reload it. Nothing to install.
- The desktop shell itself (the window, tray, shortcut and link) has no built-in updater. For a new release, download it and
  install it over the old one: `sudo apt install ./starfire_<new version>_amd64.deb`, replace the AppImage file, run
  the new Windows installer, or drag the new app over the old one on a Mac (the Gatekeeper steps above are needed once
  more). Your address, shortcut and pairing are kept.
- When a newer starfire Desktop is out, the window shows "Version X is available" with a link that opens the release
  page in your browser, and only when that release has a build for your system (the `.dmg` or `-mac.zip` for your Mac's
  processor, the `.exe` on Windows, the `.AppImage` for your Linux processor). Older starfire Desktop versions that do
  not report their system skip that check. Dismiss hides it until the next version. Your starfire server looks the
  release up on GitHub (at most once every 6 hours, or again after 15 minutes when GitHub could not be reached) and the page checks shortly
  after it opens, then once a day; nothing is downloaded or installed. Turn it off on this PC with **Tell me when a
  new starfire Desktop is out** in Settings (on by default); a server admin can turn it off for everyone with
  `DESKTOP_UPDATE_CHECK=false`.

### 8. Uninstall

- **Debian package:** `sudo apt remove starfire`.
- **AppImage:** delete the AppImage and the `~/.local/share/applications/starfire.desktop` entry you added.
- **Windows:** Settings, Apps, starfire, Uninstall (or run the uninstaller from the installation folder).

Your settings and the signed-in session stay behind on purpose, so a later reinstall picks up where you left off. To
remove them as well, delete the config folder: `~/.config/starfire` on Linux, `%APPDATA%\starfire` on Windows. If you
switched on Start with the PC, switch it off first or delete `~/.config/autostart/starfire-desktop.desktop` on Linux.
Deleting the config folder also forgets the Arty link on this PC; unlink in Arty Desktop too.

### 9. Troubleshooting

| What you see | What to do |
|---|---|
| `Could not reach <host>. Check the address and your connection.` | The address is wrong, the server is down or you are offline. Open the same address in a web browser; if that fails too the problem is the server or network. |
| `<host> answered, but it does not look like starfire.` | The address answers, but not as starfire: wrong port, a different service, or a proxy page in the way. Use the address you use for starfire in your browser. |
| `<host> did not answer in time.` | The server is slow or blocked by a firewall; try again, or check it is reachable from this PC. |
| `Only https is allowed outside your own network.` | A public address must start with `https://`. Fix the address or put https in front of the server. |
| `http is only for localhost and your own network. Tick the box to allow it.` | The address is a local `http` one: tick the box on the address screen. |
| **Cannot reach `<host>`** after it worked, with a reason line | The server is down, or the network changed. Press **Try again**, or **Change address**. |
| The reason line names a certificate error (for example `ERR_CERT_AUTHORITY_INVALID`), or Connect says it could not reach a `https` address on your home network | The app never overrides certificate errors, so the server must present a certificate this PC trusts and that matches the name you typed. A certificate for a different name or an address typed as a bare IP will not match. Use the server's real https name (a public one, or a name with a certificate from an authority you have installed on this PC), or, on a private network without https, use `http` with the tick box. |
| The sign-in page comes back after you change the address | A login only works on the host name it was made on, so sign in again after changing the address (for example from a LAN address to the public one). |
| Link light says **Arty Desktop is not running** | Start Arty Desktop on this PC and wait for it to finish starting. |
| `The pairing was not accepted...` or `Whatever answered did not prove it is Arty Desktop holding that code...` | The code expired (two minutes), was already used, was typed wrong five times or has a typo. Make a new code in Arty Desktop (**Link starfire...**) and type it again within two minutes. |
| `The code from Arty Desktop is 6 digits.` | Type only the six digits. |
| Light says **Arty Desktop did not prove itself** | Nothing was sent. Unpair in starfire, then pair again. If you did not unlink in Arty Desktop, something other than Arty Desktop may be answering on its port, so do not pair until you know what. |
| "Look at my ..." does nothing or the chat answers without looking | You need an admin account, starfire Desktop (not a browser), the link **Connected** and the request made in a chat window of the app. A look is also refused while Arty Desktop's computer control is off, while Arty Desktop is already waiting on another step, or for a minute after three refusals in a row. |
| "Open my ..." gets no further than saying it cannot control the PC | The reply names the reason; fix that one. You need an admin account, starfire Desktop, the link **Connected**, **Use your mouse and keyboard** available in Settings (turn on computer control and screen control in Arty Desktop) and a local model with the full tool set. Remote connections and small models never get it. |
| **Work on a folder on this computer** is missing from the + menu | The page is open in a browser, or starfire Desktop is too old. |
| `ArtyCode has a saved model server called "outside"...` | ArtyCode would use that server instead of starfire. Give it another name in ArtyCode. |
| `This starfire server is too old for working on a folder.` | Update the starfire server. |
| `This model cannot work in folders...` or `This model can only look at the files of this folder...` | The model has a low tool level on this server. Pick another model, or have an admin check this one under **Settings > Connections**. See [tool levels](../docs/tools.md#tool-levels-for-local-models). |
| ArtyCode is installed but starfire Desktop does not find it | It looks in the full folders on your PATH and in `~/.local/bin`, and on Windows in ArtyCode's own install folder first. A program inside the picked folder is never used. Sign out and in again after an install that changed PATH. |
| The shortcut does nothing | Another program may hold it (starfire says so in Settings); choose a different one. On a Wayland desktop that does not pass global shortcuts through, bind a shortcut in your desktop's own settings to the command `starfire --quick-ask` (or `~/Applications/starfire.AppImage --quick-ask`). |
| No tray icon or the window does not come back after closing it | Some desktops (plain GNOME) have no tray. Switch off **Closing the window keeps starfire in the tray**. |
| Need to start over | Quit starfire and delete the config folder (see Uninstall). The next start shows the first-run screen again. |

---

## Features

- **First run** - a clean screen asks for the address. The app calls `/api/health` and only saves an address that
  answers as starfire. Nothing is hard-coded.
- **Stays signed in** - the window uses its own persistent session, so a restart does not log you out (until your
  starfire's own session lifetime ends).
- **Tray icon** - Open, Quick ask, Settings and Quit. Closing the window keeps starfire in the tray (switch this off in
  Settings to quit on close).
- **Quick ask** - **Ctrl+Shift+Space** opens a small always-on-top window. Type a question and press Enter: starfire Desktop
  opens a new chat in the main window and sends it. The shortcut is shown and can be changed in Settings; an invalid or
  already used shortcut is refused and the old one keeps working.
- **Notifications** - when a reply finishes and the window is hidden, minimised or in the background, a desktop
  notification says so. Click it to open the window. Off in Settings if you prefer.
- **Start with the PC** - off by default. On Linux it writes `~/.config/autostart/starfire-desktop.desktop`; on Windows it
  uses the login item. It starts hidden in the tray. An entry from an older version that left out the launcher of the
  Debian package is put right the next time the app starts.
- **Link to Arty Desktop** - a switch in Settings, with a second switch to link by itself when Arty Desktop runs as the
  same user (see step 5), and a light that says Off, Not paired, Arty Desktop is not running,
  Arty Desktop did not prove itself, or Connected. Switched on, you pair once: Arty Desktop's tray menu has **Link
  starfire...**, which shows a 6 digit code (one use, two minutes); type it into Settings. After that starfire Desktop can
  ask Arty Desktop's computer control to take a step (Settings has a **Try it** button that asks for the list of open
  windows; it works only from a click in that window). Arty Desktop puts every step to you as its normal Allow / Not now
  card, showing the whole step, so starfire never gets round it, and a step is refused while the switch is off or
  Arty's HANDS is off. Everything goes to `127.0.0.1` only (the port is Arty Desktop's 8765, `artyPort` in the config
  file for a different one); the token is kept in `~/.config/starfire/config.json` (mode 600) and never reaches the
  app's pages. Unpair in Settings forgets it on both sides.
- **Look at my screen** - with the link connected, an admin of your starfire can say "look at my discord" (or "look at my
  screen", "what's on my browser") and the chat model calls the `look_at_screen` tool. The page asks starfire Desktop,
  which sends only a screenshot request (an optional app name) to Arty Desktop. Arty puts it to you as an Allow card that
  names the app, and nothing is captured unless you click Allow. When an app is named and Arty Desktop can find its
  window (X11, or X11 windows under Wayland), the card names that window's real title, that window is captured by
  itself and nothing else is sent; when several windows match, nothing is asked and the model is told to use the full
  title; otherwise the card says plainly that the whole screen would be sent. The chat shows each step (Looking at Discord on your
  PC..., Waiting for you to allow it in Arty, Looked at Discord with a small thumbnail you can click to enlarge) and a
  clear line when you said no, Arty is not running or no window matches; the model is told to say it could not look. The
  tool is never offered in a normal browser or to an ordinary account, and the picture is not kept on the server beyond
  that chat message.
- **Work on a folder** - the chat can read, search and edit the files of one folder you pick and run commands in it, through
  ArtyCode on this computer (see [step 6c](#6c-work-on-a-folder-on-this-computer)).
- **Its own icon** - starfire's red logo on a red tile, so it never gets mixed up with Arty Desktop in the taskbar.

### Wayland

Global shortcuts need X11. The AppImage starts as an X11 client (through XWayland) like Arty Desktop does. The shortcut
registers in the headless checks below but has not been tried on a real Wayland desktop. If your desktop does not pass
it through, bind a shortcut in your desktop's own settings to `~/Applications/starfire.AppImage --quick-ask`: it asks the
running app to show the quick-ask window. `STARFIRE_WAYLAND=1` starts the app as a native Wayland client instead. **Arty on this computer** may
then not listen, look or press, because the sign cannot be kept in sight there. The same holds when the program is started
without its launcher (`starfire.bin` in the installed folder); the settings say which of the two it is.

---

## Security

- **Arty's own program**: the starfire page can ask for Arty's state and open the settings after a click, and nothing
  else. Listening, looking at the screen and using the mouse and keyboard each need a click in the settings window, for
  one use or until stopped, and a sign stays on the screen meanwhile. The program opens no port. See
  [One desktop app](../docs/one-desktop-app.md).
- `contextIsolation` on, `nodeIntegration` off, `sandbox` on and no remote module in every window. The starfire window
  has one narrow preload (`preload-web.js`): only the top frame of the configured starfire origin gets it, only while the
  Arty link is on and paired, and it exposes just `linkStatus()`, `lookAtScreen(app)`, `openInBrowser(url, browser)`
  and `controlStep(action, values)`, which takes one of six fixed steps with plain text, number and true or false values
  only (see [Control your PC](#6b-control-your-pc)); the page never names one of Arty's tools. While the link is off
  or unpaired, that same page gets only `starfireDesktopUnlinked`, set to true, and nothing it can call.
  The main process checks the sender and the exact shape of every request again on every call, and `linkStatus()` tells
  the page only whether the link is connected and the checked capability list. Separately, the same top frame learns the
  app's version number (`starfireDesktopApp.version`, for the update notice, only while **Tell me when a new starfire
  Desktop is out** is on), and nothing else. Nothing else in the page can reach the app.
- Working on a folder adds one more object to that same page, `starfireDesktopFiles`, with `open(connection, model)`,
  `ask(text, connection, model, mode)`, `stop()`, `close()` and `onEvent(listener)`. The page can never name a folder, a
  file or a command, and it is not sent file contents, diffs or command output by the app; it does get the model's
  words, which may quote them, and each step's title. The sender is checked on every call, and opening needs a recent click.
- While a folder is open, the page can ask the model questions about it without another click. Whoever controls your starfire
  server could therefore read the folder's ordinary files through the model, but could not change a file or run a
  command without your Allow. Open a folder only with a server you trust, and close it when you are done.
- The Allow window and the file viewer are local pages in their own windows with their own small preloads. Allow counts
  only from that window and only after the request has been on screen for a moment.
- ArtyCode runs as a separate program with a short list of environment variables, without your starfire session. It
  reaches the model through an address on `127.0.0.1` that exists only while a folder is open, takes a random key
  made for that one run, and only answers while a question is running. The app itself adds your session when it passes the request on.
- Every tool call of the model is checked in the app before ArtyCode sees it: only a fixed list of file and command tools, with
  known values, and only paths that really resolve inside the folder (links, `..`, `~`, and on Windows network, device,
  drive, stream and short names). Calls a model writes as plain text go through the same checks. ArtyCode gets the model's
  words with stand-ins for `{` and `\`, and your question with one for `@`, so it can find no call and no file to attach in
  them by itself. The app puts the real characters back for the model and the chat.
- Navigation, redirects and new windows are limited to the configured starfire origin. Any other link opens in the
  system browser (web and mail links only), and only for the main frame right after a click or key press in the window
  (one opening per click); other schemes (`file:`, `javascript:`, `data:` and the like) are refused.
- The app's own pages (address, settings, quick ask) are local files with a strict Content Security Policy
  (`default-src 'none'`, scripts and styles from the file itself only, no network), in a separate session with no
  permissions and all web requests cancelled. Their bridge to the app is a handful of checked calls, and the app only
  answers calls that come from those pages.
- The address must be **https**. `http` is accepted only for `localhost` and local network addresses (192.168.x.x, 10.x.x.x,
  172.16-31.x.x, link-local, `.local`), and only with the tick box on the address screen.
- The Arty Desktop link talks to `127.0.0.1` over plain http from the app's main process only (the pages cannot reach it),
  sends no Origin header, follows no redirects and caps what it reads. Only the settings page can use it. Pairing uses
  SPAKE2 (RFC 3526 group 14): both sides prove they know the 6 digit code without sending it, so whatever answers on
  the port learns nothing it could try codes against, and the token is worked out on both sides rather than sent.
  Before the token is sent on any call, Arty Desktop must answer a fresh challenge with an HMAC keyed by the hash of the
  token it keeps from pairing (`GET /link/proof`); if it cannot, nothing is sent, the light says so and the pairing is
  kept until you Unpair.
- Only the starfire origin is given notification, clipboard-write and full-screen permission, and the microphone (never
  the camera).
- Certificate errors are never overridden.
- The quick-ask text is passed to the page as data, not built into script text.

---

## Packaging notes

The Linux menu entry, the settings location and the Windows build are covered in [Set up starfire Desktop](#set-up-starfire-desktop).
`npm run deb` builds the Debian package into `release/` (the first build downloads electron-builder's packaging tool,
`fpm`, once). The config is `~/.config/starfire/config.json` (address, shortcut and the switches), written with owner-only
permissions; delete it to see the first-run screen again.

### Windows build

`npm run installer` builds an NSIS installer (`release/starfire-Setup-1.0.0.exe`, about 110 MB, per user, unsigned so
Windows SmartScreen will warn). It must be built on Windows. It was built in a Windows 10 VM with the same Electron and
electron-builder versions as Arty Desktop, the tests were run there (all pass, the three that read Unix permission
bits skip), and the installer was installed silently (`starfire-Setup-1.0.0.exe /S`), launched, driven through the
first-run screen to a local test server, and uninstalled: the program folder, both shortcuts and the uninstall entry go,
your settings in `%APPDATA%\starfire` stay. Start with the PC writes and removes the `Run` registry entry. Not tried on
Windows: the tray menu, the global shortcut (the test session had no interactive desktop, so Windows refused every
shortcut there), toast notifications, and the Arty Desktop link (Arty Desktop 1.5.5 has not been built for Windows).

---

## Build

```bash
cd desktop
npm ci
./build-app.sh        # runs the tests, then builds release/starfire-<version>-x86_64.AppImage and release/starfire_<version>_amd64.deb
./build-app-mac.sh    # on a Mac only: runs the tests, then builds release/starfire-<version>-<arch>.dmg and -mac.zip for that Mac's processor
```

The `desktop build` workflow (`.github/workflows/desktop-build.yml`) builds the Linux, Windows, Intel Mac and Apple
processor Mac packages on GitHub's machines. It runs when a `desktop-v*` tag is pushed, or by hand from the **Actions**
tab. The packages are kept as workflow artifacts; the workflow makes no release, and it uses no signing keys.

`npm test` runs the unit tests (Node 20 or newer, nothing else to install). `npm start` runs the app from source.

---

## Tests

```bash
cd desktop && npm test
```

Covers the address rules and health check, the navigation guard and permissions, settings, the shortcut parsing and
registration, autostart entries, notifications, quick-ask delivery, the settings controller, the IPC checks, and static
checks that every local page keeps the strict CSP and that no insecure Electron option is used.

The folder tests use a fake ArtyCode that speaks its protocol (`tests/fixtures/fakeHelper.js`). On Windows they start it
with Node in place of `arty-cli.exe`, and check the path rules against a real disk; on other systems the Windows path rules
are tested with Windows path functions only. The Mac build script test needs Git for Windows there.

The packaged AppImage was also launched headless (`--ozone-platform=headless`, no X server needed) against a local starfire
on `127.0.0.1` with a scratch data folder and driven over the Chrome DevTools port: first run, address checks, sign in, a
restart that stays signed in, quick ask sending a chat, the settings window and a reply notification while the window
was hidden.

---

## Next steps

- Try the Windows tray, shortcut and notifications on a signed-in Windows desktop, and the Arty Desktop link once Arty
  Desktop 1.5.5 has a Windows build.
- Chats kept in step live between starfire Desktop, the website and ArtyCode.
- Carry the quick-ask question through a sign-in when the window shows the login page.

## License

[Apache License 2.0](../LICENSE).
