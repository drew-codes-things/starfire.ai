'use strict';

const DELETE_CHANNEL = 'delete';

function channelHeirSelect(channel, extra = []) {
  const select = document.createElement('select');
  select.className = 'channel-heir';
  select.setAttribute('aria-label', `What happens to the channel ${channel.name}`);
  select.append(new Option('choose…', ''), ...channel.heirs.map(heir => new Option(`give to ${heir.name} (${heir.email})`, heir.id)), ...extra);
  return select;
}

function channelOwnerWords(channel) {
  const used = channel.last_used ? new Date(channel.last_used).toLocaleDateString() : 'unknown';
  return `owner ${channel.owner} · members ${channel.members.join(', ') || 'none'} · last used ${used}`;
}

function ownedChannelRow(channel) {
  const row = document.createElement('li');
  row.className = 'endpoint-row';
  const label = document.createElement('span');
  label.className = 'endpoint-label';
  const details = document.createElement('span');
  details.className = 'endpoint-meta';
  details.textContent = channelOwnerWords(channel);
  label.append(`${channel.name} `, details);
  row.append(label);
  return row;
}

function ownerButton(label, name, run) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'btn ghost';
  button.textContent = label;
  button.setAttribute('aria-label', `${label}: ${name}`);
  button.onclick = run;
  return button;
}

async function actOnChannelOwner(question, method, path, body, done) {
  if (!await showDialog(question)) return;
  try {
    await accountRequest(method, `/api/auth/ownerless-channels/${path}`, body);
    setAccountResult(done, 'ok');
  } catch (e) {
    setAccountResult(e.message, 'error');
  }
  refreshOwnerlessChannels();
}

function ownerlessChannelRow(channel) {
  const row = ownedChannelRow(channel);
  const heirs = channelHeirSelect(channel);
  const appoint = ownerButton('make owner', channel.name, () => {
    const heir = channel.heirs.find(offered => offered.id === heirs.value);
    actOnChannelOwner({ title: `Make ${heir.name} the owner of ${channel.name}?`, text: 'A former owner who still has an account becomes an ordinary member.', okLabel: 'make owner' },
      'PUT', `${channel.id}/owner`, { account: heir.id }, `${heir.name} now owns ${channel.name}`);
  });
  appoint.disabled = true;
  heirs.onchange = () => { appoint.disabled = !heirs.value; };
  row.append(heirs, appoint, ownerButton('delete channel', channel.name, () => actOnChannelOwner(
    { title: `Delete the channel ${channel.name}?`, text: 'Every message and file in it is deleted for everyone. This cannot be undone.', okLabel: 'delete channel', danger: true },
    'DELETE', channel.id, undefined, `${channel.name} deleted`)));
  return row;
}

async function refreshOwnerlessChannels() {
  const list = $('ownerlessChannels');
  if (!holdsAny(currentUser, 'backup.manage')) return;
  try {
    const { channels } = await accountRequest('GET', '/api/auth/ownerless-channels');
    list.replaceChildren(...channels.map(ownerlessChannelRow));
    $('ownerlessChannelsNote').textContent = channels.length ? '' : 'Every channel has an active owner.';
  } catch (e) {
    list.replaceChildren();
    $('ownerlessChannelsNote').textContent = e.message;
  }
}

function settleWords(channels, chosen) {
  const ended = channels.filter(channel => chosen[channel.id] === DELETE_CHANNEL).map(channel => channel.name);
  const given = channels.filter(channel => chosen[channel.id] !== DELETE_CHANNEL).map(channel => channel.name);
  return [given.length ? `Given away: ${given.join(', ')}.` : '', ended.length ? `Deleted with every message in them: ${ended.join(', ')}.` : '',
    'The account and everything it owns is deleted. This cannot be undone.'].filter(Boolean).join(' ');
}

function askWhatHappensToChannels(accountRow, user, channels) {
  const list = document.createElement('ul');
  list.className = 'endpoint-list channel-settling';
  list.setAttribute('aria-label', `Channels of ${user.email}`);
  const selects = new Map(channels.map(channel => [channel.id, channelHeirSelect(channel, [new Option('delete with it', DELETE_CHANNEL)])]));
  const remove = ownerButton('delete account', user.email, async () => {
    const chosen = Object.fromEntries([...selects].map(([id, select]) => [id, select.value]));
    if (await showDialog({ title: `delete ${user.email}?`, text: settleWords(channels, chosen), okLabel: 'delete account', danger: true })) {
      deleteAccount(accountRow, user, chosen);
    }
  });
  remove.disabled = true;
  channels.forEach(channel => {
    const row = ownedChannelRow(channel);
    row.append(selects.get(channel.id));
    list.append(row);
  });
  list.onchange = () => { remove.disabled = [...selects.values()].some(select => !select.value); };
  const last = document.createElement('li');
  last.append(remove);
  list.append(last);
  accountRow.querySelector('.channel-settling')?.remove();
  accountRow.append(list);
  selects.get(channels[0].id).focus();
}

async function deleteAccount(accountRow, user, channels = {}) {
  try {
    await accountRequest('DELETE', `/api/auth/users/${user.id}`, { channels });
    setAccountResult(`${user.email} deleted`, 'ok');
  } catch (e) {
    setAccountResult(e.message, 'error');
    if (e.channels && e.channels.length) {
      askWhatHappensToChannels(accountRow, user, e.channels);
      return;
    }
  }
  refreshAccounts();
}
