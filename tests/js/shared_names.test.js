'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const STATIC = path.join(__dirname, '..', '..', 'static');
const TOP_LEVEL_NAME = /^(?:async\s+)?(?:function\*?|const|let|var|class)\s+([\w$]+)/gm;

function pageScripts() {
  const page = fs.readFileSync(path.join(STATIC, 'index.html'), 'utf8');
  return [...page.matchAll(/<script src="([^"]+)"/g)].map(found => found[1]).filter(name => !name.startsWith('vendor/'));
}

test('no two scripts of the page give the same name to different things', () => {
  const scripts = pageScripts();
  assert.ok(scripts.includes('citations.js') && scripts.includes('projects.js'));
  const givenIn = new Map();
  for (const script of scripts) {
    const source = fs.readFileSync(path.join(STATIC, script), 'utf8');
    for (const [, name] of source.matchAll(TOP_LEVEL_NAME)) givenIn.set(name, [...(givenIn.get(name) || []), script]);
  }
  assert.deepEqual([...givenIn].filter(([, files]) => files.length > 1), []);
});
