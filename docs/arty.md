# Arty, Arty CLI and starfire.ai

These three projects are made to work together, and each one links to the other two.

| Project | What it is | What it does for the other two |
|---|---|---|
| [Arty](https://github.com/drew-codes-things/Arty) | The assistant: the brain and its API, tools, memory and voice, plus the desktop, Android, iPhone and Quest apps | Answers for both. Arty CLI and starfire.ai send their chats to Arty's API and use its models and tools. Arty's approve page sends a browser that has no Arty key to starfire.ai |
| [Arty CLI](https://github.com/drew-codes-things/ArtyCode) (ArtyCode) | Arty in your terminal: a coding agent that reads, edits and runs code in a project, asking first | Talks only to Arty. Logs in with an Arty API key, or by approving the computer in the browser. With `/remote` it shares a session through Arty, so starfire.ai and the Arty phone apps can follow and steer it |
| [starfire.ai](https://github.com/drew-codes-things/starfire.ai) | A web chat dashboard for local and hosted models | Lets you chat with Arty in the browser. Its admin-only **Arty devices** page approves a computer that is logging in (Arty CLI's browser login), lists and turns off approved devices, chooses which devices may control Arty CLI, and makes a new key with a QR code for a phone. Its admin-only **Arty CLI** page follows and steers shared Arty CLI sessions |

How to link them:

- **Arty to starfire.ai**: set `BRAIN_STARFIRE_URL` in the brain's `brain.env` to starfire's address, so the approve
  page can send people there.
- **starfire.ai to Arty**: add Arty under **Settings > Connections** with its address and API key, and set
  `ARTY_BASE_URL` in starfire's `.env` to exactly the same address (the **Arty devices** page needs it).
  `ARTY_PHONE_URL`, `ARTY_ACCESS_CLIENT_ID` and `ARTY_ACCESS_CLIENT_SECRET` are optional, for phone setup codes that
  work away from home.
- **Arty CLI to Arty**: set `ARTY_URL` (home network) or `ARTY_REMOTE_URL` (from anywhere, with
  `ARTY_ACCESS_CLIENT_ID` and `ARTY_ACCESS_CLIENT_SECRET` if Cloudflare Access guards it), then run `arty login`.

- **Controlling Arty CLI from elsewhere**: run `/remote` (or start with `arty --remote`) on the computer, then open
  **Arty CLI** in starfire's sidebar (admins only). It lists the computers sharing a session; open one to read what
  Arty is doing, answer its permission questions with **Allow** or **Deny**, send a message, or **Stop** the current
  turn. starfire uses its own Arty connection for this, so the browser never holds Arty's key. For a phone with its
  own device key, switch on **Arty CLI** for it on the **Arty devices** page.
  The steps between two messages are one line: the step that runs now with its seconds, then a sum such as **Read 2 files, ran a
  command**. Open it for a row per step; a row with an arrow opens to the command and its output, and a step that failed is red. The
  seconds are counted from when this page saw a step begin, so steps from before you opened it show none. A result whose step was not seen has a row of its own.
- **Editing Arty's memory**: **Settings > Arty memory** (admins only) lists what Arty remembers, by name with its
  kind and facts, with a search over all three. A fact can be edited in place or removed (after a confirm), a name
  can be removed with all its facts, and a new fact can be added under a new or existing name. starfire passes each
  change to Arty's `GET /v1/memory` and `POST /v1/memory/add`, `/edit` and `/delete` with its own Arty connection
  and shows Arty's answer as it comes (a fact already saved, a name that isn't there, text that is too long, the
  memory store being down). Every chat reads the same memory, so the next chat anywhere sees the change. Other
  accounts get a 403 from `/api/arty-memory` and no tab.
  The same page lists **Recently learned**: the facts Arty picked up in chats, with its own memory tools or from an
  app, newest first, with how long ago and how (from Arty's `GET /v1/memory/facts`), and **Forget these minutes**,
  which asks Arty (`POST /v1/memory/forget-recent`, 1 to 1440 minutes, after a confirm) to forget everything it learned
  in that window and says how many facts and names went.
- **Other accounts and Arty**: Arty is the owner's own assistant (their memory, email, calendar and past chats), so
  only active admin accounts can use it, as with app keys. For an ordinary or disabled account starfire leaves Arty's
  models and every model on an Arty connection out of the model picker, refuses them with "only an active admin
  account can use it" when asked for one in a chat, regenerate, side chat, saved model choice, scheduled task or
  email rule, and refuses at the point of sending too, which also covers helper calls. A connection counts as Arty's
  when it is at the host and port of `ARTY_BASE_URL` (by any name or address of that machine) or lists only models
  that bring their own tools (`OWN_TOOLS_MODELS`: `Arty`, `assistant-core` and `arty/*` by default), and a model
  counts as Arty's when its name is one of those, on any connection. So a second address for the same brain or an
  unset `ARTY_BASE_URL` changes nothing. As a second lock, any request
  such an account makes to a connection on the home network carries `X-Arty-Other-Account: 1`, and the brain answers
  that with a 403 on every path. Admin requests never carry it.
  What this does not cover, so it stays with whoever configures starfire:
  - a proxy in front of the brain that renames Arty's models to names outside `OWN_TOOLS_MODELS` and also lists other
    models is not recognised, and proxies do not pass `X-Arty-Other-Account` on, so give its address as
    `ARTY_BASE_URL` or add its names to `OWN_TOOLS_MODELS`;
  - an app key's raw forward to a connection never adds the header; there the only lock is that app keys reach an
    Arty connection only for active admin accounts;
  - demoting or disabling an admin ends their sessions and app keys, but a reply already streaming from Arty
    finishes that one turn (including any actions); every new request after that is refused.
- **Undoing a send or a delete**: when Arty holds an email send or a delete for its 10 second undo window, an
  admin chatting with an Arty model sees a bar above the chat, "Sending held: ... in 7 s" with **Undo**, which stops
  just that item (`POST /v1/held/{id}/undo`). Saying "undo" in the chat works too, and now only for that chat, because
  starfire sends the saved chat's id to Arty (an `X-Arty-Chat-Id` header, to the Arty connection only, never for a
  temporary or side chat and never to another provider). The bar is admin-only: Arty's list of held items is not
  split by chat or by account, and shows what an email says.
- **A slow Arty**: when Arty reports (`GET /v1/wait`) that the GPU is busy, a note above the chat says why replies are
  slow and roughly how long one would take, for every signed-in account, and goes away when the reply starts. For an
  admin the note adds that Arty may offer to answer later in its own reply: say yes and the answer is kept under
  **Settings > Arty later** instead of waiting. The note appears only for models on the Arty connection, and a wait
  check that fails shows nothing.
- **PC models**: while a reply comes from a model on the local engine, starfire tells Arty (`POST /v1/pc-session`,
  under a new random name for each reply) so Arty keeps its background work off the GPU for a model that needs the
  PC. It renews for 5 minutes when the reply starts, around each tool step and every 10 seconds of silence, and for
  30 seconds as the reply's text arrives (at most every 10 seconds). A finished reply holds for 5 minutes for the
  next message; a reply that breaks off or is stopped ends at once. A renewal that fails is tried again after 2
  seconds, then waits twice as long each time up to a minute, and the reply itself never waits for it; after Arty
  restarts, the next renewal takes the session again. When Arty refuses a renewal (a 4xx answer other than 429),
  starfire stops renewing for that reply. Arty answers that other models need nothing, and starfire then
  stops asking for that reply. A reply keeps going and is saved when the tab is closed, so its session lasts until
  it ends.
- **Answers for later**: **Settings > Arty later** (admins only) lists the questions waiting for the GPU and the
  answers Arty got back with (`GET /v1/later`), and cancels one that is still waiting (`DELETE /v1/later/{id}`). The
  answer is also in Arty's Updates and its own chat history.
- **Rating replies**: the thumbs under a reply still mark it in the chat. For an admin, on a reply from an Arty model in
  a saved chat on the Arty connection, a thumb also goes to Arty (`POST /v1/ratings`, with the reply and the question before it), and taking
  the thumb back removes it (`DELETE /v1/ratings/{id}`). Arty keeps rated replies for the owner and can export the
  up-rated ones as training data, so other accounts' thumbs, temporary chats and side chats never go to Arty (starfire
  refuses a `private` rating itself with a 403 before asking). If Arty can't find the reply in its history it says
  so in the chat.

Arty works without the other two. Arty CLI needs Arty. starfire.ai works with other models on its own, but its
**Arty devices**, **Arty CLI**, **Arty memory** and **Arty later** pages need Arty.

## The steps of a reply

On the Arty connection starfire sends the header `X-Arty-Steps: 1` with a chat, and shows the steps Arty tells as they come, in the
[Summary panel](chat.md#the-steps-of-a-reply). An Arty that does not know the header answers as before, and starfire then shows its own
steps. No other connection gets the header, and steps that another connection sends are ignored. starfire checks
Arty's steps like its own: secrets, private addresses and words of the system prompt are left out.

## Looking at your screen

With the Arty Desktop link on, an admin can ask the chat to "look at my discord": Arty asks you to Allow a screenshot and the model sees it. If ArtyEngine says the chat model cannot see pictures, a vision model on the same connection or on a connection inside the home network (never a `remote/` model, an outside connection, or one under Arty's rules) describes the screenshot instead, and the step line names it; if there is none, nothing is captured and the chat says so. See [Set up starfire Desktop](../desktop/README.md#set-up-starfire-desktop).

## Linking starfire Desktop to Arty Desktop

starfire Desktop links to Arty Desktop on the same PC with a 6 digit code from Arty's tray menu, or, with Arty Desktop
1.6.0 or newer running as the same user, by itself: Arty leaves a private same-user offer file while nothing is linked and
starfire Desktop pairs with it (the same SPAKE2 pairing as the code, so the offer never crosses the wire and Arty must
prove it first). Unpair switches linking by itself off. Any program running as the same user could already reach Arty's
token, so this adds no new trust; web pages and other users still get nothing. See
[Link starfire Desktop with Arty Desktop](../desktop/README.md#5-link-starfire-desktop-with-arty-desktop-optional).

## Capabilities and opening pages

Arty Desktop 1.6.0 and newer tells starfire Desktop which capabilities it has (look at the screen, open pages in your
browsers, and later Arty's own browser, mouse and keyboard, and the quiz helper); starfire Desktop keeps only the ones it
knows, in the expected shape, and lists them in its Settings. When **open pages in your browsers** is available, an admin
can ask the chat to "open example.org in Firefox" and the model calls `open_in_browser`. Every open shows Arty's Allow
card with the exact address and browser, and nothing happens until you allow it. Nothing from the page comes back to
starfire or the model. Only http and https addresses are accepted, and scheduled tasks never get the tool. See
[Capabilities and "open this page"](../desktop/README.md#6a-capabilities-and-open-this-page).

## Controlling your PC

When **Use your mouse and keyboard** is available (Arty Desktop's computer control and screen control both on), an
admin chatting with a **local** model can ask the chat to do things on the PC, such as "open my Discord and open the chat
with skype". The model calls `control_my_pc` one step at a time, using Arty Desktop's own steps: list the open windows,
open an app, click, drag, type, press keys, scroll, and a screenshot to see what happened. Every step shows Arty's Allow
card and runs only after you allow it; once anything from outside has entered the reply (a web page, a document, an email,
the screen or a step's result), starfire shows its own approval card first as well. A reply may take at most 8 steps.
Remote and ruled connections, `remote/` models, cloud models (`-cloud` or `:cloud` in the name), small models,
ordinary accounts, `/v1` and scheduled tasks never get the tool. When an admin in starfire Desktop is not offered it,
the model is told why (not linked, Arty Desktop not running, screen control off, a cloud or remote model, a
model too small) so it can say what to change. See [Control your PC](../desktop/README.md#6b-control-your-pc).
