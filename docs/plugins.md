# Plugins

A plugin changes what a chat sends to a model, or what the reply shows. It is a small JSON file that lists steps. It holds
no code, and starfire runs nothing from it.

## Installing one

Only an admin can do this, under **Settings → Plugins**.

1. Pick the file. starfire says in plain words what the plugin may touch and what each step does.
2. Select **Install, switched off**. The server only installs the exact file that was shown.
3. Select **turn on**. A plugin does nothing before that.

Each plugin works for all accounts, or only for those you pick with **accounts**. The list shows the order: plugins run from
top to bottom, and each one works on what the one above it left. **up** and **down** change the order. There can be 20.

## The file

```json
{
  "starfire_plugin": 1,
  "name": "House rules",
  "version": "1.0",
  "touches": ["system_prompt", "message", "reply"],
  "request": [
    {"do": "add_to_system_prompt", "text": "Answer in short sentences."},
    {"do": "block", "pattern": "(?i)card number", "reason": "Please do not send card numbers."}
  ],
  "reply": [
    {"do": "hide", "pattern": "[0-9]{3}-[0-9]{4}"},
    {"do": "add_footer", "text": "Checked by the house rules."}
  ]
}
```

A file with an unknown field, or with a step outside what it lists under `touches`, is refused.

| Step | List | `touches` | What it does |
|---|---|---|---|
| `add_to_system_prompt` with `text` | `request` | `system_prompt` | Adds the text to the end of the system prompt |
| `replace_in_system_prompt` with `find` and `text` | `request` | `system_prompt` | Replaces exact words in the system prompt |
| `set_model` with `model` | `request` | `model` | Sends the message to this model |
| `set_setting` with `setting` and `value` | `request` | `settings` | Sets `temperature`, `top_p`, `top_k`, `num_predict`, `num_ctx`, `repeat_penalty` or `seed` |
| `add_prefix` with `text` | `request` | `message` | Puts text in front of the newest message. The saved message stays as it was typed |
| `block` with `pattern` and `reason` | `request` | `message` | Does not send a message that matches, and shows the reason. All `block` steps read the message as it was typed, before any other step |
| `replace` with `pattern` and `text` | `reply` | `reply` | Replaces each match |
| `hide` with `pattern` | `reply` | `reply` | Shows `•••` instead of each match |
| `add_footer` with `text` | `reply` | `reply` | Adds a line under the reply |

A pattern is a Python regular expression. It is matched against one line at a time, so it never matches across lines.
starfire never tries a pattern in the server itself, only in a separate process with a time limit. That is also so when you
look at a file, install it or open the list, so a pattern that takes too long is refused there.

## What a plugin cannot do

- It gets no keys, files, approvals or other chats. A step only works on the system prompt, the newest message, the model
  and settings, and the text of the reply. Only `block` reads more, see [a blocked message](#a-blocked-message).
- It cannot pick a model the account may not use, or one that starfire checks less strictly than the model that was
  picked. It never raises a reply length or context window that the chat set lower.
- It cannot change which tools are offered, who may use them, or what waits for approval.
- It cannot get around the checks on requests and replies. They read the text both before and after a plugin changed it, and
  the refusal of a check, or why an answer ended a reply, is never changed.
- Its name, reason, replacement and footer must be plain text. Characters that make markup or links are refused,
  and so are characters that do not show on screen.

## A blocked message

While a plugin with a `block` step is on, the server checks everything again each time something is about to be sent to a
model: the new message, the older turns, imported chats, quotes, the text and names of attached files, answers to questions
of the model, tool results, the system prompt and the instructions of a project. This holds for:

- every chat, tab, side chat or copy, and compare
- chat titles, tags, follow-up suggestions and summaries
- memory: a blocked `remember:` message is not saved
- questions from one chat to another, and ratings for Arty
- [team channels](channels.md#rules-of-plugins): messages, changed messages, the text and names of files, and the model's
  answer. There a plugin for all accounts holds for everyone, and one for some accounts only for what they write
- **Continue in ArtyBox**: the server says what may go along, also for the title
- apps that use the `/v1` API with a key of that account, with their system prompts and descriptions of tools

An older turn that matches is left out. When the match is in the system prompt, the project instructions or the newest turn,
nothing is sent and the chat says why. A quoted line is also read without its `>`. Text inside pictures, audio and video is
not read.

The server also marks a blocked message, without its text, so that it stays out of its own saved chat when the plugin is
switched off later. Sending it again checks it again, and it goes out if no plugin blocks it then. A mark belongs to one
message in one chat, and is removed with the chat, the account or the plugin. A title made of a blocked message goes back to
"New chat".

A marked message and its notice are also left out of everything that is made of the saved chat: a branch (editing or
regenerating), a clone, an export, a rating, a webhook, and the chat as an app with a key reads it. You still see it in the
chat itself. The title of a new chat is made before any check, so a webhook gets no title while a plugin with a `block` step is
on. An app cannot replace the messages of such a chat, because it would delete what it does not see. Temporary
chats, imported files and apps that use the `/v1` API have no marks: there, a message is kept out only while the plugin is on. A side chat follows the marks of the chat it was opened
from, and its own messages get none.

When the marks of an account cannot be read, nothing of its saved chats is sent, copied, rated or exported, and the chat says
why. **Settings → Plugins** shows the account. Repair `withheld_messages.json`, or select **let these chats go on**: the
damaged file stays beside the new one, and a message that was blocked before may then be sent when no rule stops it. When
only the marks of one chat are damaged, only that chat waits.

## In the chat

A line under a reply names each plugin that changed the request or the reply, blocked it, or had an error. It is saved with
the reply. A changed reply also says when the checks in its steps were made before the change. It does not count as Arty's
own words, and a rating of it is not sent to Arty.

With a pattern step on, a reply appears line by line: a line is shown once it is finished and changed, so the unchanged text
never reaches the page.

## When a plugin fails

A failing plugin is skipped for the rest of that reply, the line under the reply names it, and **Settings → Plugins** shows
its last error. The two rules `block` and `hide` are not skipped:

- When a `block` cannot be checked, the message is not sent, and the chat says so.
- When a line cannot be checked for a `hide`, a sentence takes the place of that line.
- When what is stored for a plugin is damaged, it counts as a rule that blocks. No message is sent for the accounts it works
  for, until an admin switches it off or removes it.
- When the list of plugins cannot be read, the last good copy is used, and **Settings → Plugins** says so. The next change made
  there saves that copy as the list. The copy follows every change. Only a plugin whose entry was damaged stays in it as it was
  before the damage. Without a good copy no message is sent until an admin repairs `plugins.json`, or removes the line **The
  list of plugins** and installs the plugins again. The marks of blocked messages stay.

A pattern gets 1 second for each line and 5 seconds of work for each reply. It runs in a separate process that is ended when
the time is up. Each account has up to four of these processes at a time, so nobody waits for the slow rule of another account.

A pattern only finds what it was written to find. Do not rely on a plugin to keep a secret.

## Limits

- Plugins work in chats and in compare. Reply patterns also work on short helper answers, such as chat titles and
  follow-up suggestions, but footers do not. A code fix or an improved note that a pattern changed is not used.
- They do not work on automations, email, chats in a folder on your computer, or apps that use the `/v1` API,
  except that `block` also works for those apps.
- In [team channels](channels.md#rules-of-plugins) only `block` holds, and `hide` and `replace` for the model's answer when the
  plugin works for all accounts.
- Only the text of a reply is changed. Tool results, sources and the labels of steps are shown as they are.
- Plugins are part of a [backup](backup.md), with their switches.
