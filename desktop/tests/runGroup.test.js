const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const { openRunGroup } = require('../src/runGroup');

test('a cgroup that cannot be made is no reason to start nothing', { skip: process.platform !== 'linux' }, (t) => {
  t.mock.method(console, 'error', () => {});
  for (const [code, reports] of [['EACCES', 0], ['EROFS', 0], ['ENOSPC', 1]]) {
    const made = t.mock.method(fs, 'mkdirSync', () => { throw Object.assign(new Error(code), { code }); });
    console.error.mock.resetCalls();
    assert.equal(openRunGroup({ platform: 'linux' }), null, code);
    assert.equal(console.error.mock.callCount(), reports, code);
    made.mock.restore();
  }
  assert.equal(openRunGroup({ platform: 'darwin' }), null);
});
