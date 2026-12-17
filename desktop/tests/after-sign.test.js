'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const afterSign = require('../build/afterSign');

const MACH_O = Buffer.from('cffaedfe00000000', 'hex');
const SCRIPT = Buffer.from('#!/bin/sh\n');

function makeApp() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'starfire-sign-'));
  const app = path.join(root, 'starfire.app');
  const files = {
    'Contents/MacOS/starfire': MACH_O,
    'Contents/Resources/native/helper': MACH_O,
    'Contents/Resources/native/lib/_x.so': MACH_O,
    'Contents/Resources/native/run-script': SCRIPT,
    'Contents/Resources/app.asar': SCRIPT,
    'Contents/Frameworks/Helper.app/Contents/MacOS/Helper': MACH_O,
  };
  for (const [name, bytes] of Object.entries(files)) {
    const full = path.join(app, name);
    fs.mkdirSync(path.dirname(full), { recursive: true });
    fs.writeFileSync(full, bytes);
  }
  fs.symlinkSync('helper', path.join(app, 'Contents/Resources/native/helper-link'));
  return { root, app };
}

test('Mach-O files are told apart from scripts by their first bytes', () => {
  assert.ok(afterSign.isMachO(MACH_O));
  assert.ok(afterSign.isMachO(Buffer.from('cafebabe00000002', 'hex')));
  assert.ok(!afterSign.isMachO(Buffer.from('cafebabe00000034', 'hex')));
  assert.ok(!afterSign.isMachO(Buffer.from('cafebabe00000000', 'hex')));
  assert.ok(!afterSign.isMachO(SCRIPT));
  assert.ok(!afterSign.isMachO(Buffer.alloc(2)));
});

test('every Mach-O file in the packaged app tree is signed, deepest first, and the app last', () => {
  const { root, app } = makeApp();
  try {
    const order = afterSign.signingOrder(app);
    const relative = order.map((file) => path.relative(app, file));
    assert.ok(relative.includes(path.join('Contents/Resources/native/helper')));
    assert.ok(relative.includes(path.join('Contents/Resources/native/lib/_x.so')));
    assert.ok(!relative.includes(path.join('Contents/Resources/native/run-script')));
    assert.ok(!relative.includes(path.join('Contents/Resources/native/helper-link')));
    assert.equal(order.at(-1), app);
    assert.ok(order.indexOf(path.join(app, 'Contents/Frameworks/Helper.app/Contents/MacOS/Helper')) < order.indexOf(path.join(app, 'Contents/Frameworks/Helper.app')));
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('each file is signed ad hoc with the hardened runtime and the entitlements file', () => {
  const args = afterSign.codesignArgs('/x/starfire.app', '/e.plist');
  assert.deepEqual(args, ['--force', '--sign', '-', '--timestamp=none', '--options', 'runtime', '--entitlements', '/e.plist', '/x/starfire.app']);
  assert.ok(fs.existsSync(path.join(__dirname, '..', 'build', 'entitlements.mac.plist')));
});

const adHocContext = (electronPlatformName, options = { identity: null }) => ({
  electronPlatformName,
  appOutDir: '/nowhere',
  packager: { projectDir: '/project', platformSpecificBuildOptions: options, appInfo: { productFilename: 'starfire' } },
});

test('signing is skipped unless the target is macOS, the build machine is a Mac and no identity is set', () => {
  assert.ok(afterSign.shouldSign(adHocContext('darwin'), 'darwin'));
  assert.ok(!afterSign.shouldSign(adHocContext('darwin'), 'linux'));
  assert.ok(!afterSign.shouldSign(adHocContext('linux'), 'darwin'));
  assert.ok(!afterSign.shouldSign(adHocContext('win32'), 'win32'));
  assert.ok(!afterSign.shouldSign(adHocContext('darwin', { identity: 'Developer ID Application: Someone' }), 'darwin'));
  assert.ok(!afterSign.shouldSign(adHocContext('darwin', {}), 'darwin'));
});

test('the entitlements file comes from the build options', () => {
  assert.equal(afterSign.entitlementsFor(adHocContext('darwin', { identity: null, entitlements: 'build/e.plist' })), path.resolve('/project', 'build/e.plist'));
  assert.ok(afterSign.entitlementsFor(adHocContext('darwin')).endsWith('entitlements.mac.plist'));
});

test('the hook does nothing and does not throw when the build machine is not a Mac', async () => {
  await afterSign(adHocContext('darwin'), 'linux');
  await afterSign(adHocContext('linux'), 'linux');
});

test('signAll hands every target to the signer in order', () => {
  const { root, app } = makeApp();
  try {
    const seen = [];
    const order = afterSign.signAll(app, '/e.plist', (args) => seen.push(args.at(-1)));
    assert.deepEqual(seen, order);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});
