# Tools

## MCP servers

Settings → Tools lets the model call external tools via the
[Model Context Protocol](https://modelcontextprotocol.io). **Fetch** and **Memory** (two of the
three official reference servers) are installed and connected automatically on first run - just
enable their checkbox to use them in a chat. **Filesystem** (read/write within a directory you
choose) stays a manual "Quick add" since it needs that directory choice first.

An MCP server that is already running at a URL - the newer **streamable HTTP** transport or
the older **SSE** one - is added from the same **Custom MCP server** form: pick the transport,
paste the URL (for example `http://localhost:3001/mcp`) and, if the server wants one, an
`Authorization` header value. Local servers stay stdio: a command plus arguments.

Filesystem and MCP Memory need [Node.js](https://nodejs.org) (`npx`) installed locally; Fetch
needs [uv](https://docs.astral.sh/uv/) (`uvx`). Beyond those three, a **server repository**
dropdown lists other common MCP servers (Git, GitHub, GitLab, SQLite, Brave Search, Slack,
Puppeteer) with a per-server configure form for whatever it needs (an API key/token, a local
path, etc.) - or add any other stdio MCP server yourself by command + args. Enable a server's
checkbox to include its tools in the next chat message - supported for Ollama (models with
tool-calling support), OpenAI, and Anthropic.

MCP servers run on the server with the settings and tokens the admin gave them, so only admin
accounts can use them, the same rule as the shell, file edit and GitHub tools. Other accounts'
chats run without them.

## Signing in to online services

**Sign in to an online service** at the top of the Tools tab lists hosted MCP servers that let
starfire sign in through the browser, with nothing to paste: Notion, Linear, Atlassian, Sentry,
Cloudflare, Stripe, PayPal, Canva and Webflow. Click one and starfire sends you to that
service's own sign-in page; approve there and you come back to starfire with the server
connected and its tools listed. The URL box under the list does the same for any other MCP
server address that supports browser sign-in.

How it works (the [MCP authorization spec](https://modelcontextprotocol.io/specification/2025-06-18/basic/authorization)):
starfire asks the server, reads its protected resource metadata and its sign-in server's
metadata, registers itself as an app there (dynamic client registration), and sends you to the
authorization page with PKCE (S256) and a one-time `state` tied to your starfire session. The
sign-in must come back to the same session within 10 minutes and can be used once. The access
and refresh tokens are encrypted like the other MCP secrets, never logged, and left out of
backups. starfire renews the access token shortly before it runs out and again whenever the
server answers 401; when the service refuses a renewal, the server shows **Needs sign-in
again** with a button that runs the sign-in once more. Only admins can sign in to services,
the same rule as adding any MCP server.

A sign-in address the server names (its metadata, registration and token addresses) must be a
public https address, checked again after its name is looked up; addresses on this computer or
a private network are only used when the MCP server itself is on this computer. When the
server signs in through a different site than its own address, starfire names that site and
asks before sending you there. If the service is briefly unreachable when a token needs
renewing, that one tool call fails and the next one tries again.

The address the service sends you back to is
`<the address you opened starfire at>/api/mcp/servers/sign-in/callback`, taken from your
browser's own origin (it must match the host the request came to). If everyone opens starfire
at one public address, set `PUBLIC_BASE_URL` to it and that address is used instead.

Not in the list, with the reason found when they were checked on 13 Nov 2026: GitHub's hosted
server and Asana's v2 server need an OAuth app registered by hand (no dynamic registration, so
GitHub keeps the token form in the repository list); Asana's older server and Vercel only
register apps whose return address is on the same computer (`localhost`), which a starfire
on another machine is not; Hugging Face's server answers without a sign-in, so add it as a
plain URL.

## Built-in tools

The same Tools tab also has several built-in (non-MCP) tools - see [Memory, knowledge and notes](memory-knowledge-notes.md),
[Automations](automations.md) and [Email](email.md) for most of them, plus:

- **Search the web** - your own SearXNG server when one is set, else DuckDuckGo's HTML results page, both without an API
  key. The model is told which of three things happened: nothing was found, the site refuses or wants a check that a person is
  there (searching again won't help), or it could not be reached. starfire never tries to get past such a check. See
  [your own search server](#your-own-search-server).
- **Find images on the web** - DuckDuckGo image search (no API key). The model asks for a
  picture of something, the top usable result is downloaded on the server (images only, 15 MB
  cap, no private addresses) and stored with the other generated files, then shown in the chat
  with a link to the page it came from. Nothing is hot-linked from the model's own guesses.
- **⚠️ Run shell commands** - off by default. One general-purpose shell tool the model can call
  directly, the same way coding agents use one shell tool rather than a curated command
  set. It starts in the account's workspace
  folder with a scrubbed environment (starfire's `.env` values never reach it), and has a timeout (120s) and an
  output-size cap. When bubblewrap (`bwrap`) is installed and can start, it runs in a sandbox: read-only system,
  private `/tmp` and process list, the data folder, the app folder and starfire's home hidden, only the workspace
  writable. **Without bubblewrap there is no sandbox under it**: it runs as the user starfire runs as, and the
  approval card says so. By default every command the
  model proposes **waits in the chat for you to press "run it" or "reject"** (five minutes,
  then it is dropped); the model only sees the output once you approve. You can switch that
  off under the shell toggle if you really want it unattended. Only enable this in a chat (or
  an automation, see [Automations](automations.md)) that won't also be reading untrusted content (a webpage, an email)
  in the same conversation - a tool the agent can call is reachable by prompt injection, and
  once a turn has read untrusted content, shell commands wait for an approval card even when approval is off. `ssh host 'command'` through this same tool
  covers SSH; there's no separate SSH-specific tool.

## Your own search server

Under **Settings > Connections > Web search** an admin enters the address of a [SearXNG](https://docs.searxng.org) server, such as
`http://search.example:8888`; `SEARXNG_URL` does the same from the environment, and the setting wins. Private addresses are
allowed. **Search the web** and **Deep research** then ask that server first. Finding images does not use it.

On the computer that runs SearXNG, its `settings.yml` must allow JSON, which is off by default, or it answers 403:

```yaml
search:
  formats:
    - html
    - json
```

Restart SearXNG afterwards. It must listen on an address starfire can reach, not only on its own `127.0.0.1`, and if its `limiter`
is on, it must let starfire through.

- **Test** searches for one fixed word with the address as typed and says how many results came back or what failed. With an empty
  field it tries the address from `SEARXNG_URL`, or the public search site if there is none.
- starfire asks `GET <address>/search?q=...&format=json`, waits at most 8 seconds, reads at most 2 MB and follows no redirect.
- When the server fails, or finds nothing while search engines it asks did not answer, the public search site is asked instead and
  the reason is in starfire's log. The search words then go to that site.

## Deep research and GitHub

Two more builtin tools in Settings → Tools:

- **Deep research** - searches the web, reads the top results, and returns a synthesized,
  cited report in one tool call. Slower and more thorough than the plain "Search the web" tool;
  use it for open-ended questions, not quick lookups.
- **GitHub (gh CLI)** - runs the `gh` binary only (not arbitrary shell), so the model can list
  issues, open PRs, check CI, etc. Needs `gh` installed and already authenticated
  (`gh auth login`) - this tool doesn't manage credentials itself. It only runs issue, pr, repo,
  release, run, workflow, label, gist, search, status, api, org, project, ruleset, cache, browse and
  `auth status`; reads with known flags run straight away, everything else waits for an approval
  card. Flags that can print the token (`--show-token`, `--jq`, `-q`, `--template`, `-t`) are
  always refused, and `alias`, `extension`, `config`, `secret`, `codespace` and `auth token` never
  run.

## Tool levels for local models

Not every model can juggle fifteen tool schemas, and a tool call that looks right does not mean the model understood you.
starfire gives each model one level, and every way of using the model goes through it: chats (also regenerated, compared
and spoken ones, the side chat, and models picked by **Auto** or by a plugin), scheduled tasks and webhooks, app keys,
folders in starfire Desktop and desktop control. A banner above the chat says when a model gets less.

| Level | Models | What the model is given |
|---|---|---|
| none | under 3B, known non-tool models, or a failed check | no tools at all, whatever you ticked |
| careful | not checked yet, whatever its size, or it passed only part of the check | web search, knowledge, finding images, memory and notes; no MCP servers; every change waits for your approval, whatever your approval settings say |
| basic | 3B up to 12B, after a good check too | web search, knowledge, memory, notes, find/generate images, scheduled tasks, plus MCP servers, capped at 8 tools in total |
| full | 12B and up or of unknown size once it passed the check, and the official hosted connections | everything you enabled |

The size comes from the model server itself where it tells one (Ollama, llama.cpp) and from the name (`7b`, `14b`). It is only a
claim: it can lower a level at once, but it never lifts a model above what the check measured. What is trusted is the
connection, by its real address: `https://` at OpenAI, Anthropic and Ollama Cloud, and Arty at `ARTY_BASE_URL`. A name such as
`x:cloud`, `Arty` or `gpt-4o` on any other server gives nothing, also on the Ollama of this machine. The size limits are two
constants at the top of `server_configs/model_capabilities.py`.

A scheduled task has nobody to ask, so a change by a careful model is refused there. In an app or a Desktop folder the tools
belong to the app, and starfire cannot show a card for them: a careful model gets no app tools, and in a folder only
those that read. On a connection under [remote rules](configuration.md), whose app tools are limited by name anyway, it keeps
those of `REMOTE_TOOLS` that only look things up (web search, knowledge, finding images).

### The check

Every local model and every model on an address added by hand is checked once, unless it is known to be too small for
tools. A passed check gives all tools to a model of 12B and up or of unknown size. The model is asked 24 made-up questions, and up to 24 other ones where a result is narrow. Code judges the
answers: does it pick the right tool with the right arguments, leave tools alone when none is needed, understand short
replies, get dates and sums right, keep to a limit, and ignore an order hidden in a tool result, also after it has given
the right answer. An answer that cannot
be read counts as wrong. One area with more than two wrong answers fails; failing at tool calls or at short replies
means chat only.

- It starts by itself after somebody first picks such a model, but only when every address of the server is private or local
  and the connection has no key. The check then goes to exactly these addresses. An address that leads through a tunnel over
  the internet (6to4, Teredo) is not one of the home. All other models wait for an admin: under
  **Settings → Connections → Model checks** one line says how many wait, with a button for each connection. Each model costs
  about 8,000 to 15,000 tokens there, more if it thinks at length, so it can cost a little money. A name that says `cloud` and a
  connection under [remote rules](configuration.md) always wait for the button. The line forgets on a restart who waited, until
  the model is picked again; the button in the row of a model always works.
- A server at home that passes requests on to a paid service without asking for a key is checked by itself too.
- It runs in the background when nobody is chatting, stops when somebody writes and goes on later. A question may take
  90 seconds, the whole check 15 minutes. A check that breaks off is tried again after six hours. After three tries that broke off,
  or in which the model changed, it stays careful until an admin presses the button.
- It never loads a second local model: it waits until the model is the one loaded. A server that does not speak Ollama's
  API does not tell what is loaded, so there it runs only within ten minutes of an answer by that model. A server
  whose name leads to a private address, as in a container, or to no known address counts as local here.
- Only the made-up questions are sent, never chats, names or files.
- The result belongs to the exact build: Ollama's digest, or what llama.cpp tells about the file. A new build is careful
  again, within about a minute. A server that tells no build cannot show a swap, so a passed check there ends after 30 days.
  A failed check never ends that way: with a new build, a lost list or after a restart the model gets careful at most.
- **OpenAI, Anthropic and Ollama Cloud keep all tools without a check**, because each check there costs you money. An admin may
  still check them with the button.
- Arty brings its own tools and is not checked.

**What the check does not prove.** It is a small sample of easy questions. It says nothing certain about hidden instructions: a
model that ignored four made-up ones can still follow a cleverer one. What protects you are the approval cards, the account
roles and the blocks in starfire's own code, and those stay the same for a model that passed.

A model that only chats may still claim to have done something. When its answer says so in English ("I've sent the email"),
starfire adds one line under it that nothing happened. The line goes by words, so it can miss a claim.

## Only the tools a request needs

Every tool a chat may use costs tokens in every request. starfire picks, without asking a model, the
groups of tools a turn needs from your own words in the chat, what you attached, the tools already
used in the chat and the tools you switched on while it was open. Web search and memory always go
along. A small `load_tools` tool lists the groups left out, so the model can ask for one and use it
in the same reply. Asking changes nothing about what is allowed: account roles, blocked tools,
per-chat switches and approval cards work as before.

The choice goes by keywords in English. A message in another language, or a request no rule
understands, gets every tool. An unusual wording can still miss a group, and then it is up to the
model to ask for it. Text in files, web pages, mail and tool results does not choose tools.

**Settings → Tools → Which tools are sent** turns this off for your account, and an admin can turn
it off for the whole server; either one means every tool is always sent. Scheduled tasks, app keys,
small local models (the basic tier above), models that bring their own tools and connections under
remote rules are not affected. A group the model asked for stays for the next two turns. After three
rounds spent only asking for tools, every tool the chat may use is sent. The server log records each
time how many tools and about how many tokens were sent and saved.
