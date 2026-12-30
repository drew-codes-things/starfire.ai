'use strict';

const CHANNEL_RETRY_MS = 5000;
const CHANNEL_NEWS_PAUSE_MS = 200;
const NEAR_THE_END_PX = 80;

const channelsView = {
  list: [], channel: null, thread: 0, before: 0, change: 0, messages: [], rows: new Map(), mode: 'list', visit: 0,
  news: null, retry: null, pause: null, syncing: null, syncAgain: false, files: [], sendKey: null, editing: null, drafts: new Map(),
  announced: [],
};

function channelUrl(path = '', id = channelsView.channel.id) {
  return `/api/channels/${encodeURIComponent(id)}${path}`;
}

function sayInChannels(text, announced = []) {
  channelsView.announced = announced;
  $('channelsAnnouncer').textContent = text;
}

function showChannelProblem(text) {
  $('channelProblem').textContent = text;
}

function channelsAreOpen() {
  return !$('channelsModal').hidden;
}

function showChannelMode(mode) {
  channelsView.mode = mode;
  $('channelsModal').dataset.view = mode;
  $('channelTalk').hidden = mode !== 'talk';
  $('channelFound').hidden = mode !== 'found';
  $('channelDetails').hidden = mode !== 'details';
  $('channelDetailsBtn').setAttribute('aria-expanded', String(mode === 'details'));
  $('channelBackBtn').hidden = mode === 'list';
}

function renderChannelHead() {
  const { channel, thread, mode } = channelsView;
  const isFound = mode === 'found';
  $('channelsModal').toggleAttribute('data-thread', thread > 0);
  $('channelTitle').textContent = isFound ? 'Search' : !channel ? 'Pick a channel' : thread && mode === 'talk' ? `Thread in ${channel.name}` : channel.name;
  $('channelTopic').textContent = channel && !isFound ? channel.topic : '';
  $('channelMuteBtn').hidden = $('channelDetailsBtn').hidden = !channel || isFound;
  if (!channel) return;
  $('channelMuteBtn').textContent = channel.muted ? 'Unmute' : 'Mute';
  $('channelMuteBtn').setAttribute('aria-pressed', String(channel.muted));
  if (!channelsView.editing) $('channelTextHint').textContent = askHint(channel);
}

function renderChannelsBadge() {
  const waiting = waitingCount(channelsView.list);
  $('channelsBadge').hidden = !waiting;
  $('channelsBadge').textContent = unreadWords(waiting);
  $('channelsBtn').setAttribute('aria-label', waiting ? `Channels, ${unreadWords(waiting)} unread` : 'Channels');
}

function channelRow(channel) {
  const row = threadElement('li');
  const button = threadButton('', 'channel-link', () => (channel.member ? openChannel(channel.id) : joinChannel(channel)));
  button.dataset.channel = channel.id;
  button.setAttribute('aria-label', channel.member ? channelLabel(channel) : `Join ${channelLabel(channel)}`);
  if (channelsView.channel && channelsView.channel.id === channel.id) button.setAttribute('aria-current', 'true');
  button.append(threadElement('span', 'channel-link-name', channel.name));
  if (!channel.member) button.append(threadElement('span', 'channels-hint', 'Join'));
  if (channel.muted) button.append(threadElement('span', 'channels-hint', 'Muted'));
  if (channel.unread) {
    button.append(threadElement('span', channel.muted ? 'channels-badge quiet' : 'channels-badge', unreadWords(channel.unread)));
  }
  row.append(button);
  return row;
}

function renderChannelsList() {
  const focused = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.channel : '';
  $('channelsList').replaceChildren(...channelsView.list.map(channelRow));
  $('channelsEmpty').hidden = channelsView.list.length > 0;
  if (focused) [...$('channelsList').querySelectorAll('button')].find(button => button.dataset.channel === focused)?.focus();
  renderChannelsBadge();
}

async function loadChannels() {
  const { channels, may_create: mayCreate } = await apiJson('/api/channels');
  channelsView.list = channels;
  $('channelsNewBtn').hidden = !mayCreate;
  renderChannelsList();
}

function channelFile(message, file) {
  const address = channelUrl(`/messages/${message.id}/files/${encodeURIComponent(file.id)}`);
  const link = threadElement('a', 'channel-file', file.kind === 'image' ? '' : file.name);
  link.href = address;
  link.target = '_blank';
  link.rel = 'noopener';
  if (file.kind !== 'image') return link;
  const image = threadElement('img');
  image.src = address;
  image.alt = file.name;
  image.loading = 'lazy';
  image.onerror = () => link.replaceChildren(`${file.name} (expired)`);
  link.append(image);
  return link;
}

function channelDocument(held) {
  const box = threadElement('details', 'channel-document');
  const text = threadElement('pre', '', held.text);
  text.tabIndex = 0;
  box.append(threadElement('summary', '', held.name), text);
  return box;
}

function channelWords(message) {
  if (message.kind !== 'model') return threadElement('p', 'channel-words', message.text);
  const words = threadElement('div', 'channel-words from-model');
  words.innerHTML = markdownRender(message.text);
  return words;
}

const CHANNEL_ACTIONS = {
  thread: { label: message => replyWords(message.replies), run: message => openChannelThread(message.id) },
  edit: { label: () => 'Edit', run: message => startEditing(message) },
  delete: { label: () => 'Delete', run: message => deleteChannelMessage(message) },
  stop: { label: () => 'Stop', run: message => actInChannel(() => apiJson(channelUrl(`/messages/${message.id}/stop`), { method: 'POST' })) },
};

function channelMessage(message) {
  const row = threadElement('li', `channel-message${message.kind === 'model' ? ' from-model' : ''}`);
  row.dataset.message = message.id;
  const head = threadElement('div', 'channel-message-head');
  head.append(threadElement('strong', '', message.name), threadElement('span', 'channels-hint', messageStamp(message.created)));
  if (message.kind === 'model') head.append(threadElement('span', 'channels-hint', `model, asked by ${message.asked_by}`));
  if (message.edited) head.append(threadElement('span', 'channels-hint', '(edited)'));
  row.append(head);
  if (message.text) row.append(channelWords(message));
  message.documents.forEach(held => row.append(channelDocument(held)));
  if (message.files.length) {
    const files = threadElement('div', 'channel-message-files');
    files.append(...message.files.map(file => channelFile(message, file)));
    row.append(files);
  }
  const note = messageNote(message);
  if (note) row.append(threadElement('p', 'channels-hint', note));
  const actions = threadElement('div', 'channel-message-actions');
  messageActions(message, channelsView.channel, channelsView.thread > 0).forEach(name => {
    const { label, run } = CHANNEL_ACTIONS[name];
    const button = threadButton(label(message), 'btn ghost', () => run(message), name);
    button.setAttribute('aria-label', `${label(message)}: message from ${message.name}, ${messageStamp(message.created)}`);
    actions.append(button);
  });
  if (actions.children.length) row.append(actions);
  return row;
}

function focusedMessageControl() {
  const button = document.activeElement;
  const row = button && button.closest ? button.closest('#channelMessages [data-message]') : null;
  return row ? { id: Number(row.dataset.message), action: button.dataset.action } : null;
}

function restoreMessageFocus(held) {
  if (!held || $('channelMessages').contains(document.activeElement)) return;
  const row = channelsView.rows.get(held.id);
  const same = row && held.action ? row.element.querySelector(`[data-action="${held.action}"]`) : null;
  (same || $('channelText')).focus({ preventScroll: true });
}

function renderChannelMessages() {
  const list = $('channelMessages');
  const held = focusedMessageControl();
  const rows = new Map();
  channelsView.messages.forEach((message, index) => {
    const signature = JSON.stringify([message, channelsView.channel.standing, channelsView.thread]);
    let row = channelsView.rows.get(message.id);
    if (!row || row.signature !== signature) {
      const element = channelMessage(message);
      if (row) row.element.replaceWith(element);
      row = { element, signature };
    }
    if (list.children[index] !== row.element) list.insertBefore(row.element, list.children[index] || null);
    rows.set(message.id, row);
  });
  channelsView.rows.forEach((row, id) => { if (!rows.has(id)) row.element.remove(); });
  channelsView.rows = rows;
  if (isAnyGone(channelsView.announced, channelsView.messages)) sayInChannels('');
  $('channelEarlierBtn').hidden = !channelsView.before;
  restoreMessageFocus(held);
}

function isAtTheEnd() {
  const box = $('channelScroll');
  return box.scrollHeight - box.scrollTop - box.clientHeight < NEAR_THE_END_PX;
}

function goToTheEnd() {
  $('channelScroll').scrollTop = $('channelScroll').scrollHeight;
}

function clearShownMessages() {
  $('channelMessages').replaceChildren();
  channelsView.rows = new Map();
  channelsView.messages = [];
  channelsView.before = 0;
  sayInChannels('');
}

async function markChannelRead() {
  const { channel } = channelsView;
  const listed = channelsView.list.find(held => held.id === channel.id);
  if (!channelsAreOpen() || document.hidden || channelsView.mode !== 'talk' || !listed || !listed.unread) return;
  const marked = await apiJson(channelUrl('/marks'), { method: 'PUT', body: { read: listed.last_id } });
  Object.assign(listed, marked);
  renderChannelsList();
}

function draftPlace() {
  return `${channelsView.channel.id}:${channelsView.thread}`;
}

function keepChannelDraft() {
  if (!channelsView.channel || channelsView.editing) return;
  const text = $('channelText').value;
  if (text || channelsView.files.length) channelsView.drafts.set(draftPlace(), { text, files: channelsView.files });
  else channelsView.drafts.delete(draftPlace());
}

function showChannelDraft() {
  const draft = channelsView.drafts.get(draftPlace()) || { text: '', files: [] };
  channelsView.sendKey = null;
  $('channelText').value = draft.text;
  channelsView.files = draft.files;
  renderChannelFiles();
}

async function loadChannelPlace(id, thread) {
  const [channel, { change, before, messages, root }] = await Promise.all([
    apiJson(channelUrl('', id)),
    apiJson(channelUrl(thread ? `/messages/${thread}/thread` : '/messages', id)),
  ]);
  return { channel, thread, change, before, messages: thread ? [root, ...messages] : messages };
}

async function showChannelPlace(id, thread) {
  keepChannelDraft();
  stopEditing();
  const visit = ++channelsView.visit;
  const place = await loadChannelPlace(id, thread);
  if (visit !== channelsView.visit) return false;
  clearShownMessages();
  Object.assign(channelsView, place);
  showChannelMode('talk');
  renderChannelHead();
  renderChannelMessages();
  renderChannelsList();
  showChannelDraft();
  showChannelProblem('');
  goToTheEnd();
  await markChannelRead();
  return true;
}

async function actInChannel(action) {
  try {
    showChannelProblem('');
    return await action();
  } catch (failure) {
    showChannelProblem(failure.message);
    return null;
  }
}

async function openChannel(id) {
  if (await actInChannel(() => showChannelPlace(id, 0))) $('channelText').focus();
}

async function openChannelThread(id) {
  if (await actInChannel(() => showChannelPlace(channelsView.channel.id, id))) $('channelText').focus();
}

async function joinChannel(channel) {
  await actInChannel(async () => {
    await apiJson(channelUrl('/join', channel.id), { method: 'POST' });
    await loadChannels();
    await openChannel(channel.id);
  });
}

function leaveShownChannel(words) {
  channelsView.visit += 1;
  Object.assign(channelsView, { channel: null, thread: 0, files: [], editing: null, sendKey: null });
  clearShownMessages();
  $('channelText').value = '';
  $('channelPeople').replaceChildren();
  $('channelCandidates').replaceChildren();
  $('channelForm').reset();
  showChannelMode('list');
  renderChannelHead();
  showChannelProblem(words);
  if (channelsAreOpen()) $('channelsCloseBtn').focus();
}

function forgetChannel(id) {
  [...channelsView.drafts.keys()].filter(place => place.startsWith(`${id}:`)).forEach(place => channelsView.drafts.delete(place));
  $('channelFoundList').replaceChildren();
  channelsView.list = channelsView.list.filter(held => held.id !== id);
  renderChannelsList();
  if (channelsView.channel && channelsView.channel.id === id) leaveShownChannel('You are no longer in this channel.');
}

function takeChannelChanges(answer) {
  const stay = isAtTheEnd();
  const before = channelsView.messages;
  channelsView.change = answer.change;
  channelsView.messages = withChanges(before, answer.messages, channelsView);
  if (answer.channel) {
    channelsView.channel = answer.channel;
    if (channelsView.mode === 'details') renderChannelPeople();
  }
  renderChannelHead();
  renderChannelMessages();
  if (stay) goToTheEnd();
  const news = messageNews(before, channelsView.messages);
  if (news.length && channelsAreOpen() && channelsView.mode === 'talk') {
    sayInChannels(news.join('. '), newMessages(before, channelsView.messages));
  }
}

async function refreshShownChannel() {
  const { visit, channel, thread } = channelsView;
  const place = await loadChannelPlace(channel.id, thread);
  if (visit !== channelsView.visit) return;
  Object.assign(channelsView, place);
  renderChannelHead();
  renderChannelMessages();
  if (channelsView.mode === 'details') renderChannelPeople();
}

async function catchUpInChannel() {
  const { channel, visit, change } = channelsView;
  if (!channel) return;
  const answer = await apiJson(channelUrl(`/changes?since=${change}`));
  if (visit !== channelsView.visit) return;
  if (!answer.reset) takeChannelChanges(answer);
  else if (channelsView.mode === 'talk') await showChannelPlace(channel.id, channelsView.thread);
  else await refreshShownChannel();
}

async function refreshChannels() {
  await loadChannels();
  const { channel } = channelsView;
  if (channel && !channelsView.list.some(held => held.id === channel.id && held.member)) {
    forgetChannel(channel.id);
    return;
  }
  await catchUpInChannel();
  if (channel) await markChannelRead();
}

function syncChannels() {
  if (channelsView.syncing) {
    channelsView.syncAgain = true;
    return;
  }
  channelsView.syncing = refreshChannels()
    .catch(failure => showChannelProblem(`Could not load the channels: ${failure.message}`))
    .finally(() => {
      channelsView.syncing = null;
      if (channelsView.syncAgain) syncChannels();
      channelsView.syncAgain = false;
    });
}

function syncChannelsSoon() {
  clearTimeout(channelsView.pause);
  channelsView.pause = setTimeout(syncChannels, CHANNEL_NEWS_PAUSE_MS);
}

function hearChannelNews(event) {
  const news = JSON.parse(event.data);
  if (news.gone) forgetChannel(news.gone);
  if (news.ready) showChannelProblem('');
  if (news.reset) channelsView.change = -1;
  syncChannelsSoon();
}

function stopFollowingChannels() {
  clearTimeout(channelsView.retry);
  if (channelsView.news) channelsView.news.close();
  channelsView.news = null;
}

function followChannels() {
  stopFollowingChannels();
  if (document.hidden) return;
  const news = new EventSource('/api/channels/events');
  channelsView.news = news;
  news.onmessage = hearChannelNews;
  news.onerror = () => {
    if (channelsAreOpen()) showChannelProblem('The connection was lost. Trying again…');
    if (news.readyState !== EventSource.CLOSED) return;
    stopFollowingChannels();
    channelsView.retry = setTimeout(tryChannelsAgain, CHANNEL_RETRY_MS);
  };
}

async function tryChannelsAgain() {
  const response = await fetch('/api/channels').catch(() => null);
  if (response && response.status === 403) {
    channelsView.list = [];
    leaveShownChannel('Your role does not allow channels.');
    renderChannelsList();
    return;
  }
  followChannels();
}

function watchChannels() {
  if (!holdsAny(currentUser, 'channels.use')) return;
  document.addEventListener('visibilitychange', followChannels);
  followChannels();
}

async function showEarlierMessages() {
  const { visit, thread, before } = channelsView;
  const box = $('channelScroll');
  const fromTheEnd = box.scrollHeight - box.scrollTop;
  await actInChannel(async () => {
    const path = thread ? `/messages/${thread}/thread` : '/messages';
    const part = await apiJson(channelUrl(`${path}?before=${before}`));
    if (visit !== channelsView.visit) return;
    const known = new Set(channelsView.messages.map(message => message.id));
    channelsView.messages = [...channelsView.messages, ...part.messages.filter(message => !known.has(message.id))]
      .sort((one, other) => one.id - other.id);
    channelsView.before = part.before;
    renderChannelMessages();
    box.scrollTop = box.scrollHeight - fromTheEnd;
    sayInChannels(part.messages.length ? `${part.messages.length} earlier messages shown` : 'No messages in that part');
    if ($('channelEarlierBtn').hidden) $('channelText').focus({ preventScroll: true });
  });
}

function renderChannelFiles() {
  $('channelFiles').replaceChildren(...channelsView.files.map(entry => {
    const chip = threadElement('span', `chip${entry.status === 'loading' ? ' pending' : entry.status === 'error' ? ' error' : ''}`);
    chip.append(threadElement('span', 'chip-label', entry.note ? `${entry.name} (${entry.note})` : entry.name));
    const remove = threadButton('×', '', () => {
      channelsView.files = channelsView.files.filter(other => other !== entry);
      channelsView.sendKey = null;
      renderChannelFiles();
    });
    remove.setAttribute('aria-label', `Remove ${entry.name}`);
    chip.append(remove);
    return chip;
  }));
}

async function readChannelFile(file, address) {
  if (MEDIA_TYPE.test(file.type)) {
    const form = new FormData();
    form.append('file', file);
    const { id } = await apiJson(address, { method: 'POST', body: form });
    return { id, note: '' };
  }
  const raw = isPdf(file) ? '\u0000' : await file.text();
  if (raw.includes('\u0000')) throw new Error('only images, audio, video and text files');
  const { text, truncated } = limitText(raw);
  return { text, note: truncated ? 'truncated' : '' };
}

async function addChannelFiles(files) {
  const address = channelUrl('/files');
  channelsView.sendKey = null;
  for (const file of files) {
    const entry = { name: file.name, status: 'loading', note: 'reading…' };
    channelsView.files.push(entry);
    renderChannelFiles();
    try {
      Object.assign(entry, await readChannelFile(file, address), { status: 'ready' });
    } catch (failure) {
      Object.assign(entry, { status: 'error', note: failure.message });
      showChannelProblem(`${file.name}: ${failure.message}`);
    }
    renderChannelFiles();
  }
}

function startEditing(message) {
  keepChannelDraft();
  channelsView.editing = message.id;
  channelsView.files = [];
  renderChannelFiles();
  $('channelText').value = message.text;
  $('channelEditing').hidden = $('channelEditCancelBtn').hidden = false;
  $('channelAttach').hidden = true;
  $('channelSendBtn').textContent = 'Save';
  $('channelText').focus();
}

function stopEditing() {
  if (!channelsView.editing) return;
  channelsView.editing = null;
  $('channelEditing').hidden = $('channelEditCancelBtn').hidden = true;
  $('channelAttach').hidden = false;
  $('channelSendBtn').textContent = 'Send';
  showChannelDraft();
}

async function saveEditedMessage() {
  const url = channelUrl(`/messages/${channelsView.editing}`);
  const message = await apiJson(url, { method: 'PATCH', body: { text: $('channelText').value } });
  stopEditing();
  takeOwnMessage(message);
}

function takeOwnMessage(message) {
  channelsView.messages = withChanges(channelsView.messages, [message], channelsView);
  renderChannelMessages();
}

async function sendChannelMessage() {
  const files = channelsView.files.filter(entry => entry.status === 'ready');
  const text = $('channelText').value;
  if (channelsView.files.some(entry => entry.status === 'loading')) throw new Error('Wait until the files are read.');
  if (!text.trim() && !files.length) throw new Error('Write a message first.');
  channelsView.sendKey = channelsView.sendKey || newTurnId(crypto);
  const { visit } = channelsView;
  const answer = await apiJson(channelUrl('/messages'), {
    method: 'POST',
    body: {
      text, thread: channelsView.thread, key: channelsView.sendKey, files: files.filter(entry => entry.id).map(entry => entry.id),
      documents: files.filter(entry => !entry.id).map(entry => ({ name: entry.name.slice(0, 200), text: entry.text })),
    },
  });
  if (visit !== channelsView.visit) return;
  Object.assign(channelsView, { sendKey: null, files: [] });
  if ($('channelText').value === text) $('channelText').value = '';
  keepChannelDraft();
  renderChannelFiles();
  takeOwnMessage(answer.message);
  goToTheEnd();
  if (answer.model_refused) showChannelProblem(`Your message was sent, but the model was not asked: ${answer.model_refused}`);
}

async function submitChannelEditor(event) {
  event.preventDefault();
  if ($('channelSendBtn').disabled) return;
  $('channelSendBtn').disabled = true;
  await actInChannel(channelsView.editing ? saveEditedMessage : sendChannelMessage);
  $('channelSendBtn').disabled = false;
}

async function deleteChannelMessage(message) {
  const yes = await showDialog({ title: 'Delete this message?', text: 'It is gone for everyone in the channel.', okLabel: 'Delete', danger: true });
  if (!yes) return;
  await actInChannel(async () => takeOwnMessage(await apiJson(channelUrl(`/messages/${message.id}`), { method: 'DELETE' })));
}

function foundRow(found) {
  const row = threadElement('li', 'channel-message');
  const open = threadButton('', 'channel-found-open', async () => {
    await openChannel(found.channel);
    if (found.thread) await openChannelThread(found.thread);
  });
  open.append(threadElement('strong', '', `${found.name} in ${found.channel_name}`),
    threadElement('span', 'channels-hint', messageStamp(found.created)), threadElement('span', 'channel-words', found.text || found.files.map(file => file.name).join(', ')));
  row.append(open);
  return row;
}

async function searchInChannels(event) {
  event.preventDefault();
  const words = $('channelsSearch').value.trim();
  if (!words) return;
  await actInChannel(async () => {
    const { found, more } = await apiJson(`/api/channels/search?q=${encodeURIComponent(words)}`);
    keepChannelDraft();
    $('channelFoundList').replaceChildren(...found.map(foundRow));
    $('channelFoundNote').textContent = `${found.length || 'No'} ${found.length === 1 ? 'message' : 'messages'} found.` +
      (more ? ' Only the newest are shown; add a word to find older ones.' : '');
    showChannelMode('found');
    renderChannelHead();
    $('channelTitle').focus();
  });
}

async function toggleChannelMute() {
  await actInChannel(async () => {
    const { muted } = await apiJson(channelUrl('/marks'), { method: 'PUT', body: { muted: !channelsView.channel.muted } });
    channelsView.channel.muted = muted;
    renderChannelHead();
    await loadChannels();
  });
}

async function createChannel() {
  const name = await showDialog({ title: 'New channel', input: '', okLabel: 'Create', placeholder: 'Name' });
  if (!name) return;
  await actInChannel(async () => {
    const channel = await apiJson('/api/channels', { method: 'POST', body: { name } });
    await loadChannels();
    await openChannel(channel.id);
    openChannelDetails();
  });
}

function goBackInChannels() {
  const { mode, channel, thread } = channelsView;
  if (channel && (thread || mode !== 'talk')) {
    openChannel(channel.id);
    return;
  }
  leaveShownChannel('');
  renderChannelsList();
}

function openChannels() {
  $('channelsModal').hidden = false;
  $('channelsCloseBtn').focus();
  syncChannels();
}

function closeChannels() {
  $('channelsModal').hidden = true;
}

function sendOnEnter(event) {
  if (event.key !== 'Enter' || event.shiftKey || event.isComposing || matchMedia('(pointer: coarse)').matches) return;
  event.preventDefault();
  $('channelEditor').requestSubmit();
}

$('channelsBtn').onclick = openChannels;
$('channelsCloseBtn').onclick = closeChannels;
$('channelsModal').addEventListener('click', event => { if (event.target === $('channelsModal')) closeChannels(); });
$('channelsNewBtn').onclick = createChannel;
$('channelsSearchForm').addEventListener('submit', searchInChannels);
$('channelBackBtn').onclick = goBackInChannels;
$('channelMuteBtn').onclick = toggleChannelMute;
$('channelEarlierBtn').onclick = showEarlierMessages;
$('channelEditor').addEventListener('submit', submitChannelEditor);
$('channelText').addEventListener('keydown', sendOnEnter);
$('channelText').addEventListener('input', () => { channelsView.sendKey = null; });
$('channelEditCancelBtn').onclick = stopEditing;
$('channelFileInput').addEventListener('change', event => {
  addChannelFiles([...event.target.files]);
  event.target.value = '';
});
showChannelMode('list');
