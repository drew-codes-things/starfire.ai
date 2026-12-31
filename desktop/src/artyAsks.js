const MS = 1000;
const MINUTE_MS = 60 * MS;
const CARDS_APART_MS = 1000;
const MOST_CARDS_A_MINUTE = 20;
const MOST_WAITS_A_MINUTE = 5;
const TOO_MANY = 'Arty asked too many questions in a short time, so it was ended.';

function createArtyAsks({ send, card, uses, refuseProgram, now = Date.now }) {
  let open = null;
  let lastAsk = 0;
  let cardTimes = [];
  let waitTimes = [];
  let isRefused = false;

  function reply(ask, isAllowed) {
    send({ type: 'answer', ask, allowed: isAllowed });
  }

  function takeAway() {
    clearTimeout(open.timer);
    open = null;
    card.close();
  }

  function settle(question, isAllowed) {
    if (open !== question) return;
    takeAway();
    reply(question.ask, isAllowed && now() < question.endsAt && uses.isAllowed(question.use, question.id));
  }

  function inTheLastMinute(times) {
    return times.filter((time) => now() - time < MINUTE_MS);
  }

  function msToNextCard() {
    cardTimes = inTheLastMinute(cardTimes);
    if (cardTimes.length === 0) return 0;
    const pauseEndsAt = cardTimes.at(-1) + CARDS_APART_MS;
    const minuteEndsAt = cardTimes.length < MOST_CARDS_A_MINUTE ? 0 : cardTimes[0] + MINUTE_MS;
    return Math.min(MINUTE_MS, Math.max(pauseEndsAt, minuteEndsAt) - now());
  }

  function tellToWait(ask, ms) {
    waitTimes = inTheLastMinute(waitTimes);
    if (waitTimes.length >= MOST_WAITS_A_MINUTE) {
      isRefused = true;
      refuseProgram(TOO_MANY);
      return;
    }
    waitTimes.push(now());
    send({ type: 'wait', ask, seconds: Math.ceil(ms / MS) });
  }

  async function show(question) {
    try {
      await card.open(question, (isAllowed) => settle(question, isAllowed));
    } catch (error) {
      console.error(`The card for Arty's question could not be shown: ${error.message}`);
      settle(question, false);
    }
  }

  function handleAsk(message) {
    const { ask, isSound, use, id, title, words, until, read } = message;
    if (isRefused || ask <= lastAsk) return;
    lastAsk = ask;
    if (open || !isSound || !uses.isAllowed(use, id)) {
      reply(ask, false);
      return;
    }
    const tooSoonByMs = msToNextCard();
    if (tooSoonByMs > 0) {
      tellToWait(ask, tooSoonByMs);
      return;
    }
    cardTimes.push(now());
    const question = { ask, use, id, title, words, read, endsAt: now() + until * MS };
    question.timer = setTimeout(() => settle(question, false), until * MS);
    open = question;
    show(question);
  }

  function handleMessage(message) {
    if (message.type === 'ask') handleAsk(message);
    else if (open && message.ask === open.ask) takeAway();
  }

  function useEnded({ use, id }) {
    if (open && open.use === use && open.id === id) settle(open, false);
  }

  function programGone() {
    lastAsk = 0;
    if (isRefused) {
      cardTimes = [];
      waitTimes = [];
    }
    isRefused = false;
    if (open) takeAway();
  }

  return { handleMessage, useEnded, programGone };
}

module.exports = { CARDS_APART_MS, createArtyAsks, MOST_CARDS_A_MINUTE };
