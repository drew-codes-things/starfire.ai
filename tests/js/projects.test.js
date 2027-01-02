'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const STATIC = path.join(__dirname, '..', '..', 'static');
const logic = require(path.join(STATIC, 'projectsLogic.js'));
const PROJECT = { id: 'aaaaaaaaaaaa', name: 'Alpha', instructions: 'be kind' };

function source(name) {
  return fs.readFileSync(path.join(STATIC, name), 'utf8');
}

function openPage({ answers = {}, scripts = [] } = {}) {
  const calls = [];
  const byId = {};
  const storage = {};
  const state = { cleared: 0, refreshed: 0, toasts: [] };
  let focused = null;

  function node(tag) {
    return {
      tag, children: [], attributes: {}, style: {}, value: '', textContent: '', hidden: false, parent: null,
      get isConnected() { return this === body || !!this.parent && this.parent.isConnected; },
      setAttribute(name, value) { this.attributes[name] = value; },
      append(...children) {
        for (const child of children) if (typeof child === 'object') child.parent = this;
        this.children.push(...children);
      },
      replaceChildren(...children) { this.children = []; this.append(...children); },
      insertBefore(child) { this.append(child); },
      remove() { this.parent.children = this.parent.children.filter(c => c !== this); this.parent = null; },
      focus() { focused = this; },
      appendChild(child) { this.append(child); },
      scrollIntoView() {},
      addEventListener() {},
      querySelector() { return node('span'); },
    };
  }

  const body = node('body');
  const fixed = id => {
    if (!byId[id]) { byId[id] = node('div'); body.append(byId[id]); }
    return byId[id];
  };
  const context = vm.createContext({
    document: { createElement: node, body, querySelector: () => node('main') },
    $: fixed,
    els: { input: fixed('userInput'), form: fixed('chatForm') },
    placeMenu() {},
    localStorage: { getItem: key => storage[key] ?? null, setItem: (key, value) => { storage[key] = value; } },
    sidebarState: { projects: [PROJECT], expandedFolders: new Set(), sessions: [], query: '' },
    apiJson: async (url, options = {}) => {
      calls.push({ url, method: options.method || 'GET', body: options.body });
      const answer = answers[url];
      return typeof answer === 'function' ? answer(options) : answer || {};
    },
    refreshSidebar: async () => { state.refreshed += 1; },
    clearChat: () => { state.cleared += 1; },
    temporaryChatId: () => '',
    FormData,
    encodeURIComponent,
    escapeHtml: String,
    icon: () => '',
    window: {},
  });
  for (const name of ['uiLogic.js', 'projectsLogic.js', 'projects.js', 'attachments.js', ...scripts]) {
    vm.runInContext(source(name), context, { filename: name });
  }
  context.showToast = (text, kind) => { state.toasts.push([text, kind]); };

  const all = root => root.children.filter(c => typeof c === 'object').flatMap(c => [c, ...all(c)]);
  return {
    context, calls, state, body, node,
    focused: () => focused,
    find: match => all(body).find(match),
    labelled: label => all(body).find(el => el.attributes['aria-label'] === label),
    button: text => all(body).find(el => el.tag === 'button' && el.textContent === text),
    overlay: id => all(body).find(el => el.id === id),
  };
}

function key(name) {
  return { key: name, isComposing: false, prevented: false, preventDefault() { this.prevented = true; } };
}

const settle = () => new Promise(resolve => setImmediate(resolve));

test('chats are listed under their project and never twice', () => {
  const sessions = [{ id: 1, project_id: PROJECT.id }, { id: 2, project_id: '' }, { id: 3, project_id: 'gone' }, { id: 4 }];
  const { inProject, rest } = logic.chatsByProject(sessions, [PROJECT]);
  assert.deepEqual(inProject.get(PROJECT.id).map(s => s.id), [1]);
  assert.deepEqual(rest.map(s => s.id), [2, 3, 4]);
});

test('a chat is offered every other project, and a way out when it is in one', () => {
  const other = { id: 'bbbbbbbbbbbb', name: 'Beta' };
  const inside = logic.projectMoveTargets([PROJECT, other], { project_id: PROJECT.id });
  assert.deepEqual(inside.map(t => t.projectId), [other.id, '']);
  const outside = logic.projectMoveTargets([PROJECT, other], { project_id: '' });
  assert.deepEqual(outside.map(t => t.projectId), [PROJECT.id, other.id]);
  const lost = logic.projectMoveTargets([], { project_id: 'cccccccccccc' });
  assert.deepEqual(lost.map(t => t.projectId), ['']);
});

test('a chat whose project cannot be found says so, but not before the projects are loaded', () => {
  assert.equal(logic.projectBannerText(undefined, '', true), '');
  assert.equal(logic.projectBannerText(undefined, PROJECT.id, false), '');
  assert.match(logic.projectBannerText(undefined, PROJECT.id, true), /can't be found.*move/i);
  const page = openPage();
  page.context.sidebarState.projects = [];
  page.context.noteChatProject(PROJECT.id);
  assert.equal(page.context.$('projectBanner').hidden, true);
  page.context.sidebarState.projectsLoaded = true;
  page.context.renderProjects(new Map());
  assert.equal(page.context.$('projectBanner').hidden, false);
  assert.match(page.context.$('projectBanner').textContent, /can't be found/);
});

test('a damaged project list is named in the sidebar', () => {
  const page = openPage();
  page.context.sidebarState.projects = [];
  page.context.renderProjects(new Map());
  assert.match(page.context.$('projectList').innerHTML, /No projects yet/);
  page.context.sidebarState.projectListWasDamaged = true;
  page.context.renderProjects(new Map());
  assert.match(page.context.$('projectList').innerHTML, /could not be read.*kept/);
});

test('loading the sidebar takes over what the server says about the projects', async () => {
  const answers = { '/api/projects': { projects: [], list_was_damaged: true } };
  const context = vm.createContext({
    sidebarState: { query: '' }, apiJson: async url => answers[url] || {}, renderSidebar() {}, encodeURIComponent,
  });
  vm.runInContext(source('sidebar.js').match(/^async function refreshSidebar[\s\S]*?^}/m)[0], context);
  await context.refreshSidebar();
  assert.equal(context.sidebarState.projectsLoaded, true);
  assert.equal(context.sidebarState.projectListWasDamaged, true);
});

test('uploads go to the project the chat is in', () => {
  assert.equal(logic.documentsUrl(''), '/api/documents');
  assert.equal(logic.documentsUrl(PROJECT.id), `/api/projects/${PROJECT.id}/documents`);
});

test('the knowledge popup lists project files with their own addresses', async () => {
  const page = openPage({ answers: {
    [`/api/projects/${PROJECT.id}/documents`]: { documents: [{ id: 'p', filename: 'plan.txt' }] },
    '/api/documents': { documents: [{ id: 'a', filename: 'all.txt' }] },
  } });
  page.context.noteChatProject(PROJECT.id);
  const found = await page.context.knowledgeDocuments();
  assert.deepEqual(JSON.parse(JSON.stringify(found.map(d => [d.id, d.url, d.projectId]))),
    [['p', `/api/projects/${PROJECT.id}/documents`, PROJECT.id], ['a', '/api/documents', '']]);
  assert.equal(page.context.$('projectBanner').hidden, false);
  page.context.noteChatProject('');
  assert.equal(page.context.$('projectBanner').hidden, true);
});

test('the project panel takes focus, closes on Escape and gives focus back', async () => {
  const page = openPage();
  const opener = page.context.$('opener');
  page.context.openProjectPanel({ ...PROJECT }, opener);
  assert.equal(page.focused(), page.labelled('Project name'));
  const overlay = page.overlay('projectModal');
  const panel = overlay.children[0];
  assert.equal(panel.attributes.role, 'dialog');
  assert.equal(panel.attributes['aria-modal'], 'true');
  const escape = key('Escape');
  overlay.onkeydown(escape);
  assert.equal(escape.prevented, true);
  assert.equal(page.overlay('projectModal'), undefined);
  assert.equal(page.focused(), opener);
});

test('Enter in the memory field remembers the text in that project', async () => {
  const page = openPage();
  page.context.openProjectPanel({ ...PROJECT }, page.context.$('opener'));
  const field = page.labelled('Something to remember in this project');
  field.value = 'we ship on Friday';
  field.onkeydown(key('Enter'));
  await settle();
  const sent = page.calls.find(c => c.method === 'POST');
  assert.equal(sent.url, `/api/projects/${PROJECT.id}/memory`);
  assert.equal(sent.body.text, 'we ship on Friday');
});

test('deleting a project starts on Cancel, and Escape changes nothing', async () => {
  const page = openPage();
  const opener = page.context.$('opener');
  page.context.deleteProject(PROJECT, opener);
  assert.equal(page.focused(), page.button('Cancel'));
  page.overlay('projectDeleteModal').onkeydown(key('Escape'));
  await settle();
  assert.deepEqual(page.calls, []);
  assert.equal(page.focused(), opener);
});

for (const [label, choice, cleared] of [['Delete, keep chats', 'keep', 0], ['Delete with chats', 'delete', 1]]) {
  test(`choosing "${label}" sends that choice`, async () => {
    const page = openPage();
    page.context.noteChatProject(PROJECT.id);
    page.context.deleteProject(PROJECT, page.context.$('opener'));
    page.button(label).onclick();
    await settle();
    assert.deepEqual(page.calls.map(c => [c.method, c.url]), [['DELETE', `/api/projects/${PROJECT.id}?chats=${choice}`]]);
    assert.equal(page.state.cleared, cleared);
    assert.equal(page.context.currentProjectId(), choice === 'keep' ? '' : PROJECT.id);
  });
}

test('every way a chat reaches the server says which project it is in', () => {
  const send = source('chatSend.js');
  assert.equal(send.match(/project_id: currentProjectId\(\)/g).length, 4);
  assert.match(send, /project_id: chat\.project_id/);
  assert.match(source('chatControls.js'), /noteChatProject\(session\.project_id\)/);
  assert.match(send, /noteChatProject\(''\)/);
  assert.match(source('attachments.js'), /documentsUrl\(projectId\)/);
  assert.match(source('attachments.js'), /isPdf\(file\) \? currentProjectId\(\) : ''/);
});

const attached = page => JSON.parse(vm.runInContext('JSON.stringify(attachments.map(a => a.name))', page.context));

test('project files waiting in the composer do not follow you to another chat', async () => {
  const documents = `/api/projects/${PROJECT.id}/documents`;
  const page = openPage({ answers: { [documents]: { id: 'd1' } } });
  page.context.noteChatProject(PROJECT.id);
  await page.context.attachKnowledge({ id: 'p', filename: 'plan.txt', url: documents, projectId: PROJECT.id });
  await page.context.attachKnowledge({ id: 'a', filename: 'all.txt', url: '/api/documents', projectId: '' });
  await page.context.addAttachmentFiles([{ name: 'brief.pdf', type: 'application/pdf' }].map(f => new File(['x'], f.name, f)));
  assert.deepEqual(attached(page), ['#plan.txt', '#all.txt', 'brief.pdf']);
  page.context.noteChatProject(PROJECT.id);
  assert.equal(attached(page).length, 3);
  page.context.noteChatProject('');
  assert.deepEqual(attached(page), ['#all.txt']);
});

test('signing in as someone else forgets which project the chat was in', () => {
  const page = openPage();
  page.context.noteChatProject(PROJECT.id);
  page.context.document.body.classList = { toggle() {} };
  page.context.document.querySelectorAll = () => [];
  page.context.localStorage.removeItem = key => page.context.localStorage.setItem(key, null);
  const applyUserScope = source('appState.js').match(/^function applyUserScope[\s\S]*?^}/m)[0];
  const unsavedChatKey = source('appState.js').match(/^const UNSAVED_CHAT_KEY = .*$/m)[0];
  vm.runInContext(`${unsavedChatKey} let currentUser; let currentSessionId; ${applyUserScope}; applyUserScope({ id: 'someone-else' })`, page.context);
  assert.equal(page.context.currentProjectId(), '');
  assert.equal(page.context.localStorage.getItem('sf_chat_project'), null);
});

test('editing the first message of a chat not yet saved keeps it in its project', async () => {
  let sent = null;
  const context = vm.createContext({
    isTemporaryChat: () => false,
    currentProjectId: () => PROJECT.id,
    chatTitleFrom: () => 'title',
    localStorage: { setItem() {} },
    fetch: async (url, options) => { sent = JSON.parse(options.body); return { ok: false }; },
  });
  const forkSession = source('chatMessages.js').match(/^async function forkSession[\s\S]*?^}/m)[0];
  await vm.runInContext(`let messages = []; let currentSessionId = null; ${forkSession}; forkSession(0, 'again')`, context);
  assert.equal(sent.project_id, PROJECT.id);
});
test('saving the panel sends the version it was opened with, then the one it got back', async () => {
  const base = `/api/projects/${PROJECT.id}`;
  const page = openPage({ answers: { [base]: { ok: true, version: 'v2' } } });
  page.context.openProjectPanel({ ...PROJECT, version: 'v1' }, page.context.$('opener'));
  for (const expected of ['v1', 'v2']) {
    page.button('Save').onclick();
    await settle();
    assert.equal(page.calls.filter(c => c.method === 'PUT').at(-1).body.version, expected);
  }
});

test('a refused save keeps the typed text and fetches the newer project', async () => {
  const base = `/api/projects/${PROJECT.id}`;
  const page = openPage({ answers: { [base]: () => { throw new Error('changed somewhere else'); } } });
  page.context.openProjectPanel({ ...PROJECT, version: 'v1' }, page.context.$('opener'));
  page.labelled('Project name').value = 'typed';
  page.button('Save').onclick();
  await settle();
  assert.deepEqual(page.state.toasts.at(-1), ['changed somewhere else', 'error']);
  assert.equal(page.state.refreshed, 1);
  assert.equal(page.labelled('Project name').value, 'typed');
});

const OTHER_PROJECT = 'bbbbbbbbbbbb';

test('a file listed for one project is not attached after moving to another chat', async () => {
  const documents = `/api/projects/${PROJECT.id}/documents`;
  for (const next of ['', OTHER_PROJECT]) {
    const page = openPage();
    page.context.noteChatProject(PROJECT.id);
    page.context.noteChatProject(next);
    await page.context.attachKnowledge({ id: 'p', filename: 'plan.txt', url: documents, projectId: PROJECT.id });
    assert.deepEqual(attached(page), []);
    assert.deepEqual(page.calls, []);
    assert.equal(page.state.toasts.length, 1);
  }
});

test('a slow # list is dropped when another chat is open by the time it arrives', async () => {
  let arrive;
  const slow = new Promise(resolve => { arrive = resolve; });
  const page = openPage({
    scripts: ['composerPopup.js'],
    answers: {
      [`/api/projects/${PROJECT.id}/documents`]: () => slow,
      '/api/documents': { documents: [{ id: 'a', filename: 'all.txt', chunk_count: 1 }] },
    },
  });
  const shown = () => JSON.parse(vm.runInContext('JSON.stringify(popupItems.map(i => i.key))', page.context));
  const { input } = page.context.els;
  page.context.currentSessionId = 'chat-one';
  page.context.noteChatProject(PROJECT.id);
  input.value = '#';
  input.selectionStart = input.value.length;
  const listing = page.context.updateComposerPopup();
  page.context.currentSessionId = 'chat-two';
  page.context.noteChatProject('');
  arrive({ documents: [{ id: 'p', filename: 'plan.txt', chunk_count: 1 }] });
  await listing;
  assert.deepEqual(shown(), []);
  await page.context.updateComposerPopup();
  assert.deepEqual(shown(), ['#all.txt']);
  page.context.currentSessionId = 'chat-one';
  page.context.noteChatProject(PROJECT.id);
  await page.context.updateComposerPopup();
  assert.deepEqual(shown(), ['#plan.txt', '#all.txt']);
});

function functionFrom(name, declaration) {
  return source(name).match(new RegExp(`^${declaration}[\\s\\S]*?^}`, 'm'))[0];
}

test('the sidebar shows every chat exactly once', () => {
  const page = openPage();
  const shown = [];
  Object.assign(page.context, {
    chatItem: session => { shown.push(session.id); return page.node('li'); },
    makeDropTarget() {}, dateGroupLabel: () => 'today', updateDocumentTitle() {},
  });
  vm.runInContext(functionFrom('sidebar.js', 'function renderSidebar'), page.context);
  const folder = { id: 'folder', name: 'Work' };
  Object.assign(page.context.sidebarState, {
    folders: [folder],
    expandedFolders: new Set([folder.id, PROJECT.id]),
    sessions: [
      { id: 'in project', project_id: PROJECT.id }, { id: 'in both', project_id: PROJECT.id, folder_id: folder.id },
      { id: 'pinned in project', project_id: PROJECT.id, pinned: true }, { id: 'in folder', folder_id: folder.id },
      { id: 'loose' },
    ],
  });
  page.context.renderSidebar();
  assert.deepEqual(shown.sort(), ['in both', 'in folder', 'in project', 'loose', 'pinned in project']);
});

test('a chat in a project is not offered folders', () => {
  const page = openPage();
  let offered;
  page.context.showContextMenu = (_, items) => { offered = items.map(i => i.heading).filter(Boolean); };
  page.context.sidebarState.folders = [{ id: 'folder', name: 'Work' }];
  vm.runInContext(functionFrom('sidebarMenus.js', 'function openChatMenu'), page.context);
  page.context.openChatMenu({ id: 'c', project_id: PROJECT.id }, null);
  assert.deepEqual([...offered], ['move to project']);
  page.context.openChatMenu({ id: 'c', project_id: '' }, null);
  assert.deepEqual([...offered], ['move to folder', 'move to project']);
});

test('a move waits for a yes and only the open chat takes over the project', async () => {
  const session = { id: 'c1', project_id: '' };
  for (const [agreed, open, moves, project] of [[null, true, 0, ''], [true, false, 1, ''], [true, true, 1, PROJECT.id]]) {
    const page = openPage();
    Object.assign(page.context, { showDialog: async () => agreed, isChatOpen: () => open, saveExpandedFolders() {} });
    await page.context.moveChatToProject(session, PROJECT.id);
    assert.equal(page.calls.filter(c => c.method === 'PUT').length, moves);
    assert.equal(page.context.currentProjectId(), project);
  }
});

test('nothing is created or remembered without any text', async () => {
  const page = openPage();
  page.context.showDialog = async () => null;
  await page.context.createProject();
  page.context.openProjectPanel({ ...PROJECT }, page.context.$('opener'));
  page.labelled('Something to remember in this project').value = '   ';
  page.button('Remember').onclick();
  await settle();
  assert.deepEqual(page.calls.filter(c => c.method === 'POST'), []);
});

test('deleting a project leaves a chat open in another place alone', async () => {
  const page = openPage();
  page.context.noteChatProject(OTHER_PROJECT);
  page.context.deleteProject(PROJECT, page.context.$('opener'));
  page.button('Delete with chats').onclick();
  await settle();
  assert.equal(page.state.cleared, 0);
  assert.equal(page.context.currentProjectId(), OTHER_PROJECT);
});

test('a chat started in a project is not a temporary one', () => {
  const page = openPage();
  page.context.saveExpandedFolders = () => {};
  page.context.$('tempChatToggle').checked = true;
  page.context.startChatInProject(PROJECT.id);
  assert.equal(page.context.$('tempChatToggle').checked, false);
  assert.equal(page.context.$('tempBanner').hidden, true);
  assert.equal(page.context.currentProjectId(), PROJECT.id);
});
