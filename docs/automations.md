# Automations

Settings → Automations schedules a prompt to be sent to a model on a repeating basis (once,
daily, weekly, or a cron expression) and records what came back. Pick which tools that run may
use from the same list as chat (memory, documents, tasks, email, notes, web search, and - if you
choose to enable it - shell). There's no separate "run a shell command" task type;
a task is "send a prompt, with these tools available" and reuses the model's
normal tool-calling for that, one mechanism rather than two. The same warning as the chat
toggle applies: only give an automation the shell tool if it isn't also going to encounter
untrusted content - an automation runs unattended, so there is nobody to answer an approval card.
A scheduled task follows its owner's stored approval setting and refuses at once a command that needs approval;
with approval switched off, its commands run straight away, except once the task has read untrusted
content, when it refuses them. The [tool levels](tools.md#tool-levels-for-local-models) apply to automations too.

## Only when something changes

An automation can check a value first and ask the model only when it differs from last time. The first check stores a
starting value without asking. A failed check or an empty answer is shown on the automation and leaves the stored value
as it was. The model gets the old and new value marked as untrusted text, so the run follows the same tool limits as any
other run that has read untrusted content.

Because that value comes from outside, a run woken by a change gets either your own data (mail, notes, memory, documents
and tasks) or the tools that reach the internet (web search, research, image search, speech), never both. Otherwise a
hostile page could get your text sent out in a search. If you pick both kinds, your own data wins; tick **Let it use the
web instead of my own data** for the automation to turn that round. Making pictures and videos and the GitHub tool are
always off in such a run.

An account can have 20 watches. Checks run side by side, two at a time for one account and six in all, so a slow site
does not hold up other accounts.

- **Web page** (`daily`, `weekly` or `cron`): compares the text of the page. A page that shows a clock or a visit
  counter differs every time, so watch a JSON field instead where there is one.
- **JSON value** (same schedules): compares one field, named with dots, for example `data.items.0.price`.
- **Webhook**: starfire shows an address and a secret once. Send a POST with a JSON body and the header
  `Authorization: Bearer <secret>`; the named field is compared. The body may be up to 64 KB.

Pages are fetched like other web fetches: private and local network addresses are refused, also after redirects. A
page may be up to 1 MB. Pages in UTF-8, UTF-16, the Windows-125x and ISO-8859 families and the common Japanese, Korean
and Chinese encodings are read as such; any other named encoding is read as UTF-8. Up to 4000 characters of a value
are kept and sent to the model; a change after that is still noticed.

A webhook takes 30 calls a minute and asks the model at most 5 times a minute and 100 times a day. Past that, or while
a run is still going, it answers 429 with `Retry-After` and does not store the new value, so send it again later. Four
webhook runs can go at once, two for one account. **New secret** on the automation replaces the secret; the old one
stops at once. After 10 wrong secrets an address is locked out for a while, also with a right one.

The new value is stored only once the model run succeeded. A run that failed, or was cut off by a restart, is tried
again after 5 minutes and then after an hour. After 3 failed runs for the same change the automation waits until the
value changes again, and a page that differs at every check goes back to its normal schedule. A restart at the very
end of a run can make the model answer the same change twice.

There is no script check: starfire has no sandbox that would be safe for running a script unattended.

### Going back to a version without watches

An older version leaves webhook automations alone, also one that waits for its retry. It does not know watches, so it
runs a page or JSON automation on its schedule and asks the model every time; pause those first. The first time it
saves any automation it also drops every watch, and updating again does not bring them back: make those automations
again.
