const { checkStarfire } = require('./address');

const MODELS_PATH = '/v1/models';
const ANSWER_MS = 8000;
const KEY_REFUSED = new Set([401, 403]);

function refuse(error) {
  return { ok: false, error };
}

async function tryStarfire({ address, key, check = checkStarfire, fetchImpl = fetch }) {
  const health = await check(address);
  if (!health.ok) return health;
  try {
    const response = await fetchImpl(`${address}${MODELS_PATH}`, {
      redirect: 'manual', headers: { Accept: 'application/json', Authorization: `Bearer ${key}` }, signal: AbortSignal.timeout(ANSWER_MS),
    });
    if (response.body) await response.body.cancel();
    if (KEY_REFUSED.has(response.status)) return refuse('starfire answered, but it did not take the key.');
    return response.ok ? { ok: true } : refuse(`starfire answered ${response.status} to the key. Try again later.`);
  } catch (error) {
    return refuse('starfire stopped answering while the key was tried. Try again.');
  }
}

module.exports = { tryStarfire };
