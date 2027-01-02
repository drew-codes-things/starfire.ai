const CLIENT_HEADERS = { 'Content-Type': 'application/json', 'X-Starfire-Client': '1' };
const CARRIES_ON_HEADER = 'X-Starfire-Carries-On';
const DESCRIBE_TIMEOUT_MS = 20000;
const TOO_OLD = 'This starfire server is too old for working on a folder. Update the server first.';
const NO_ANSWER = 'starfire did not say where that model runs, so the folder was not opened. Check that you are signed in, then try again.';

function createStarfireModels({ session, getAddress }) {
  async function describeModel({ endpointId, model }) {
    const query = new URLSearchParams({ endpoint_id: endpointId, model });
    let response;
    try {
      response = await session.fetch(`${getAddress()}/api/desktop-files/model?${query}`, { headers: CLIENT_HEADERS, credentials: 'include', redirect: 'error', signal: AbortSignal.timeout(DESCRIBE_TIMEOUT_MS) });
    } catch (error) {
      throw new Error(NO_ANSWER);
    }
    let answer = null;
    try {
      answer = await response.json();
    } catch (error) {
      throw new Error(NO_ANSWER);
    }
    if (response.ok && answer && typeof answer.local === 'boolean') return answer;
    if (response.status === 404 && answer && answer.detail === 'Not Found') throw new Error(TOO_OLD);
    throw new Error(answer && typeof answer.detail === 'string' && response.status !== 401 ? answer.detail : NO_ANSWER);
  }

  function complete(body, signal, carriesOn = '') {
    const headers = carriesOn === '' ? CLIENT_HEADERS : { ...CLIENT_HEADERS, [CARRIES_ON_HEADER]: carriesOn };
    return session.fetch(`${getAddress()}/api/desktop-files/chat/completions`, {
      method: 'POST', headers, body: JSON.stringify(body), signal, credentials: 'include', redirect: 'error',
    });
  }

  return { describeModel, complete };
}

module.exports = { createStarfireModels };
