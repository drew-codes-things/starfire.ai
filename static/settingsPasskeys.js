'use strict';

const passkeyEls = {
  problem: document.getElementById('passkeyProblem'),
  confirmForm: document.getElementById('passkeyConfirmForm'),
  password: document.getElementById('passkeyPassword'),
  confirm: document.getElementById('passkeyConfirm'),
  manage: document.getElementById('passkeyManage'),
  addForm: document.getElementById('passkeyAddForm'),
  name: document.getElementById('passkeyName'),
  add: document.getElementById('passkeyAdd'),
  list: document.getElementById('passkeyList'),
  result: document.getElementById('passkeyResult'),
};
const passwordPasskeyEls = {
  status: document.getElementById('passwordStatus'),
  box: document.getElementById('passwordPasskeys'),
  text: document.getElementById('passwordPasskeysText'),
  list: document.getElementById('passwordPasskeysList'),
  remove: document.getElementById('passwordPasskeysRemove'),
  keep: document.getElementById('passwordPasskeysKeep'),
};
const PASSKEY_LABEL_MARKUP = '<span class="endpoint-label"><span class="passkey-name"></span> <span class="endpoint-meta"></span></span>';
const PASSKEYS_LOCKED_STATUS = 403;

function setPasskeyResult(text, kind = '') {
  passkeyEls.result.textContent = text;
  passkeyEls.result.className = `settings-hint ${kind}`.trim();
}

function showPasskeysUnlocked(unlocked) {
  passkeyEls.confirmForm.hidden = unlocked;
  passkeyEls.manage.hidden = !unlocked;
}

function reportPasskeyError(error) {
  if (error.status === PASSKEYS_LOCKED_STATUS) showPasskeysUnlocked(false);
  setPasskeyResult(passkeyErrorText(error), 'error');
}

async function showPasskeyProblem() {
  const status = await passkeyRequest('GET', '/api/auth/passkey-login');
  const problem = passkeyProblem(passkeyBrowserFacts(window), status);
  passkeyEls.problem.textContent = problem;
  passkeyEls.problem.hidden = !problem;
  passkeyEls.addForm.hidden = !!problem;
}

function passkeyDates(passkey) {
  const day = moment => new Date(moment).toLocaleDateString();
  return `added ${day(passkey.created)} · ${passkey.last_used ? `last used ${day(passkey.last_used)}` : 'never used'}`;
}

async function renamePasskey(passkey) {
  const name = await showDialog({ title: `Rename ${passkey.name}`, input: passkey.name, placeholder: 'name', okLabel: 'Rename' });
  if (!name) return;
  await passkeyRequest('PATCH', `/api/auth/passkeys/${passkey.id}`, { name });
  setPasskeyResult(`renamed to ${name}`, 'ok');
  await refreshPasskeys();
}

async function removePasskey(passkey) {
  const sure = await showDialog({
    title: `Remove ${passkey.name}?`,
    text: 'You can still log in with your password. Browsers that are already logged in stay logged in; change your password to log them out.',
    okLabel: 'Remove', danger: true,
  });
  if (!sure) return;
  await passkeyRequest('DELETE', `/api/auth/passkeys/${passkey.id}`);
  setPasskeyResult(`${passkey.name} removed`, 'ok');
  await refreshPasskeys();
}

function passkeyRow(passkey) {
  const row = document.createElement('li');
  row.className = 'endpoint-row';
  row.innerHTML =
    PASSKEY_LABEL_MARKUP +
    '<button class="btn ghost" type="button">rename</button>' +
    '<button class="endpoint-remove" type="button" title="Remove this passkey" aria-label="Remove this passkey">×</button>';
  row.querySelector('.passkey-name').textContent = passkey.name;
  row.querySelector('.endpoint-meta').textContent = passkeyDates(passkey);
  row.querySelector('.btn').onclick = () => renamePasskey(passkey).catch(reportPasskeyError);
  row.querySelector('.endpoint-remove').onclick = () => removePasskey(passkey).catch(reportPasskeyError);
  return row;
}

async function refreshPasskeys() {
  const { passkeys } = await passkeyRequest('GET', '/api/auth/passkeys');
  passkeyEls.list.replaceChildren(...passkeys.map(passkeyRow));
  if (!passkeys.length) {
    const empty = document.createElement('li');
    empty.className = 'settings-hint';
    empty.textContent = 'no passkeys yet';
    passkeyEls.list.appendChild(empty);
  }
  showPasskeysUnlocked(true);
}

async function unlockPasskeys() {
  await passkeyRequest('POST', '/api/auth/passkeys/confirm', { password: passkeyEls.password.value });
  setPasskeyResult('');
  await showPasskeyProblem();
  await refreshPasskeys();
}

async function createPasskey(name) {
  setPasskeyResult('follow the steps on your device…');
  const options = await passkeyRequest('POST', '/api/auth/passkeys/options', { name });
  const credential = await navigator.credentials.create({ publicKey: passkeyCreationOptions(options) });
  const added = await passkeyRequest('POST', '/api/auth/passkeys', newPasskeyBody(credential, name));
  passkeyEls.addForm.reset();
  setPasskeyResult(`${added.name} added - you can log in with it now`, 'ok');
  await refreshPasskeys();
}

function setPasswordStatus(text, kind) {
  passwordPasskeyEls.status.textContent = text;
  passwordPasskeyEls.status.className = `settings-hint ${kind}`;
}

function stillWorkingPasskeyRow(passkey) {
  const row = document.createElement('li');
  row.className = 'endpoint-row';
  row.innerHTML = PASSKEY_LABEL_MARKUP;
  row.querySelector('.passkey-name').textContent = passkey.name;
  row.querySelector('.endpoint-meta').textContent = [
    passkeyDates(passkey), passkey.is_new && 'added after your old password', passkey.in_use && 'in use here',
  ].filter(Boolean).join(' · ');
  return row;
}

async function removeOtherPasskeys(password, oneIsKept) {
  passwordPasskeyEls.remove.disabled = true;
  try {
    await passkeyRequest('POST', '/api/auth/passkeys/confirm', { password });
    const { removed } = await passkeyRequest('DELETE', '/api/auth/passkeys');
    setPasswordStatus(passkeysRemovedText(removed, oneIsKept), 'ok');
    passwordPasskeyEls.box.hidden = true;
  } catch (error) {
    setPasswordStatus(`password changed, but removing the passkeys failed: ${passkeyErrorText(error)}. They may still log in, so try again.`, 'error');
    return;
  } finally {
    passwordPasskeyEls.remove.disabled = false;
  }
  await refreshPasskeys().catch(reportPasskeyError);
}

function showPasswordChanged(passkeys, password) {
  const { box, text, list, remove, keep } = passwordPasskeyEls;
  setPasswordStatus(passwordChangedText(passkeys), 'ok');
  showPasskeysUnlocked(false);
  box.hidden = !passkeys || !passkeys.length;
  if (box.hidden) return;
  const removable = passkeys.filter(passkey => !passkey.in_use);
  const oneIsKept = removable.length < passkeys.length;
  const removalIsMarked = removable.some(passkey => passkey.is_new);
  text.textContent = passkeyChoiceText(removable);
  list.replaceChildren(...passkeys.map(stillWorkingPasskeyRow));
  remove.hidden = !removable.length;
  remove.textContent = oneIsKept ? 'Remove all but the one in use' : 'Remove all passkeys';
  remove.className = removalIsMarked ? 'btn danger-fill' : 'btn ghost';
  keep.className = removalIsMarked ? 'btn ghost' : 'btn send';
  remove.onclick = () => removeOtherPasskeys(password, oneIsKept);
  keep.onclick = () => { box.hidden = true; };
  (removalIsMarked ? remove : keep).focus();
}

async function whileDisabled(button, work) {
  button.disabled = true;
  try {
    await work();
  } catch (error) {
    reportPasskeyError(error);
  } finally {
    button.disabled = false;
  }
}

passkeyEls.confirmForm.addEventListener('submit', event => {
  event.preventDefault();
  if (!passkeyEls.password.value) { setPasskeyResult('enter your current password', 'error'); return; }
  whileDisabled(passkeyEls.confirm, unlockPasskeys).finally(() => passkeyEls.confirmForm.reset());
});

passkeyEls.addForm.addEventListener('submit', event => {
  event.preventDefault();
  const name = passkeyEls.name.value.trim();
  if (!name) { setPasskeyResult('give the passkey a name first', 'error'); return; }
  whileDisabled(passkeyEls.add, () => createPasskey(name));
});

showPasskeyProblem().catch(error => console.warn('could not check whether passkeys work here', error));
