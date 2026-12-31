const { isKey, NOT_A_KEY } = require('./artyKey');
const { tryStarfire } = require('./artyTry');
const { withArtyChoice } = require('./settings');

const ANSWER_MS = 120000;
const MOST_TRIES = 2;
const REFUSED = {
  address: 'Arty cannot use this address. Check it and save again.',
  key: 'Arty was refused with this key. Make a new app key in starfire and save it here.',
  voice: 'Arty has no voice with this name. Type another one and save again.',
  data: 'Arty cannot use the folder for its history and settings.',
  unreachable: 'Arty could not reach starfire at this address. Check the address and your connection, then save again.',
  nomodel: 'starfire offers this app key no model that Arty can talk to. Give the key a chat model in starfire, then save again.',
  noanswer: 'The model that starfire offers Arty did not answer. Check in starfire that a model of this app key works, then save again.',
};
const REFUSED_WITHOUT_REASON = 'Arty did not take the address, the key and the voice, and did not say why.';
const KEY_AGAIN = 'This is a new address, and the saved key is not sent there. Type the app key of the new address too.';
const NOT_SET_UP = 'Arty needs the address of your starfire, an app key and a voice before it can start.';

function refuse(error) {
  return { ok: false, error };
}

function createArtySetup({ getChoice, saveChoice, key, data, send, endProgram, onChange = () => {}, answerMs = ANSWER_MS, tryOut = tryStarfire }) {
  let stage = 'none';
  let problem = '';
  let tries = 0;
  let run = 0;
  let timer = null;

  function setStage(next, message = '') {
    clearTimeout(timer);
    stage = next;
    problem = message;
    onChange();
  }

  async function give() {
    const ownRun = run;
    const { address, voice } = getChoice();
    if (!address || !voice || !key.has()) {
      setStage('missing', NOT_SET_UP);
      return;
    }
    setStage('preparing');
    try {
      const secret = key.read();
      const folder = await data.prepare();
      if (ownRun !== run) return;
      tries += 1;
      setStage('waiting');
      timer = setTimeout(endProgram, answerMs);
      send({ type: 'setup', address, key: secret, voice, data: folder });
    } catch (error) {
      if (ownRun === run) setStage('refused', error.message);
    }
  }

  function programReady() {
    run += 1;
    tries = 0;
    return give();
  }

  function programGone() {
    run += 1;
    setStage('none');
  }

  function canGiveAgain() {
    return stage === 'missing' || (stage === 'refused' && tries < MOST_TRIES);
  }

  function handleMessage({ type, why }) {
    if (stage !== 'waiting') return;
    if (type === 'set') setStage('set');
    else setStage('refused', Object.hasOwn(REFUSED, why) ? REFUSED[why] : REFUSED_WITHOUT_REASON);
  }

  function state() {
    if (stage === 'set') return { state: 'on', message: '' };
    return problem ? { state: 'setup', message: problem } : { state: 'starting', message: '' };
  }

  function view() {
    return { ...getChoice(), hasKey: key.has(), isKeyKept: key.isKept() };
  }

  function save({ address, voice, key: typedKey }) {
    if (typedKey && !isKey(typedKey)) return refuse(NOT_A_KEY);
    const checked = withArtyChoice({}, { address, voice });
    if (!checked.ok) return checked;
    const isNewAddress = checked.settings.artyAddress !== getChoice().address;
    if (isNewAddress && !typedKey && key.has()) return refuse(KEY_AGAIN);
    if (isNewAddress) key.remove();
    const saved = saveChoice({ address, voice });
    return saved.ok && typedKey ? key.store(typedKey) : saved;
  }

  async function test() {
    const { address } = getChoice();
    if (!address || !key.has()) return refuse('Save the address and the key first.');
    let secret;
    try {
      secret = key.read();
    } catch (error) {
      return refuse(error.message);
    }
    const tried = await tryOut({ address, key: secret });
    if (!tried.ok) return tried;
    if (stage === 'refused') return refuse(`starfire took the key, but Arty is not set up. ${problem}`);
    return { ok: true, said: stage === 'set' ? 'starfire answered and took the key, and Arty is set up.' : 'starfire answered and took the key.' };
  }

  return { programReady, programGone, handleMessage, give, canGiveAgain, state, view, save, test, removeKey: key.remove, isKeyOnDisk: key.isOnDisk };
}

module.exports = { createArtySetup };
