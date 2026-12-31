# Tests that measure time

`tests/measured_time.py` holds the two ways a test may measure time. A limit in plain seconds is red on a busy machine
although nothing is wrong.

- **Growth**: the processor time for a text and for a quarter of it, best of three. A linear way takes 4 times as much, a
  quadratic one 16; the limit is 6. A way that is slower by the same factor at every length passes.
- **Promise**: an answer within some seconds. The limit is stretched by how long a small fixed piece of work takes right
  before and after. It is never below the number in the test and stays under the wait it guards against.
- **Wait**: the test waits for an event, for up to 20 seconds.

Each test below was red after the change in the last column was put into the code. "Slow step" is processor time that
grows with the square of the length. Of tests with many texts, those named were tried.

| Test | Kind | Old limit | New way | Caught |
|---|---|---|---|---|
| `test_content_screen.py`: long unbroken requests | growth | 5 s | growth, each check | slow step (base64) |
| rule words as earlier text, runs of fence marks | growth | 1 s | growth | slow step |
| long history of short turns | growth | 5 s | growth, gathering and reading apart | slow step in each |
| short lines, then a long line of marks | growth | 10 s | growth | slow step (`x(`) |
| long runs of spaces or marks | growth | 1 s | growth | slow step (newlines, brackets) |
| long unbroken replies | growth | 10 s | growth | slow step per piece (base64) |
| mark runs by a slash, scrambled runs, streamed | growth | 10 s | growth | slow step per piece (brackets after a slash) |
| an age in every sentence | growth | 6 s | growth | slow step per piece (spaces) |
| long marked reply, long streamed reply | growth | 10 s | growth | slow step per piece (`a.`, spaces) |
| long repeated wrapper request | growth | 2.5 s | growth | slow step |
| `test_screen_speed.py`: tables, cards, names, families in a long answer | growth | new | growth, each kind | the code before: half an age, cards, teens, a tag without an end |
| `test_long_checks.py`: other chats go on during a long check | promise | new | processor time between two turns of the server, 0.2 s | the check inside the server |
| `test_long_check_queue.py`: who waits for whom | promise | new | order, no time | one shared queue; six more rules broken one by one |
| `test_long_checks_of_app_keys.py`: a key does not wait for somebody else's | promise | new | order, no time | checks without a member |
| `test_stream_holds.py`: many spaces, long ordinary reply | growth | 2 s | growth | slow step per piece |
| long encoded-looking line | growth | 1 s | growth | slow step per piece |
| spaced marks, space runs | growth | 0.05 and 0.1 s | growth, by number and by width | slow step in the search and in the reading |
| long encoded reply, a bit at a time | growth | 0.5 s a call | the longest call at most doubles | a call that reads everything again |
| `test_remote_rules.py`, `test_decline_shapes_web.py`: long streams and lines | growth | 1 s | growth | slow step per piece |
| `test_model_named_in_chat.py`: long repeats | growth | 0.5 s | growth | slow step |
| `test_auto_model.py`: patterns, huge messages | growth | 0.5 and 0.25 s | growth | slow step in each pattern and in the whole |
| `test_tool_selection.py`: words just under the limit | growth | 0.6 s | growth | slow step |
| very long words, large attached file | growth | 0.15 s | must cost less than the longest words that are read | words over the limit read, the file read |
| `test_citations.py`: long run of brackets | growth | 5 s for six texts | growth, each text | slow step |
| `test_code_check_files.py`, `test_code_check_limits.py`: filters | growth | 0.5 s | growth | slow step |
| `test_app_keys.py`: dripping lists, deadlines, revoked keys | promise | 2 s | stretched | no deadline, no check of the key, waiting for every connection |
| caller hangs up | promise | 3 s | stretched, after the server was asked | hang-up not watched, 5 s before closing |
| `test_mail_limits.py`: drips, floods, huge message | promise | 4, 5, 10 s | stretched | no deadline, 15 s wait |
| ten slow mail calls | wait | 3 and 5 s | 20 s | not tried |
| `test_email_safety.py`: a server that never answers | promise | 3 s | stretched | no timeout |
| a slow mail server holds up nobody | wait | 1 s | 20 s, the server lets go afterwards | not tried |
| `test_hardware_probe.py`: probes side by side | wait | 0.9 s | counts the commands that run at once | commands one after another |
| time limit, output limit, escaped grandchild | promise | 3.5, 15, 3.5 s | stretched | no time limit, 26 s wait |
| grandchildren are killed | wait | 3 s | 20 s | not tried |
| `test_host_containment.py`: too long, endless output | promise | 5, 10 s | stretched | no time limit, 15 s wait |
| `test_change_watch.py`: a server that never answers | promise | 15 s | stretched | no deadline |
| `test_code_check_deadline.py`: YAML bomb, deadline | promise | 10 s | stretched | 49 s wait, no deadline |
| `test_code_check_limits.py`: processor limit, `/dev/zero`, macro flood | promise | 10, 20, 10 s | stretched | limit of 40 s, 21 s wait, 18 s wait |
| `test_mcp_manager_urls.py`: a server that never answers | promise | 15 s | stretched | no timeout |
| `test_citations.py`: a page sent slowly | promise | 2 s | stretched | no deadline |
| `test_joined_replies.py`: signing out | promise | 2.5 s | stretched | the rights are not looked at again |
| `test_account_changes.py`: a reader that stopped | promise | 1 s | stretched | 5.5 s wait |
| a change ends every reply | promise | 2 s | stretched | replies not ended |
| `test_preview_browser.py`: endless loop, message flood | promise | 3 and 1.5 s | stretched | the page stands still for 8 and 15 s |
| loops that stop when told: `test_task_scheduler.py`, `test_email_rules.py`, `test_app_keys.py` | wait | 5, 5, 2 s | 20 s | stop does nothing |
| `test_reply_rejoin.py` and the files that use its wait, `test_reply_runs.py` | wait | 5 and 1 s | 20 s | the reply is not stopped |
| `test_auth.py`: setup codes at once | wait | 2 quiet seconds | until every code is answered for | no limit on codes |
| `test_browser_open.py`, `test_desktop_control.py`, `test_screen_look.py` | wait | 5 s | 20 s | the request is never sent |
| `test_desktop_files.py`: password changed | wait | 5 and 3 s | 20 s | work is not ended |
| `test_mcp_oauth.py`: a step past the deadline | wait | 5 s | 20 s | no deadline |
| `test_store_locks.py`: the next thread gets in | wait | 5 s | 20 s | the lock is kept |
| `test_decline_history.py`: a check that takes too long | wait | 0.1 s | 0.5 s against a check of 1.5 s | no time limit |
| `time_limit.py`: no test hangs | wait | 30 s | 60 s | a test that sleeps 100 s |
| `test_change_watch.py`, `test_imap_commands.py`, `test_request_limits.py`, `test_untrusted_content.py`, `desktop/tests/folderSession.test.js` | wait | 5 s | 20 s | not tried |
