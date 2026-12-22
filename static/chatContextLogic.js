'use strict';

const CONTEXT_PART_LABELS = [['instructions', 'Instructions'], ['tools', 'Tools'], ['messages', 'Messages']];
const CONTEXT_FULL_PERCENT = 100;
const CONTEXT_NEARLY_FULL_SHARE = 0.9;
const contextTokenText = typeof compactTokens === 'function' ? compactTokens : require('./chatStatsLogic.js').compactTokens;

function contextPercent(share) {
  return Math.min(Math.round(share * CONTEXT_FULL_PERCENT), CONTEXT_FULL_PERCENT);
}

function contextState(view) {
  if (view.share === null || view.share === undefined) return 'unknown';
  if (view.share >= 1) return 'over';
  return view.share >= CONTEXT_NEARLY_FULL_SHARE ? 'nearly-full' : 'ok';
}

function contextRows(view) {
  return CONTEXT_PART_LABELS.map(([key, label]) => ({
    key, label, tokens: view.tokens[key], text: `${contextTokenText(view.tokens[key])} tok`,
  }));
}

function contextHeadline(view) {
  const used = `${contextTokenText(view.tokens.total)} tok used`;
  return `${used} of the ${contextTokenText(view.budget)} each prompt is cut to fit (${contextPercent(view.share)}%)`;
}

function contextNotes(view) {
  const notes = ['Counts are estimates (about 4 characters per token).'];
  const budget = contextTokenText(view.budget);
  if (!view.window) {
    notes.push(`This model's window size is not known, so prompts are cut to fit ${budget}.`);
  } else if (view.window !== view.budget) {
    notes.push(`The model's own window is ${contextTokenText(view.window)} (${view.window_source}), but prompts are cut to fit ${budget}.`);
  }
  notes.push(`Summarising is worth doing from about ${contextTokenText(view.summarise_from_tokens)} tok. Nothing is summarised on its own.`);
  if (view.messages_left_out > 0) {
    notes.push(`${view.messages_left_out} older ${view.messages_left_out === 1 ? 'message is' : 'messages are'} too long to fit and are left out of the prompt.`);
  }
  if (view.compactions_kept > 0) {
    notes.push(`The last ${view.compactions_limit} compactions are kept so they can be undone.`);
  }
  return notes;
}

function contextView(view) {
  return {
    state: contextState(view),
    percent: contextPercent(view.share),
    headline: contextHeadline(view),
    rows: contextRows(view),
    notes: contextNotes(view),
    suggestCompact: !!view.summarise_suggested,
    canCompact: view.compactable_messages > 0,
    canUndo: view.compactions_kept > 0,
  };
}

function contextRequestBody(model, options, system, enabledMcp, enabledBuiltin, hasOwnTools, isAuto) {
  const picked = model && !isAuto ? { endpoint_id: model.endpoint_id, model: model.id } : {};
  const chosen = options && Object.keys(options).length ? { options } : {};
  return {
    ...picked,
    system,
    ...chosen,
    enabled_mcp_servers: hasOwnTools ? [] : [...enabledMcp],
    enabled_builtin_tools: hasOwnTools ? [] : [...enabledBuiltin],
  };
}

function messagesAfterCompact(local, summarised, summary) {
  return [summary, ...local.slice(summarised)];
}

function messagesAfterUndo(local, restoredOriginals) {
  return [...restoredOriginals, ...local.slice(1)];
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = { contextRequestBody, messagesAfterCompact, messagesAfterUndo, contextView, contextPercent, contextState, contextRows, contextHeadline, contextNotes };
}
