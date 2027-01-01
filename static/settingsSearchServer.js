'use strict';

const searchServerEls = {
  address: $('searchServerAddress'), save: $('saveSearchServerBtn'), test: $('testSearchServerBtn'), result: $('searchServerResult'),
};

function showSearchServer({ address, from_environment: fromEnvironment }) {
  searchServerEls.address.value = address;
  searchServerEls.address.placeholder = fromEnvironment || 'https://search.example';
}

function searchTestText({ asked, results, problem }) {
  if (problem) return 'failed: ' + problem;
  const count = results === 1 ? '1 result' : `${results} results`;
  return `${count} came back from ${asked === 'server' ? 'the search server' : 'the public search site'}`;
}

async function refreshSearchServer() {
  try {
    showSearchServer(await apiJson('/api/search-server'));
  } catch (e) {
    setHint(searchServerEls.result, 'could not load the search server: ' + e.message, 'error');
  }
}

searchServerEls.save.onclick = async () => {
  try {
    showSearchServer(await apiJson('/api/search-server', { method: 'PUT', body: { address: searchServerEls.address.value } }));
    setHint(searchServerEls.result, 'saved', 'ok');
  } catch (e) {
    setHint(searchServerEls.result, 'not saved: ' + e.message, 'error');
  }
};

searchServerEls.test.onclick = async () => {
  searchServerEls.test.disabled = true;
  setHint(searchServerEls.result, 'searching…');
  try {
    const told = await apiJson('/api/search-server/test', { method: 'POST', body: { address: searchServerEls.address.value } });
    setHint(searchServerEls.result, searchTestText(told), told.problem ? 'error' : 'ok');
  } catch (e) {
    setHint(searchServerEls.result, 'failed: ' + e.message, 'error');
  } finally {
    searchServerEls.test.disabled = false;
  }
};
