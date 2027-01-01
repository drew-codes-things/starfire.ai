'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { newPage, PageElement } = require('./page_scripts.js');

const SERVER = 'http://box:8888';

function settings(answer) {
  const elements = {};
  const asked = [];
  const page = newPage({
    $: id => (elements[id] ||= new PageElement()),
    setHint: (element, text, kind) => { element.textContent = text; element.kind = kind; },
    apiJson: async (url, options = {}) => { asked.push([options.method || 'GET', url, options.body && options.body.address]); return answer(); },
  });
  page.load('settingsSearchServer.js');
  return { page, elements, asked, said: () => [elements.searchServerResult.textContent, elements.searchServerResult.kind] };
}

test('the card shows the saved address, and that of the environment behind it', async () => {
  const { page, elements } = settings(() => ({ address: '', from_environment: SERVER }));
  await page.refreshSearchServer();
  assert.deepEqual([elements.searchServerAddress.value, elements.searchServerAddress.placeholder], ['', SERVER]);
});

test('the test button sends the typed address and says how many results came back or what failed', async () => {
  const cases = [
    [{ asked: 'server', results: 12, problem: '' }, ['12 results came back from the search server', 'ok']],
    [{ asked: 'site', results: 1, problem: '' }, ['1 result came back from the public search site', 'ok']],
    [{ asked: 'server', results: 0, problem: 'no luck' }, ['failed: no luck', 'error']],
  ];
  for (const [answer, expected] of cases) {
    const { elements, asked, said } = settings(() => answer);
    elements.searchServerAddress.value = SERVER;
    await elements.testSearchServerBtn.onclick();
    assert.deepEqual([asked, said(), elements.testSearchServerBtn.disabled], [[['POST', '/api/search-server/test', SERVER]], expected, false]);
  }
});

test('the test button cannot be pressed again while it runs, and comes back after a fault', async () => {
  let answerNow = null;
  const { elements } = settings(() => new Promise((_, fail) => { answerNow = fail; }));
  const running = elements.testSearchServerBtn.onclick();
  assert.equal(elements.testSearchServerBtn.disabled, true);
  answerNow(new Error('gone'));
  await running;
  assert.equal(elements.testSearchServerBtn.disabled, false);
});

test('an address that is refused is not shown as saved', async () => {
  const { elements, said } = settings(() => { throw new Error('give the web address'); });
  await elements.saveSearchServerBtn.onclick();
  assert.deepEqual(said(), ['not saved: give the web address', 'error']);
});
