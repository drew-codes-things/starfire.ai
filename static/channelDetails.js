'use strict';

function changeChannel(path, method, body) {
  return actInChannel(async () => {
    channelsView.channel = await apiJson(channelUrl(path), { method, body });
    renderChannelHead();
    renderChannelPeople();
    await loadChannels();
    return channelsView.channel;
  });
}

function memberChoices(member) {
  const { channel } = channelsView;
  const path = encodeURIComponent(member.id);
  const isOwner = channel.standing === 'owner';
  const choices = [];
  if (isOwner && member.standing === 'member') choices.push(['Make moderator', () => changeChannel(`/moderators/${path}`, 'PUT')]);
  if (isOwner && member.standing === 'moderator') choices.push(['Remove as moderator', () => changeChannel(`/moderators/${path}`, 'DELETE')]);
  if (isOwner && member.standing !== 'owner') choices.push(['Make owner', () => handChannelOver(member)]);
  if (member.standing === 'member' ? moderates(channel) : isOwner && member.standing === 'moderator') {
    choices.push(['Remove', () => removeFromChannel(member)]);
  }
  return choices;
}

async function handChannelOver(member) {
  const yes = await showDialog({ title: `Make ${member.name} the owner?`, text: 'You become a moderator.', okLabel: 'Make owner' });
  if (yes) await changeChannel('', 'PATCH', { owner: member.id });
}

async function removeFromChannel(member) {
  const yes = await showDialog({ title: `Remove ${member.name}?`, text: 'They lose access to the channel at once.', okLabel: 'Remove', danger: true });
  if (yes) await changeChannel(`/members/${encodeURIComponent(member.id)}`, 'DELETE');
}

function personRow(name, note, choices) {
  const row = threadElement('li');
  row.append(threadElement('span', 'channel-person', name), threadElement('span', 'channels-hint', note));
  choices.forEach(([label, run]) => {
    const button = threadButton(label, 'btn ghost', run, label);
    button.setAttribute('aria-label', `${label}: ${name}`);
    row.append(button);
  });
  return row;
}

async function loadSignInNames() {
  if (!holdsAny(currentUser, 'accounts.manage')) return;
  const { users } = await apiJson('/api/auth/users');
  channelsView.signIns = new Map(users.map(user => [user.id, user.email]));
}

function withSignInName(person) {
  const signIn = channelsView.signIns?.get(person.id);
  return signIn ? `${person.name} (${signIn})` : person.name;
}

function renderChannelPeople() {
  const { channel } = channelsView;
  const hadFocus = $('channelPeople').contains(document.activeElement) || $('channelCandidates').contains(document.activeElement);
  const roles = channel.roles.map(role => personRow(`Everyone with the role ${role.name}`, '',
    moderates(channel) ? [['Remove', () => removeFromChannel(role)]] : []));
  $('channelPeople').replaceChildren(...roles, ...channel.members.map(member =>
    personRow(withSignInName(member), STANDING_WORDS[member.standing], memberChoices(member))));
  $('channelAdding').hidden = !moderates(channel);
  $('channelForm').hidden = !moderates(channel);
  $('channelOwnerFields').hidden = $('channelDeleteBtn').hidden = channel.standing !== 'owner';
  $('channelLeaveBtn').hidden = channel.standing === 'owner';
  if (hadFocus) $('channelAddSearch').focus();
}

function modelValue(endpointId, model) {
  return JSON.stringify([endpointId, model]);
}

function fillChannelForm() {
  const { channel } = channelsView;
  $('channelNameInput').value = channel.name;
  $('channelTopicInput').value = channel.topic;
  $('channelOpenInput').checked = channel.open;
  $('channelModelName').value = channel.model_name;
  $('channelInstructions').value = channel.instructions;
  const chosen = modelValue(channel.endpoint_id, channel.model);
  const choices = [new Option('No model', modelValue('', '')),
    ...models.filter(model => model.endpoint_id && model.id !== 'auto').map(model => new Option(model.id, modelValue(model.endpoint_id, model.id)))];
  if (channel.model && !choices.some(choice => choice.value === chosen)) choices.push(new Option(`${channel.model} (not available)`, chosen));
  $('channelModelSelect').replaceChildren(...choices);
  $('channelModelSelect').value = chosen;
}

async function listCandidates() {
  const { visit } = channelsView;
  await actInChannel(async () => {
    const wanted = $('channelAddSearch').value.trim();
    const { accounts, roles, more } = await apiJson(channelUrl(`/candidates?q=${encodeURIComponent(wanted)}`));
    await actInChannel(loadSignInNames);
    if (visit !== channelsView.visit || wanted !== $('channelAddSearch').value.trim()) return;
    const add = async body => {
      if (await changeChannel('/members', 'POST', body)) await listCandidates();
    };
    const roleRows = roles.filter(role => role.name.toLowerCase().includes(wanted.toLowerCase()))
      .map(role => personRow(`Everyone with the role ${role.name}`, '', [['Add', () => add({ roles: [role.id] })]]));
    $('channelCandidates').replaceChildren(...accounts.map(account => personRow(withSignInName(account), '', [['Add', () => add({ accounts: [account.id] })]])), ...roleRows);
    if (more) $('channelCandidates').append(threadElement('li', 'channels-hint', 'There are more; type a name.'));
  });
}

function openChannelDetails() {
  keepChannelDraft();
  stopEditing();
  showChannelMode('details');
  renderChannelHead();
  renderChannelPeople();
  fillChannelForm();
  actInChannel(loadSignInNames).then(() => { if (channelsView.mode === 'details') renderChannelPeople(); });
  if (moderates(channelsView.channel)) listCandidates();
  $('channelTitle').focus();
}

async function saveChannelForm(event) {
  event.preventDefault();
  const body = { name: $('channelNameInput').value, topic: $('channelTopicInput').value };
  if (channelsView.channel.standing === 'owner') {
    const [endpointId, model] = JSON.parse($('channelModelSelect').value);
    Object.assign(body, {
      open: $('channelOpenInput').checked, endpoint_id: endpointId, model,
      model_name: model ? $('channelModelName').value.trim().replace(/^@/, '') : '', instructions: $('channelInstructions').value,
    });
  }
  if (await changeChannel('', 'PATCH', body)) {
    fillChannelForm();
    sayInChannels('Saved');
    showToast('Channel saved');
  }
}

async function leaveOrDelete(question, path, method) {
  if (!await showDialog({ ...question, danger: true })) return;
  const { id } = channelsView.channel;
  await actInChannel(async () => {
    await apiJson(channelUrl(path, id), { method });
    forgetChannel(id);
    await loadChannels();
  });
}

$('channelDetailsBtn').onclick = () => (channelsView.mode === 'details' ? openChannel(channelsView.channel.id) : openChannelDetails());
$('channelForm').addEventListener('submit', saveChannelForm);
$('channelModelSelect').addEventListener('change', () => {
  const [, model] = JSON.parse($('channelModelSelect').value);
  if (!$('channelModelName').value) $('channelModelName').value = suggestedModelName(model);
});
$('channelAddSearch').addEventListener('input', listCandidates);
$('channelExportBtn').onclick = () => downloadAddress(channelUrl('/export'));
$('channelLeaveBtn').onclick = () => leaveOrDelete({ title: 'Leave this channel?', text: 'You lose access to it at once.', okLabel: 'Leave' }, '/leave', 'POST');
$('channelDeleteBtn').onclick = () => leaveOrDelete({ title: 'Delete this channel?', text: 'Every message and file in it is deleted for everyone.', okLabel: 'Delete' }, '', 'DELETE');
