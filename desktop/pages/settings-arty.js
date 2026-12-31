(function () {
  const bridge = window.starfireDesktop;
  const byId = (id) => document.getElementById(id);
  const toggle = byId('arty-switch');
  const message = byId('arty-message');
  const POLL_MS = 1000;
  const USES = ['listen', 'look', 'press'];
  const STATE_WORDS = { off: 'Off', fetching: 'Fetching', starting: 'Starting', setup: 'Needs setting up', on: 'Ready', other: 'Arty Desktop is running', problem: 'Problem' };
  const KEY_KEPT = 'A key is saved, encrypted by this computer. It is not shown again. Type a new one to replace it.';
  const KEY_IN_MEMORY = 'A key is here until starfire Desktop closes. This computer has no safe place for it, so it is asked for again each time.';
  const NO_KEY = 'No key yet. It is kept encrypted by this computer.';
  const NO_KEY_NO_PLACE = 'No key yet. This computer has no safe place for it, so it is kept only until starfire Desktop closes and asked for again.';
  let isAsking = false;
  let isFilled = false;

  function percent(progress) {
    return progress ? ` (${Math.floor((progress.done / progress.total) * 100)}%)` : '';
  }

  function renderUse(use, view) {
    const isActive = view.uses.some((active) => active.use === use);
    byId(`arty-${use}-once`).hidden = isActive;
    byId(`arty-${use}-keep`).hidden = isActive;
    byId(`arty-${use}-stop`).hidden = !isActive;
  }

  function keyNote({ hasKey, isKeyKept }) {
    if (hasKey) return isKeyKept ? KEY_KEPT : KEY_IN_MEMORY;
    return isKeyKept ? NO_KEY : NO_KEY_NO_PLACE;
  }

  function suggested({ address, suggestedAddress }) {
    return address || (suggestedAddress.startsWith('https:') ? suggestedAddress : '');
  }

  function renderSetup(setup) {
    byId('arty-setup').hidden = !setup;
    byId('arty-told-row').hidden = !setup;
    if (!setup) {
      isFilled = false;
      return;
    }
    byId('arty-key-note').textContent = keyNote(setup);
    byId('arty-remove-key').hidden = !setup.hasKey;
    byId('arty-told').checked = setup.showsTold;
    if (isFilled) return;
    isFilled = true;
    byId('arty-address').value = suggested(setup);
    byId('arty-voice').value = setup.voice;
    byId('arty-key').value = '';
  }

  function render(view) {
    renderSetup(view.setup);
    toggle.checked = view.isOn;
    byId('arty-light').dataset.state = view.state;
    byId('arty-state').textContent = `${STATE_WORDS[view.state]}${percent(view.progress)}`;
    byId('arty-detail').textContent = view.message;
    byId('arty-again').hidden = view.state !== 'problem';
    byId('arty-remove').hidden = !view.hasFiles;
    byId('arty-uses').hidden = view.state !== 'on';
    byId('arty-notes').textContent = (view.notes || []).join(' ');
    USES.forEach((use) => renderUse(use, view));
  }

  async function refresh() {
    if (!document.hidden && !isAsking) render(await bridge.artyView());
  }

  async function ask(request, { place = message, done = '' } = {}) {
    isAsking = true;
    place.textContent = '';
    try {
      const result = await request;
      place.textContent = result.ok ? result.said || done : result.error;
      isFilled = isFilled && !(result.ok && done !== '');
    } catch (error) {
      place.textContent = 'That did not work. Try it again.';
    } finally {
      isAsking = false;
    }
    await refresh();
  }

  toggle.addEventListener('change', () => ask(bridge.artySwitch(toggle.checked)));
  byId('arty-again').addEventListener('click', () => ask(bridge.artySwitch(true)));
  byId('arty-remove').addEventListener('click', () => ask(bridge.artyRemove()));
  for (const use of USES) {
    byId(`arty-${use}-once`).addEventListener('click', () => ask(bridge.artyAllow(use, 'once')));
    byId(`arty-${use}-keep`).addEventListener('click', () => ask(bridge.artyAllow(use, 'until-stopped')));
    byId(`arty-${use}-stop`).addEventListener('click', () => bridge.artyStop(use).then(refresh));
  }

  const place = byId('arty-setup-message');
  byId('arty-save').addEventListener('click', () => ask(bridge.artySetup(byId('arty-address').value, byId('arty-voice').value.trim(), byId('arty-key').value.trim()), { place, done: 'Saved.' }));
  byId('arty-test').addEventListener('click', () => ask(bridge.artyTest(), { place }));
  byId('arty-remove-key').addEventListener('click', () => ask(bridge.artyRemoveKey(), { place, done: 'The key was removed.' }));
  byId('arty-told').addEventListener('change', () => ask(bridge.artyTold(byId('arty-told').checked), { place }));

  refresh();
  setInterval(refresh, POLL_MS);
})();
