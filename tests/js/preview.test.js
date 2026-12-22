'use strict';

const test = require('node:test');
const assert = require('node:assert');
const vm = require('node:vm');
const {
  previewKind, previewRuns, previewDocument, previewFrameUrl, isPreviewMessage, fencedBlock,
  PREVIEW_MISSING, PREVIEW_OFFLINE_NOTE, PREVIEW_ONLINE_NOTE, PREVIEW_OFFLINE_GUARD, PREVIEW_READY,
} = require('../../static/previewLogic.js');

test('html, svg, react and diagram blocks are recognised and nothing else', () => {
  const kinds = [['html', '<p>', 'html'], ['SVG', '<svg/>', 'svg'], ['xml', '<?xml version="1.0"?>\n<svg></svg>', 'svg'],
    ['', '<!DOCTYPE html><p>', 'html'], ['', '<!-- a -->\n<html>', 'html'], ['jsx', 'x', 'react'], ['tsx', 'x', 'react'],
    ['mermaid', 'graph TD', 'mermaid'], ['dot', 'digraph{}', 'dot'], ['python', '<svg>', null], ['xml', '<note/>', null],
    ['', 'echo hi', null], ['constructor', 'x', null]];
  for (const [lang, code, kind] of kinds) assert.strictEqual(previewKind(lang, code), kind, `${lang} ${code}`);
});

test('only html and svg run, and the others name what is missing', () => {
  assert.deepStrictEqual(['html', 'svg', 'react', 'mermaid', 'dot'].map(previewRuns), [true, true, false, false, false]);
  for (const kind of ['react', 'mermaid', 'dot']) assert.match(PREVIEW_MISSING[kind], /does not ship/);
});

test('an isolated document carries the guard after its doctype and before any of its own code', () => {
  const page = previewDocument('html', '<!doctype html>\n<script>mine()</script>', false);
  assert.ok(page.startsWith('<!doctype html>' + PREVIEW_OFFLINE_GUARD));
  assert.ok(previewDocument('html', '<p>', false).startsWith(PREVIEW_OFFLINE_GUARD));
  assert.ok(previewDocument('svg', '<svg></svg>', false).indexOf(PREVIEW_OFFLINE_GUARD) < previewDocument('svg', '<svg></svg>', false).indexOf('<svg>'));
  assert.strictEqual(previewDocument('html', '<template shadowrootmode="open">', false).includes('<template data-shadowrootmode'), true);
});

test('with network allowed the code is run as written', () => {
  assert.strictEqual(previewDocument('html', '<template shadowrootmode="open">', true), '<template shadowrootmode="open">');
});

test('the guard is a script the browser can parse', () => {
  new vm.Script(PREVIEW_OFFLINE_GUARD.replace(/^<script>|<\/script>$/g, ''));
});

const REMOVED_CALLS = {
  window: ['RTCPeerConnection', 'webkitRTCPeerConnection'],
  Element: ['setHTMLUnsafe', 'appendHTMLUnsafe'],
  ShadowRoot: ['setHTMLUnsafe'],
  Document: ['parseHTMLUnsafe'],
};

function sealedWindow() {
  class Node { remove() {} querySelector() { return null; } }
  class Element extends Node { attachShadow(options) { return Object.assign(new ShadowRoot(), { options }); } }
  class ShadowRoot extends Node {}
  class Document extends Node {}
  class History { pushState() { return 'added an entry'; } replaceState() { return 'replaced the entry'; } }
  const window = { Element, ShadowRoot, Document, History, DocumentFragment: Node, MutationObserver: class { observe() {} } };
  const owners = { window, Element: Element.prototype, ShadowRoot: ShadowRoot.prototype, Document };
  for (const [owner, names] of Object.entries(REMOVED_CALLS)) for (const name of names) owners[owner][name] = () => name;
  for (const name of ['alert', 'confirm', 'prompt', 'print', 'open', 'focus', 'blur']) window[name] = () => 'reached the browser';
  window.window = window;
  window.document = Object.assign(new Document(), { currentScript: new Node() });
  vm.runInNewContext(PREVIEW_OFFLINE_GUARD.replace(/^<script>|<\/script>$/g, ''), window);
  return { window, owners };
}

test('the guard removes every call that opens a peer connection or parses hidden shadow roots', () => {
  const { owners } = sealedWindow();
  for (const [owner, names] of Object.entries(REMOVED_CALLS)) {
    for (const name of names) assert.strictEqual(name in owners[owner], false, `${owner} ${name}`);
  }
});

test('the guard turns a new history entry into a replaced one', () => {
  const { window } = sealedWindow();
  assert.strictEqual(new window.History().pushState(), 'replaced the entry');
});

test('the guard makes shadow roots that cannot be cloned and keeps the other options', () => {
  const { window } = sealedWindow();
  const { options } = new window.Element().attachShadow({ mode: 'open', delegatesFocus: true, clonable: true });
  assert.deepStrictEqual({ ...options }, { mode: 'open', delegatesFocus: true, clonable: false });
});

test('dialogs, windows and focus calls end inside the preview instead of flooding the browser', () => {
  const { window } = sealedWindow();
  for (const name of ['alert', 'confirm', 'prompt', 'print', 'open', 'focus', 'blur']) assert.strictEqual(window[name](), null, name);
});

test('links that open a connection early are taken out of isolated code only', () => {
  const code = '<p>preconnect</p><link rel="preconnect" href="https://example.com"><LINK rel=dns-prefetch href="//example.com">';
  const isolated = previewDocument('html', code, false);
  assert.match(isolated, /<p>preconnect<\/p><link rel="blocked" href/);
  assert.match(isolated, /<LINK rel=blocked href/);
  assert.strictEqual(previewDocument('html', code, true), code);
});

test('neither note claims that web requests are blocked, and both say what stays out of reach', () => {
  for (const note of [PREVIEW_OFFLINE_NOTE, PREVIEW_ONLINE_NOTE]) {
    assert.match(note, /cannot see your chat or your account/);
    assert.doesNotMatch(note, /blocked/);
  }
  assert.match(PREVIEW_OFFLINE_NOTE, /may still contact the internet and devices in your home network/);
});

test('the frame address asks for the network only when it is switched on', () => {
  assert.strictEqual(previewFrameUrl(false), '/preview-frame');
  assert.strictEqual(previewFrameUrl(true), '/preview-frame?network=on');
});

test('a message counts only from the preview frame, sandboxed, with the expected shape', () => {
  const frame = {};
  const good = { source: frame, origin: 'null', data: { type: PREVIEW_READY } };
  assert.strictEqual(isPreviewMessage(good, frame, PREVIEW_READY), true);
  for (const bad of [{ ...good, source: {} }, { ...good, origin: 'https://example.com' }, { ...good, data: PREVIEW_READY },
    { ...good, data: null }, { ...good, data: { type: 'other' } }]) {
    assert.strictEqual(isPreviewMessage(bad, frame, PREVIEW_READY), false);
  }
  assert.strictEqual(isPreviewMessage({ ...good, source: null }, null, PREVIEW_READY), false);
});

test('edited code goes back inside a fence its own backticks cannot close', () => {
  assert.strictEqual(fencedBlock('html', '<p>\n\n'), '```html\n<p>\n```');
  assert.strictEqual(fencedBlock('html', 'a ```` b'), '`````html\na ```` b\n`````');
});
