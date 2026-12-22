'use strict';

let chatProjectId = '';
try { chatProjectId = localStorage.getItem('sf_chat_project') || ''; } catch (_) {}

function currentProjectId() { return chatProjectId; }

function noteChatProject(projectId) {
  chatProjectId = projectId || '';
  try { localStorage.setItem('sf_chat_project', chatProjectId); } catch (_) {}
  showProjectBanner();
  dropAttachmentsOfOtherProjects(chatProjectId);
}

function showProjectBanner() {
  const project = sidebarState.projects.find(p => p.id === chatProjectId);
  const text = projectBannerText(project, chatProjectId, sidebarState.projectsLoaded);
  $('projectBanner').textContent = text;
  $('projectBanner').hidden = !text;
}

function renderProjects(inProject) {
  const list = $('projectList');
  list.innerHTML = '';
  if (!sidebarState.projects.length) list.innerHTML = `<li class="folder-empty">${emptyProjectListText(sidebarState.projectListWasDamaged)}</li>`;
  for (const project of sidebarState.projects) {
    const chats = inProject.get(project.id).filter(s => !s.pinned);
    const open = sidebarState.expandedFolders.has(project.id) || (sidebarState.query && chats.length);
    const li = document.createElement('li');
    const row = document.createElement('div');
    row.className = 'folder-row';
    row.innerHTML =
      `<button type="button" class="folder-toggle" aria-expanded="${open ? 'true' : 'false'}">${icon(open ? 'chevron-down' : 'chevron-right')}<span class="chat-item-title">${escapeHtml(project.name)}</span><span class="chat-item-tags">${chats.length}</span></button>` +
      `<button type="button" class="icon-btn small folder-menu-btn" aria-label="Options for project ${escapeHtml(project.name)}" aria-haspopup="menu" title="Project options">${icon('more', 'solid')}</button>`;
    row.querySelector('.folder-toggle').onclick = () => {
      if (sidebarState.expandedFolders.has(project.id)) sidebarState.expandedFolders.delete(project.id);
      else sidebarState.expandedFolders.add(project.id);
      saveExpandedFolders();
      renderSidebar();
      $('projectList').querySelectorAll('.folder-toggle')[sidebarState.projects.indexOf(project)]?.focus();
    };
    row.querySelector('.folder-menu-btn').onclick = e => {
      e.stopPropagation();
      openProjectMenu(project, e.currentTarget);
    };
    li.appendChild(row);
    if (open) {
      const children = document.createElement('ul');
      children.className = 'folder-children';
      if (!chats.length) children.innerHTML = '<li class="folder-empty">Empty</li>';
      chats.forEach(s => children.appendChild(chatItem(s)));
      li.appendChild(children);
    }
    list.appendChild(li);
  }
  showProjectBanner();
}

function openProjectMenu(project, anchor) {
  showContextMenu(anchor, [
    { label: 'new chat here', run: () => startChatInProject(project.id) },
    { label: 'instructions, files and memory…', run: () => openProjectPanel(project, anchor) },
    { label: 'delete project', danger: true, run: () => deleteProject(project, anchor) },
  ]);
}

function startChatInProject(projectId) {
  if ($('tempChatToggle').checked) {
    $('tempChatToggle').checked = false;
    $('tempBanner').hidden = true;
  }
  clearChat();
  noteChatProject(projectId);
  sidebarState.expandedFolders.add(projectId);
  saveExpandedFolders();
  els.input.focus();
}

async function createProject() {
  const name = await showDialog({ title: 'new project', input: '', okLabel: 'create' });
  if (!name) return;
  try {
    const project = await apiJson('/api/projects', { method: 'POST', body: { name } });
    sidebarState.expandedFolders.add(project.id);
    saveExpandedFolders();
    await refreshSidebar();
    openProjectPanel(project, $('newProjectBtn'));
  } catch (e) {
    showToast(e.message, 'error');
  }
}

function projectMenuEntries(session) {
  const targets = projectMoveTargets(sidebarState.projects, session)
    .map(t => ({ label: t.label, run: () => moveChatToProject(session, t.projectId) }));
  return targets.length ? [{ heading: 'move to project' }, ...targets] : [];
}

async function moveChatToProject(session, projectId) {
  const url = `/api/chat/sessions/${session.id}/project`;
  try {
    const { note } = await apiJson(`${url}?to=${encodeURIComponent(projectId)}`);
    if (!await showDialog({ title: 'move chat', text: note, okLabel: 'move' })) return;
    await apiJson(url, { method: 'PUT', body: { project_id: projectId } });
    if (isChatOpen(session.id)) noteChatProject(projectId);
    if (projectId) {
      sidebarState.expandedFolders.add(projectId);
      saveExpandedFolders();
    }
  } catch (e) {
    showToast(e.message, 'error');
  }
  refreshSidebar();
}

function element(tag, properties = {}, children = []) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(properties)) {
    if (name.startsWith('aria-') || name === 'role' || name === 'tabindex') node.setAttribute(name, value);
    else node[name] = value;
  }
  node.append(...children);
  return node;
}

function actionButton(label, className, onclick, properties = {}) {
  return element('button', { type: 'button', className, textContent: label, onclick, ...properties });
}

function openLayer(id, title, body, opener) {
  const titleId = id + 'Title';
  const overlay = element('div', { id, className: 'modal-overlay', tabindex: '-1' });
  const close = () => {
    overlay.remove();
    const target = opener && opener.isConnected ? opener : els.input;
    target.focus();
  };
  overlay.onkeydown = closeOnEscape(close);
  overlay.append(element('div', { className: 'modal', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': titleId }, [
    element('div', { className: 'modal-header' }, [
      element('span', { id: titleId, textContent: title }),
      actionButton('×', 'btn ghost modal-close', close, { 'aria-label': 'Close' }),
    ]),
    element('div', { className: 'modal-body' }, body),
  ]));
  document.body.insertBefore(overlay, $('dialogModal'));
  return close;
}

function deleteProject(project, opener) {
  let close = () => {};
  const remove = async chats => {
    close();
    try {
      await apiJson(projectDeleteUrl(project.id, chats), { method: 'DELETE' });
      if (currentProjectId() === project.id) {
        if (chats === 'delete') clearChat();
        else noteChatProject('');
      }
    } catch (e) {
      showToast(e.message, 'error');
    }
    refreshSidebar();
  };
  const cancel = actionButton('Cancel', 'btn ghost', () => close());
  close = openLayer('projectDeleteModal', 'delete project', [
    element('p', {
      className: 'dialog-text',
      textContent: `Delete "${project.name}"? Its files and memory are removed for good. `
        + 'Choose what happens to its chats. Kept chats move to the main list with their messages.',
    }),
    element('div', { className: 'dialog-actions' }, [
      cancel,
      actionButton('Delete, keep chats', 'btn send', () => remove('keep')),
      actionButton('Delete with chats', 'btn danger-fill', () => remove('delete')),
    ]),
  ], opener);
  cancel.focus();
}

function openProjectPanel(project, opener) {
  const base = `/api/projects/${encodeURIComponent(project.id)}`;
  const name = element('input', { type: 'text', value: project.name, 'aria-label': 'Project name' });
  const instructions = element('textarea', { rows: 6, value: project.instructions, 'aria-label': 'Instructions for every chat in this project' });
  const file = element('input', { type: 'file', accept: '.txt,.md,.pdf', 'aria-label': 'File to add to this project' });
  const fact = element('input', { type: 'text', placeholder: 'Something to remember in this project', 'aria-label': 'Something to remember in this project' });
  const files = element('ul', { className: 'endpoint-list' });
  const memories = element('ul', { className: 'endpoint-list' });
  instructions.style.width = '100%';

  const attempt = async action => {
    try { await action(); }
    catch (e) { showToast(e.message, 'error'); }
  };
  const row = (label, removeLabel, onRemove) => element('li', { className: 'endpoint-row' }, [
    element('span', { className: 'endpoint-label', textContent: label }),
    actionButton('×', 'endpoint-remove', onRemove, { 'aria-label': removeLabel }),
  ]);
  const showList = (list, rows, empty) => list.replaceChildren(
    ...(rows.length ? rows : [element('li', { className: 'settings-hint', textContent: empty })]));
  const loadFiles = () => attempt(async () => {
    const { documents } = await apiJson(base + '/documents');
    showList(files, documents.map(d => row(d.filename, 'Remove ' + d.filename, () => attempt(async () => {
      await apiJson(`${base}/documents/${d.id}`, { method: 'DELETE' });
      file.focus();
      await loadFiles();
    }))), 'no files yet');
  });
  const loadMemories = () => attempt(async () => {
    const { memories: entries } = await apiJson(base + '/memory');
    showList(memories, entries.map(m => row(m.text, 'Forget: ' + m.text, () => attempt(async () => {
      await apiJson(`${base}/memory/${m.id}`, { method: 'DELETE' });
      fact.focus();
      await loadMemories();
    }))), 'nothing remembered yet');
  });
  const save = () => attempt(async () => {
    const body = { name: name.value, instructions: instructions.value, version: project.version };
    try {
      project.version = (await apiJson(base, { method: 'PUT', body })).version;
    } catch (e) {
      refreshSidebar();
      throw e;
    }
    project.name = body.name;
    project.instructions = body.instructions;
    showToast('Project saved');
    await refreshSidebar();
  });
  const remember = () => attempt(async () => {
    if (!fact.value.trim()) return;
    await apiJson(base + '/memory', { method: 'POST', body: { text: fact.value } });
    fact.value = '';
    await loadMemories();
  });
  name.onkeydown = submitOnEnter(save);
  fact.onkeydown = submitOnEnter(remember);
  file.onchange = () => attempt(async () => {
    const form = new FormData();
    form.append('file', file.files[0]);
    await apiJson(base + '/documents', { method: 'POST', body: form });
    file.value = '';
    await loadFiles();
  });

  openLayer('projectModal', 'project', [
    element('div', { className: 'settings-row' }, [name]),
    element('div', { className: 'settings-row' }, [instructions]),
    element('div', { className: 'settings-row' }, [actionButton('Save', 'btn send', save)]),
    element('h4', { className: 'sidebar-heading', textContent: 'Files' }),
    files,
    element('div', { className: 'settings-row' }, [file]),
    element('h4', { className: 'sidebar-heading', textContent: 'Memory' }),
    memories,
    element('div', { className: 'settings-row' }, [fact, actionButton('Remember', 'btn ghost', remember)]),
  ], opener);
  name.focus();
  loadFiles();
  loadMemories();
}

async function knowledgeDocuments() {
  const listed = async projectId => {
    const url = documentsUrl(projectId);
    const { documents = [] } = await apiJson(url);
    return documents.map(d => ({ ...d, url, projectId }));
  };
  const own = currentProjectId() ? await listed(currentProjectId()) : [];
  return [...own, ...await listed('')];
}

$('newProjectBtn').onclick = createProject;
