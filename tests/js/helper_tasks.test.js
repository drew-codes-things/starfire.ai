'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { newPage } = require('./page_scripts.js');

const MODEL = { id: 'm', endpoint_id: 'e' };

async function titleFrom(text) {
  const saved = [];
  const page = newPage({
    fetch: async (url, options) => {
      if (url !== '/api/quick-complete') saved.push(JSON.parse(options.body).title);
      return { ok: true, json: async () => ({ text }) };
    },
    withAnswersTold: list => list, sentSeconds: () => null,
  });
  page.load('helperTasks.js');
  await page.generateSessionTitle('chat-1', MODEL);
  return saved[0];
}

test('a title has no Markdown marks around its words', async () => {
  assert.equal(await titleFrom('**Ferry times**'), 'Ferry times');
  assert.equal(await titleFrom('"**Ferry** from `pier 3`."'), 'Ferry from pier 3');
  assert.equal(await titleFrom('## Ferry times'), 'Ferry times');
});

test('a title keeps signs that belong to its words', async () => {
  assert.equal(await titleFrom('What is 2 * 3 in C#?'), 'What is 2 * 3 in C#');
  assert.equal(await titleFrom('Using __init__ in Python'), 'Using __init__ in Python');
  assert.equal(await titleFrom('#Python tips'), '#Python tips');
});

test('a title loses stars and backticks only where a pair stands around words', async () => {
  for (const kept of ['2**10', '2 ** 10 ** 2', 'Why 2**10 and 3**4 differ', 'The ** sign', 'a`b`c', 'One ` alone']) assert.equal(await titleFrom(kept), kept);
  assert.equal(await titleFrom('**Why `2**10` is 1024**'), 'Why 2**10 is 1024');
  assert.equal(await titleFrom('**C** and **Go**, (`x`)'), 'C and Go, (x)');
});

test('a title in a script without spaces loses the marks around its words and keeps the stars of a sum', async () => {
  for (const [told, title] of [['日本**太字**語', '日本太字語'], ['東京の`駅`案内', '東京の駅案内'], ['**サーバー**の設定', 'サーバーの設定'],
    ['**파이썬**은 쉽다', '파이썬은 쉽다'], ['วิธี**ทำ**อาหาร', 'วิธีทำอาหาร']]) assert.equal(await titleFrom(told), title);
  for (const kept of ['2**10は1024', '計算2**10と3**4', 'x**太**y', '記号**の意味']) assert.equal(await titleFrom(kept), kept);
});

test('suggested questions have no Markdown marks around their words', () => {
  const page = newPage();
  page.load('helperTasks.js');
  assert.deepEqual([...page.parseFollowUps('1. **When** does it leave?\n- Is `pier 3` far?')], ['When does it leave?', 'Is pier 3 far?']);
});
