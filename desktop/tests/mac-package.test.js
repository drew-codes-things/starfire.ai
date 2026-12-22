const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const root = path.join(__dirname, '..');
const pkg = JSON.parse(fs.readFileSync(path.join(root, 'package.json'), 'utf8'));
const entitlements = fs.readFileSync(path.join(root, 'build', 'entitlements.mac.plist'), 'utf8');

test('the Mac build makes a disk image and a zip for the machine it runs on', () => {
  assert.deepEqual(pkg.build.mac.target, ['dmg', 'zip']);
  assert.equal(pkg.build.mac.category, 'public.app-category.productivity');
  assert.equal(pkg.build.mac.artifactName, 'starfire-${version}-${arch}-mac.${ext}');
  assert.equal(pkg.build.dmg.artifactName, 'starfire-${version}-${arch}.${ext}');
});

test('the Mac app has no signing identity, so the after-sign hook signs it ad hoc with the hardened runtime and its entitlements', () => {
  assert.equal(pkg.build.mac.identity, null);
  assert.equal(pkg.build.mac.hardenedRuntime, true);
  assert.equal(pkg.build.mac.gatekeeperAssess, false);
  assert.equal(pkg.build.mac.entitlements, 'build/entitlements.mac.plist');
  assert.equal(pkg.build.mac.entitlementsInherit, 'build/entitlements.mac.plist');
  assert.equal(pkg.build.afterSign, 'build/afterSign.js');
  assert.ok(fs.existsSync(path.join(root, pkg.build.afterSign)));
});

test('the Mac app explains the microphone and asks for nothing else', () => {
  const usage = Object.keys(pkg.build.mac.extendInfo);
  assert.deepEqual(usage, ['NSMicrophoneUsageDescription']);
  assert.ok(pkg.build.mac.extendInfo.NSMicrophoneUsageDescription.length > 20);
});

test('the entitlements allow the microphone and the JIT, with no network or camera', () => {
  for (const key of ['com.apple.security.device.audio-input', 'com.apple.security.cs.allow-jit', 'com.apple.security.cs.disable-library-validation']) {
    assert.ok(entitlements.includes(`<key>${key}</key>`), key);
  }
  assert.ok(!entitlements.includes('allow-unsigned-executable-memory'));
  assert.ok(!entitlements.includes('network.client'));
  assert.ok(!entitlements.includes('device.camera'));
  assert.ok(!entitlements.includes('apple-events'));
});

test('there is a build:mac script', () => {
  assert.match(pkg.scripts['build:mac'], /electron-builder .*--mac dmg zip/);
});

test('the template tray icons are 18 and 36 pixels, black with transparency', () => {
  for (const [name, size] of [['trayTemplate.png', 18], ['trayTemplate@2x.png', 36]]) {
    const file = fs.readFileSync(path.join(root, 'assets', name));
    assert.equal(file.subarray(1, 4).toString(), 'PNG');
    assert.equal(file.readUInt32BE(16), size, name);
    assert.equal(file.readUInt32BE(20), size, name);
  }
});

test('the Mac build script refuses to run anywhere but macOS', { skip: process.platform === 'darwin' }, () => {
  const { spawnSync } = require('node:child_process');
  let shell = 'bash';
  let env = process.env;
  if (process.platform === 'win32') {
    const gitTools = path.resolve(spawnSync('git', ['--exec-path'], { encoding: 'utf8' }).stdout.trim(), '..', '..', '..', 'usr', 'bin');
    shell = path.join(gitTools, 'sh.exe');
    env = { ...process.env, PATH: `${gitTools}${path.delimiter}${process.env.PATH}` };
  }
  const result = spawnSync(shell, [path.join(root, 'build-app-mac.sh')], { encoding: 'utf8', env });
  assert.notEqual(result.status, 0);
  assert.match(result.stderr, /macOS/);
  assert.equal(result.stdout, '');
});
