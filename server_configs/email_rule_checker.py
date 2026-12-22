from __future__ import annotations

import asyncio
import logging

import email_client
import user_data
from email_store import EmailAccountStore, EmailRule, EmailRuleStore
from mail_runner import mail_runner
from note_store import NoteStore

logger = logging.getLogger(__name__)

TICK_SECONDS = 120
RULE_MESSAGES_PER_CHECK = 50

def _message_uid(message: dict) -> int | None:
    try:
        return int(message["uid"])
    except (KeyError, ValueError, TypeError):
        return None

def _starts_over(rule: EmailRule, folder: email_client.FolderState) -> bool:
    folder_was_replaced = (rule.uid_validity is not None and folder.uid_validity is not None
                           and folder.uid_validity != rule.uid_validity)
    return rule.last_seen_uid is None or folder_was_replaced

class EmailRuleChecker:
    def __init__(self, rules: EmailRuleStore, accounts: EmailAccountStore, get_password, chat_fn, notes: NoteStore,
                 user_ids_fn=None, private_hosts_fn=None, may_run_fn=None):
        self.rules = rules
        self.private_hosts_fn = private_hosts_fn or (lambda: False)
        self.may_run_fn = may_run_fn or (lambda action: True)
        self.accounts = accounts
        self.get_password = get_password
        self.chat_fn = chat_fn
        self.notes = notes
        self.user_ids_fn = user_ids_fn
        self._stop = asyncio.Event()

    async def run_loop(self):
        while not self._stop.is_set():
            try:
                await self._tick()
            except Exception as e:
                logger.warning("email rule check failed: %s", e)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=TICK_SECONDS)
            except asyncio.TimeoutError:
                logger.debug("email rule checker woke after %ss", TICK_SECONDS)

    def stop(self):
        self._stop.set()

    async def _tick(self):
        if self.user_ids_fn is None:
            await self._tick_current_user()
            return
        for user_id in self.user_ids_fn():
            with user_data.run_as(user_id):
                try:
                    await self._tick_current_user()
                except Exception as e:
                    logger.warning("email rule check failed for user %s: %s", user_id, e)

    async def _tick_current_user(self):
        for rule in self.rules.list():
            if rule.enabled:
                await self._check_rule(rule)

    def _mail(self, action, *args, **kwargs):
        return mail_runner.run(user_data.current_user_id.get() or "", None, action, *args, **kwargs)

    async def _check_rule(self, rule: EmailRule):
        if not self.may_run_fn(rule.action):
            logger.warning("email rule %s did not run: its account may no longer %s", rule.id, rule.action)
            return
        account = self.accounts.get(rule.account_id)
        if not account:
            return
        password = self.get_password(rule.account_id)
        if not password:
            return
        if not rule.match_value:
            return
        after_uid = rule.last_seen_uid or 0
        try:
            folder, messages = await self._mail(email_client.rule_candidates, account, password, rule.folder,
                                                rule.match_field, rule.match_value, after_uid,
                                                RULE_MESSAGES_PER_CHECK, allow_private_hosts=self.private_hosts_fn())
        except Exception as e:
            logger.warning("email rule %s: could not list messages: %s", rule.id, e)
            return

        if _starts_over(rule, folder):
            first_mail_to_act_on = folder.highest_uid if rule.new_mail_only else 0
            self.rules.advance_if_scope_unchanged(rule, last_seen_uid=first_mail_to_act_on,
                                                  uid_validity=folder.uid_validity)
            return

        done_up_to = after_uid
        for message in messages:
            uid = _message_uid(message)
            if uid is not None and uid > after_uid and self._matches(rule, message):
                if not self.may_run_fn(rule.action):
                    logger.warning("email rule %s stopped: its account may no longer %s", rule.id, rule.action)
                    self.rules.advance_if_scope_unchanged(rule, last_seen_uid=done_up_to, uid_validity=folder.uid_validity)
                    return
                await self._apply_action(rule, account, password, message)
                done_up_to = max(done_up_to, uid)

        self.rules.advance_if_scope_unchanged(rule, last_seen_uid=max(after_uid, folder.checked_up_to),
                                              uid_validity=folder.uid_validity)

    def _matches(self, rule: EmailRule, message: dict) -> bool:
        if not rule.match_value:
            return False
        field_value = (message.get(rule.match_field) or "").lower()
        return rule.match_value.lower() in field_value

    async def _apply_action(self, rule: EmailRule, account, password: str, message: dict):
        uid = message["uid"]
        try:
            if rule.action == "mark_read":
                await self._mail(email_client.mark_read, account, password, rule.folder, uid,
                                        allow_private_hosts=self.private_hosts_fn())
            elif rule.action == "archive":
                await self._mail(email_client.archive_message, account, password, rule.folder, uid,
                                        allow_private_hosts=self.private_hosts_fn())
            elif rule.action == "delete":
                await self._mail(email_client.delete_message, account, password, rule.folder, uid,
                                        allow_private_hosts=self.private_hosts_fn())
            elif rule.action == "add_note":
                self.notes.add(
                    title=f"Email: {message.get('subject') or '(no subject)'}",
                    content=f"From: {message.get('from', '')}\n\n(added automatically - matched an email rule)",
                    source="agent",
                )
            elif rule.action == "ai_summarize_note":
                full = await self._mail(email_client.read_message, account, password, rule.folder, uid, False,
                                               allow_private_hosts=self.private_hosts_fn())
                prompt = (f"Summarize this email in 2-3 sentences.\n\nFrom: {full['from']}\n"
                          f"Subject: {full['subject']}\n\n{full['body']}")
                summary = await self.chat_fn(rule.endpoint_id, rule.model, prompt)
                if not self.may_run_fn(rule.action):
                    raise PermissionError("the account lost the right to do this while the summary was written")
                self.notes.add(title=f"Email: {full.get('subject') or '(no subject)'}", content=summary, source="agent")
        except Exception as e:
            logger.warning("email rule %s action %s failed: %s", rule.id, rule.action, e)
