'use strict';

const ARTY_SECONDS_PER_MINUTE = 60;
const ARTY_MINUTES_PER_HOUR = 60;
const ARTY_HOURS_PER_DAY = 24;
const ARTY_MIN_FORGET_MINUTES = 1;
const ARTY_MAX_FORGET_MINUTES = 1440;
const ARTY_RATING_UP = 1;
const ARTY_RATING_DOWN = -1;
const ARTY_HOLD_STATES_THAT_CAN_STOP = ['waiting', 'counting'];
const ARTY_LEARNED_FROM = { chat: 'picked out of a chat', tool: 'saved by Arty with its memory tools', app: 'added from an app' };
const ARTY_LATER_STATUS = {
  waiting: 'waiting for the GPU', answering: 'being answered now', done: 'answered', failed: "couldn't be answered",
  cancelled: 'cancelled', expired: 'dropped after waiting too long',
};
const ARTY_HOLD_KIND = { send: 'Sending', delete: 'Deleting' };
const ARTY_BUSY_WORDS = {
  training: "Arty's GPU is busy training its own model",
  pc_model: "Arty's GPU is busy with another model",
  long_job: 'Arty is busy with a background task',
  gpu_lock: "Arty's GPU is busy",
  other: 'Arty is busy',
};
const ARTY_HELD_MAX_FAILURES = 4;
const ARTY_HELD_RETRY_NOTE = "Couldn't check just now, trying again.";
const ARTY_ACTION_WORDS = { add: 'add that', edit: 'change that', delete: 'remove that', 'forget-recent': 'forget those minutes' };
const ARTY_LATER_CAN_CANCEL = 'waiting';

function artyBusyWords(reason) {
  return ARTY_BUSY_WORDS[reason] || ARTY_BUSY_WORDS.other;
}

function artyWaitNote(wait, isAdmin) {
  if (!wait || wait.delayed !== true) return '';
  const estimate = typeof wait.estimate === 'string' && wait.estimate ? ` A reply would take ${wait.estimate}.` : '';
  const later = isAdmin === true
    ? ' Arty may offer to answer later: say yes and the answer shows up under Settings > Arty later.' : '';
  return `${artyBusyWords(wait.reason)}, so replies are slow.${estimate}${later}`;
}

function artyHeldCanStop(item) {
  return !!item && ARTY_HOLD_STATES_THAT_CAN_STOP.includes(item.state);
}

function artyHeldToStop(items) {
  return (Array.isArray(items) ? items : []).filter(artyHeldCanStop);
}

function artyHeldLine(item) {
  const verb = ARTY_HOLD_KIND[item.kind] || ARTY_HOLD_KIND.send;
  const left = Number.isFinite(item.seconds_left) && item.seconds_left > 0 ? `in ${Math.ceil(item.seconds_left)} s` : 'as soon as the reply ends';
  return `${verb} ${left}: ${item.summary || item.tool}`;
}

function artyHeldAfterPoll(state, polled) {
  if (!polled.failed) return { items: polled.items, failures: 0, retry: polled.items.length > 0, note: '' };
  const failures = state.failures + 1;
  const keep = failures <= ARTY_HELD_MAX_FAILURES && state.items.length > 0;
  return { items: keep ? state.items : [], failures, retry: keep, note: keep ? ARTY_HELD_RETRY_NOTE : '' };
}

function artyActionFailure(action, status) {
  return `Arty couldn't ${ARTY_ACTION_WORDS[action] || 'do that'} (error ${status})`;
}

function artyLearnedWhen(learned, nowSeconds) {
  if (!Number.isFinite(learned)) return '';
  const minutes = Math.max(0, Math.floor((nowSeconds - learned) / ARTY_SECONDS_PER_MINUTE));
  if (minutes < 1) return 'just now';
  if (minutes < ARTY_MINUTES_PER_HOUR) return `${minutes} min ago`;
  const hours = Math.floor(minutes / ARTY_MINUTES_PER_HOUR);
  if (hours < ARTY_HOURS_PER_DAY) return `${hours} h ago`;
  return `${Math.floor(hours / ARTY_HOURS_PER_DAY)} d ago`;
}

function artyLearnedLine(item, nowSeconds) {
  const when = artyLearnedWhen(item.learned, nowSeconds);
  const how = ARTY_LEARNED_FROM[item.source] || '';
  return [when, how].filter(Boolean).join(', ');
}

function artyLaterStatus(status) {
  return ARTY_LATER_STATUS[status] || status;
}

function artyLaterCanCancel(item) {
  return !!item && item.status === ARTY_LATER_CAN_CANCEL;
}

function artyForgetMinutes(text) {
  const trimmed = String(text === undefined || text === null ? '' : text).trim();
  if (!/^\d{1,5}$/.test(trimmed)) return null;
  const minutes = Number(trimmed);
  return minutes >= ARTY_MIN_FORGET_MINUTES && minutes <= ARTY_MAX_FORGET_MINUTES ? minutes : null;
}

function artyForgetSummary(answer, minutes) {
  const removed = answer && Number.isInteger(answer.removed) ? answer.removed : 0;
  if (!removed) return `Arty had learned nothing in the last ${minutes} minutes.`;
  const names = answer.entities_removed && answer.entities_removed.length
    ? ` ${answer.entities_removed.length === 1 ? 'The name' : 'The names'} ${answer.entities_removed.join(', ')} went too.` : '';
  return `Forgot ${removed} ${removed === 1 ? 'fact' : 'facts'} from the last ${minutes} minutes.${names}`;
}

function artyRatingValue(value) {
  return value === ARTY_RATING_UP ? 'up' : value === ARTY_RATING_DOWN ? 'down' : '';
}

function artyCanRateOnArty({ isAdmin, ownTools, temporary, hasText, changedByPlugins }) {
  return isAdmin === true && ownTools === true && temporary !== true && hasText === true && !changedByPlugins;
}

function artyMatchingIndex(list, message) {
  if (!Array.isArray(list) || !message) return -1;
  return list.findIndex(item => !!item && item.role === message.role && item.created === message.created
    && item.content === message.content);
}

function artyWithRatingId(list, message) {
  const at = artyMatchingIndex(list, message);
  if (at < 0) return null;
  const { artyRatingId, ...rest } = list[at];
  const updated = message.artyRatingId ? { ...rest, artyRatingId: message.artyRatingId } : rest;
  return list.map((item, position) => (position === at ? updated : item));
}

function artyRatingRequest(list, message, value, withoutNote = text => text) {
  const index = list.indexOf(message);
  const reply = list[index];
  const rating = artyRatingValue(value);
  if (index < 0 || !reply || reply.role !== 'assistant' || !rating) return null;
  const asked = list.slice(0, index).reverse().find(message => message.role === 'user');
  return { reply: withoutNote(reply.content), rating, ...(asked && asked.content ? { message: asked.content } : {}) };
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = {
    artyWaitNote, artyBusyWords, artyHeldAfterPoll, artyActionFailure, artyHeldCanStop, artyHeldToStop, artyHeldLine, artyLearnedWhen, artyLearnedLine, artyLaterStatus,
    artyLaterCanCancel, artyForgetMinutes, artyForgetSummary, artyRatingValue, artyCanRateOnArty, artyRatingRequest, artyMatchingIndex, artyWithRatingId,
  };
}
