# Team channels

A channel is a place where several accounts of the same starfire write to each other. A model can take part, but it only
answers when somebody addresses it. **Channels** in the sidebar opens them and shows how many messages you have not read.

## Making a channel

Making one needs the permission "make team channels". Admins have it, and an admin can put it in a role under
**Settings → Roles**. Whoever makes a channel owns it.

- **Private** channels can be found and read only by their members. An admin who is not a member does not see them either.
- **Open** channels are listed with their name and topic for everyone who may use channels. Reading them takes **Join**.

Under **Details** the owner and the moderators add people, or everyone with a role. Those who manage accounts also see each
person's email address there. An account that gets or loses that role
gets or loses the channel with it. New members can read what was written before. People see each other's name, never the
email address; for an account that has no name, the part before the @ is shown.

| | Owner | Moderator | Member |
|---|---|---|---|
| Write, reply, edit and delete own messages | yes | yes | yes |
| Delete messages of others | yes | yes | no |
| Change name and topic, add and remove members | yes | yes | no |
| Open or private, model and instructions, moderators | yes | no | no |
| Hand over or delete the channel | yes | no | no |

The owner has to hand the channel over before leaving, to a member who is not disabled and may use channels, and becomes a
moderator. If two people change the owner at the same moment, one of them counts and the other is told. Someone who is
removed cannot join an open channel again until they are added; someone who left can. Leaving, being removed, being disabled or losing the permission takes effect at once: open
pages empty themselves, and an answer that person had asked for stops.

A name needs at least one character that can be seen; accents and emoji signs alone are refused.

## Writing

Enter sends, Shift+Enter starts a new line. **Reply** opens the thread of a message. A deleted message leaves a note in its
place. Images, audio and video have the types, sizes and 30 days that they have in chats and count towards the same limit
per account. Text files are put in the message, up to 60,000 characters together. PDFs cannot be added, because in chats
they go into your own knowledge documents. **Mute** keeps a channel out of the count in the sidebar.

There are no reactions, and people are not notified of messages beyond the count.

After a lost connection the page fetches what it missed. A message that could not be sent stays in the box; sending it again
does not post it twice.

## The model of a channel

The owner picks a model and gives it a name, for example `helper`. A message with `@helper` in it is answered in the same
place, so in the thread if it was written in one. The name in code or in a quoted line does not count, and neither do edits.

- **What it sees**: the instructions of the channel and its latest messages, or only the thread when it is asked in one.
  Memory, documents, notes, email, chats and connected services of a person never go in, and it has no tools at all. Images
  and other media are named to it but not shown; text files are.
- **Whose connection**: the server's own, like in chats. The person who asks needs the right to chat and access to that model,
  and the answer counts towards their limits and usage.
- **What members write** is given to it as quoted conversation with the writer's name. No message can change the
  channel's settings.
- Models that bring their own memory or tools, such as Arty, and Arty Auto cannot be the model of a channel.
- Of the [plugins](plugins.md) only the rules hold here, see [rules of plugins](#rules-of-plugins).

If the model cannot be asked, the message is still posted and only the person who wrote it is told why. The person who asked,
the owner and the moderators can stop an answer.

## Rules of plugins

A [plugin](plugins.md) with a `block` step that an admin switched on for all accounts also holds in channels: for a message, a
changed message, the text and name of an attached file, and the answer of the model. A plugin that works only for some accounts
holds for what those accounts write, not for others and not for the model's answer.

What a rule stops is not sent. Whoever wrote it reads why, and the others see nothing of it. When the answer of the model is
stopped, the person who asked reads the reason; everyone else only sees that the model could not answer. Earlier messages stay
in the channel, but those that a rule for all accounts would stop are not given to the model, and no model is asked when the
instructions of the channel match. When a rule cannot be checked, nothing it holds for is sent.

`hide` and `replace` steps of a plugin for all accounts also change the model's answer before it is stored. Other steps, such as a
prefix, a setting or a footer, do nothing in channels. The name, topic and settings of a channel are not checked.

## Channels without an active owner

Nobody ever becomes an owner without somebody's act. When an owner is disabled or loses the right to channels, they stay the
owner: the members and moderators go on as before, and what only an owner may do waits. An admin sees such channels under
**Settings → Accounts → Channels without an active owner**, with their name, owner, members and when they were last written
in, never a message. There the admin can make an active member who may use channels the owner, or delete the channel. The
former owner stays an ordinary member. Both ask first and are written to starfire's log in a line starting with `audit:`.
Only the built-in admin role can do this; an account that manages accounts through another role cannot.

## Deleted accounts, export and backup

Deleting an account removes the text and files of its messages from every channel; a note "Deleted account" stays, and so
do answers of the model. An account that owns channels with other members is not deleted until an admin has chosen for each:
**give to** a member, or **delete with it**. **Settings → Accounts** lists them when you delete the account. A channel with
no other member goes with the account. If the deletion stops part way, deleting the account again finishes it.

A deleted channel closes for everyone at once, and its messages and files are removed from the disk. If a file cannot be
removed at that moment, starfire says so and tries again with the next deletion and when it starts. Until then the folder,
whose name ends in `.deleted`, is named in the [warning for admins](data-and-security.md). It never stops the deletion of
another channel or of an account.

A text with half of a character (a lone surrogate) is refused before anything is stored. In a text file somebody adds,
only that file is left out, with a note in its place.

A channel whose `channel.json` is damaged is left out of every list and named in the
[warning for admins](data-and-security.md); the other channels go on. Repair the file, or remove the channel's folder
yourself. Half of a character anywhere in the file, or a `last_id` more than one message file above the newest one, counts as
damage too. It never stops the deletion of an account: the first deletion moves the file aside with a line in the log, and the
words and files of the deleted account go from that channel as from every other. If the deleted account owned the channel and
nobody else was in it, all of it goes; when that is not certain, because `channel.json` cannot be opened or something of
others is still in the folder, the channel stays. To open such a channel again, repair the moved copy and name it `channel.json`.

A damaged message file is moved aside like other damaged files, except that half of a character in a text file somebody added
leaves out only that text file. When an account is deleted, its words go from the moved copy too: the whole messages of
others stay in it, and what can no longer be told apart, or names no author who can be read, is dropped. Only a file that the disk does not let starfire read or
change stops the deletion, after everything else is removed; an admin who tries is told which file it is. If `channel.json`
is gone, the channel is closed, but the words and files of deleted accounts and old uploads are still removed from its folder.

If a message file cannot be opened, the list of channels stays whole and that channel shows nothing unread. A search leaves
the channel out and says there may be more.

**Details → Export** downloads one channel as JSON, and **Settings → Chats → Export all channels** every channel you are in.
Files are listed in it by name. `left_out` in the export of all channels holds the `id` of each channel whose
`channel.json` is missing or damaged; starfire cannot tell who is in those, so everyone sees the same list. A channel with messages that could not be read has a
`problem` in the export. An export that is still running ends when you sign out, your password changes, or you lose
the channel or your account; that file is not complete. [Backups](backup.md) hold every channel with its files.

One account can own 50 channels, a channel can have 500 members, and a message 16,000 characters. How often an account can
write is set with `CHANNEL_MESSAGES_PER_MINUTE` in the [configuration](configuration.md).
