'use strict';

function artyLaterElement(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function showArtyLaterNote(text, isError) {
  settingsEls.artyLaterStatus.textContent = text;
  settingsEls.artyLaterStatus.className = 'settings-hint' + (isError ? ' error' : '');
}

function artyLaterRow(item) {
  const li = artyLaterElement('li', 'endpoint-row arty-later-item');
  const text = artyLaterElement('div', 'endpoint-label');
  text.append(artyLaterElement('strong', '', item.message), artyLaterElement('div', 'endpoint-meta', artyLaterStatus(item.status)));
  if (item.answer) text.append(artyLaterElement('div', 'arty-later-answer', item.answer));
  li.append(text);
  if (artyLaterCanCancel(item)) {
    const cancel = artyLaterElement('button', 'btn ghost', 'Cancel');
    cancel.type = 'button';
    cancel.onclick = async () => {
      cancel.disabled = true;
      try {
        const r = await fetch(`/api/arty-live/later/${encodeURIComponent(item.id)}`, { method: 'DELETE' });
        if (!r.ok) throw new Error(await failureMessage(r, `Arty could not cancel that (error ${r.status})`));
      } catch (e) {
        showArtyLaterNote(e.message, true);
        cancel.disabled = false;
        return;
      }
      await refreshArtyLater();
      showArtyLaterNote('Cancelled.', false);
    };
    li.append(cancel);
  }
  return li;
}

async function refreshArtyLater() {
  const list = settingsEls.artyLaterList;
  let items = [];
  try {
    const r = await fetch('/api/arty-live/later');
    if (!r.ok) throw new Error(await failureMessage(r, `could not load Arty's answers for later (error ${r.status})`));
    ({ items = [] } = await r.json());
  } catch (e) {
    list.replaceChildren();
    showArtyLaterNote(e.message, true);
    return;
  }
  showArtyLaterNote('', false);
  list.replaceChildren();
  if (!items.length) list.append(artyLaterElement('li', 'settings-hint', 'Nothing is waiting and nothing has been answered later yet'));
  for (const item of items) list.append(artyLaterRow(item));
}

settingsEls.refreshArtyLaterBtn.onclick = refreshArtyLater;
