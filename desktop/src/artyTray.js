const STATE_WORDS = {
  fetching: 'is fetching its voice parts', starting: 'is starting', setup: 'needs its address, key and voice, see Settings', on: 'is ready', other: 'is running in Arty Desktop', problem: 'has a problem, see Settings',
};

function artyWords({ state, uses }) {
  return uses.length > 0 ? `Arty is ${uses.map(({ doing }) => doing).join(', ')}` : `Arty ${STATE_WORDS[state]}`;
}

function artyToolTip(view) {
  return view.isOn ? `starfire: ${artyWords(view)}` : 'starfire';
}

function artyLines(view, stopAllUses) {
  if (!view.isOn) return [];
  const about = { label: artyWords(view), enabled: false };
  const stop = { label: 'Stop Arty now', click: stopAllUses };
  return [{ type: 'separator' }, about, ...(view.uses.length > 0 ? [stop] : [])];
}

module.exports = { artyLines, artyToolTip };
