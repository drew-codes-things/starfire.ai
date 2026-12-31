# Logging in and accounts

## Logging in

The first time you open starfire it shows a setup page: enter the one-time setup code, then
choose your name, email and a password (at least 10 characters). While no account exists,
starfire prints the code in its log when it starts, in a line like
`no account yet: open /setup.html and enter the setup code ...` (the terminal for
`python server.py`, `docker compose logs` for Docker, `journalctl -u <service>` for a service).
Only someone who can read that log can make the admin account, so a stranger who reaches a fresh
copy first cannot. The code is random, lives in memory only (a restart makes a new one, and it
is gone once the account exists), and 5 wrong codes from one address lock that address out of
setup for 15 minutes. That makes the admin account, and the setup page closes
for good (a `data/.setup-done` marker keeps it closed: if `data/users.json` ever goes missing,
starfire answers 503 until it is restored, instead of offering setup to whoever comes first).
Until then, every other page and API call is locked, so set it up straight away
on a new install. After that, every page and API call needs a login (kept for 30 days in an
HttpOnly cookie; 5 wrong passwords lock that email from that address for 15 minutes, and
20 wrong passwords for one email within an hour, from anywhere, lock it for an hour except
from an address that has signed in to it before or a browser already signed in to it). The
login and setup pages can load only the stylesheet, the logo, the icons, the fonts, the app manifest
and the small scripts for the [phone app](phone.md) without a login.
A login only works on the host name it was made on, so a cookie handed to another site behind
the same proxy cannot open this one.
Change your password under **Settings → Account**; that logs out every other browser. Forgot
it? Reset it from the terminal on the machine starfire runs on (this also logs out every
browser that was signed in):

```bash
python reset_password.py you@example.com
```

### Passkeys

A passkey logs you in with a fingerprint, face, screen lock or security key instead of typing the
password. Under **Settings → Account → Passkeys**, enter your password again (that opens the list for
10 minutes in this browser), then add, rename or remove your own passkeys, up to 20. The login page then
offers **Log in with a passkey**, with no email to type. The password always keeps working, so removing
the last passkey never locks anyone out.

Passkeys belong to one address: the one in `PUBLIC_BASE_URL`, which must be `https` with a host name, or
`http://localhost:<PORT>` when it is unset. On any other address, or a page that is neither `https` nor
`localhost`, they are off and the page says why; an admin of a public site must set `PUBLIC_BASE_URL` and
restart starfire. Changing the address makes the passkeys made for the old
one useless; remove them and add new ones.

A passkey login follows the password rules: the same tries per address, the same account locks, no
disabled accounts, and the same 30-day session. A refused passkey gets the same answer whatever the reason.
The device must check who is using it (fingerprint, face or PIN) and must store the passkey itself, so an
old security key that can't do either is refused.

Removing a passkey does not log out browsers that are already logged in; changing the password does. A
password set for you (by an admin or `reset_password.py`) also removes your passkeys. Changing your own password keeps them, so the page
then lists them with when each was added and last used, and offers to remove all but the one you logged in
with; that also logs out every other browser once more. Removal is the marked choice when a passkey was
added after your old password was set, because someone who knew that password could have added it. An admin can remove all of a person's passkeys with **remove passkeys** under
**Settings → Accounts**, but can't add or see them. An account whose role may manage accounts can do that
only for accounts that hold no more than it does.

To copy logins from Open WebUI instead (same email and password - only the bcrypt hash is
copied):

```bash
python import_openwebui_users.py /path/to/open-webui/data/webui.db
```

Accounts are kept in
`data/users.json`. The cookie is `Secure`, so serve it over HTTPS (or `localhost`), or set
`COOKIE_SECURE=false` for plain HTTP on a trusted network. The shell tool runs as whichever
system user starfire runs as, so give it an unprivileged one.

## Accounts

The first account is the admin. Under **Settings → Accounts** an admin adds more people (name,
email, a starting password they can change later, and a role), renames an account, resets a password, disables or
re-enables an account, and deletes one along with everything it owns (its mail passwords, even
when its mail account list is damaged, its model list and the addresses it signed in from
included). The login itself goes last: if a data file cannot be read or written part way, the
delete answers 503, the account still exists and signs in as before, and deleting it again
finishes the job. An account that owns [team channels](channels.md#channels-without-an-active-owner) with other members is
deleted only after an admin has given away or deleted each of them. The import script only adds accounts that don't exist here yet; an account that
already exists keeps its role, password and disabled setting, and the script lists it as kept.

A new name or email address, at creation or a rename, may not hold a character nobody sees or one that turns the text
round, such as a zero-width or control character, so joined emoji cannot be used in names. The import script takes such
characters out of names and refuses such an address, and goes on with the other accounts. Names and addresses made before
keep working. Accounts may share a name, because they are told apart by their email address.

Each account has its own chats, folders, memory, knowledge documents, notes and templates,
automations, email accounts and rules, prompts, presets, usage figures, attachments and
generated files, stored under `data/users/<id>/`. What's shared is the house's infrastructure:
model connections and their API keys, MCP servers, local image and audio setup, hardware and
backup. Only admins can change those; everyone can use them. Non-admins don't see the
Connections, Audio & Images, Hardware, Data and Accounts tabs, and the tools menu hides the
MCP server management for them.

## Roles

Every account has one role. **admin** holds everything and **user** holds what each account always
had; neither can be changed. Under **Settings → Roles** you can make others from a list of
permissions, such as "read notes" or "manage accounts", and give them to accounts under
**Settings → Accounts**. An account can open only what its role holds, in the pages, the API, its
chat tools and its automations, and a change counts from the next request.

- Nobody can give more than they hold: not by making or editing a role (their own included), not by
  giving an account a role, and not by adding an account. A role or account that holds more than you
  do cannot be edited, disabled, deleted or given a new password by you.
- Anyone with "manage accounts" can reset the password of an account that holds no more than they do,
  and so sign in as it. Give that permission only to people you trust with those accounts.
- Server tools and MCP servers, model limits, backups, webhooks, analytics, plugins and Arty stay with the built-in admin role and
  cannot be put in another role.
- The last active admin cannot be demoted, disabled or deleted, and a backup without an active admin
  is not restored.
- A role that accounts still have cannot be deleted. If `data/roles.json` cannot be read, accounts
  with a made role can do nothing until it can; admin and user accounts are not affected. The
  Accounts and Roles pages then say so, and an admin can press **Set the file aside and start again**
  under **Settings → Roles**: the old file stays in the data folder as `roles.json.unreadable-<time>`.
- If only one entry of that file is damaged, accounts with that role can do nothing, and only an admin
  can change them or their password. Saving another role keeps the damaged entry as it is.
- The files and memory of a project need the same permissions as an account's own documents and memory. Its
  memory list needs "read knowledge documents" too, and deleting a project needs the right to change chats,
  documents and memory.
- An email rule or automation needs the permissions for what it does (a rule that deletes mail needs
  read and send email, one that writes a note needs read email and change notes, every automation
  needs chat). They are checked when it is saved and again each time it runs. A webhook call to an
  account that may no longer run automations is refused like one with a wrong secret.
- [Team channels](channels.md) need "take part in team channels", which every account with the built-in user role has. Making
  one needs "make team channels", which only admins and roles made with it have.
- **Threads** needs the rights to read chats and to chat, and lists task runs only with "read automations".
  Adding an answer to a chat also needs the right to change chats, and stopping a task run needs the right to run
  automations.

Changes to accounts' roles, to roles, to app keys and by an admin to the owner of a channel are written to starfire's log in lines starting
with `audit:`, with the id of the account that made them.

The list of permissions, and which one each address needs, is in `server_configs/permissions.py`. An
address that is not listed there answers 404 to everyone, admins included, and never runs. How to add
one is in [Development](development.md#adding-a-route).

### Going back to a version without roles

A version from before roles does not know them, so starfire stores accounts and keys in a way it
refuses: an account with a made role shows there as disabled and cannot sign in, and a key with chosen
areas is never accepted. Both work again as before once you upgrade. While on the older version:

- Leave accounts with a made role disabled. Enabling one there gives it everything a normal account has.
- Any change to such an account there also deletes its app keys, as for every disabled account.
- To lock such an account out for good, delete it or give it the role user there and leave it disabled.

Upgrading from a single-user install: on the first start your existing data moves into the
first admin's folder automatically. The Open WebUI import script now takes `--user EMAIL`
(default: the first admin).
