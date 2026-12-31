const USES = { listen: 'listening', look: 'looking at your screen', press: 'using your mouse and keyboard' };
const ONCE = 'once';
const MODES = new Set([ONCE, 'until-stopped']);
const ONE_USE_MS = 60000;
const STOP_MS = 2000;
const NOT_RUNNING = 'Arty is not running.';

function refuse(error) {
  return { ok: false, error };
}

function createArtyUses({ send, sign, endProgram, whyNot = () => '', onChange = () => {}, onEnd = () => {}, oneUseMs = ONE_USE_MS, stopMs = STOP_MS }) {
  const active = new Map();
  let lastId = 0;

  function list() {
    return [...active.values()].map(({ use, mode }) => ({ use, mode, doing: USES[use] }));
  }

  function showSign() {
    return active.size > 0 ? sign.show(list()) : sign.hide();
  }

  function finish(grant) {
    clearTimeout(grant.timer);
    if (active.get(grant.use) !== grant) return;
    active.delete(grant.use);
    onEnd(grant);
    Promise.resolve(showSign()).catch(() => stopAll());
    onChange();
  }

  function stop(use) {
    const grant = active.get(use);
    if (!grant || grant.isStopping) return;
    grant.isStopping = true;
    clearTimeout(grant.timer);
    if (!grant.isTold) {
      finish(grant);
      return;
    }
    onEnd(grant);
    if (!send({ type: 'stop', use, id: grant.id })) {
      endProgram();
      return;
    }
    grant.timer = setTimeout(endProgram, stopMs);
  }

  function stopAll() {
    [...active.keys()].forEach(stop);
  }

  async function allow(use, mode) {
    if (!Object.hasOwn(USES, use) || !MODES.has(mode)) return refuse('That is not something Arty can be allowed.');
    if (whyNot()) return refuse(whyNot());
    if (active.has(use)) return refuse(`Arty is already ${USES[use]}.`);
    lastId += 1;
    const grant = { use, mode, id: lastId, isTold: false, isStopping: false, timer: null };
    active.set(use, grant);
    try {
      await sign.show(list());
    } catch (error) {
      finish(grant);
      return refuse('The sign that shows when Arty is in use could not be opened, so nothing was allowed.');
    }
    if (active.get(use) !== grant) return refuse('It was stopped before it began.');
    grant.isTold = send({ type: 'allow', use, mode, id: grant.id });
    if (!grant.isTold) {
      finish(grant);
      return refuse(NOT_RUNNING);
    }
    if (mode === ONCE) grant.timer = setTimeout(() => stop(use), oneUseMs);
    onChange();
    return { ok: true };
  }

  function isAllowed(use, id) {
    const grant = active.get(use);
    return Boolean(grant) && grant.id === id && grant.isTold && !grant.isStopping;
  }

  function handleMessage({ type, use, id }) {
    const grant = active.get(use);
    if (!grant || grant.id !== id) return;
    if (type === 'stopped' || (type === 'used' && grant.mode === ONCE)) finish(grant);
  }

  function programGone() {
    [...active.values()].forEach(finish);
  }

  return { allow, stop, stopAll, handleMessage, programGone, list, isAllowed };
}

module.exports = { createArtyUses, NOT_RUNNING, USES };
