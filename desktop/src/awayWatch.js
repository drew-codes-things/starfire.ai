const LOOK_EVERY_MS = 1000;
const IDLE_AFTER_SECONDS = 3600;
const LOCKED = 'locked';
const AWAY_EVENTS = ['lock-screen', 'suspend', 'user-did-resign-active'];

function createAwayWatch({ powerMonitor, isInUse, stopUses, endProgram, isSessionAway, everyMs = LOOK_EVERY_MS }) {
  let timer = null;
  let isLooking = false;

  async function look() {
    if (isLooking) return;
    isLooking = true;
    try {
      if (powerMonitor.getSystemIdleState(IDLE_AFTER_SECONDS) === LOCKED || await isSessionAway()) stopUses();
    } finally {
      isLooking = false;
    }
  }

  function refresh() {
    if (!isInUse()) {
      clearInterval(timer);
      timer = null;
    } else if (timer === null) {
      timer = setInterval(look, everyMs);
      look();
    }
  }

  function endWhatIsLeft() {
    if (isInUse()) endProgram();
  }

  function register() {
    AWAY_EVENTS.forEach((event) => powerMonitor.on(event, stopUses));
    powerMonitor.on('resume', endWhatIsLeft);
  }

  return { register, refresh };
}

module.exports = { createAwayWatch };
