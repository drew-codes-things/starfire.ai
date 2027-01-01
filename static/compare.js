'use strict';

const compareEls = {
  modal: $('compareModal'), closeBtn: $('compareCloseBtn'), form: $('compareForm'),
  input: $('comparePromptInput'), columns: $('compareColumns'), addColumnBtn: $('compareAddColumnBtn'),
};

function compareModelOptionsHtml() {
  return onlineModels().map(m =>
    `<option value="${escapeHtml(m.id)}" data-endpoint-id="${escapeHtml(m.endpoint_id)}">${escapeHtml(m.id)} (${escapeHtml(window.providerLabel ? window.providerLabel(m.provider) : m.provider)})</option>`
  ).join('');
}

const COMPARE_EMPTY_TEXT = 'The reply shows here';
const COMPARE_WAITING_TEXT = 'Waiting for the reply…';

function comparedModelKeys() {
  return [...compareEls.columns.querySelectorAll('.compare-model-select')]
    .map(select => select.selectedOptions[0])
    .filter(Boolean)
    .map(option => modelKey({ endpoint_id: option.dataset.endpointId, id: option.value }));
}

function addCompareColumn() {
  const unusedModel = firstUnusedModel(onlineModels(), comparedModelKeys(), modelKey);
  const col = document.createElement('div');
  col.className = 'compare-column';
  col.innerHTML =
    `<div class="compare-column-header">` +
      `<select class="compare-model-select" aria-label="Model of this column">${compareModelOptionsHtml()}</select>` +
      `<button class="btn ghost compare-remove" type="button" title="Remove column" aria-label="Remove column">×</button>` +
    `</div>` +
    `<div class="compare-column-output line ai" data-empty="${COMPARE_EMPTY_TEXT}"></div>`;
  if (unusedModel) col.querySelector('.compare-model-select').selectedIndex = models.indexOf(unusedModel);
  col.querySelector('.compare-remove').onclick = () => {
    if (compareEls.columns.children.length > 1) col.remove();
  };
  compareEls.columns.appendChild(col);
}

function openCompare() {
  compareEls.modal.hidden = false;
  if (!compareEls.columns.children.length) {
    addCompareColumn();
    addCompareColumn();
  }
  compareEls.input.focus();
}
function closeCompare() { compareEls.modal.hidden = true; }

els.compareBtn = $('compareBtn');
els.compareBtn.onclick = openCompare;
compareEls.closeBtn.onclick = closeCompare;
compareEls.addColumnBtn.onclick = addCompareColumn;
compareEls.modal.addEventListener('click', e => { if (e.target === compareEls.modal) closeCompare(); });

function compareFailure(failure) {
  const line = document.createElement('div');
  line.className = 'line err';
  line.textContent = plainFailure(failure);
  addOriginal(line, failure.original);
  return line;
}

async function runCompareColumn(col, prompt) {
  const select = col.querySelector('.compare-model-select');
  const output = col.querySelector('.compare-column-output');
  const opt = select.selectedOptions[0];
  if (!opt) { output.textContent = 'no model selected'; return; }
  output.textContent = '';
  output.dataset.empty = COMPARE_WAITING_TEXT;
  const shownLine = () => col.querySelector('.steps-line');
  if (shownLine()) shownLine().remove();
  const model = models.find(entry => entry.id === opt.value && entry.endpoint_id === opt.dataset.endpointId);
  const liveSteps = showLiveSteps(document.createElement('div'), null, 0, () => !!model && isAnsweredByArty(model), shownLine);
  liveSteps.moveInto(col, output);
  let full = '';
  let plugins = null;
  let failure = null;
  try {
    const r = await fetch('/api/chat_stream', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        endpoint_id: opt.dataset.endpointId, model: opt.value,
        messages: [{ role: 'user', content: prompt }],
        show_steps: true,
      }),
    });
    if (!r.ok) throw failedRequest(await r.json().catch(() => ({})));
    const reader = r.body.getReader();
    const dec = new TextDecoder();
    let buf = '';
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let sep;
      while ((sep = buf.indexOf('\n\n')) >= 0) {
        const frame = buf.slice(0, sep);
        buf = buf.slice(sep + 2);
        const line = frame.trim();
        if (!line.startsWith('data:')) continue;
        try {
          const obj = JSON.parse(line.slice(5).trim());
          if (obj.delta) { full += obj.delta; output.textContent = full; }
          else if (obj.step || obj.steps) liveSteps.take(obj);
          else if (obj.plugins) plugins = obj.plugins;
          else if (obj.error) failure = failedReply(obj);
        } catch (_) {}
      }
    }
    renderAiContent(output, full);
    if (plugins) output.append(pluginNoteElement({ plugins }));
  } catch (e) {
    failure = e;
  } finally {
    liveSteps.end();
  }
  if (failure) output.append(compareFailure(failure));
}

compareEls.form.addEventListener('submit', e => {
  e.preventDefault();
  const prompt = compareEls.input.value.trim();
  if (!prompt) return;
  for (const col of compareEls.columns.children) runCompareColumn(col, prompt);
});
