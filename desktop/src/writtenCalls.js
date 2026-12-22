const TAGGED = /<\/?tool_call>|```[ \t]*tool(?![A-Za-z0-9_-])/i;
const TAGGED_REGION = /<tool_call>\s*([\s\S]*?)\s*(?:<\/tool_call>|$)/g;
const FENCED_REGION = /```[A-Za-z0-9_-]*[ \t]*\n?([\s\S]*?)(?:```|$)/g;
const LINE_START_JSON = /^[ \t]*([[{])/gm;
const NAME_VALUE = /["'\u201c\u201d]?name["'\u201c\u201d]?\s*:\s*["'\u201c\u201d]?([A-Za-z0-9_.\- ]+)/gi;
const ESCAPED_LETTER = /\\u([0-9a-fA-F]{4})/g;
const HELPER_TOOLS = [
  'read_file', 'list_files', 'search', 'search_code', 'impact', 'write_file', 'edit_file', 'multi_edit', 'notebook_edit', 'run_command',
  'command_output', 'stop_command', 'todo_write', 'web_fetch', 'web_search', 'search_transcripts', 'terminal_start', 'terminal_send',
  'terminal_read', 'terminal_stop', 'terminal_handover', 'explore', 'helper', 'present_plan', 'plan_progress', 'undo_edits', 'skill',
  'run_tools', 'pull_request', 'workspace__browser_open', 'research__web_search',
];
const CLOSERS = { '{': '}', '[': ']' };

function squashed(name) {
  return name.toLowerCase().replace(/^(functions|default_api)\./, '').replace(/[^a-z0-9]/g, '');
}

function jsonEnd(text, start) {
  const open = [];
  let isInText = false;
  for (let index = start; index < text.length; index += 1) {
    const character = text[index];
    if (isInText) {
      if (character === '\\') index += 1;
      else if (character === '"') isInText = false;
    } else if (character === '"') isInText = true;
    else if (CLOSERS[character]) open.push(CLOSERS[character]);
    else if (character === open.at(-1)) {
      open.pop();
      if (open.length === 0) return index + 1;
    }
  }
  return -1;
}

function lineStartRegions(text) {
  const regions = [];
  let position = 0;
  for (const found of text.matchAll(LINE_START_JSON)) {
    const start = found.index + found[0].length - 1;
    if (start < position) continue;
    const end = jsonEnd(text, start);
    if (end < 0) {
      regions.push(text.slice(start));
      break;
    }
    regions.push(text.slice(start, end));
    position = end;
  }
  return regions;
}

function regionsOf(text) {
  const inside = [...text.matchAll(TAGGED_REGION), ...text.matchAll(FENCED_REGION)].map((found) => found[1]);
  return [...inside, ...lineStartRegions(text)].map((region) => region.trim()).filter((region) => region !== '');
}

function parsedValues(region) {
  const values = [];
  let position = 0;
  while (position < region.length) {
    const end = CLOSERS[region[position]] ? jsonEnd(region, position) : -1;
    if (end < 0) return null;
    try {
      values.push(JSON.parse(region.slice(position, end)));
    } catch (error) {
      return null;
    }
    position = end;
    while (position < region.length && /\s/.test(region[position])) position += 1;
  }
  return values.flat();
}

function createWrittenCallReader() {
  const known = new Set(HELPER_TOOLS.map(squashed));

  function learn(names) {
    names.forEach((name) => known.add(squashed(name)));
  }

  function namesATool(text) {
    const readable = text.replace(ESCAPED_LETTER, (_, code) => String.fromCharCode(parseInt(code, 16)));
    return [...readable.matchAll(NAME_VALUE)].some((found) => known.has(squashed(found[1])));
  }

  function read(text) {
    const isTagged = TAGGED.test(text);
    if (!isTagged && !namesATool(text)) return { isCall: false, calls: [] };
    const seen = new Set();
    const calls = [];
    let isUnreadable = false;
    for (const region of regionsOf(text)) {
      if (seen.has(region)) continue;
      seen.add(region);
      const entries = parsedValues(region);
      if (entries === null) {
        isUnreadable = isUnreadable || isTagged || namesATool(region);
        continue;
      }
      for (const entry of entries) {
        if (entry === null || typeof entry !== 'object' || typeof entry.name !== 'string') continue;
        if (!isTagged && !known.has(squashed(entry.name))) continue;
        calls.push({ name: entry.name, args: entry.arguments ?? entry.parameters ?? {} });
      }
    }
    if (isUnreadable || (isTagged && calls.length === 0)) return { isCall: true, calls: [] };
    return { isCall: calls.length > 0, calls };
  }

  return { learn, read };
}

module.exports = { createWrittenCallReader };
