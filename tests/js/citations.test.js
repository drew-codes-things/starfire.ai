'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const STATIC = path.join(__dirname, '..', '..', 'static');
const read = name => fs.readFileSync(path.join(STATIC, name), 'utf8');

class Node {
  constructor(tag, text = '') {
    this.nodeType = tag ? 1 : 3;
    this.tagName = tag ? tag.toUpperCase() : undefined;
    this.childNodes = [];
    this.parent = null;
    this.data = text;
    this.attributes = {};
    this.hidden = false;
  }

  get textContent() {
    return this.nodeType === 3 ? this.data : this.childNodes.map(child => child.textContent).join('');
  }

  set textContent(value) {
    if (this.nodeType === 3) this.data = String(value);
    else this.replaceChildren(new Node('', String(value)));
  }

  set innerHTML(_) {
    throw new Error('the citation code must not parse HTML');
  }

  append(...children) {
    for (const child of children) {
      child.parent = this;
      this.childNodes.push(child);
    }
  }

  appendChild(child) { this.append(child); }

  replaceChildren(...children) {
    this.childNodes = [];
    this.append(...children);
  }

  replaceWith(...nodes) {
    const siblings = this.parent.childNodes;
    for (const node of nodes) node.parent = this.parent;
    siblings.splice(siblings.indexOf(this), 1, ...nodes);
  }

  after(node) {
    node.parent = this.parent;
    this.parent.childNodes.splice(this.parent.childNodes.indexOf(this) + 1, 0, node);
  }

  setAttribute(name, value) { this.attributes[name] = value; }

  focus() { global.document.activeElement = this; }

  scrollIntoView() {}

  querySelector(tag) { return this.all(tag)[0] || null; }

  all(tag) {
    const found = [];
    for (const child of this.childNodes) {
      if (child.tagName === tag.toUpperCase()) found.push(child);
      if (child.nodeType === 1) found.push(...child.all(tag));
    }
    return found;
  }
}

function el(tag, ...children) {
  const node = new Node(tag);
  node.append(...children.map(child => typeof child === 'string' ? new Node('', child) : child));
  return node;
}

function freshPage(answers = {}) {
  const calls = [];
  global.document = {
    body: el('body'),
    activeElement: null,
    createElement: tag => new Node(tag),
    createTextNode: text => new Node('', text),
  };
  global.documentsUrl = require(path.join(STATIC, 'projectsLogic.js')).documentsUrl;
  global.fetch = async (url, init) => {
    calls.push({ url, init });
    const answer = typeof answers === 'function' ? answers(url) : answers;
    return { ok: (answer.status || 200) < 400, status: answer.status || 200, json: async () => answer.body };
  };
  delete require.cache[require.resolve(path.join(STATIC, 'citations.js'))];
  const citations = require(path.join(STATIC, 'citations.js'));
  const overlay = global.document.body.childNodes[0];
  return { citations, calls, overlay };
}

const DOCUMENT = { n: 1, kind: 'document', title: 'report.pdf', text: 'The exact paragraph.', document_id: 'abc123', start: 10, end: 30, page: 2 };
const held = extra => ({ body: { filename: 'report.pdf', pdf: true, text: DOCUMENT.text, page: 2, before: 'Earlier. ', after: ' Later.', ...extra } });

const settle = () => new Promise(resolve => setImmediate(resolve));

async function opened(source, answers) {
  const page = freshPage(answers);
  const container = el('div', el('p', `See [${source.n}].`));
  page.citations.linkCitations(container, [source]);
  const [button] = container.all('button');
  button.onclick();
  await settle();
  await settle();
  return { ...page, button };
}

const statusOf = overlay => overlay.all('p')[0].textContent;

test('known numbers become real buttons and everything else is left alone', () => {
  const { citations } = freshPage();
  const container = el('div', el('p', 'One [1], two [1, 2], none [7].'), el('pre', el('code', 'a[1]')), el('a', '[1]'));
  citations.linkCitations(container, [DOCUMENT, { ...DOCUMENT, n: 2, title: 'b.txt', page: undefined }]);
  const buttons = container.all('button');
  assert.deepEqual(buttons.map(b => b.textContent), ['[1]', '[1]', '[2]']);
  assert.equal(buttons[0].type, 'button');
  assert.equal(buttons[0].attributes['aria-label'], 'Source 1: report.pdf, page 2');
  assert.equal(buttons[2].attributes['aria-label'], 'Source 2: b.txt');
  assert.equal(container.all('p')[0].textContent, 'One [1], two [1][2], none [7].');
  assert.equal(container.all('code')[0].textContent, 'a[1]');
});

test('an old reply without sources is shown as it always was', () => {
  const { citations } = freshPage();
  for (const sources of [undefined, [], 'nonsense', [{ n: 1 }], [null]]) {
    const container = el('div', el('p', 'See [1].'));
    citations.linkCitations(container, sources);
    assert.equal(container.all('button').length, 0);
    assert.equal(container.textContent, 'See [1].');
  }
});

test('only cited sources are kept with a reply', () => {
  const { citations } = freshPage();
  const sources = [1, 2, 3].map(n => ({ ...DOCUMENT, n }));
  assert.deepEqual(citations.citedSources('A [2] and [3,1].', sources).map(s => s.n), [1, 2, 3]);
  assert.deepEqual(citations.citedSources('Only [2].', sources).map(s => s.n), [2]);
});

test('a PDF source is highlighted and opened at its page', async () => {
  const { overlay, calls } = await opened(DOCUMENT, held());
  assert.equal(calls[0].url, '/api/documents/abc123/passage?start=10&end=30');
  assert.equal(overlay.hidden, false);
  assert.equal(overlay.all('mark')[0].textContent, DOCUMENT.text);
  assert.match(statusOf(overlay), /highlighted below, from page 2/);
  assert.equal(overlay.all('iframe')[0].src, '/api/documents/abc123/file#page=2');
  assert.equal(overlay.all('a')[0].href, '/api/documents/abc123/file#page=2');
});

test('a source from a project is read and opened inside that project', async () => {
  const { overlay, calls } = await opened({ ...DOCUMENT, project_id: 'f00d00000001' }, held());
  const address = '/api/projects/f00d00000001/documents/abc123';
  assert.equal(calls[0].url, `${address}/passage?start=10&end=30`);
  assert.equal(overlay.all('iframe')[0].src, `${address}/file#page=2`);
  assert.equal(overlay.all('a')[0].href, `${address}/file#page=2`);
});

test('a deleted or changed document says so and keeps the passage that was used', async () => {
  const gone = await opened(DOCUMENT, { status: 404, body: {} });
  assert.match(statusOf(gone.overlay), /deleted, or it does not belong to this account/);
  assert.equal(gone.overlay.all('mark')[0].textContent, DOCUMENT.text);
  assert.equal(gone.overlay.all('iframe').length, 0);

  const changed = await opened(DOCUMENT, held({ text: 'Different words.' }));
  assert.match(statusOf(changed.overlay), /has changed/);
  assert.equal(changed.overlay.all('mark')[0].textContent, DOCUMENT.text);
  assert.equal(changed.overlay.all('iframe').length, 0);

  const failed = await opened(DOCUMENT, { status: 500, body: {} });
  assert.match(statusOf(failed.overlay), /could not be checked \(server error 500\)/);
});

test('the panel names the passage as the one cited', async () => {
  const shown = await opened(DOCUMENT, held());
  assert.equal(statusOf(shown.overlay), 'The passage cited is highlighted below, from page 2.');
  const gone = await opened(DOCUMENT, { status: 404, body: {} });
  assert.match(statusOf(gone.overlay), /Below is the passage cited, as it was then\.$/);
});

test('a web source reports what the page check found', async () => {
  const source = { n: 1, kind: 'web', title: 'Ports', text: 'Ships dock.', url: 'https://example.com/p' };
  for (const [status, words] of [['same', /still contains/], ['changed', /has changed/], ['gone', /removed/], ['unreachable', /could not be checked/]]) {
    const { overlay, calls } = await opened(source, { body: { status } });
    assert.deepEqual(JSON.parse(calls[0].init.body), { url: source.url, text: source.text });
    assert.match(statusOf(overlay), words);
    assert.equal(overlay.all('a')[0].rel, 'noopener noreferrer');
  }
});

test('a search summary is named as one and a script address is never linked', async () => {
  const snippet = { n: 1, kind: 'snippet', title: 'Ports', text: 'Summary.', url: 'javascript:alert(1)' };
  const { overlay, calls } = await opened(snippet, {});
  assert.match(statusOf(overlay), /search result summary/);
  assert.equal(overlay.all('a').length, 0);
  assert.equal(calls.length, 0);
});

test('hostile document text is only ever text', async () => {
  const text = '<img src=x onerror="alert(1)"></mark><script>alert(2)</script>';
  const source = { ...DOCUMENT, text, title: '<b>x</b>.pdf', document_id: '../../auth?x=1#' };
  const { overlay, calls } = await opened(source, held({ text, before: '<script>', after: '</div>' }));
  assert.equal(overlay.all('mark')[0].textContent, text);
  assert.equal(overlay.all('script').length + overlay.all('img').length + overlay.all('b').length, 0);
  assert.ok(calls[0].url.startsWith('/api/documents/..%2F..%2Fauth%3Fx%3D1%23/passage'));
});

test('the panel is a labelled dialog that takes focus and closes with Escape', async () => {
  const { overlay, button } = await opened(DOCUMENT, held());
  const [modal] = overlay.childNodes;
  assert.equal(modal.attributes.role, 'dialog');
  assert.equal(modal.attributes['aria-modal'], 'true');
  assert.equal(modal.tabIndex, -1);
  assert.equal(document.activeElement.textContent, 'close');
  assert.equal(button.type, 'button');

  let prevented = false;
  overlay.onkeydown({ key: 'a', preventDefault: () => { prevented = true; } });
  assert.equal(overlay.hidden, false);
  overlay.onkeydown({ key: 'Escape', preventDefault: () => { prevented = true; } });
  assert.equal(overlay.hidden, true);
  assert.equal(prevented, true);
});

test('a late answer for a closed panel is dropped', async () => {
  const page = freshPage(held());
  const container = el('div', el('p', '[1]'));
  page.citations.linkCitations(container, [DOCUMENT]);
  container.all('button')[0].onclick();
  page.overlay.onkeydown({ key: 'Escape', preventDefault() {} });
  await settle();
  await settle();
  assert.equal(page.overlay.all('mark').length, 0);
});

test('a late answer about a web page does not land in the panel opened after it', async () => {
  const waiting = [];
  const { citations, overlay } = freshPage();
  global.fetch = () => new Promise(resolve => waiting.push(status => resolve({ ok: true, status: 200, json: async () => ({ status }) })));
  const web = { n: 1, kind: 'web', title: 'First', text: 'First passage.', url: 'https://example.com/1' };
  const container = el('div', el('p', '[1] [2]'));
  citations.linkCitations(container, [web, { ...web, n: 2, title: 'Second', text: 'Second passage.' }]);
  for (const button of container.all('button')) button.onclick();

  waiting[1]('same');
  await settle();
  waiting[0]('gone');
  await settle();

  assert.deepEqual(overlay.all('mark').map(mark => mark.textContent), ['Second passage.']);
  assert.match(statusOf(overlay), /still contains/);
});

test('the chat page loads citations and links them wherever a reply is drawn', () => {
  const html = read('index.html');
  assert.ok(html.indexOf('<script src="citations.js"></script>') < html.indexOf('<script src="chatMessages.js"></script>'));
  assert.ok(html.indexOf('<script src="projectsLogic.js"></script>') < html.indexOf('<script src="citations.js"></script>'));
  assert.ok(html.includes('<link rel="stylesheet" href="citations.css" />'));
  assert.match(read('chatMessages.js'), /renderAiContent\(content, text, msg\.code_checks, msg\.sources\)/);
  assert.match(read('codeBlocks.js'), /renderAiContent\(container, msg\.content, checks, msg\.sources\)/);
  const send = read('chatSend.js');
  assert.equal(send.match(/linkCitations\(aiLine, sources\)/g).length, 2);
  assert.match(send, /sources\.push\(\.\.\.obj\.sources\)/);
});
