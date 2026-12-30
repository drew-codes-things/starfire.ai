# Development

`pip install -r requirements.txt pytest pyflakes`, then `python -m pytest -q` for the server
and the static-file checks, and `node --test tests/js/*.test.js` for the browser logic in
`static/uiLogic.js` and the inline theme script (Node 20 or newer, no packages to install); the desktop
app has its own tests (`cd desktop && npm test`).
GitHub runs the server tests in four jobs side by side: `python tests/split_tests.py 2 4` prints the test files of the
second one, and a new test file joins one of them by its name.
The pages and scripts are served as written, with no build step; the server sends static
files gzip-compressed to browsers that accept it and leaves API replies and streams alone. It adds
`?v=<version>` to the scripts, styles and logo a page names; the version is made from the contents of
`static`, so it changes with any file. `static/sw.js` is served with that version in front of it.

## Adding a route

Every route needs an entry in `ROUTES_BY_NEED` in `server_configs/permissions.py`. Without one it
answers 404 to everyone, and
`tests/test_route_permissions.py::test_every_route_the_server_offers_has_an_entry_and_no_entry_is_left_over`
fails and names it.

1. Write the entry as the method, a space and the path as the router has it, prefix included:
   `"GET /api/notes/{note_id}"`. `HEAD` follows `GET`. The path does not have to start with `/api/`.
2. Put it under the permissions it needs; all of them are needed. A route that reads notes and asks a
   model goes under `("notes.read", CHAT)`. `(SIGNED_IN,)` is for what every account may do, and
   `(ANYONE,)` opens it without a login.
3. If two entries match one address, both sets are needed.
4. In `tests/test_route_permissions.py`, add it to `NEW_ROUTES` if accounts with the role user may not open
   it, to `OPEN_TO_KEYS` if app keys may, and to `OPEN_TO_ANYONE` if it needs no login.
5. If it saves something that runs later, check what that will do when it is saved and again when it
   runs, as `needs_of_rule` and `needs_of_task` do. A new chat tool needs a line in `TOOL_NEEDS`.

An add-on lists its admin paths in `admin_only_prefixes` instead; everything under them is for admins only,
wherever the path starts. Websockets are refused, and a mounted app other than the pages in `static` answers 404.
