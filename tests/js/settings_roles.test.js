'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const STATIC = path.join(__dirname, '..', '..', 'static');
const PROBLEM = 'The roles file (data/roles.json) cannot be read.';

class FakeElement {
  constructor() {
    this.children = [];
    this.textContent = '';
    this.hidden = false;
    this.disabled = false;
  }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute() {}
  addEventListener() {}
  focus() {}
  querySelectorAll() { return []; }
}

function rolesPage({ agrees }) {
  const elements = new Map();
  const asked = [];
  const answers = { problem: PROBLEM };
  const context = vm.createContext({
    console,
    currentUser: { role: 'admin', permissions: ['roles.manage'] },
    document: { createElement: () => new FakeElement() },
    $: id => elements.get(id) || elements.set(id, new FakeElement()).get(id),
    showDialog: async () => agrees,
    confirmRemove: async () => true,
    accountRequest: async (method, url) => {
      asked.push(`${method} ${url}`);
      if (url === '/api/roles/repair') {
        answers.problem = '';
        return { ok: true, kept_as: 'roles.json.unreadable-1' };
      }
      return { roles: [], permissions: [], problem: answers.problem };
    },
  });
  for (const script of ['permissionLogic.js', 'settingsRoles.js']) {
    vm.runInContext(fs.readFileSync(path.join(STATIC, script), 'utf8'), context, { filename: script });
  }
  return { context, asked, element: id => elements.get(id) };
}

test('an unreadable roles file is shown with a button that starts again', async () => {
  const page = rolesPage({ agrees: true });
  await page.context.refreshRoles();
  assert.equal(page.element('rolesProblem').hidden, false);
  assert.equal(page.element('rolesProblemText').textContent, PROBLEM);
  assert.equal(page.element('saveRoleBtn').disabled, true);
  await page.element('repairRolesBtn').onclick();
  assert.deepEqual(page.asked, ['GET /api/roles', 'POST /api/roles/repair', 'GET /api/roles']);
  assert.equal(page.element('rolesProblem').hidden, true);
  assert.equal(page.element('saveRoleBtn').disabled, false);
  assert.match(page.element('roleResult').textContent, /roles\.json\.unreadable-1/);
});

test('nothing is started again unless the admin agrees', async () => {
  const page = rolesPage({ agrees: false });
  await page.context.refreshRoles();
  await page.element('repairRolesBtn').onclick();
  assert.deepEqual(page.asked, ['GET /api/roles']);
  assert.equal(page.element('rolesProblem').hidden, false);
});
