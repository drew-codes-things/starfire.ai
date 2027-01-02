# Changelog

## Unreleased

### Changed
- **Steps in a folder or through an app key** no longer count as replies of their own: a request that carries on a reply starfire
  just gave is part of it. A short limit is waited out and told in the chat, a daily limit says when it goes on. Two answers after
  one another stand apart, and the line **Thought for 12s** no longer gets a red ring. See [the API](docs/remote-ai-to-starfire.md).
- **No more "calling" and "done" lines** in chats: the line above the reply and its Summary say it. The line counts steps that
  did not work, and the Summary gives the reason while the reply is on the page. See [the steps of a reply](docs/chat.md#the-steps-of-a-reply).
- **The Summary of a reply** is a timeline: a mark for each step on a thin line, results and seconds beside its name, pages as cards that
  fold, and a failed step in red. Steps in a row with the same words are one row that says how many times. On a phone it slides up from the bottom and
  closes with a swipe, a tap beside it or Back. The finished line says **Thought for 12s**. Compare and **Threads** now have
  the same line and Summary. See [the steps of a reply](docs/chat.md#the-steps-of-a-reply).
- **The steps on the Arty CLI page** look like those of the Arty phone app: one line with the step that runs and its seconds, which opens to framed
  rows with the command in colours and its output, and becomes one line that sums up the steps. See [Arty](docs/arty.md).
- **Suggestions on a phone**: the four suggestions of a new chat are one row of small buttons above the message box,
  swiped sideways, and the box sits at the bottom. A low page, such as a phone held sideways, has no suggestions. A computer
  looks as before.

### Added
- **Your own search server**: under **Settings > Connections > Web search**, or with `SEARXNG_URL`, an admin can enter the address of a
  SearXNG server. Web search and deep research ask it first and use the public site when it fails. See
  [your own search server](docs/tools.md#your-own-search-server).
- **Tool levels for every model**: a local model, or one on an address added by hand, now only looks things up, and each change
  waits for approval, until it passed a short check of made-up questions. What such a server says about a model (name, size) can
  lower its level but never raise it. App keys, Desktop folders and scheduled tasks follow the same level. OpenAI, Anthropic and
  Ollama Cloud keep all tools without a check. The check starts by itself only on a home address without a key; the others wait
  for a button under **Settings > Connections**, where admins also see the results. See
  [tool levels](docs/tools.md#tool-levels-for-local-models).
- **Dragging on your PC**: `control_my_pc` has a `drag` step for files, sliders, selections and windows, also into another
  window. Arty Desktop asks every time and names both places. An Arty Desktop without the tool refuses the step, and the
  chat says so. See [Control your PC](desktop/README.md#6b-control-your-pc).
- **Team channels**: **Channels** in the sidebar holds places where the accounts of a starfire write to each other, in
  threads, with files, search, unread counts and mute. A model answers only when it is addressed by its name, with the
  channel's own model and instructions; it sees only that channel and has no tools. Channels are private or open, have an
  owner and moderators, and are in backups. A plugin that blocks messages holds there too. An admin sees channels whose owner cannot act and gives them to a
  member. Admins and roles with the new permission make them. See [channels](docs/channels.md).
- **Plugins**: under **Settings > Plugins** an admin can install a small file that changes what a chat sends or what a reply
  shows: text in the system prompt, a model or a setting, a prefix, a block with a reason, a replacement, a hidden match or
  a footer. A plugin holds no code. starfire first says in plain words what it changes, it is off until switched on, for all
  accounts or some, and the chat says when one changed something. A message that a plugin blocks is not sent to a model later
  either. See [plugins](docs/plugins.md).
- **Phone app**: starfire can be added to the Home Screen on iPhone and Android and opens full screen, with its own icon,
  an offline page, a button for an access page that wants a new sign-in, and a hint that shows once in a phone browser.
  `SERVICE_WORKER=false` switches the offline part off. See [Phone app](docs/phone.md).
- **Outgoing webhooks**: under **Settings > Webhooks** an admin can have starfire call an address when a chat is made, a
  reply finishes, an account is added or a model fails. Calls are signed, tried again when they fail, and listed in a log
  with a test button. Chat text is only sent when the admin ticks a box for that webhook, and private or local addresses
  are refused unless allowed. Nothing is sent by default. See [automations](docs/automations.md#outgoing-webhooks).
- **Analytics**: **Settings > Analytics** shows admins the replies, tokens and errors of all accounts per model and per
  day, without message text. See [chat](docs/chat.md#usage).
- **The steps of a reply**: a line above a reply names the step that runs now and says how long it has been worked on, and
  opens a **Summary** of each step that really ran: searches with their words, pages with their site, files and connected
  tools with their name, and what failed or was refused. It stays with the saved
  reply and is in the JSON export. Arty tells its own steps, and its line reads like in Arty's own apps, such as
  "Searching the web... 4s". See [chat](docs/chat.md#the-steps-of-a-reply).
- **Continue in ArtyBox**: with an ArtyBox address set by an admin under **Settings > Connections**, a chat has a button that
  hands its visible words to ArtyBox in a new tab, only after a click. Off by default. See
  [chat](docs/chat.md#continue-in-artybox).
- **Only the tools a request needs**: a chat turn sends the tool groups its words call for, plus a short list the
  model can load more from, which saves tokens. On by default; turn it off under **Settings > Tools**, per account
  or (admins) for the whole server.
- **Source numbers**: replies that use your documents, web search or deep research cite passages as `[n]`; select a
  number to see that passage highlighted, with a PDF opened at its page, and whether the source has since changed or
  been deleted. Uploaded PDFs are now kept (they count towards the document storage limit).
- **starfire Desktop: a switch for Arty**: the first part of one desktop app. **Arty on this computer** in the desktop
  settings will fetch and run Arty's voice, small window and screen control, with one tray icon and no pairing code. It
  is off by default and this version has no voice parts to fetch yet, which the switch says. The setup with an app key,
  the Allow card for each step and the small window with what was heard are ready for it. See
  [One desktop app](docs/one-desktop-app.md).
- **starfire Desktop: work on a folder on this computer**: the plus menu opens a folder you pick, and the chat's own
  model, local or online, can then read, search and edit its files and run commands there. The work is done by ArtyCode,
  which has to be installed on that computer, under its allow, ask and deny rules and its sandbox. Every command and every edit waits for **Allow once**
  in a window of the desktop app that shows the exact command or change. Files outside the folder and files that keep
  secrets, such as `.env`, are refused, and an online model is only used after a clear warning. Without ArtyCode there is a
  look-only file viewer. Needs this server version and starfire Desktop 1.3.0 or newer. See
  [the desktop guide](desktop/README.md#6c-work-on-a-folder-on-this-computer).
- **Threads**: a view of handed-off work (replies the server is writing, task runs and questions between chats) with
  each tool step, the approvals it is waiting for and **Stop**. Stop now also cancels the running tool, including a
  shell command, and says when something had already started and may still finish; in a temporary or side chat it
  cancels the tool but cannot show that warning. A stopped reply keeps what was written so far, marked as stopped. Work
  lost in a restart shows as lost. A file edit is refused if the file changed after it was proposed.
- **Ask another chat**: one saved chat can ask another of the same account. The answer is quoted text that joins a
  chat only when you add it. Deleting either chat deletes the question and the answer.
- **Change-only automations**: an automation can first check a web page, one JSON field or a webhook body field and ask
  the model only when the value changed. A run woken that way gets either your own data or the internet tools, never
  both. See [Automations](docs/automations.md#only-when-something-changes). Going back to an older version
  [loses the watches](docs/automations.md#going-back-to-a-version-without-watches).
- **Projects**: group chats under shared instructions, files and memory. What a project chat remembers, the
  files added to the project and the PDFs attached in its chats stay in that project, account memory is only written
  from one when you say so, and deleting a project removes its files and memory after asking whether to keep its
  chats. See [chat](docs/chat.md#projects). **Going back to an older version loses the project grouping**: the
  first time the older version saves any chat, every project chat becomes an ordinary one, and updating again does not
  group them back. The projects themselves, with their files and memory, stay on disk.
- **Roles**: **Settings > Roles** makes roles from a list of permissions, and an account can be given one instead of
  admin or user. Nobody can give more than they hold, and the last active admin cannot be removed. Existing accounts
  keep admin or user, which hold what they did before.
- **App keys for chosen areas**: a key can open areas such as notes or usage instead of, or as well as, models, and
  never does more than its account can do at that moment. Existing keys stay models only.
- Changes to roles, accounts' roles and app keys are written to the log in lines starting with `audit:`.
- An older version refuses accounts with a made role and keys with chosen areas, and nothing is lost when you
  upgrade again. If the roles file cannot be read, an admin can start again from **Settings > Roles**.
- **Live code previews**: an HTML or SVG block in a reply has a **Preview** button that runs it in a sandboxed side
  panel, with edit, rerun, **Stop** and **Send to chat**. The code cannot see your account or the chat, and
  ordinary web requests need your permission for that preview, but a browser cannot stop it from contacting the
  internet or your home network altogether. React and diagram blocks can be edited there but not run, as starfire
  ships no library for them. Limits are listed under **Live previews** in docs/chat.md.
- **Passkeys**: log in with a fingerprint, face, screen lock or security key. Add, rename and remove your own under
  **Settings > Account > Passkeys** after entering your password again; the password keeps working. They work at the
  `PUBLIC_BASE_URL` address (or `http://localhost:<PORT>`), follow the same login limits as passwords, and are left out of
  backups. An admin can remove a person's passkeys but not add one, and a password reset removes them.
  After changing your own password the page lists the passkeys that still log in and offers to remove them.
- **An account change ends its replies**: changing or resetting a password, removing the other sign-ins and passkeys
  at once, and disabling or deleting an account stop every reply, open stream and unanswered question of that account
  before the change is confirmed, in your own browser too. The chat says why the reply stopped.
  Closing an account also ends its automations, however they were started, and so does a role that loses the right to
  chat or to automations. Nothing new is kept for a closed account.
- **Context view and Compact**: **Chat controls** shows how full a saved chat's context is (instructions, tools and
  messages, estimated at about 4 characters per token) against the budget each prompt is really cut to (the model's own
  window is named separately when known), the point where
  summarising is worth doing, and any older messages already left out of the prompt. **Compact** summarises all but
  the last four messages into one kept summary with the chat's own model; the originals stay in the chat's record
  and **Undo compact** puts them back (the last 5 compactions per chat are kept). Arty connections cannot be compacted here, as Arty keeps its own memory.
- **Image service**: `IMAGE_SERVICE_URL` and `IMAGE_SERVICE_KEY_FILE` point `generate_image` at one image service
  (OpenAI-style `/v1/images/generations`, PNG in `b64_json`). When set it is the only place pictures come from: no
  ComfyUI, OpenAI or chat connection is tried, and a service that is down or refuses gives a plain error.
  The service is a model (`IMAGE_SERVICE_MODEL`, default `image-service`) in each account's model list: admins
  always have it, other accounts only when an admin ticks it, since it counts as a restricted model.
- **Arty undo bar**: an admin chatting with an Arty model sees "Sending held: ... in 7 s" with an **Undo** button
  while Arty holds an email send or a delete in its 10 second window. Saved chats now send their id to the Arty
  connection (`X-Arty-Chat-Id`), so saying "undo" in the chat only stops that chat's holds.
- **Wait note**: when Arty says the GPU is busy, a note above the chat gives the reason and the estimate.
- **Settings > Arty later** (admins): questions Arty is holding for a free GPU, the answers it got back with, and
  Cancel for a waiting one.
- **Recently learned** and **Forget these minutes** on **Settings > Arty memory**.
- A thumb on an Arty reply (admin, saved chat) is also sent to Arty and removed when taken back; temporary and side
  chats and other accounts' thumbs never are.

### Fixed
- **Temporary and side chats leave nothing behind unasked**: attached pictures, audio and video and files made by tools go when the
  chat is closed, or a day after its last message when the page vanished, unless a saved chat, note or channel uses them. An attached PDF is read without joining Knowledge. A tool asks before
  it changes memory, notes or tasks. The server's log and the `model.error` webhook leave out what a model server said, a side chat adds no
  plugin marks to its main chat, and the browser does not bring back typed words. See
  [what stays](docs/chat.md#temporary-and-side-chats).
- **A file that is no longer kept** does not stop a chat: the reply says once which file is gone, leaves it out and goes on.
- **The list of models** says **careful** beside a model that only gets the careful tools.
- **The steps of a reply** count one step that failed once when the reply ended inside it.
- **Search servers** that answer with a huge list no longer hold the search up: a thousand entries are looked at.
- **Temporary chats are never kept in the browser**: after a reload such a chat came back as an ordinary one, and the next message saved
  it to the history. A chat left behind by an older version is removed once.
- **Web search** no longer says "no results found" when the search site refuses starfire, wants a check that a person is there or
  can't be reached. The model is told which it was, and that searching again won't help after a refusal. The Summary shows
  such a search as failed.
- **A refused file**: everybody reads one sentence with the name of the file. Only an administrator can unfold what the model server said.
- **Saved keys** are found in more places: in every error field of an answer to a program using the API, also when it is split over two
  lines, and in keys written for an address in small letters or with a plain slash.
- **A model that sends nothing back** is also told when its answer holds only the sign of the end or a sign of life.
- **Titles** in scripts without spaces, such as Japanese, lose their Markdown stars again.
- **Errors**: saved keys are also taken out of what an administrator reads from Arty, of the reason a file was refused, and of an
  error that a model server sends inside a good answer to a program using the API, also when nothing marks it as an error.
- **A model server that sends very long empty lines** can no longer hold up starfire.
- **A failed reply**: its original message can no longer be opened by somebody who has become a normal user in the meantime.
- **A model that sends nothing back**: the chat says so. It ended without a word before.
- **Titles** keep stars that belong to them, such as 2**10. The red error line is easier to read in the light theme.
- **Menus and folders**: the highlighted line above the message field stays in view with the arrow keys, and "Opening the folder…"
  stays until the folder is open, also when somebody asks twice.
- **Opening a folder**: the chat shows "Opening the folder…" while ArtyCode starts. Nothing was shown for some seconds.
- **A folder with a model that may not use tools**: the chat now says once that this model cannot work in folders, or can only
  look at the files, and which model to pick instead. It did nothing before and gave no reason.
- **A refused step in a folder**: the chat showed words that are meant for the model. It now says in one sentence what was not
  done, such as "You did not allow this command".
- **Menus stay in the window**: the **+** menu of a new chat ran over the top of the window, so **Upload files** could not be
  clicked. Each menu now takes the room that is free, opens to the other side when there is more, and scrolls inside, also on
  a phone with its keyboard open and with large text.
- **starfire Desktop after "Cannot reach"**: when that window was closed, opening starfire from the tray showed an empty dark
  window, also once the server was back. The page is now loaded again.
- **starfire Desktop on a small screen**: the main window and the settings open no larger than the screen. On a screen 768 pixels
  high the end of the settings lay below the edge, and that window cannot be made smaller by hand.
- **First start at home without https**: with the box "without https" ticked, an address like `localhost:8080` is now tried over
  http. It was tried over https and could not be reached. Without the box the message says what to do.
- **When a model fails**: the chat, side chats, Compare, threads, channels, pictures and speech say in one plain sentence what
  happened and what to do, for example that the model needs more memory than is free. What was already answered stays.
  Administrators can unfold the original message; other accounts are not sent it. It is always in the log, without keys.
- **Automations**: the form shows the time, weekday or cron field only for a schedule that uses it, keeps what was typed
  when the schedule is switched back and forth, and does not send what is hidden.
- **Arty pages without an Arty**: they say quietly that this part is optional and where an administrator can connect it.
- **Settings**: plainer words above the list of connections and on the hardware page.
- **Replies on a phone**: a wide table keeps its words whole and scrolls, and columns keep their alignment. A list of tasks
  shows which ones are done. Titles and suggested questions no longer show Markdown stars.
- **Keyboard and screen reader**: menus, Compare and the chat controls take the focus and give it back, a menu closes when Tab
  moves on, and the boxes of memories and checklists and the button of each chat and folder have names of their own.
- **Work on a folder on Windows**: starfire Desktop finds an ArtyCode that pipx installed also when `.local\bin` is not on PATH. An
  ArtyCode that ends before it answers, as an older one does, is said to need an update. A byte order mark stays in the change
  that is shown when this ArtyCode keeps it, and the crash window no longer shows `\r` after each line.
- **Long notices with large text**: a notice at the top of a chat no longer pushes the message box off a small screen or
  lies under the start page. It scrolls inside when there is no room, and a long word breaks.
- **Reloading after "Try again"**: a reload shows the offline page after 8 seconds again when the server does not answer.
- **Long answers no longer hold up everybody else**: the check that no answer crosses the line about minors reads a long text
  in a process of its own, about two to three times as fast, and other chats go on meanwhile, without waiting for the long
  texts of somebody else. An answer too long to be checked is refused in plain words. A tool call for an app waits for that check
  whatever comes in between, and the app is told when the call was cut or the connection broke. See [long answers](docs/data-and-security.md#long-answers-and-the-check).
- **New chat during "Continue this reply"**: the added words are saved in their own chat, and no empty chat is made. In a
  temporary or side chat the continuation ends.
- **A dropped connection**: **New chat** frees the box even while the old chat is still being loaded again.
- **Starting starfire**: only `python server.py` still installs missing packages by itself, no longer every import of the server.
- **Stop while a dropped reply is loaded again**: what was already written stays in the chat, marked as stopped.
- **Small answers that fill the memory**: an answer of another server is now also refused when it holds far more values than
  an ordinary one, before it is read as JSON. Answers of ComfyUI and Arty may be 8 MB, one line of a chat and all tool calls
  of a reply 8 MB, an answer with a picture 24 MB, plain text of an MCP server about 40 MB. A tool answer that is too big fails
  only its own call and says so. An app is told not to run a tool call from a reply that was stopped or ended in the middle.
- **Cut tool calls**: a tool call whose arguments were cut off is no longer run without them; the chat says that it did not run.
- **Answers that drip in**: what a person waits for ends after 30 seconds, making a picture or sound after its own limit (speech ten minutes).
  Downloads and long chats that still make progress have no such limit.
- **Endless answers of other servers**: pictures and result pages of a search, MCP servers and their sign-in pages, ComfyUI,
  and voice and checkpoint downloads are now read up to a limit too, and the text sent along with a redirect is not read at
  all. In a streamed app reply, tool calls count towards the 8 MB that may wait in memory until the reply ends.
- **Endless answers of a model server**: every answer, model list and error text is now read up to a limit.
  Replies are asked for unpacked; one packed with gzip all the same is unpacked in small pieces up to that limit, and any
  other packing is refused unread. A streamed app reply may be 1 GB long, of which at most 8 MB may wait to be passed on.
- **Folders in the chat list**: a new chat stays in the folder it was started in, also when another is begun while it is first
  saved.
- **starfire Desktop folders**: a reply that ends because you left its chat is marked as stopped.
- **New chat during a reply**: the box to write in no longer stays locked, and nothing of the old reply shows in the new chat. The
  reply goes on and is saved in its own chat.
- **Every page tried in a browser at phone, tablet and desktop width**: a chat opens at its end and stays there when it
  is rated; connection failures and unreadable files are explained in plain words; buttons say which field is empty
  instead of doing nothing; a member no longer sees tools that only run for an admin; the model access window keeps the
  focus; and on phones, cut words, covered buttons and small touch targets are fixed. Coming back to a page no longer
  moves someone who reads far above. Text files with a few stray bytes and UTF-16 or UTF-32 text are read.
- **Names of accounts**: a name with half of a character no longer stops the list of accounts and the channels; it is refused,
  and one that is already stored is shown with a replacement character. Admins can rename an account. A rename is logged, a new
  name may not hold hidden characters or ones that turn text round, your own new name shows at once, and admins see email
  addresses where channel members are chosen. A damaged name no longer stops a restore or a list of app keys or passkeys.
  New email addresses follow the rule of names, and a backup whose damaged ids or addresses would collide is refused.
- **Keys and connection errors**: a key with a line break in it no longer reaches the log, a certificate that isn't
  trusted is named as the reason, only admins read host names in chat errors, and an app key gets its reply back whenever
  nothing was sent, on every kind of connection.
- **Encodings named by the other side**: text from web pages, mail, search results and model servers is read with
  ordinary encodings only, and research pages are read outside the server's main loop with a time limit. A page or mail
  naming a slow encoding could freeze the server for seconds.
- **Who can make pictures**: `generate_image` is offered only to admins and accounts given the image model, and
  `generate_video` only to admins; a call from any other account is refused on the server (chat, scheduled tasks
  and every tool loop), checked again on every call. Before, any account could use them.
- **Email**: folder names and search text are sent to the mail server quoted, and a folder, search, username or
  password with a line break or control character is refused (400) before the server is contacted; a message uid
  must be one number. A crafted folder could otherwise add IMAP commands, such as deleting every message.
  Folder names without quotes after the delimiter (`(\HasNoChildren) "/" INBOX`) are read whole, not as `/`.
  The username is quoted at login, folder names outside ASCII use modified UTF-7 both ways, search text outside
  ASCII is sent with `CHARSET UTF-8` (it used to fail with 502), and folder names and search text over 1000
  characters answer 400.
- **Email rules**: a rule made on the page applies to all matching mail in its folder, found by a server search
  and worked through 50 messages a check; a rule made any other way only acts on mail that arrives after its first
  check, is marked "new mail only" on the page and can be switched to all mail there. A folder whose UIDVALIDITY
  changes counts as a new folder, and a rule with a bad folder name answers 400.
  A page rule that deletes or archives asks first, since it acts on mail already in the folder; Apply to all
  mail pressed during a check is kept.
- **Model access**: if `model_access.json` cannot be read, accounts other than admins may use no model until it is
  fixed (it used to mean no limits), and changes to it answer 503. An account entry that is not a list gives that
  account no model. Helper jobs only run on the main model for accounts that may use it, otherwise on the model
  the page chose.
- **Data problems**: admins see a banner naming each data file starfire could not read (moved aside, cannot be
  opened, or an unreadable `model_access.json`) and what happened, until it is fixed; other accounts never see it.
- **Stores**: a data file that is not JSON, not UTF-8 or the wrong shape is moved aside as
  `<name>.unreadable-<date>-<time>` instead of being read as empty and replaced on the next save. A file that
  cannot be opened (permissions, too many open files, disk errors) fails the request and stays where it is, and
  what the account, the model and task runs see is "a data file could not be opened; an admin has been told"
  with no path; the keys, documents and login files are reported on the admin banner too.
- **Accounts**: deleting an account also removes its mail passwords (even with a damaged mail account list), model
  list and remembered sign-in addresses, and removes the login last so a failure part way answers 503 and can be
  retried. Importing logins again only adds
  accounts that don't exist yet; existing ones keep their role, password and disabled setting.
- **MCP**: a tool result the server marks as an error reaches the model and the page as an error, and stdio MCP
  servers close without the "cancel scope" error at shutdown.
- **Logs**: model, embedding, image, Arty and MCP server addresses are logged as `scheme://host:port/path`,
  without a `user:password@` part or query keys, including addresses inside logged errors and tracebacks and
  passwords that hold quotes or spaces, from every logger on the server (uvicorn, asyncio and library loggers
  included) except uvicorn's access lines.
- **Tasks**: a task the model runs now from a chat goes through the same checks as a scheduled run (model access,
  quota, remote rules, no desktop tools); it used to run the task's model straight on the chat's connection.
- **Notes**: an impossible due date ("tomorrow at 25") answers 400 with the reason, not 500.
- **Memory**: an edited memory is searched by its new meaning.
- The warning for a model list that cannot be read names the connection's host and port as well as its label.

### starfire Desktop 1.3.0
Changes since desktop-v1.2.0:
- A version for macOS, for Intel Macs and for Macs with Apple processors, with a menu bar icon, Dock click and a
  microphone question at first use. It is not notarised, and it has not been tried on a real Mac yet.
  [How to open it](desktop/README.md#1-install).
- Work on a folder on this computer, through ArtyCode, with every command and edit waiting for your approval.
- The page offers an update only when the release has a build for your system.
- GitHub builds the Linux, Windows and Mac packages when a `desktop-v` tag is pushed.

## 1.3.0 - 2026-11-27

### Fixed
- **Stop response**: the stop button is now labelled "Stop response" for screen readers. Esc and the button stop a
  reply through the same action, in every phase: while the message is still being prepared, while the server checks it
  (before any reply text), and while it streams. Each send carries a turn id, and a stop for that id cancels the
  server's run, or is remembered for ten minutes so a run that has not started yet never starts and nothing is
  placed in the chat. A stop the server refuses is shown in the chat instead of being ignored.

### Removed
- `FALLBACK_MODEL`: no other model ever answers in the main model's place. When the main model fails before
  writing anything, the reply says "The main model couldn't answer just now (reason). Try again in a moment, or pick a
  different model in the model list." Helper jobs get the same error, and the next request asks the main model again.

### Changed
- Arty Auto never moves to another model by itself when a default model (or `TASK_MODEL`) is set: no first-listed
  or leftover guess, the agent guess takes only an exact name such as `Arty` (never `arty/*`), and hidden models
  are never guessed for pictures. When the default model isn't listed Auto says so; an account that may not use the
  default model picks a model by hand. A blind model picked by hand still gets a hidden picture helper.

### Added
- Naming a model in a chat message ("use the 14B to summarise this", "from now on use X") runs the reply on
  that model with the account's own access rules; two matches get "Which one did you mean: A or B?" and hidden
  models can't be named. Only the chat page opts in (`names_a_model`), only the typed text of the latest message
  counts, a name must be a whole id, a label or a short form of a label, and "from now on" moves the picker
  instead of being read back from the chat. A refusal never names the model.
- **starfire Desktop update notice**: inside starfire Desktop the page shows "Version X is available" when a newer
  `desktop-v*` release is on GitHub, with a link that opens the release page in your browser; Dismiss hides it for
  that version only. The page checks shortly after it opens and then once a day through `GET /api/desktop/latest`
  (signed-in pages only); the server asks the GitHub releases API for drew-codes-things/starfire.ai at most once
  every 6 hours (pages of 20 releases, usually one, at most 5 when no desktop release is among the newest; 5 second
  limit in all, 256 KB cap per page counted before any decoding, compressed answers refused, no cookies or account
  details). When GitHub can't be reached it keeps the last answer and tries again after 15 minutes. Nothing is
  downloaded or installed, and a normal browser never sees the notice. `DESKTOP_UPDATE_CHECK=false` turns it off for
  the whole server.
- `control_my_pc`: in starfire Desktop with the Arty Desktop link connected and **Use your mouse and keyboard** on in
  Arty, an admin chatting with a local model can ask the chat to work their PC ("open my Discord and open the chat with
  skype"). The tool's steps are Arty Desktop's own: list the open windows, open an app, click, type, press keys, scroll,
  and a screenshot through the existing look path. Every step is one Allow card in Arty Desktop; once anything from
  outside has entered the turn (web, documents, email, the screen, a step's own result) starfire asks first as well.
  One reply may take at most 8 steps. Each failure (control off, not linked, Arty not running, you said no, nobody
  answered, Arty busy) reaches the model as a plain message, so the reply says what did not happen. Never offered to
  remote or ruled connections, `remote/` or cloud models, the smaller-model tool set, ordinary accounts, `/v1`,
  scheduled tasks or any other run that cannot show a card.
- When an admin chats in starfire Desktop and `control_my_pc` is not offered, the model gets a one-line note saying
  why and what to change (starfire Desktop not linked, Arty Desktop not running, screen control off in Arty, starfire
  Desktop too old, a remote model, or a model too small for the tool), so it says "I can't control your PC
  right now because ..." instead of claiming it can only take screenshots. Ruled connections, `/v1` and ordinary
  accounts get no note and hear nothing about the PC.

### Changed
- The README now follows the layout of the other projects: badges, a contents list, a screenshot, short sections, a
  "What it can do" and a "Limitations" section, and a pointer to controlling your PC through starfire Desktop. The
  documentation index no longer describes the local model servers by name. A new test checks every relative link and
  heading anchor in the Markdown files and that the README and the docs index link every docs page.

### Fixed
- A chat whose checks fail in an unexpected way after the keep-alive lines have started now ends with starfire's
  error message instead of a broken connection; the details go to the server log.
- starfire Desktop says "Your reply is ready." only when the page has a reply with text, not when a chat stream ends
  with an error. The page tells Desktop through a call offered only to the starfire page in the main window; an older
  Desktop keeps its old notice and an older page shows none.
- Looking at your screen: when ArtyEngine says the chat model cannot see pictures, a vision model the engine confirms can see
  describes the screenshot, but only one on the chat's own connection or inside the home network (never a `remote/` model,
  an outside connection or one under Arty's rules); the step line names it, and with none nothing is captured and the
  chat says so. A model nobody says is blind is handed the picture as before. Markers inside a description can no longer
  rebuild the end marker, and the describe call runs without thinking.
- A model error after a tool ran ends the reply with a saved note instead of losing the turn; the error detail stays in the
  log, and a collected answer raises even an error with no text.
- Main model: a connect or pool timeout and the engine's "model busy" answers no longer hand the reply to the fallback or
  start the 10 minute rest; a busy answer is waited out once (5 seconds) and the main asked again.
- The Arty Auto "Default model" and "Coding model" count only when they are local models starfire can see; Arty, models
  through Arty, remote, retired or unknown ids fall back to `TASK_MODEL` with a log line, and the Settings lists offer
  local models only.
- Helper jobs and plain chats on any qwen3 model (including `hf.co` ids such as Qwen3.6) are sent `think: false`
  unless asked otherwise, and helper jobs on them get 1024 tokens.
- An account without Arty starts on its first local model, and on a Remote model only when nothing local is allowed.
- starfire waits for Arty's rules longer than Arty's 300 second safety check, and still refuses when the wait runs out.
- An Arty reply its fallback wrote is saved, counted and labelled as the fallback model.
- The length-limit note is never sent back to a model or read aloud; a reply that was all thinking says so; scheduled
  and tool-run results get "(This result was cut off at the length limit.)" and helper jobs no note.
- A `MODEL_RENAMES` target that brings its own tools goes to Arty's connection (`ARTY_BASE_URL`), and a model server
  refuses it clearly when there is none. Scheduled tasks, email rules, saved choices and chats follow the renames.
- Auto takes an admin-named model from the local connection when the same id is also listed remotely.
- Only Arty's own connection (or a model that brings its own tools) may name the model that answered a reply.
- A page chat whose checks with Arty take over 10 seconds starts its stream with keep-alive lines every 15 seconds, so a
  proxy such as Cloudflare (125 s) does not cut it off; no reply text is sent until the checks pass, and a failure
  ends the stream with starfire's own message.
- App keys: a streamed `/v1/chat/completions` reply gets the same keep-alive lines while Arty's checks run, and a
  failure ends it with an OpenAI-style error event and `data: [DONE]`. Whole (non-streamed) replies are unchanged.
- The starting model counts a `remote/` model as remote, as the server does, and never picks an embedding model.
- A saved Default model is no longer reported as missing before the first model listing.
- An account with only remote models no longer sees the Arty tab or Arty Auto.

### starfire Desktop 1.1.0
Changes since desktop-v1.0.0:
- The update notice above: the starfire page in the main window learns the app's version number through the page
  preload, and nothing else; the main process still makes no outside request. A new switch in Settings, **Tell me
  when a new starfire Desktop is out** (on by default), turns it off on that PC.
- Links to Arty Desktop by itself when both run as the same user, without flipping the link switch.
- Arty Desktop capabilities, a Capabilities panel in Settings and **Open pages in your browsers**.
- A site too long to show on the open in browser card is refused.
- No longer says Arty makes a new offer after too many tries.
- A **Set up starfire Desktop** guide in `desktop/README.md`.
- Passes `control_my_pc` steps from the starfire page to Arty Desktop, and refuses before sending any step it would
  not show truthfully on its card, such as text Arty Desktop would type differently from how it is written.

### starfire Desktop 1.2.0
Changes since desktop-v1.1.0:
- "Your reply is ready." is shown when the starfire page reports a reply with text, not when a chat stream simply
  ends, so a stream that ends with an error no longer says a reply is ready. The page tells the app through a call
  offered only to the starfire page in the main window, so an older page shows no notice with this app.

## 1.2.0 - 2026-11-26

### Changed
- Settings: the model tick list is always shown; unticking a model while All models is on switches it off.
- Models on a connection that is down are listed as offline in the access list and the chat picker, also after a restart (last known lists are kept in the data folder), and models of connections outside the home network sit under a Remote heading.

### Fixed
- Remote model rules, second round: Arty checks every message the caller wrote since the last reply (newest first,
  tool results included), not only the last user message; on a ruled connection `/v1` refuses roles other than
  system, developer, user, assistant and tool and content parts other than text, and the web chat refuses other
  roles and files Arty can't check. Deep research on a ruled connection asks the model under Arty's rules, and the
  email tool refuses ruled connections and `remote/` models. The long dash filter keeps only the unsettled end of a
  line, so long replies stream in time in line with their length.
- Quick complete, scheduled tasks (when saved and when run), email AI actions and email rules only send a model
  the connection lists, as the web chat does.
- `/v1` app-key API, second review: a whole reply, and a stream still waiting for the model server's headers, stop
  within a second when the caller hangs up, even behind the page middlewares (the server's own receive is kept by an
  outermost layer); a translated stream that only sends thinking or tool-argument pieces still meets its deadline and
  stops on a revoked key, and its raw size is capped at 8 MiB; a number too big to hold (`1e999`) is a 400; a reply
  stopped for being too long or too slow is no longer given back to the key's daily limit.
- Web chat: only a model the connection lists is sent (a stale list is checked again first; Auto and Arty work as
  before); models behind a list that is only unreadable are shown as usable, not offline; an attachment refusal
  names the connection by its label, never its address.
- Model access: restricted names are also caught with quantisation, imatrix and split-file suffixes after a dot
  (`x-abl.i1-Q4_K_M.gguf`, `x-abl.bf16-00001-of-00003.gguf`), a copy number (`x-abl (1).gguf`) or a trailing slash.
- The /side command checks for an offline model before it rewrites the composer, a voice call ended during that
  check sends nothing, and an older model list answer can no longer overwrite a newer one in the picker.
- `docs/development.md` gives a Node test command that works on Node 24.
- Third review: the web chat checks a connection it has never checked before it takes a model name; the `/v1`
  reply size cap counts unpacked text and asks the model server for identity encoding; a reply is given back to the
  daily limit only when the model server could not be reached or refused it (a read timeout after sending counts);
  a dot inside a version number (`qwen2.5`, `gpt-4.1`) is no longer a place where a restricted pattern can cut a name.
- Fourth review: a first chat to a connection that has never been checked runs the check first, so a connection
  that turns out to be down answers 503 instead of letting any model name through; a `/v1` reply that fails after
  the model server sent thinking or tool argument pieces still uses up a daily reply, and a refusal from the model
  server is given back only when it came within 5 seconds of sending (a server that was never reached still gives
  it back however long the attempt took).
- Fifth review: a model server chunk whose fields have the wrong shape (a choice, delta, message, tool call or
  event that is not an object, text that is not a string) is skipped like an unreadable line instead of breaking
  the reply; a failure inside starfire while answering a `/v1` request gives the reply back only within 5 seconds
  and before any text, and a streamed reply now ends with an error event instead of breaking off.
- Sixth review: tool call indexes sent as digit strings or whole floats keep their calls apart again, tool call
  arguments sent as an object are kept, a numeric tool call id is kept as text, reply text sent as a list of text
  parts comes through, and the first skipped field in a reply is logged so an empty reply can be traced; a
  scheduled task refused for an unlisted model no longer leaves its model call unawaited.
- Seventh review: empty object tool call arguments followed by string pieces keep the real arguments, and a tool
  call index sent as a digit string longer than 9 digits is skipped instead of breaking the reply.
- Eighth review: a number too long to convert (over 4300 digits) anywhere in a model server chunk or inside tool
  call arguments is treated like unreadable JSON, so the line is skipped or the arguments are empty, instead of
  breaking the reply.
- Ninth review: tool call arguments holding Infinity, NaN or JSON nested too deep to read become no arguments, so
  the next round can still be sent; a tool call with no name is dropped and logged, and a tool name that is not
  text is refused as not enabled; a line nested too deep to read is skipped; token counts and durations that are
  infinite, NaN or too large to divide are left out of the usage figures.
- Tenth review: tool call arguments that are not an object (a list, text, a number or null) become no arguments
  in every reader and in earlier tool calls sent back to a model server; token counts above 10^12 are left out,
  so adding two of them can no longer break the usage line.
- Remote model rules: quick complete, scheduled tasks and every other model call on a `REMOTE_RULES_CONNECTIONS`
  connection (matched by id or by host) go through Arty's rules; email AI and email rules refuse those connections
  and `remote/` models; `remote/` names are refused on the ArtyEngine connection; ruled replies pass the always-on safety
  guard; the long dash filter knows double backtick spans, `~~~` fences and
  indented code, keeps a comma after inline code and writes number ranges with a hyphen; Arty's LAN address is no
  longer shown when it is down, and an Arty without `/v1/rules` is reported as out of date.
- `/v1` app-key API: request bodies are capped at 4 MiB and checked off the event loop (at most 200,000 JSON values,
  64 levels); NaN, Infinity, lone surrogates and tools without a name are a 400. Whole replies are read with an 8 MiB
  cap, error bodies are never read, identity encoding is asked for, every reply has a 20 minute deadline, a key may
  run 3 replies at once, and a whole reply stops at once when its caller leaves or its key is revoked. A stream that
  breaks off ends with an `upstream_error` event. Requests to a `REMOTE_RULES_CONNECTIONS` connection get Arty's rules
  as in the web chat (502 when Arty can't be reached).
- App keys: grant names with spaces around them are refused; the key file keeps entries with unknown fields, logs
  skipped ones and is set aside, not overwritten, when unreadable.
- The model picker and the connection check share one capped fetch; one bad entry no longer drops a connection's
  list; a connection whose list shrank no longer shows old models as offline; a list that is only unreadable does not
  block chats; an offline connection is re-checked at most every 10 s and only after the reply quota allows it.
- Ordinary accounts see a connection's label or "Connection N", never its address; admins see host and port, never
  the sign-in part. A provider-wide key is only sent to that provider's own servers.
- Model access: names holding `*`, `?` or `[` can be ticked as exact names, restricted patterns also catch
  file-style names (paths, extensions, underscores), an account's list may hold 1000 entries, a save without
  `models` is a 400, and the Open WebUI import gives new accounts the default models (an account that cannot get them
  is not made).
- The picker refresh leaves a running reply alone, offline models are refused before a chat is forked or attachments
  are taken, the @mention popup skips offline models, and the access dialog can add a pattern again.

### Added
- `REMOTE_RULES_CONNECTIONS` (connection ids): models on those connections answer under Arty's rules. starfire asks
  Arty (`ARTY_BASE_URL`) for its system prompt and safety check for the model, uses it in place of its own, keeps the
  chat's own instructions after it, sends a request Arty would decline straight back without asking the model, and
  takes long dashes out of the reply (not out of code). Only the tools in `REMOTE_TOOLS` (default `search_web`,
  `deep_research`, `find_image`) are offered, with no connectors and no desktop; scheduled tasks on those models get
  the same. When Arty can't be reached the chat is refused rather than answered without its rules.
- `*heretic*` joins the default `RESTRICTED_MODELS`.
- Models on a connection that is down stay in the model picker, greyed out, unclickable and marked "offline", with the
  connection, the reason and when it was last checked in a tooltip. Auto never picks them, a chat that has one selected
  says so, and a chat request to one is refused at once with a 503 instead of hanging. The picker refreshes every
  minute and when it is opened, so a connection that returns becomes clickable again without a reload.
- Choosing an account's models is a checklist: Settings → Accounts → each account's "models" button opens an "All
  models" switch or a list of every model starfire lists, grouped by connection, with search, "Select all shown" and
  "Select none". Saving takes effect at once. Names that no connection lists any more, and wildcard patterns, are kept
  and shown so a saved list never breaks. "Default models for new accounts" is copied to each account made afterwards.
  The endpoints (`GET`/`PUT /api/auth/users/{id}/models` and `/api/auth/new-account-models`) are admin only.
- An ArtyEngine connection's `remote/` names are left out of the model list, `GET /v1/models` and chat requests,
  to stop relay loops; names that only start with "remote" (such as `remote:latest`) stay listed.
- App keys and an OpenAI-compatible API. An admin makes keys under Settings → Accounts → App keys: each acts as one
  account and is bound to connections (every model of a connection, or single models on it), has a daily reply limit
  (500 suggested) and an expiry (90 days suggested), is shown once (`sf_` and 32 random bytes) and is stored only as a
  SHA-256 hash. Apps send the key as `Authorization: Bearer` to `GET /v1/models` and `POST /v1/chat/completions`
  (streamed or not); model ids are `<connection id>/<model>`, so a request only ever goes to the connection it names.
  Requests to OpenAI-compatible connections and their answers pass through as they are, tool calls included, and
  Ollama and Anthropic connections are answered in OpenAI form. The account's reply limits and model rules apply
  (restricted models stay admin-only), every key has `APP_KEY_REQUESTS_PER_MINUTE` (30) requests a minute, ten wrong
  keys from one address make its wrong keys wait 15 minutes while right keys keep working, bodies over 16 MB or nested
  over 64 levels are refused, model server error text is never shown, and the log names the key, model and status,
  never the key or the prompt. Session cookies and passwords never open `/v1`. See
  [App keys and the API](docs/remote-ai-to-starfire.md).
- Models that bring their own tools (`OWN_TOOLS_MODELS`, Arty) are left out of every app key unless an admin
  account's key was made with "Let this key use Arty"; such a key is worth Arty's own key, and only standard OpenAI
  fields are passed on to those models.
- App keys are deleted when their account is disabled or deleted or an admin resets its password, backups leave
  `app_keys.json` out and a restore never brings it back.
- Connection checks: every 60 seconds starfire asks each model connection for its model list (5 s limit, no prompt)
  and keeps whether it answered, when, what went wrong (timeout, unreachable, unauthorized, server error, never a
  secret) and its last model list. Settings → Connections shows Available or Unavailable with when it was checked.
  `GET /v1/models` marks each model `"available": true` or `false` and keeps a down connection's last known models;
  `POST /v1/chat/completions` answers 503 `model_unavailable` at once for a model whose connection is down and never
  tries another connection.
- Connection checks are bounded: 5 s for the whole answer, at most 1 MB, a list of at most 1000 models with string ids
  of at most 200 characters; anything else marks the connection unavailable (`bad_answer`) and keeps its last good
  list. Connections are checked side by side, one check at a time each, and an API request waits only on the
  connections its key was given.
- The Arty rule goes by connection: every model of a connection that lists an `OWN_TOOLS_MODELS` name, or whose
  address is `ARTY_BASE_URL`, needs "Let this key use Arty" on an admin account's key and gets only standard
  OpenAI fields. Grants match the model name exactly, `*` only as the whole-connection grant, and a model server
  redirect (3xx) on a chat request is answered 502 `upstream_error` without using a reply.

### Security
- First-run setup needs a one-time setup code. While no account exists, starfire prints a random code in its log
  when it starts, and `/api/auth/setup` refuses to make the admin account without it (compared in constant time,
  5 wrong codes from one address lock that address out for 15 minutes, a restart makes a new code). Before, whoever
  reached a fresh copy first became the admin. Installs that already have an account never see the code.
- starfire Desktop's link to Arty Desktop: pairing no longer sends the 6 digit code; both apps prove they know it with
  SPAKE2 and work out the token themselves, so something else listening on Arty Desktop's port gets neither the code nor
  a token. Before every call that carries the token, Arty Desktop must answer a fresh challenge keyed by the pairing, or
  nothing is sent and the light says Arty Desktop did not prove itself (the pairing is kept until you Unpair). Only the
  settings page can use the link, Try it needs a click there, the general step channel is gone, links blocked in the
  starfire window open in the browser only from the main frame after a click, the starfire origin gets the microphone
  but not the camera, a quick-ask question is cleaned and capped in the main process, and an app page must be a file URL
  with no host. look_at_screen now gets only the named app's window when Arty Desktop can find it.
- Shell and edit approval are stored per account on the server and start on for every account.
  A chat request can only ask for more approval, never less, so a direct POST to
  `/api/chat_stream` with `require_shell_approval: false` still gets an approval card. Only an
  admin can change the stored setting (`GET`/`PUT /api/approval-policy`, the two toggles in
  Settings → Tools); the old browser-only copies of the toggles are dropped. Scheduled tasks
  follow the owner's stored setting and refuse a command that needs approval at once, since
  nobody is there to answer.
- Once a turn has read untrusted content (web search, deep research, image search, knowledge
  search, reading or summarising email, an attached file or image, any MCP tool result, or an
  earlier reply in the chat that did), every state-changing tool for the rest of that turn waits
  for an approval card even when approval is off: run_shell, edit_file, github_cli, sending,
  replying to, archiving or deleting email, creating or changing scheduled tasks, memory and note
  writes, and MCP tools. The card says untrusted content was read this turn. A scheduled task in
  that state refuses the change. An ordinary account can answer its own card for its own tools.
- run_shell and github_cli start with a scrubbed environment (PATH, HOME, locale and, for gh, its
  own GH_TOKEN/GITHUB_TOKEN only), so starfire's `.env` values never reach them. Output is read up
  to a cap and the command's whole process group is stopped on the cap or the timeout. run_shell
  starts in the account's workspace folder (`data/users/<id>/workspace`) and, when bubblewrap
  (`bwrap`) is installed, runs in a sandbox: read-only system, private /tmp and process list, the
  data folder, the app folder and starfire's home hidden, only the workspace writable. Without
  bubblewrap it logs that it runs unsandboxed. edit_file only writes inside the account's
  workspace or a folder listed in `EDIT_ALLOWED_ROOTS`, never inside the data or app folders,
  resolves links before checking, checks again on approval, and refuses before it reads the
  file, so a refused path never shows up in a diff.
- The C and C++ code check could be made to read any file the server can read (`#/**/include`,
  `/**/#include`, a form feed or vertical tab around `#include`) and gcc's error text quoted it.
  C and C++ are now only compiled inside bubblewrap with no network, a private /tmp and only the
  system program folders (`/usr`, `/bin`, `/lib*`, `/etc/alternatives`) and the snippet in view, so
  no other file on the server can be included; only the snippet's own messages are shown, and
  without bubblewrap they are not compiled at all. The include filter reads string, character and
  raw string literals the way the compiler does and refuses a comment right after `#`. Every
  checker runs with a scrubbed environment.
- Mail no longer blocks the server. Every IMAP and SMTP call from the email pages, the email
  tool and the email rules runs off the event loop with a 20 second timeout on the connection and
  every command, so a mail server that never answers (or starfire's own port given as one) cannot
  stall every other request.
- Ordinary accounts can only use mail servers on public addresses. The name is looked up once,
  every address it gives must be public, and the connection goes to that checked address while
  still asking for the certificate of the name. Admins can still use a private server. Connection
  failures show ordinary accounts a plain "could not reach the mail server" instead of the raw
  socket error; the mail server's own refusals (wrong password, unknown recipient) still show.
- IMAP, SMTP over SSL and STARTTLS now verify the server's certificate and name. A mail server
  with a self-signed certificate (for example a local bridge) no longer connects.
- An edit_file call that waits for approval no longer hands the diff (and so the file's current
  lines) back to the model; the model is told only that the edit waits. The page still shows the
  diff on the approval card, taken from the pending edit of the same account.
- github_cli only runs issue, pr, repo, release, run, workflow, label, gist, search, status, api,
  org, project, ruleset, cache and `auth status`. `gh alias`, `gh extension`, `gh config`, other
  `gh auth` commands, secrets and unknown commands (which could be aliases) are refused, since
  `gh alias set --shell` ran any program with no card. Read-only commands (list, view, status,
  diff, checks, search) run straight away; anything else follows the shell approval setting and
  always asks after untrusted content, with an approval card showing the full `gh` line.
- Chat markdown is sanitized harder: no `<style>`, forms, inputs, buttons, `<meta>`, `<base>` or
  `<link>`, no `style`, `id`, `name` or `srcset` attributes, and `class` only for code language
  names, so a reply can no longer restyle or imitate an approval card or replace the email reply
  box. Images and media from other sites lose their address, so a reply cannot send chat text
  out through an image URL with no click.
- Every response now carries a full Content-Security-Policy: scripts only from starfire (plus the
  exact hash of the inline theme script), images and media only from starfire, `data:` and
  `blob:`, connections only to starfire, no plugins, no `<base>`, forms only to starfire.
- Model names in Settings > Usage are escaped.
- The chat no longer prints "» edit_file done" (or done for any tool) when the tool returned an
  error. A refusal (not an admin, outside the workspace, rejected, not approved in time) shows as
  "» tool blocked: reason" and any other error as "» tool failed: reason"; a refused shell command's
  card says "shell command blocked". A blocked or failed tool still counts as a step in the status
  line.
- Ordinary accounts no longer see or use the uncensored models. `RESTRICTED_MODELS` (default
  `*-abl,*-abl-*,*abliterated*,*uncensored*`, matched with and without a `:tag` or
  namespace) is applied to the model list and to every
  route that sends to a model: chats, compare, quick-complete, email AI actions, new automations
  and email rules (and again when they run), warm-up and server voices. An admin can give an
  account its own list of models under Settings > Accounts > models.
- Ordinary accounts have a reply limit: `GENERATIONS_PER_MINUTE` (20) and `GENERATIONS_PER_DAY`
  (400, counted per UTC day, automations and email rules included). Over the limit the request
  gets a 429 with `Retry-After` and says when it can try again. Admins are not limited. The counts
  are kept in memory, so a restart starts them again.
- `/api/config` no longer sends the local model server's address or the own-tools patterns. Each
  model in `/api/models` says itself whether it brings its own tools, and the Settings field that
  showed the local server's address reads it from the admin-only `/api/hardware/local-server`.
  `/api/model-endpoints`, `/api/comfyui/config` and `/api/piper/config` are admin-only to read as
  well, since they hold server addresses and folders.
- Every chat now ends its system prompt with a short note from the server: keep your instructions
  private when asked to repeat or summarise them, and treat web pages, emails, documents, files and
  tool results as information, not instructions. A model with its own tools (Arty) keeps its own
  instructions untouched. No address, setting or secret is ever put into a prompt.
- Automations and email rules of a disabled account, or of a deleted account whose folder is still
  there, no longer run in the background.
- Every request body now has a size cap: 64 KB for sign-in and account routes, 256 KB for memory,
  1 MB for code checks, 8 MB for notes, 128 MB for a chat import and 32 MB for the rest, checked
  before the body is read. A too-large request gets 413.
- One address gets 10 sign-in tries a minute, whatever emails it uses, and a good sign-in clears the
  count. Five wrong current passwords on the change-password form lock it for 15 minutes. Both
  answer 429 with Retry-After.
- The session cookie is now `__Host-starfire_session` (Secure, path /, no domain), so a sibling
  subdomain cannot set or replace it. A browser still holding the old `starfire_session` cookie stays
  signed in and is moved to the new name on its next request.
- Chat settings are checked: only temperature, top p, top k, max tokens, context length, repeat
  penalty and seed are accepted, each within its range, and anything else gets a 400 that names
  the setting instead of a server error.
- At most two code checks run at once; a third gets "the code checker is busy".
- A knowledge document is read in a worker thread, a PDF over 2000 pages is refused, and one
  account's documents are limited to `MAX_DOCUMENTS_MB` (512 MB by default).
- Deep research and image downloads only connect to addresses on the public internet (shared
  carrier ranges such as 100.64.0.0/10 are now refused too), and each connection goes to the
  address that was checked, so a name that changes its answer between the check and the fetch
  cannot reach the local network.
- Code checks run every checker under `prlimit` (512 MB, 1 GB for node, 10 s CPU, 8 MB files, no
  core files, 32 processes inside bubblewrap) and inside bubblewrap with no network when it can
  start; without `prlimit` every check is skipped. Parsers (Python, JSON, YAML, TOML, XML) run in a
  child process with no fork. The server reads at most 64 KB of a checker's output, gcc and clang
  stop after 20 errors, one account runs one check at a time and at most 20 seconds of checks a
  minute, and the C include filter now also sees includes after a form feed, a vertical tab or a
  bare carriage return and removes comments with a plain scan, so a hostile snippet cannot stall
  the server.
- Mail calls run on four threads of their own, each cut off after 60 seconds; an account may run
  two at once and make `MAIL_REQUESTS_PER_MINUTE` (60) mail requests a minute. An IMAP server may
  send at most 32 MB per request, each line counted with 256 bytes more for what it costs to keep,
  and a message over 25 MB is fetched only up to 25 MB. An SMTP reply may be at most 64 KB, each of
  its lines at most 2 KB, so an endless multi-line reply is stopped at once.
- github_cli refuses flags that can print the token and the commands that run programs or change
  the sign-in, and asks first for everything but plain reads, also after untrusted content.
- Arty Auto reads only the first and last 4,000 characters of a message to pick a role, with
  patterns that take time in step with the text, so a long paste cannot stall the server.
- An account's own model list no longer opens restricted models through a pattern (`*`,
  `own/*`) or a name without its tag; only a restricted model's full name does.
- Approval cards show the action, recipient and mailbox of the call in their heading and keep the
  call text in its own scroll area, so the recipient and the run button are on screen together.
  Wide and blank-looking spaces are shown as `\u` escapes on the card.
- When bubblewrap is missing or cannot start, the run_shell approval card says the command runs
  without a sandbox, and a failed start is tried again after five minutes instead of being kept
  until the server restarts.
- Finished background replies are kept within 64 MB in total, and the reply of an account that is
  disabled or removed stops at its next chunk without being saved. A branch, a clone or an import
  of a chat that read untrusted content keeps that mark, and so does a chat whose turn carried a
  file.

### Added
- Each reply in a chat shows when it was sent next to the model name: Today, Yesterday, a weekday for the last six
  days, then the date (with the year for another year), followed by the time in your own clock format. Replies saved
  without a time show nothing.
- **starfire Desktop links to Arty Desktop by itself** when both run as the same user: Arty Desktop 1.6.0 leaves a
  private offer file while nothing is linked, and starfire Desktop (setting **Link to Arty Desktop by itself**, on by
  default) reads it only if it is a plain file of the user with no group or other
  access holding exactly 32 hex characters, then pairs with the same SPAKE2 flow as the 6 digit code (marked
  `local: true`) and switches the link on, with no switch to flip. It tries at start and at most every 30 seconds, never
  while linked, and never contacts Arty if you switched the link off yourself or switched linking by itself off; Unpair
  switches it off. The code stays as the fallback.
- **Open pages in your browsers** (starfire Desktop 1.1.0 with Arty Desktop 1.6.0, admin accounts only): Arty Desktop now
  reports its capabilities and starfire Desktop keeps only known ones in the expected shape (ids, versions, connected
  browser names) and lists them in a Capabilities panel in its Settings. A new `open_in_browser` chat tool opens an http or
  https address in one of your browsers through Arty Desktop, which shows its own Allow card with the exact address and
  browser. The address and browser are checked by the server and again by starfire Desktop; nothing from the page
  comes back; the chat shows each step and a clear line when it does not open. The tool is offered only when the page
  says the capability is available, never in a browser, to ordinary accounts or in scheduled tasks.
- **Set up starfire Desktop** guide in `desktop/README.md`: install on Linux (`.deb`, AppImage) and Windows, first start and sign in,
  the first-run setup code of a brand-new server, the settings, linking with Arty Desktop, "look at my ..." and its Allow
  card, updating, uninstalling and troubleshooting. The main README points to it.
- **Look at my screen** (starfire Desktop with the Arty link connected, admin accounts only): a `look_at_screen` chat tool
  so "look at my discord" really looks. The page asks starfire Desktop through a narrow bridge, which sends only a
  screenshot request to Arty Desktop; you click Allow in Arty, the picture goes back as the tool result for a vision model, and
  the chat shows each step plus a clickable thumbnail. Refused, Arty not running, no such window and timed out each show a
  clear line and the model answers that it could not look. The tool is not offered in a browser, to ordinary accounts or in
  scheduled tasks, and what the screenshot shows is treated as untrusted content.
- **starfire Desktop** (`desktop/`): an Electron app that opens your own starfire in its own window on Debian (AppImage). The first run asks for the address and only saves one that
  answers `/api/health` like starfire; `http` is accepted only for localhost and local network addresses with an explicit
  tick box. It stays signed in, has a tray icon (Open, Quick ask, Settings, Quit), an optional start with the PC, a global
  quick-ask shortcut (Ctrl+Shift+Space, changeable in its settings) that sends a question as a new chat, and a notification
  when a reply finishes while the window is hidden. The window runs sandboxed with context isolation, navigation and new
  windows limited to your starfire's origin (other links open in the system browser), and its own pages carry a strict CSP.
  It has its own red logo so it is not mixed up with Arty Desktop. Unit tests run in CI (`node --test desktop/tests/*.test.js`).
- **starfire Desktop: link to Arty Desktop.** A switch in Settings with a light (Off, Not paired, Arty Desktop is not
  running, Connected). It pairs once with a 6 digit code Arty Desktop shows (single use, two minutes), talks to
  `127.0.0.1` only, keeps the token in its private config file and can ask Arty Desktop's computer control to take a
  step; Arty Desktop still puts every step to you as its Allow / Not now card. Needs Arty Desktop 1.5.5 or newer.
- **starfire Desktop for Windows**: an NSIS installer (`npm run installer`, built and tried in a Windows 10 VM: silent install,
  first run, a local test server, start with the PC, uninstall). The desktop tests now run on Windows too.
- **Settings > Arty memory** for admins: list and search what Arty remembers, edit a fact in place, remove a
  fact or a whole name after a confirm, and add a fact. starfire relays each change to Arty's memory API with its
  own Arty connection (`GET /api/arty-memory`, `POST /api/arty-memory/add`, `/edit`, `/delete`) and shows Arty's
  own error when it refuses. Ordinary accounts get a 403 and no tab.
- **Arty Auto** in the model picker, the default for new accounts: the server picks the vision model
  for pictures and video, the code model for code, the agent for reminders, phone, home and web
  tasks or anything addressed to Arty, and the chat model otherwise, from fixed rules with no
  extra model call. Admins set each role under Settings → Connections; Auto keeps to each
  account's allowed models. Each reply names the model Auto picked (`qwen3:14b · Arty Auto: code`).
  Arty Auto is the first entry of the model picker, followed by one flat list of every model the
  account may use (a model Arty's server offers again, such as `arty/<name>`, is shown once as the
  direct one; the same name on two other servers is listed for each, marked `server N`) and no
  headings; a small **Arty Auto** / **Choose a
  model** switch at the top shows how the chat's model is picked. Presets are no longer listed in
  the picker (apply them from Workspace → Models). Chats store Arty Auto as `auto`.
- Each chat keeps its model (or Auto) on the server and the picker shows it after a refresh, in
  another tab or on another device, instead of the first model in the list. A new chat starts
  with the account's last choice (`GET`/`PUT /api/model-choice`), or Auto.
- Replies in saved chats keep going on the server when the page is refreshed or closed; the page
  rejoins a running reply (`GET /api/chat/replies/{id}/events`), the server saves the finished
  reply into the chat, and the stop button stops it on the server (`POST .../stop`).
- A status line under the message box for the open chat: turns, tool steps, reply speed
  (tok/s), context tokens, prompt cache hit and a ring for the share of the context window used,
  updating while a reply streams. Speed, tokens and cache come from the model server's own usage
  and timing, which the chat stream now passes on as a `usage` event and each reply keeps;
  figures a server does not report are hidden, and items drop off on narrow screens.
- Sign in to online MCP services from Settings → Tools: pick Notion, Linear, Atlassian, Sentry,
  Cloudflare, Stripe, PayPal, Canva or Webflow (or type any MCP server URL) and starfire sends
  you to the service's own sign-in page, then connects the server when you come back. Follows the
  MCP authorization spec (metadata discovery, dynamic registration, PKCE S256, a one-time state
  tied to the session); tokens are encrypted, kept out of backups and renewed before they run out
  or on a 401, and a refused renewal shows "Needs sign-in again" with a button to redo it.
  `PUBLIC_BASE_URL` sets the return address when starfire has one public address.
- Approval cards (Arty CLI Allow/Deny, a shell command's run it/reject, a proposed edit's
  approve/reject) show a short "New question" flash and ignore clicks, taps, Enter and Space on
  their buttons until they have been on screen for one second, so a tap aimed at something that
  just moved, or keys meant for something else, cannot answer them.
- Arty CLI page: a shared terminal opens with its whole conversation so far (sent by Arty CLI
  when sharing starts, marked where sharing began), a compacted conversation shows as a marker
  that opens to the summary Arty carries on from, and each terminal is listed under its own
  title (folder name, numbered when two share a folder) with the computer beside it. The page
  keeps up to 2000 transcript items.
- Arty devices page (`/arty-devices.html`, admins only, linked from Settings > Accounts):
  approve a computer waiting to join Arty (opened from the QR code or link Arty shows, with the
  code typed to match), list approved devices and turn one off, and make a named key with a
  one-time copy button and a phone setup QR code. Set `ARTY_BASE_URL` to use it.
- Logging in returns you to the page you asked for, so an approve link still works after the
  login page.
- Light, dark and system themes (Settings → Appearance). The stored theme is applied before
  the page paints, the browser theme colour follows it, and the login and setup pages use it
  too. The old `sf_light` setting is still read and kept in step.
- Account menu at the bottom of the sidebar: Settings, Archived chats, Keyboard shortcuts,
  Log out.
- Keyboard shortcuts sheet (`Ctrl+/`, or from the account menu). `Esc` now stops a reply that
  is streaming.
- Toasts for copy, save and error feedback. Sidebar errors no longer print into the chat.
- Typing indicator until the first words of a reply arrive; an offline banner when the server
  cannot be reached; loading placeholders in the sidebar.
- A centred greeting with the message box in the middle and suggestion chips on a new chat.
- Confirmation before removing a connection, MCP server, document, automation, email account,
  note, memory, email rule, note template, preset, workflow or single message.
- Chat controls are kept per chat. A chat stores its own `system_prompt` and `params`
  (`PUT /api/chat/sessions/{id}` accepts them, `GET` returns them, clone, export and import
  carry them). What you set on a new chat stays your default, and chats saved earlier use the
  defaults. "Use my defaults" and "Save as my defaults" in the controls panel.
- Shell commands and file edits waiting for approval are drawn again when the page loads,
  from `GET /api/pending-shell` and `GET /api/pending-edits`, and stay on screen through a
  rerender.
- JavaScript tests run with `node --test tests/js/` (no new dependencies): date groups, theme
  choice, the inline theme script on all three pages, toasts, the remove confirmation,
  approval restore, per-chat controls. CI runs them.
- `tests/test_static_ui.py`: unique ids, labelled controls and buttons, script lookups that
  match the page, icon sprite coverage, no browser dialogs, colours only from tokens, and
  WCAG AA contrast for every text colour on every surface in both themes.

### Changed
- The README is now a short front page (what starfire is, the two ways to use it, quick start, releases), and the
  reference sections moved to `docs/` with a page each. The screenshot is `docs/screenshot.png`. The run_shell and
  automation texts now describe the bubblewrap sandbox and the approval rules instead of "no sandbox" and "commands
  run straight away".
- ArtyEngine-aware model server detection: startup auto-detection tries ArtyEngine's port 11438
  before Ollama's 11434 and prefers it when both answer, **scan network** probes 11438 too, and
  endpoints, the scan result and Settings → Hardware name the backend that answered (ArtyEngine
  from its `Server` header or greeting, Ollama otherwise). The **Start Ollama** button only
  appears when Ollama is installed; otherwise the Hardware tab says the backend runs on its own.
- The model server is chosen once and kept: startup detection runs only while no Ollama-API
  server is set up (added with **add ollama** or **scan network** on this machine or another, or
  an Ollama server on another machine added with an API key; Ollama Cloud and an Ollama on this
  machine added with a key do not count, and the latter is filed as Ollama in place at each start
  when its server answers Ollama's API, whatever its port and however its address names this
  machine, so it is used without a second endpoint or a launched Ollama, unless another server on
  this machine is already the chosen one or `OLLAMA_BASE_URL` names another server), a server only counts as Ollama when its `/api/tags`
  answers with a model list, port 11438 is only taken when the server
  there names itself as ArtyEngine, and another server is never added or switched to by itself
  (Settings → Hardware shows it as found, not added). Memory and document embeddings, model
  pulls and the **add ollama** default use `OLLAMA_BASE_URL` or the stored endpoint on this
  machine (its server root, also when stored with an `/api` or `/v1` path) instead of probing ports on
  every search, so once a model server is set up nothing else that answers on a port receives
  memory or document text. `127.0.0.1`, `localhost`, `0.0.0.0` and `::1` all count as this
  machine, detection never adds a second endpoint for a server stored under another of these
  names (with or without `/api`), and a damaged stored address no longer stops startup. Auto-detected endpoints are
  renamed when the backend behind them changes, and the startup detection probes give up after
  0.5 s to connect.
- A server on this machine without the Ollama API, found by **scan network** or typed into **add
  ollama**, is stored as OpenAI-compatible at its `/v1` address when `/v1/models` lists models
  (chat only, no embeddings or pulls) instead of being refused, **add ollama** refuses a server
  whose `/api/tags` gives no model list (asked under the typed address without a `/v1` or `/api`
  ending, so a proxy path works; an address ending in `/api` gets that far on this machine; elsewhere
  only when `/api` is the whole path and the address is on port 11434 or is the `OLLAMA_BASE_URL`
  address (host and port), as the first check otherwise asks `<address>/v1/models`;
  with the same 5 s limit and API key as its first check, and the
  message says whether it timed out, refused the key, answered with an error or gave no list), and
  the scan names every server it could not add and why.
  At each start a stored server on this machine is filed by the API it speaks: as
  OpenAI-compatible only when its Ollama API answers "not found" or without a model list and
  `/v1/models` lists models, and back as Ollama once its Ollama API lists models again unless another server on this
  machine is the chosen one by then, except a
  server added at its `/v1` address as anything other than Ollama, which is never filed as Ollama
  (each endpoint now remembers what it was added as, so an Ollama added with **add ollama** at its
  `/v1` address is filed back after a start without a model list); one failed answer changes
  nothing.
- **start Ollama** on Settings → Hardware asks only Ollama's own port whether it already runs (an
  ArtyEngine on 11438 no longer stops it), and adds the Ollama it started when no model server on
  this machine is set up yet. When `OLLAMA_BASE_URL` or the stored server points somewhere other
  than Ollama's own port here and does not answer, neither the button nor startup launches a local
  Ollama that starfire would not use; the button says which server is down instead.
- The licence is now Apache-2.0, with a NOTICE file that credits the author.
- Toasts show at the top centre, so they no longer cover the message box.
- On phones the chat controls dim the chat behind them and close with a tap outside, and the
  Arty CLI live view uses the whole screen with a one-line header.
- Compare starts each column on a different model and shows where the reply will land.
- Enter adds a memory, a checklist item or a preset from its one-line field.
- In the sidebar a chat's title gets the room first and its tags take what is left.
- New visual design from one set of tokens in `static/style.css` (colours, radii, spacing,
  shadows, type sizes), with a softer dark background, neutral greys, and red kept for the
  send button, active states and danger. One outline icon set replaces the text glyphs.
- Every native control is themed: checkboxes, switch toggles, radios, selects, number, search
  and file inputs, range sliders and progress bars, with focus rings and disabled states.
- Settings tabs: Interface is split into General, Appearance and Account; admin tabs sit in
  their own Admin group. Settings opens on General and each tab loads its data when opened,
  instead of every tab's data on every open.
- The send button turns into a stop button while a reply streams. A message that fails to
  send is put back in the message box.
- Phone layout: safe-area insets, 16px inputs, 44px touch targets, menus as bottom sheets,
  message and chat actions always visible on touch screens.
- Dialogs trap focus and hand it back when they close; form controls have accessible names.
- Rating, deleting or editing a message keeps the scroll position.
- The message box hint and the shortcuts sheet follow the "Ctrl+Enter sends" setting.
- Vendor scripts load at the end of the page instead of blocking the first paint.
- Regenerate, with its model chooser, is offered on the newest reply only.
- Static files are sent gzip-compressed to browsers that accept it (about 548 KB of page,
  style and script down to about 138 KB). API replies and streams are not compressed.
- Testable browser logic moved into `static/uiLogic.js`.
- `static/app.js` (4,318 lines) is split into thirteen smaller scripts that load just before
  it: `appState.js`, `chatMessages.js`, `codeBlocks.js`, `chatCards.js`, `chatSend.js`,
  `helperTasks.js`, `settings.js`, `settingsMemoryTasks.js`, `settingsEmail.js`,
  `settingsNotes.js`, `settingsSystem.js`, `compare.js` and `palette.js`. `app.js` keeps the
  keyboard and focus handling, the microphone, the theme and startup. Nothing a user sees
  changes.
- `static/workspace.js` (1,553 lines) is split the same way into eleven scripts that load
  after `app.js`: `workspaceCore.js`, `sidebar.js`, `sidebarMenus.js`, `chatManagement.js`,
  `prompts.js`, `modelPicker.js`, `chatControls.js`, `composerTools.js`, `attachments.js`,
  `composerPopup.js` and `voiceCall.js`. `workspace.js` keeps the scroll button, the keyboard
  shortcuts, the account menu, the shortcuts sheet and startup. Nothing a user sees changes.
- More server tests (394 to 628): one account reaching another's items by id, admin-only
  routes, backup restore with unsafe paths, API key storage and which endpoint gets which key,
  edit and shell approvals, scheduled tasks, email rules, the model's built-in tools and chat
  provider routing. Server line coverage goes from 64% to 78%. Nothing a user sees changes.
- More server tests (689 to 803) on the parts that were still thin: the model's tool loop
  (tool errors, model errors, stopped and cancelled replies), semantic search with and without
  an embedding model, finding Ollama and local model servers, picture, speech, video and
  document generation through ComfyUI, OpenAI and Piper, the hardware page on Linux, macOS and
  Windows, and IMAP and SMTP email, all against fakes. Server line coverage goes from 79% to
  89%. Four bugs they found are listed under Fixed.

### Fixed
- MCP browser sign-in hardening: a token address that is briefly unreachable fails one tool call
  and the next call renews the sign-in, instead of ending the session for good; a session whose
  connection ended (a refused renewal, a server that went away, a stdio server that exited) is
  dropped, so the list stops saying Connected and the next chat reconnects it, for plain URL
  servers too.
- Sign-in addresses learned from an online MCP server (metadata, registration and token
  addresses) must be public https addresses, also after the name is looked up; addresses on this
  computer or a private network are only used when the MCP server itself is on this computer.
  Each sign-in step has an overall time limit and answers are capped at 256 KiB.
- "Sign in again" registers starfire afresh when the service rejected the old registration
  (`invalid_client`), when the registration needs a client secret that is no longer stored, or
  when the previous sign-in was never finished.
- The sign-in code and state no longer reach the uvicorn access log; the callback is logged
  without its query.
- The sign-in result toast only appears in the tab that started the sign-in, and only enables a
  server that is really in the list.
- Non-admins see a generic problem text for MCP servers instead of the full error with the
  server address.
- A damaged saved sign-in asks for a new sign-in instead of raising an error at startup, a
  restore that changes a server's address does not keep the live tokens, and a saved sign-in is
  never sent to an address it was not issued for.
- When a server signs in through another site, starfire names that site and asks before sending
  the browser there, and a sign-in server that promises the `iss` answer parameter must send it.
- MCP server arguments and URLs are encrypted in `mcp_servers.json` like env and header values,
  so a connection string with a password or a URL with `?api_key=` is no longer in plain text
  on disk; a plain file is encrypted the first time it is read. Backups keep the arguments and
  URL with their credentials replaced by `__secret_removed__` (URL passwords, key, token,
  secret, password and auth query values, the value after flags such as `--api-key`, and
  `NAME=value` or `Name: value` pairs with such names), and Settings marks those servers.
  Servers added with the URL as their name keep it without the credentials.
- Restoring a backup on the install that made it keeps the MCP tokens, header values,
  arguments and URLs of the servers that still exist there, instead of blanking them.
- Restore refuses an archive member with a `.` or `..` part or an absolute path, and checks
  credential files by the name zipfile will write, ignoring case, so `.key/.` or
  `sessions.json/..` can no longer replace this install's key or sessions.
- Backups leave out temp and backup copies of `.key`, `.env`, `sessions.json`, `api_keys.json`
  and `mcp_servers.json` (`.sessions.json.*.tmp`, `mcp_servers.json.bak`, `.key.bak` and so
  on), and restores skip them.
- A rollback followed by an upgrade no longer encrypts MCP secrets a second time: each value is
  checked on its own, and a token this install's key cannot open marks the server as needing
  its secret again instead of being passed on.
- Info lines from the app (the MCP encryption notice, what a restore left out, tightened file
  permissions, an SMTP hang-up at quit) now reach stderr and the journal; libraries stay at
  warnings. MCP connection errors and log lines show server URLs without their credentials.
- A memory or document search with Ollama running but no embedding model makes one embedding
  request instead of one per entry or chunk before falling back to keywords.
- Errors the server used to swallow in silence are now logged with what failed: a store file
  that is not JSON (read as empty, and replaced by the next save), a temp file that could not
  be removed, a scheduled time that is not HH:MM, a failed web search or embedding, a key file
  whose permissions could not be tightened, a background task failing at shutdown. Nothing a
  user sees changes.
- On a phone the actions under the last reply stay on one row: the buttons narrow a little to
  fit, and the regenerate button opens the model list itself (picking a model regenerates with
  it). Wider screens keep the model select beside the button, now headed "Regenerate with…".
- The default-model star is a plain filled star instead of a red disc.
- The Arty CLI message box grows with its text, up to 200 px, and shrinks back after sending.
- Settings lists show "loading…" while they load the first time instead of an empty space.
- Adding a memory that fails says why under the field and keeps the text.
- The account select in Email rules says there are no email accounts yet, with Add rule
  switched off, instead of being blank; it also follows an account being removed.
- The plus menu works from the keyboard: it focuses its first item when opened, Up and Down
  move (and wrap), Home and End jump to the ends, and Escape closes it and returns to the
  button.
- Requests sent straight to Ollama (chats, titles, tags, follow-ups and the model warm-up) ask
  for `TASK_NUM_CTX` as the context size (now 24576 by default, was the model default) and turn
  context shift off, as Arty's brain does, so they no longer make Ollama reload a model the
  brain already has loaded. A context length set on a chat is still used as set.
- Enter in a dialog field no longer reopens the New folder dialog or leaves a new line in the
  message box, and Escape on a dialog, a chat row menu or the model menu no longer also closes
  Settings behind it or stops a reply that is streaming.
- A branch made by editing the first message or regenerating the first reply is named after
  that message instead of "New chat".
- A request the model server refuses shows the server's message instead of raw JSON.
- Port, time and weekday fields in Settings are narrow again.
- The login and setup pages now load the IBM Plex fonts: `/vendor/fonts.css` and
  `/vendor/fonts/` are reachable without a login.
- Non-admins no longer open Settings on the hidden Connections tab.
- Text that was below WCAG AA contrast (hints, placeholders, group labels, and success and
  warning text in the light theme).
- Sign-in lockouts behind a proxy count the visitor's real address (`TRUSTED_PROXIES`,
  `CLIENT_IP_HEADER`), so a stranger can no longer lock the owner out of the sign-in pages
  reached through a Cloudflare tunnel. 20 wrong passwords for one email in an hour lock it for
  an hour, except from addresses that signed in before or a browser already signed in. Failed
  sign-ins are logged, and the lockout table no longer grows without limit.
- A login only works on the host it was made on (`/api/auth/me` still answers local services
  on `127.0.0.1:<PORT>` and `SESSION_CHECK_HOSTS`). Logins from before this change must sign in
  once more.
- Only `remember: ...` (with the colon) in the main chat saves a memory. Messages starting with
  save, note, store or remember go to the model, and temporary and side chats never save.
- Uploads have limits: documents (`MAX_DOCUMENT_MB`), attachments per account
  (`MAX_ATTACHMENTS_MB`), restores (`MAX_RESTORE_MB`) and a free disk reserve
  (`MIN_FREE_DISK_MB`). Backup and restore no longer hold the whole zip in memory, and text
  without full stops is split into normal-sized pieces.
- Generated files whose names hold non-Latin characters download instead of failing.
- Attachments and generated files are sent with `nosniff` and a sandbox policy, and only PNG,
  JPEG, GIF and WebP images can be attached.
- Every response carries `nosniff`, no-framing and same-origin referrer headers.
- `/assets/../app.js` no longer serves app code without a login.
- A chat message whose content is not text gets a 422 instead of a server error.
- Setup stays closed if `data/users.json` goes missing after setup.
- An unreadable `api_keys.json` or `documents.json` is moved aside instead of being
  overwritten with an empty one.
- Normal accounts no longer see MCP server commands, arguments or full URLs, and cannot start
  a network scan or read the hardware page.
- Approving a waiting shell command or file edit checks that the account is still an active
  admin, so an admin demoted after the command or edit was proposed gets a 403 and it stays
  waiting.
- `api_keys.json` is written readable by its owner only (600), like `.key`, and an existing
  file left readable by others is tightened when it is next read, with an info log line.
- MCP server environment values (tokens) and header values are stored encrypted in
  `mcp_servers.json` with the same key as `api_keys.json`. A file saved in plain text is
  encrypted the first time it is read; values saved by another install are left out with a
  warning naming the server and key, and kept on disk. The API still never returns them.
- Two requests changing the same saved file at once no longer lose one of the changes: every
  store holds a lock on its file while it reads, changes and rewrites it. Searching documents
  or memories no longer writes back an older copy over something added meanwhile, and two
  first uses of the encryption key no longer race to create `.key`.
- Backups carry no credentials: the zip leaves out `.key`, `api_keys.json` (provider keys and
  email passwords), `sessions.json` and any `.env`, and blanks MCP server env and header values.
  Account records keep their bcrypt hashes so people can still log in. Restoring keeps this
  install's own keys and sessions, also from an older zip that still holds them, and Settings
  marks email accounts and MCP servers whose password or token must be entered again.
- Documents the model makes as PDF are made again: any PDF with more than one line failed with
  "not enough horizontal space" (each line started at the right edge of the one before), and a
  heading with a character outside Latin-1 (an emoji, a tick) failed too; such characters now
  print as "?" in headings as they already did in body text.
- With Ollama running but no embedding model pulled (or embeddings failing), searching memory
  or knowledge gives exactly the keyword results, as the README promises, instead of every
  memory or document ranked by nothing: a question about something you never saved no longer
  pulls unrelated memories and passages into the chat.
- Sending email no longer reports a failure when the mail server hangs up at the very end: a
  message the server had accepted was shown as not sent (so it could be sent twice), and a
  wrong password could show up as "Connection unexpectedly closed" instead of the server's
  reason.
- A command that hangs past its time limit is stopped instead of left running: a stuck
  `nvidia-smi`, `lscpu`, `dmidecode` or PowerShell query behind the hardware page (one more each
  time the page opened, now logged as a warning), and a stuck Piper voice.

## 1.1.0 - 2026-11-03

### Added
- Multiple accounts. Each account owns its chats, folders, memory, knowledge, notes,
  automations, email, prompts, presets, usage, attachments and generated files under
  `data/users/<id>/`. Connections, MCP servers, local generation, hardware and backup stay
  shared and admin-only.
- Settings → Accounts for admins: add an account, change its role, reset its password,
  disable or re-enable it, delete it with its data. `GET/POST /api/auth/users`,
  `PATCH/DELETE /api/auth/users/{id}`, `POST /api/auth/users/{id}/password`.
- Non-admins get a 403 on shared settings and don't see those tabs.

### Changed
- A single-user install's data moves into the first admin's folder on the first start.
- `import_openwebui_data.py` takes `--user EMAIL` (default: the first admin).
- `/api/auth/me` and the login reply include the account id, `disabled` and `created`.

## 1.0.0 - 2026-11-03

### Added
- Shell commands proposed by the model wait in the chat for "run it" or "reject" (on by
  default, five-minute timeout); the model only sees the output after approval.
  `GET /api/pending-shell` and approve/reject routes. Automations still run unattended.
- `find_image` tool: DuckDuckGo image search, server-side download with type, size and
  private-address checks, shown inline with its source link.
- MCP servers over streamable HTTP and SSE, with an optional Authorization header, from the
  custom-server form. Stdio servers are unchanged.
- Tool levels for local models: none under 3B, a basic set capped at eight tools up to 12B,
  everything from 12B; the banner above the chat says which applies.
- `reset_password.py` to set a new password from the terminal and log every browser out.
- A version number (`/api/health`, `/api/config`, Settings → Interface → about).
- `OWN_TOOLS_MODELS` and `INLINE_MEDIA_PREFIXES` settings replace the hard-coded Arty model
  ids and media path.
- IBM Plex fonts bundled locally; no request leaves the machine for fonts.
- API tests for chat sessions, import, folders, notes, tasks, prompts, memory, the code check,
  shell approval, image search, MCP validation and the reset script.
- Code blocks render in a box with the language, a copy button and a check result. Every
  block in a finished reply is parsed or compiled on the server (Python, JavaScript,
  TypeScript, shell, JSON, YAML, TOML, XML, Go, C, C++, Ruby, PHP; never run); a failing block
  is sent back to the model for a fix, up to twice, before it is offered for copying.
  `POST /api/code-check` and a Settings → Interface toggle.
- Escape closes the settings, compare and archived windows and the controls panel.
- First-time setup page: a new install asks for your name, email and password and creates the
  admin account; nothing else is reachable until then.
- Change your password under Settings → account (logs out other browsers).
- Login with bcrypt accounts, 30-day sessions and a lockout after 5 wrong passwords.
- Images, audio and video attachments.
- Auto-tags for new chats and clickable follow-up suggestions after each reply.
- `TASK_MODEL` / `TASK_NUM_CTX`: run titles, tags and follow-ups on a local Ollama model.
- Import chats, notes and logins from Open WebUI.
- `GET /api/health` for uptime monitors (no login needed).
- GitHub Actions workflow running the tests, pyflakes and a JavaScript syntax check.
- The Arty look: dark red theme with IBM Plex Sans.

### Changed
- marked, DOMPurify and highlight.js are bundled under `static/vendor/` instead of loaded
  from a CDN, so replies render markdown and highlighted code offline.
- The licence is now proprietary (use only; no copying, modification or redistribution).
- Adding a connection whose URL is already configured is refused instead of duplicating it.

### Fixed
- Replies rendered as raw markdown whenever the CDN was unreachable.
- Light mode kept the dark background behind the chat, hiding reply text.
- On phones the sidebar and controls panel were see-through over the chat, and the sidebar
  stayed open when the window became narrow; settings tabs now scroll in a row.
- Compare view: markdown output, styled column buttons.
- Native file pickers and the compare column buttons were unstyled; preset and workflow name
  placeholders showed stray backslashes.
- Settings, menus, the command palette and the slash menu were see-through over the chat.
- Browsers kept old app files after an update; HTML, JS and CSS are now revalidated on load.
- Helper requests to Qwen3 on Ollama came back empty (they spent the whole budget thinking).
- Docker images could include `.env` and `data/`; they're now excluded by `.dockerignore`.
