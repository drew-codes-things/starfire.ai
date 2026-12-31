'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

const logic = require(path.join(__dirname, '..', '..', 'static', 'homeScreenLogic.js'));

const IPHONE = { userAgent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X)', platform: 'iPhone', maxTouchPoints: 5 };
const IPAD_AS_A_MAC = { userAgent: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)', platform: 'MacIntel', maxTouchPoints: 5 };
const MAC = { ...IPAD_AS_A_MAC, maxTouchPoints: 0 };
const ANDROID = { userAgent: 'Mozilla/5.0 (Linux; Android 16; Pixel 9) Chrome/143.0', platform: 'Linux armv81', maxTouchPoints: 5 };
const WINDOWS = { userAgent: 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)', platform: 'Win32', maxTouchPoints: 10 };

function windowShown({ standalone = false, iosFlag } = {}) {
  return { matchMedia: query => ({ matches: standalone && query === '(display-mode: standalone)' }), navigator: { standalone: iosFlag } };
}

test('phones and tablets are told apart from computers', () => {
  assert.equal(logic.phoneKind(IPHONE), 'apple');
  assert.equal(logic.phoneKind(IPAD_AS_A_MAC), 'apple');
  assert.equal(logic.phoneKind(ANDROID), 'android');
  for (const computer of [MAC, WINDOWS, {}]) assert.equal(logic.phoneKind(computer), '');
});

test('the installed app is known by its display mode or by the iPhone flag', () => {
  assert.equal(logic.isInstalledApp(windowShown({ standalone: true })), true);
  assert.equal(logic.isInstalledApp(windowShown({ iosFlag: true })), true);
  assert.equal(logic.isInstalledApp(windowShown({ iosFlag: false })), false);
  assert.equal(logic.isInstalledApp(windowShown()), false);
});

test('the steps are only for a phone browser', () => {
  assert.match(logic.homeScreenSteps({ phone: 'apple', installed: false }), /Share.*Add to Home Screen/);
  assert.match(logic.homeScreenSteps({ phone: 'android', installed: false }), /menu.*Add to Home screen/);
  assert.equal(logic.homeScreenSteps({ phone: '', installed: false }), '');
  for (const phone of ['apple', 'android']) assert.equal(logic.homeScreenSteps({ phone, installed: true }), '');
});

test('the hint comes once, and on Android only when Chrome offers to install', () => {
  const fresh = { phone: 'apple', installed: false, wasShown: false, canAsk: false };
  assert.equal(logic.showsHomeScreenHint(fresh), true);
  assert.equal(logic.showsHomeScreenHint({ ...fresh, wasShown: true }), false);
  assert.equal(logic.showsHomeScreenHint({ ...fresh, installed: true }), false);
  assert.equal(logic.showsHomeScreenHint({ ...fresh, phone: 'android' }), false);
  assert.equal(logic.showsHomeScreenHint({ ...fresh, phone: 'android', canAsk: true }), true);
  assert.equal(logic.showsHomeScreenHint({ ...fresh, phone: '', canAsk: true }), false);
});

test('an open keyboard leaves the height above it, and nothing else counts as a keyboard', () => {
  assert.equal(logic.heightAboveKeyboard(844, { height: 508, scale: 1 }), 508);
  assert.equal(logic.heightAboveKeyboard(844, { height: 844, scale: 1 }), 0);
  assert.equal(logic.heightAboveKeyboard(844, { height: 760, scale: 1 }), 0);
  assert.equal(logic.heightAboveKeyboard(844, { height: 422, scale: 2 }), 0);
  assert.equal(logic.heightAboveKeyboard(844, { height: 254, scale: 2 }), 508);
});

test('a keyboard that leaves less than 500 pixels makes a low page, and no keyboard never does', () => {
  assert.equal(logic.isLowAboveKeyboard(499), true);
  assert.equal(logic.isLowAboveKeyboard(500), false);
  assert.equal(logic.isLowAboveKeyboard(0), false);
});

test('an access page is told apart from a server that is down', () => {
  const answer = (status, type = 'basic', contentType = 'application/json') => ({ status, type, contentType });
  assert.equal(logic.isAccessPage(answer(0, 'opaqueredirect', '')), true);
  assert.equal(logic.isAccessPage(answer(403, 'basic', 'text/html')), true);
  assert.equal(logic.isAccessPage(answer(401, 'basic', 'text/html')), true);
  assert.equal(logic.isAccessPage(answer(200, 'basic', 'text/html; charset=utf-8')), true);
  assert.equal(logic.isAccessPage(answer(200)), false);
  assert.equal(logic.isAccessPage(answer(502, 'basic', 'text/html')), false);
});

test('only links to other sites leave the app', () => {
  const leaves = href => logic.isOtherSite(href, 'https://chat.example');
  assert.equal(leaves('https://news.example/a'), true);
  assert.equal(leaves('https://chat.example/arty-cli.html'), false);
  assert.equal(leaves('mailto:sam@example.com'), false);
  assert.equal(leaves('not an address'), false);
});

test('a download keeps the name the server gave it', () => {
  assert.equal(logic.nameOfDownload('attachment; filename="starfire-backup.zip"', '/api/backup'), 'starfire-backup.zip');
  assert.equal(logic.nameOfDownload("attachment; filename*=UTF-8''caf%C3%A9.txt", '/x'), 'café.txt');
  assert.equal(logic.nameOfDownload('', '/arty-files/a%20b.png?x=1'), 'a b.png');
  assert.equal(logic.nameOfDownload(null, '/'), 'download');
  assert.equal(logic.nameOfDownload("attachment; filename*=UTF-8''%E0%A4%A", '/arty-files/c.txt'), 'c.txt');
});

test('a refused microphone says what to do on that phone, and other endings stay quiet', () => {
  const onIphone = logic.voiceInputProblem('service-not-allowed', 'apple');
  assert.match(onIphone, /iPhone did not allow voice input/);
  assert.match(onIphone, /microphone on the keyboard/);
  assert.match(logic.voiceInputProblem('not-allowed', 'android'), /needs microphone permission/);
  for (const quiet of ['no-speech', 'aborted', 'network']) assert.equal(logic.voiceInputProblem(quiet, 'apple'), '');
});
