const test = require('node:test');
const assert = require('node:assert/strict');
const { ensureMicrophoneAccess, resolvePermission } = require('../src/microphone');

function fakePreferences(status, answer = true) {
  const calls = { asked: 0 };
  return {
    calls,
    getMediaAccessStatus: (kind) => {
      assert.equal(kind, 'microphone');
      return status;
    },
    askForMediaAccess: async (kind) => {
      assert.equal(kind, 'microphone');
      calls.asked += 1;
      return answer;
    },
  };
}

test('off a Mac nothing is asked', async () => {
  const systemPreferences = fakePreferences('not-determined');
  assert.equal(await ensureMicrophoneAccess({ platform: 'linux', systemPreferences }), true);
  assert.equal(systemPreferences.calls.asked, 0);
});

test('a granted microphone is not asked about again', async () => {
  const systemPreferences = fakePreferences('granted');
  assert.equal(await ensureMicrophoneAccess({ platform: 'darwin', systemPreferences }), true);
  assert.equal(systemPreferences.calls.asked, 0);
});

test('a denied or restricted microphone is not asked about and stays refused', async () => {
  for (const status of ['denied', 'restricted']) {
    const systemPreferences = fakePreferences(status);
    assert.equal(await ensureMicrophoneAccess({ platform: 'darwin', systemPreferences }), false, status);
    assert.equal(systemPreferences.calls.asked, 0, status);
  }
});

test('an undecided microphone is asked about once and the answer is returned', async () => {
  const yes = fakePreferences('not-determined', true);
  assert.equal(await ensureMicrophoneAccess({ platform: 'darwin', systemPreferences: yes }), true);
  assert.equal(yes.calls.asked, 1);
  const no = fakePreferences('not-determined', false);
  assert.equal(await ensureMicrophoneAccess({ platform: 'darwin', systemPreferences: no }), false);
});

test('a failure while asking counts as refused', async () => {
  const systemPreferences = { getMediaAccessStatus: () => 'not-determined', askForMediaAccess: async () => { throw new Error('boom'); } };
  assert.equal(await ensureMicrophoneAccess({ platform: 'darwin', systemPreferences }), false);
});

test('a refused permission never reaches the system prompt', async () => {
  const systemPreferences = fakePreferences('not-determined');
  assert.equal(await resolvePermission({ allowed: false, permission: 'media', platform: 'darwin', systemPreferences }), false);
  assert.equal(systemPreferences.calls.asked, 0);
});

test('only an allowed media request asks the system, at the moment it is made', async () => {
  const systemPreferences = fakePreferences('not-determined');
  assert.equal(await resolvePermission({ allowed: true, permission: 'notifications', platform: 'darwin', systemPreferences }), true);
  assert.equal(systemPreferences.calls.asked, 0);
  assert.equal(await resolvePermission({ allowed: true, permission: 'media', platform: 'darwin', systemPreferences }), true);
  assert.equal(systemPreferences.calls.asked, 1);
});

test('a throwing status check refuses cleanly', async () => {
  const systemPreferences = { getMediaAccessStatus: () => { throw new Error('no status'); }, askForMediaAccess: async () => true };
  assert.equal(await ensureMicrophoneAccess({ platform: 'darwin', systemPreferences }), false);
});
