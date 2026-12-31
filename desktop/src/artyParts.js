const { inMegabytes, NO_PARTS } = require('./voiceParts');
const { NOT_RUNNING } = require('./artyUses');

const WAITING = 'The voice parts for this version are not on this computer yet. Press Try again to fetch them.';
const BUSY_STEPS = { download: 'Fetching the voice parts', check: 'Checking the voice parts', unpack: 'Unpacking the voice parts' };

function refuse(error) {
  return { ok: false, error };
}

function createArtyParts({ parts, files, folder, program, uses, setup, data, isSwitchedOn, saveSwitch, confirmDownload, confirmDataRemoval, getNotes = () => [], onChange = () => {}, onBegin = () => {}, onHalt = () => {} }) {
  let stage = null;
  let progress = null;
  let stopper = null;
  let working = Promise.resolve();
  let isClosing = false;
  let turn = Promise.resolve();

  function hasPersonalFiles() {
    return data.exists() || setup.isKeyOnDisk();
  }

  function setStage(next, nextProgress = null) {
    const isNews = !stage || !next || stage.state !== next.state || stage.message !== next.message;
    stage = next;
    progress = nextProgress;
    if (isNews) onChange();
  }

  function current() {
    if (!isSwitchedOn()) return { state: 'off', message: '' };
    if (stage) return stage;
    return program.state().state === 'on' ? setup.state() : program.state();
  }

  function view() {
    const isOn = isSwitchedOn();
    const notes = getNotes();
    return { isOn, ...current(), progress, hasFiles: files.hasFiles() || hasPersonalFiles(), uses: uses.list(), ...(isOn ? { setup: setup.view() } : {}), ...(notes.length > 0 ? { notes } : {}) };
  }

  async function bringUp(signal) {
    try {
      if (!files.isInstalled()) {
        const onProgress = (step) => setStage({ state: 'fetching', message: BUSY_STEPS[step.step] }, step.total > 0 ? { done: step.done, total: step.total } : null);
        onProgress({ step: 'download', done: 0, total: 0 });
        await files.install({ signal, onProgress });
      }
      signal.throwIfAborted();
      setStage(null);
      await program.start();
    } catch (error) {
      if (!signal.aborted) setStage({ state: 'problem', message: error.message });
    }
  }

  function begin() {
    onBegin();
    stopper = new AbortController();
    working = bringUp(stopper.signal);
  }

  async function halt() {
    if (stopper) stopper.abort();
    uses.stopAll();
    await Promise.all([working, program.stop()]);
    onHalt();
    setStage(null);
  }

  function inTurn(work) {
    const result = turn.then(() => (isClosing ? refuse('starfire is closing.') : work()));
    turn = result.catch(() => {});
    return result;
  }

  async function agreesToDownload() {
    if (files.isInstalled() || files.hasStartedDownload()) return true;
    return confirmDownload({ download: inMegabytes(files.sizes().download), unpacked: inMegabytes(files.sizes().unpacked), folder, host: files.hosts().join(' and ') });
  }

  function turnOn() {
    return inTurn(async () => {
      if (!parts) return refuse(NO_PARTS);
      if (!(await agreesToDownload())) return refuse('Nothing was downloaded.');
      if (isClosing) return refuse('starfire is closing.');
      const saved = saveSwitch(true);
      if (!saved.ok) return saved;
      await halt();
      begin();
      return { ok: true };
    });
  }

  function turnOff() {
    return inTurn(async () => {
      const saved = saveSwitch(false);
      await halt();
      return saved;
    });
  }

  function remove() {
    return inTurn(async () => {
      const alsoData = hasPersonalFiles() && await confirmDataRemoval();
      const saved = saveSwitch(false);
      await halt();
      await files.remove();
      if (alsoData) {
        setup.removeKey();
        await data.remove();
      }
      return saved;
    });
  }

  function changeSetup(change) {
    return inTurn(async () => {
      const result = change();
      if (!result.ok || program.state().state !== 'on') return result;
      if (setup.canGiveAgain()) {
        await setup.give();
        return result;
      }
      await halt();
      begin();
      return result;
    });
  }

  function saveSetup(values) {
    return changeSetup(() => setup.save(values));
  }

  function removeKey() {
    return changeSetup(() => {
      setup.removeKey();
      return { ok: true };
    });
  }

  function start() {
    if (!isSwitchedOn()) return;
    if (!parts) setStage({ state: 'problem', message: NO_PARTS });
    else if (files.isInstalled() || files.hasStartedDownload()) begin();
    else setStage({ state: 'problem', message: files.whatIsMissing() || WAITING });
  }

  async function allow(use, mode) {
    return current().state === 'on' ? uses.allow(use, mode) : refuse(current().message || NOT_RUNNING);
  }

  function isBusy() {
    return program.isRunning() || ['fetching', 'starting'].includes(current().state);
  }

  function close() {
    isClosing = true;
    return halt();
  }

  return { view, start, turnOn, turnOff, remove, saveSetup, removeKey, testSetup: setup.test, close, isBusy, allow, stopUse: uses.stop, stopAllUses: uses.stopAll };
}

module.exports = { createArtyParts };
