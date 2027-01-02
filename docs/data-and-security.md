# Data and security

- `data/endpoints.json` - configured model endpoints (base URLs, non-secret).
- `data/api_keys.json` - API keys, encrypted with [Fernet](https://cryptography.io/en/latest/fernet/),
  `chmod 600` (owner-only).
- `data/.key` - the per-install encryption key, `chmod 600` (owner-only).
- `data/mcp_servers.json` - configured MCP servers; env and header values (tokens), arguments,
  URLs and browser sign-in tokens are encrypted with the same key as `api_keys.json`.
- `data/users.json` / `data/sessions.json` - accounts (bcrypt hashes) and login sessions.
- `data/roles.json` - roles made under Settings → Roles (`chmod 600`); made when the first role is.
- `data/passkeys.json` - the public half of each passkey with its owner, name, counter and dates, whether it was
  kept through a password change, and hashes of the login sessions it started; the private half never leaves the
  person's device. It is left out of backups, and a restore never writes it. Adding,
  renaming, using and removing a passkey, and every refused try, is a line in the server log with the account
  and the address it came from, never with key material.
- `data/files_named_in_shared_memory.json` - ids of files that were named to the shared memory server, so that they are not
  removed with a temporary chat.
- `data/users.json.lock`, `data/sessions.json.lock` and `data/passkeys.json.lock` - empty files that keep
  `reset_password.py` and a running server from writing the same file at once. Leave them there.
- `data/users/<id>/` - one folder per account holding that person's `memory.json`,
  `documents.json`, `tasks.json` / `task_runs.json`, `email_accounts.json` / `email_rules.json`
  (host/port/username, match/action config - all non-secret; the app password itself is
  encrypted in `data/api_keys.json` alongside provider API keys), `notes.json` /
  `note_templates.json`, `chat_sessions.json`, `chat_folders.json`, `presets.json`,
  `prompts.json`, `usage.json`, `generated_files.json` + `generated/`, `attachments/`, `document_files/`
  (the extracted text of each knowledge document and the original of each PDF, removed with the document),
  `projects.json` and `projects/<id>/` (each project's own `memory.json`, `documents.json` and `document_files/`,
  removed with the project). The passages a reply cited are kept in `chat_sessions.json` and stay there after the
  document or its project is deleted, until the chat is deleted. The [steps of a reply](chat.md#the-steps-of-a-reply) are
  kept there too: short labels, search words and page addresses, never the system prompt or a key. They go with the reply.
- `data/channels/<id>/` - one folder per [team channel](channels.md): `channel.json` (name, members, settings), `messages/`
  (100 messages in each file) and `files/`. Which messages an account has read, and what it muted, is in that account's
  own `channel_marks.json`. Whoever can read the server's disk or a backup can read every channel, private ones too.
- `data/outgoing_webhooks.json` - webhooks made under Settings → Webhooks (`chmod 600`); the address and the signing secret
  are encrypted with the same key as `api_keys.json`. It is left out of backups.
- `data/webhook_deliveries.json` - the last 50 deliveries of each webhook: event, time, tries and result, never what was sent.
- `data/model_errors.json` - how many calls to each model failed on each of the last 90 days, for Settings → Analytics.
- `data/model_checks.json` - the result of each [model check](tools.md#the-check): level, time, build and right answers per area,
  never what a model answered.
- `data/plugins.json` - the installed [plugins](plugins.md), their order, their switches and the accounts they work for, and
  `data/plugin_problems.json` - the last error of each plugin and how often it failed, never the text of a chat.
- `data/plugins.last-good.json` - the last good copy of that list, used when `plugins.json` cannot be read.
- `data/users/<account>/withheld_messages.json` - marks of the messages a plugin blocked in saved chats. A mark is made with the
  secret key of this installation (`data/.key`), so without that key no text can be guessed from it. Marks are removed with
  their chat, account or plugin. Restored on another installation, they match nothing.
- `data/artybox.json` - the address for **Continue in ArtyBox**; non-secret, and every signed-in account that may chat can read it.
- `data/search_server.json` - the address of your own [search server](tools.md#your-own-search-server); non-secret, only admins can read it.
- `data/comfyui_config.json` / `data/piper_config.json` / `data/custom_workflows.json` - local
  image/audio/video generation config (see [local generation](media-generation.md)); non-secret, no API keys
  involved.

A store file starfire can open but cannot parse (not JSON, not UTF-8, or the wrong shape) is never read
as empty and overwritten: it is renamed to `<name>.unreadable-<date>-<time>` next to the original, a new
empty file is started, and the server log says where the old one went. If it cannot even be renamed, the
request fails and the file is left alone. A file that cannot be opened at all (no permission, too many
open files, a disk error) is never moved: the request fails, the log says why, and the file is read again
on the next request. `data/model_access.json` is the exception: while it cannot be read it stays where it
is, accounts other than admins may use no model, and changes to it are refused until it is fixed. An
account whose entry in it is not a list may use no model until an admin saves its list again. A damaged `channel.json` also
stays where it is until an account is deleted, and its channel is left out. The login
files (`users.json`, `sessions.json`, `login_addresses.json`, `passkeys.json`) are never moved either: if one cannot be read,
requests that need it fail until it is fixed. The answer, a task run's output, a tool's error to the model
and the email AI action all say only "a data file could not be opened; an admin has been told", with no
file name or path.

A name in `users.json`, `app_keys.json` or `passkeys.json` that holds half of a character (a lone surrogate) is shown with a
replacement character until it is renamed. No account takes such a text any more. A backup whose accounts hold one is
restored and read the same way, unless two accounts, or one in the backup and one here, would then share an id or an
email address. A passkey or app key damaged anywhere but in its name is not used.

While any of this is the case (a moved-aside copy is still next to a store, a store or login file cannot be opened or read,
`model_access.json` cannot be read, or files of a deleted channel could not be removed), admins see a warning banner at the top of the chat page naming each
file under `data/` and what happened, checked when the page loads and every five minutes; the server log
has a WARNING or ERROR line for each. The banner comes from `GET /api/admin/data-problems`, which answers
403 to other accounts, and their own error answers never name a file or path. Only an admin who deletes an account is told in the answer
which file stopped it.

When the server log or start-up output names a model, embedding, image, Arty or MCP server address, it shows
only `scheme://host:port/path`: a `user:password@` part and the query (where `?api_key=` style keys go) are left
out, even when the password holds quotes or spaces. Every log line on the server goes through the same
redaction, tracebacks included, whichever library writes it (uvicorn, asyncio, the HTTP and MCP clients);
only uvicorn's access lines are left as they are.

Back up or delete the whole `data/` directory to reset the app (or use Settings → Data's
one-click backup/restore, which leaves keys and passwords out); deleting `data/.key` makes any
stored keys unrecoverable.

## Long answers and the check

Every request and answer is checked for sexual content that involves anyone under 18. Texts of up to 32,000 characters are
checked in the server. A longer one is read whole by a separate process, so other chats go on. At most four of these run at a
time: two for texts over 240,000 characters, one place is kept for texts up to 64,000. Short texts go first unless a long one has
waited, and each member has one long check at a time; what an app sends with a key counts for the owner of the key. An unused
process ends after a minute, the last one after ten. If they cannot start, the log and the window starfire was started in say so,
with the reason.

- The most that is checked is 16,777,216 characters, counted with the earlier conversation that the check reads (its last
  200,000 characters). A check may use 600 seconds of processor time, and 20 minutes in all.
- Beyond that the answer is refused and never let through unchecked: a chat says "This answer was too long to be checked, so
  starfire stopped it.", an app gets the error for a reply that was too long.
- A list of 30,000 files (9.9 MB) took 50 seconds of processor time and 267 MiB of memory on a laptop.
