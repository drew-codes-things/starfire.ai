'use strict';

const PLUGIN_NAME_LISTS = ['request', 'reply', 'failed'];

function pluginNames(plugins, kind) {
  const names = plugins && Array.isArray(plugins[kind]) ? plugins[kind] : [];
  return names.filter(name => typeof name === 'string' && name);
}

function hasCheckStep(message) {
  const steps = message.stepList && Array.isArray(message.stepList.steps) ? message.stepList.steps : [];
  return steps.some(step => step && step.kind === 'check');
}

function pluginNoteText(message) {
  const { plugins } = message;
  if (!plugins) return '';
  const [request, reply, failed] = PLUGIN_NAME_LISTS.map(kind => pluginNames(plugins, kind).join(', '));
  return [
    typeof plugins.blocked === 'string' && plugins.blocked && `Stopped by the plugin ${plugins.blocked}, no model answered.`,
    request && `Changed before it was sent by: ${request}.`,
    reply && `Changed after the model wrote it by: ${reply}.`,
    reply && hasCheckStep(message) && 'The checks in its steps were made before that change.',
    failed && `Had an error and did not change everything: ${failed}.`,
  ].filter(Boolean).join(' ');
}

function withoutPluginFooter(plugins, text) {
  const footer = plugins && typeof plugins.footer === 'string' ? '\n\n' + plugins.footer : '';
  return footer.trim() && text.endsWith(footer) ? text.slice(0, -footer.length) : text;
}

function withoutStoppedTurns(list) {
  const isStopped = message => !!(message && message.plugins && message.plugins.blocked);
  return list.filter((message, index) => !isStopped(message) && !(message.role === 'user' && isStopped(list[index + 1])));
}

function joinedPlugins(before, after) {
  if (!before && !after) return null;
  const joined = {};
  for (const kind of PLUGIN_NAME_LISTS) {
    const names = [...new Set([...pluginNames(before, kind), ...pluginNames(after, kind)])];
    if (names.length) joined[kind] = names;
  }
  if (after && after.footer) joined.footer = after.footer;
  const blocked = [before, after].map(plugins => plugins && plugins.blocked).find(Boolean);
  if (blocked) joined.blocked = blocked;
  return joined;
}

function pluginNoteElement(message) {
  const note = document.createElement('p');
  note.className = 'plugin-note';
  note.textContent = pluginNoteText(message);
  return note;
}

function showPluginNote(row, content, message) {
  const shown = row.querySelector('.plugin-note');
  if (shown) shown.remove();
  if (pluginNoteText(message)) row.insertBefore(pluginNoteElement(message), content.nextSibling);
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = { pluginNoteText, withoutPluginFooter, withoutStoppedTurns, joinedPlugins };
}
