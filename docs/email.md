# Email

Settings → Email connects a mailbox via IMAP/SMTP with an **app password** (Gmail, Outlook,
iCloud, Fastmail, or any provider that issues one - no OAuth, no Google Cloud project setup).
Once connected you get a simple inbox: browse folders, read, reply, send, mark read, archive,
delete, plus three on-demand AI actions per message - Summarize, Check Urgency, and AI Draft
Reply. Enable "Read & send email" in Settings → Tools to let the model do the same during a
conversation.

Every action opens a live IMAP/SMTP connection - there's no background inbox sync or caching,
so listing a folder takes a moment each time rather than being instant from a local cache.
That's the deliberate tradeoff for not needing a database or a background sync service.

Mail runs on its own four threads. Each mail call has 60 seconds in total, connection and every
reply included, and is cut off after that. An account may have two mail calls running at once and
make `MAIL_REQUESTS_PER_MINUTE` (60) mail requests a minute, admins included; past either it gets
a 429 with `Retry-After`. Over IMAP a mail server may send at most 32 MB for one request, every
line counted with 256 bytes more for what it costs to keep, so a flood of short lines is stopped
before it fills memory; a message larger than 25 MB is read up to 25 MB and says so at its end.
Over SMTP one reply may be at most 64 KB and each of its lines at most 2 KB. Ordinary accounts can
only use mail servers on public addresses.

Folder names, search text and the username are sent to the IMAP server as quoted strings. Folder
names outside plain ASCII (`Entwürfe`) are sent and listed in IMAP's modified UTF-7, and a name
that already arrives in that form (`Entw&APw-rfe`) is sent unchanged. Search text outside ASCII
is sent with `CHARSET UTF-8`. A folder name or search text over 1000 characters, or with a line
break or control character, is refused with a 400 before the server is contacted.

## Email rules

A rule (Settings → Email) watches one folder for mail whose sender or subject contains some text,
and marks it read, archives it, deletes it, or adds a note (plain, or summarised by a model). The
server asks the mail server for matching mail every two minutes, at most 50 messages a check, and
remembers the highest message it has dealt with, so nothing is acted on twice.

A rule made on the page applies to all mail in the folder, the mail already there included, so a
rule that deletes or archives asks you to confirm that first. Only the page makes rules today. A
rule stored as "new mail only" (the default for any rule made outside the page) acts only on mail
that arrives after its first check; the page marks it and offers **Apply to all mail**, which makes
it a page rule (pressing it while a check runs is kept, not overwritten by that check). Rules saved
before this distinction existed count as page rules. If the mail server reports that
the folder was replaced (its UIDVALIDITY changed), a page rule goes over the whole folder again and
a new-mail-only rule starts again from the newest mail. A rule's folder name and text follow the
same limits as above: a bad one is refused with a 400 when the rule is made.
