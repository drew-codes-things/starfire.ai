const PRIVATE_USE_START = 0x10ff00;
const MENTION_SIGN = /@/g;
const JSON_SIGNS = /[{\\]/g;
const STAND_INS = /[\u{10ff40}\u{10ff5c}\u{10ff7b}]/gu;
const WRITTEN_RESULT = /^Result of [\w-]+:\n/;

function standInFor(sign) {
  return String.fromCodePoint(PRIVATE_USE_START + sign.charCodeAt(0));
}

function withoutMentions(text) {
  return text.replace(MENTION_SIGN, standInFor);
}

function withoutWrittenCalls(text) {
  return text.replace(JSON_SIGNS, standInFor);
}

function restoredText(text) {
  return text.replace(STAND_INS, (character) => String.fromCodePoint(character.codePointAt(0) - PRIVATE_USE_START));
}

function restoredPart(part) {
  return part && typeof part.text === 'string' ? { ...part, text: restoredText(part.text) } : part;
}

function isToolResult({ role, content }) {
  return role === 'tool' || (role === 'user' && typeof content === 'string' && WRITTEN_RESULT.test(content));
}

function restoredMessage(message) {
  if (message === null || typeof message !== 'object' || isToolResult(message)) return message;
  if (typeof message.content === 'string') return { ...message, content: restoredText(message.content) };
  return Array.isArray(message.content) ? { ...message, content: message.content.map(restoredPart) } : message;
}

module.exports = { restoredMessage, restoredText, withoutMentions, withoutWrittenCalls };
