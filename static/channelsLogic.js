'use strict';

const UNREAD_SHOWN = 99;
const STANDING_WORDS = Object.freeze({ owner: 'owner', moderator: 'moderator', member: 'member' });

function unreadWords(count) {
  return count >= UNREAD_SHOWN ? `${UNREAD_SHOWN}+` : String(count);
}

function waitingCount(channels) {
  return channels.filter(channel => channel.member && !channel.muted)
    .reduce((sum, channel) => sum + channel.unread, 0);
}

function channelLabel(channel) {
  const parts = [channel.name, channel.open ? 'open' : 'private'];
  if (!channel.member) parts.push('not joined');
  if (channel.unread) parts.push(`${unreadWords(channel.unread)} unread`);
  if (channel.muted) parts.push('muted');
  return parts.join(', ');
}

function moderates(channel) {
  return channel.standing === 'owner' || channel.standing === 'moderator';
}

function belongsInView(message, view) {
  if (view.thread) return message.id === view.thread || message.thread === view.thread;
  return !message.thread;
}

function withChanges(shown, changed, view) {
  const next = new Map(shown.map(message => [message.id, message]));
  for (const message of changed) {
    const isOlderThanShown = !next.has(message.id) && view.before && message.id < view.before;
    if (belongsInView(message, view) && !isOlderThanShown) next.set(message.id, message);
  }
  return [...next.values()].sort((one, other) => one.id - other.id);
}

function newMessages(before, after) {
  const known = new Map(before.map(message => [message.id, message]));
  return after.filter(message => {
    const earlier = known.get(message.id);
    if (message.deleted || message.state === 'writing') return false;
    if (message.kind === 'model') return !earlier || earlier.state === 'writing';
    return !earlier && !message.mine;
  });
}

function messageNews(before, after) {
  return newMessages(before, after).map(message => `${message.name}: ${message.text || message.note || 'sent a file'}`);
}

function isAnyGone(announced, shown) {
  const left = new Map(shown.filter(message => !message.deleted).map(message => [message.id, message]));
  return announced.some(message => !left.has(message.id) || left.get(message.id).edited !== message.edited);
}

function messageNote(message) {
  if (message.deleted) return 'This message was deleted.';
  if (message.state === 'writing') return `${message.name} is writing an answer for ${message.asked_by}…`;
  if (message.state === 'failed') return `${message.note}.`.replace(/^./, first => first.toUpperCase());
  return '';
}

function replyWords(count) {
  if (!count) return 'Reply';
  return count === 1 ? '1 reply' : `${count} replies`;
}

function messageActions(message, channel, inThread) {
  const own = message.mine || moderates(channel);
  if (message.deleted) return !inThread && message.replies ? ['thread'] : [];
  if (message.state === 'writing') return own ? ['stop'] : [];
  return [
    ...(!inThread && !message.thread ? ['thread'] : []),
    ...(message.mine && message.kind === 'member' ? ['edit'] : []),
    ...(own ? ['delete'] : []),
  ];
}

function suggestedModelName(model) {
  return model.replace(/[^A-Za-z0-9]+/g, '-').slice(0, 40).replace(/^-+|-+$/g, '');
}

function askHint(channel) {
  return channel.model_name ? `Write @${channel.model_name} to ask the model.` : '';
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = {
    STANDING_WORDS, unreadWords, waitingCount, channelLabel, moderates, withChanges, newMessages, messageNews, isAnyGone, messageNote,
    replyWords, messageActions, askHint, suggestedModelName,
  };
}
