import argparse
import os
import sqlite3
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "server_configs"))

from dotenv import load_dotenv

load_dotenv()

from account_creation import import_account
from auth import ROLES, AccountError, UserStore, normalise_email
from config import config

ACCOUNTS_QUERY = """
    select user.email, user.name, user.role, auth.password
    from auth join user on user.id = auth.id
    where auth.active = 1
"""


def read_openwebui_accounts(database_path: str) -> list[tuple[str, str, str, str]]:
    if not os.path.isfile(database_path):
        raise FileNotFoundError(f"no Open WebUI database at {database_path}")
    connection = sqlite3.connect(f"file:{database_path}?mode=ro", uri=True)
    try:
        return connection.execute(ACCOUNTS_QUERY).fetchall()
    finally:
        connection.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Copy Open WebUI logins into starfire.ai. "
                                                 "Passwords stay the same; only their bcrypt hashes are copied.")
    parser.add_argument("database", help="path to Open WebUI's webui.db")
    args = parser.parse_args()

    users = UserStore(config.data_dir)
    imported, kept, skipped, refused = [], [], [], []
    for email, name, role, password_hash in read_openwebui_accounts(args.database):
        if role not in ROLES:
            skipped.append(f"{name or email} (role {role})")
            continue
        try:
            user = import_account(users, config.data_dir, email, name or "", role, password_hash)
        except AccountError as error:
            refused.append(f"{email!r}: {error}")
            continue
        if user is None:
            kept.append(normalise_email(email))
            continue
        imported.append(f"{user.name} ({user.role})")

    print(f"imported {len(imported)} account(s): {', '.join(imported) or 'none'}")
    if kept:
        print(f"kept {len(kept)} account(s) that already exist here unchanged: {', '.join(kept)} "
              "(their role, password and disabled setting stay as they are on this server)")
    if skipped:
        print(f"skipped {len(skipped)} account(s) that aren't approved users: {', '.join(skipped)}")
    if refused:
        print(f"refused {len(refused)} account(s): {'; '.join(refused)}")
    return 0 if imported or kept else 1


if __name__ == "__main__":
    sys.exit(main())
