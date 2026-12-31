(function () {
  const bridge = window.starfireSign;
  const doing = document.getElementById('doing');
  const HOW_LONG = { once: 'once', 'until-stopped': 'until you stop it' };

  async function render() {
    const uses = await bridge.get();
    if (uses.length > 0) doing.textContent = `Arty is ${uses.map((use) => `${use.doing} (${HOW_LONG[use.mode]})`).join(' and ')}`;
  }

  function answerWhenDrawn() {
    requestAnimationFrame(() => {
      if (document.visibilityState === 'visible') bridge.seen();
    });
  }

  document.getElementById('stop').addEventListener('click', () => bridge.stop());
  bridge.onChanged(render);
  bridge.onAsked(answerWhenDrawn);
  render();
})();
