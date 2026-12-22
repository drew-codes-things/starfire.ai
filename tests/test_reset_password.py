import json
import os
import subprocess
import sys

import bcrypt

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))

sys.path.insert(0, ROOT)

import reset_password
from auth import SessionStore, UserStore
from passkeys import PasskeyStore


def fast_hash(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=4)).decode()


def run_reset(data_dir, *args):
    return subprocess.run([sys.executable, os.path.join(ROOT, "reset_password.py"), *args],
                          env={**os.environ, "DATA_DIR": str(data_dir)}, cwd=ROOT, capture_output=True, text=True)


def test_reset_changes_the_password_and_logs_everyone_out(tmp_path):
    users = UserStore(str(tmp_path))
    user = users.upsert("sam@example.com", "Sam", "admin", fast_hash("old password here"))
    sessions = SessionStore(str(tmp_path))
    token = sessions.create(user.id)
    assert sessions.user_id_for(token) == user.id

    result = run_reset(tmp_path, "sam@example.com", "--password", "brand new password")
    assert result.returncode == 0, result.stderr
    assert "password updated for sam@example.com" in result.stdout
    assert UserStore(str(tmp_path)).verify("sam@example.com", "brand new password")
    assert not UserStore(str(tmp_path)).verify("sam@example.com", "old password here")
    assert SessionStore(str(tmp_path)).user_id_for(token) is None


def test_reset_removes_the_accounts_passkeys_and_nobody_elses(tmp_path):
    user = UserStore(str(tmp_path)).upsert("sam@example.com", "Sam", "admin", fast_hash("old password here"))
    stored = [{"id": owner, "user_id": owner, "name": "Phone", "credential_id": owner, "public_key": ""}
              for owner in (user.id, "someone-else")]
    (tmp_path / "passkeys.json").write_text(json.dumps(stored))
    result = run_reset(tmp_path, "sam@example.com", "--password", "brand new password")
    assert result.returncode == 0 and "1 passkey(s) removed" in result.stdout
    store = PasskeyStore(str(tmp_path))
    assert store.list_for(user.id) == [] and len(store.list_for("someone-else")) == 1


def test_the_reset_script_ends_sessions_after_removing_the_passkeys(tmp_path, monkeypatch):
    user = UserStore(str(tmp_path)).upsert("sam@example.com", "Sam", "admin", fast_hash("old password here"))
    steps = []
    monkeypatch.setattr(reset_password.config, "data_dir", str(tmp_path))
    monkeypatch.setattr(PasskeyStore, "remove_all_for", lambda self, user_id: steps.append(("passkeys", user_id)) or 0)
    monkeypatch.setattr(SessionStore, "revoke_all_for", lambda self, user_id: steps.append(("sessions", user_id)))
    monkeypatch.setattr(sys, "argv", ["reset_password.py", "sam@example.com", "--password", "brand new password"])
    assert reset_password.main() == 0
    assert steps == [("sessions", user.id), ("passkeys", user.id), ("sessions", user.id)]


def test_reset_rejects_unknown_accounts_and_short_passwords(tmp_path):
    UserStore(str(tmp_path)).upsert("sam@example.com", "Sam", "admin", fast_hash("old password here"))
    assert run_reset(tmp_path, "nobody@example.com", "--password", "long enough password").returncode == 1
    short = run_reset(tmp_path, "sam@example.com", "--password", "short")
    assert short.returncode == 1 and "at least" in short.stderr
