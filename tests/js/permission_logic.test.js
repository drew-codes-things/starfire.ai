'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

const { holdsAny, permissionGroups, areasForAccount, roleSummary, keyAreasText } =
  require(path.join(__dirname, '..', '..', 'static', 'permissionLogic.js'));

const OFFERED = [
  { name: 'notes.read', label: 'Read notes', group: 'Notes' },
  { name: 'models.api', label: 'Use models', group: 'Models' },
  { name: 'notes.write', label: 'Change notes', group: 'Notes' },
];

test('a tab shows when any of its permissions is held, and never without an account', () => {
  assert.equal(holdsAny({ permissions: ['keys.own'] }, 'accounts.manage keys.own'), true);
  assert.equal(holdsAny({ permissions: ['notes.read'] }, 'accounts.manage keys.own'), false);
  assert.equal(holdsAny({ role: 'admin' }, 'keys.own'), false);
  assert.equal(holdsAny(null, 'keys.own'), false);
});

test('permissions are grouped in the order the server lists them', () => {
  assert.deepEqual(permissionGroups(OFFERED).map(group => [group.name, group.permissions.map(p => p.name)]),
    [['Notes', ['notes.read', 'notes.write']], ['Models', ['models.api']]]);
});

test('a key for another account is only offered the models area', () => {
  assert.deepEqual(areasForAccount(OFFERED, true), OFFERED);
  assert.deepEqual(areasForAccount(OFFERED, false).map(area => area.name), ['models.api']);
});

test('a role and a key say what they may do', () => {
  assert.equal(roleSummary({ id: 'role-1', permissions: ['notes.read'], accounts: 1 }, OFFERED), 'Read notes · 1 account');
  assert.equal(roleSummary({ id: 'admin', permissions: [], accounts: 2 }, OFFERED), 'everything · 2 accounts');
  assert.equal(keyAreasText({ scopes: ['notes.read', 'usage.read'] }, OFFERED), 'Read notes, usage.read');
  assert.equal(keyAreasText({ scopes: [] }, OFFERED), 'no areas');
});
