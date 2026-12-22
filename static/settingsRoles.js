'use strict';

const roleEls = {
  form: $('roleForm'), heading: $('roleFormHeading'), name: $('roleName'), choices: $('rolePermissions'),
  submit: $('saveRoleBtn'), cancel: $('cancelRoleBtn'), result: $('roleResult'), list: $('roleList'),
  problem: $('rolesProblem'), problemText: $('rolesProblemText'), repair: $('repairRolesBtn'),
};
let rolePermissionsOffered = [];
let editedRoleId = null;

function permissionElement(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function permissionChoice(permission, ticked, locked) {
  const row = permissionElement('div', 'settings-row');
  const label = permissionElement('label', 'theme-toggle');
  const box = permissionElement('input');
  box.type = 'checkbox';
  box.value = permission.name;
  box.checked = ticked;
  box.disabled = locked;
  label.append(box, permissionElement('span', '', locked ? `${permission.label} (you don't hold this)` : permission.label));
  row.append(label);
  return row;
}

function showPermissionChoices(container, offered, ticked, isLocked = () => false) {
  container.replaceChildren(...permissionGroups(offered).map(group => {
    const set = permissionElement('fieldset', 'permission-group');
    set.append(permissionElement('legend', '', group.name),
      ...group.permissions.map(permission => permissionChoice(permission, ticked.has(permission.name), isLocked(permission))));
    return set;
  }));
}

function chosenPermissions(container) {
  return [...container.querySelectorAll('input:checked')].map(box => box.value);
}

function showRoleNote(text, kind) {
  roleEls.result.textContent = text;
  roleEls.result.className = 'settings-hint' + (kind ? ' ' + kind : '');
}

function editRole(role) {
  editedRoleId = role ? role.id : null;
  roleEls.heading.textContent = role ? `Change ${role.name}` : 'Make a role';
  roleEls.name.value = role ? role.name : '';
  roleEls.submit.textContent = role ? 'Save role' : 'Make role';
  roleEls.cancel.hidden = !role;
  showPermissionChoices(roleEls.choices, rolePermissionsOffered, new Set(role ? role.permissions : []), permission => !permission.held);
}

async function deleteRole(role) {
  if (!await confirmRemove(`the role ${role.name}`)) return;
  try {
    await accountRequest('DELETE', `/api/roles/${encodeURIComponent(role.id)}`);
    showRoleNote(`deleted ${role.name}`, 'ok');
    if (editedRoleId === role.id) editRole(null);
    roleEls.name.focus();
  } catch (e) {
    showRoleNote(e.message, 'error');
  }
  refreshRoles();
}

function roleRow(role) {
  const li = permissionElement('li', 'endpoint-row');
  const label = permissionElement('span', 'endpoint-label', `${role.name} `);
  label.append(permissionElement('span', 'endpoint-meta', roleSummary(role, rolePermissionsOffered)));
  li.append(label);
  if (!role.may_change) return li;
  const change = permissionElement('button', 'btn ghost', 'change');
  change.type = 'button';
  change.setAttribute('aria-label', `Change the role ${role.name}`);
  change.onclick = () => { editRole(role); roleEls.name.focus(); };
  const remove = permissionElement('button', 'btn ghost', 'delete');
  remove.type = 'button';
  remove.setAttribute('aria-label', `Delete the role ${role.name}`);
  remove.onclick = () => deleteRole(role);
  li.append(change, remove);
  return li;
}

function showRolesProblem(problem) {
  roleEls.problemText.textContent = problem;
  roleEls.problem.hidden = !problem;
  roleEls.submit.disabled = !!problem;
}

async function repairRoles() {
  const agreed = await showDialog({
    title: 'Start again with the built-in roles?', okLabel: 'start again', danger: true,
    text: 'The file that cannot be read is kept next to the new one in the data folder. Accounts that had a made role can do nothing until you give them another role under Accounts.',
  });
  if (!agreed) return;
  roleEls.repair.disabled = true;
  try {
    const { kept_as: keptAs } = await accountRequest('POST', '/api/roles/repair');
    showRoleNote(`started again with the built-in roles; the old file is kept as ${keptAs}`, 'ok');
    editRole(null);
  } catch (e) {
    showRoleNote(e.message, 'error');
  } finally {
    roleEls.repair.disabled = false;
  }
  await refreshRoles();
}

async function refreshRoles() {
  if (!holdsAny(currentUser, 'roles.manage')) return;
  try {
    const { roles, permissions, problem } = await accountRequest('GET', '/api/roles');
    const firstTime = !rolePermissionsOffered.length;
    rolePermissionsOffered = permissions;
    showRolesProblem(problem);
    roleEls.list.replaceChildren(...roles.map(roleRow));
    if (firstTime) editRole(null);
  } catch (e) {
    roleEls.list.replaceChildren(permissionElement('li', 'settings-hint error', e.message));
  }
}

roleEls.repair.onclick = repairRoles;
roleEls.cancel.onclick = () => { editRole(null); showRoleNote(''); roleEls.name.focus(); };
roleEls.form.addEventListener('submit', async event => {
  event.preventDefault();
  const body = { name: roleEls.name.value.trim(), permissions: chosenPermissions(roleEls.choices) };
  if (!body.name) { showRoleNote('give the role a name', 'error'); return; }
  roleEls.submit.disabled = true;
  try {
    const saved = editedRoleId
      ? await accountRequest('PATCH', `/api/roles/${encodeURIComponent(editedRoleId)}`, body)
      : await accountRequest('POST', '/api/roles', body);
    showRoleNote(`saved ${saved.name}`, 'ok');
    editRole(null);
    roleEls.name.focus();
    refreshRoles();
  } catch (e) {
    showRoleNote(e.message, 'error');
  } finally {
    roleEls.submit.disabled = false;
  }
});
