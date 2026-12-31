const GESTURE_INPUT_TYPES = new Set(['mouseDown', 'rawKeyDown', 'keyDown', 'gestureTap', 'touchStart', 'pointerDown']);
const RECENT_GESTURE_MS = 10000;
const SETTLE_MS = 800;

function createGestureTracker({ now = Date.now, recentMs = RECENT_GESTURE_MS, settleMs = SETTLE_MS } = {}) {
  let lastGestureAt = null;
  let settledFrom = 0;

  function note(inputEvent) {
    if (inputEvent && GESTURE_INPUT_TYPES.has(inputEvent.type)) lastGestureAt = now();
  }

  function consume() {
    const isRecent = lastGestureAt !== null && now() - lastGestureAt <= recentMs;
    lastGestureAt = null;
    return isRecent;
  }

  function cameToFront() {
    settledFrom = now() + settleMs;
  }

  function consumeSettled() {
    const isSettled = lastGestureAt !== null && lastGestureAt >= settledFrom;
    return consume() && isSettled;
  }

  function watch(contents) {
    contents.on('input-event', (event, inputEvent) => note(inputEvent));
  }

  return { note, consume, consumeSettled, cameToFront, watch };
}

module.exports = { createGestureTracker, RECENT_GESTURE_MS, SETTLE_MS };
