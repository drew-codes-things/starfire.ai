(function () {
  const bridge = window.starfireTold;
  const list = document.getElementById('lines');
  const KIND_WORDS = { heard: 'You said', answer: 'Arty', note: 'Note' };

  let shown = new Map();

  function lineNode({ kind, words }) {
    const line = document.createElement('p');
    const who = document.createElement('strong');
    who.textContent = `${KIND_WORDS[kind]}: `;
    const said = document.createElement('span');
    said.textContent = words;
    line.append(who, said);
    return { line, said };
  }

  async function render() {
    const lines = await bridge.get();
    const before = shown;
    shown = new Map(lines.map((line) => [line.number, before.get(line.number) || lineNode(line)]));
    for (const [number, { line }] of before) if (!shown.has(number)) line.remove();
    for (const { number, words } of lines) {
      const { line, said } = shown.get(number);
      if (said.textContent !== words) said.textContent = words;
      if (!before.has(number)) list.append(line);
    }
    list.scrollTop = list.scrollHeight;
  }

  document.getElementById('hide').addEventListener('click', () => bridge.hide());
  bridge.onChanged(render);
  render();
})();
