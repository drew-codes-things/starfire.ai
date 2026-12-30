'use strict';

let artyBoxAddress = '';

function showArtyBoxAddress(address) {
  artyBoxAddress = address;
  document.querySelectorAll('[data-artybox-continue]').forEach(button => { button.hidden = !address; });
  $('artyBoxAddress').value = address;
}

async function loadArtyBoxAddress() {
  try {
    showArtyBoxAddress((await apiJson('/api/artybox')).address);
  } catch (_) {
    showArtyBoxAddress('');
  }
}

async function chatTheServerLetsOut(shown) {
  const body = { title: currentChatTitle(), session_id: sourceSessionId(), messages: shown };
  const { title, messages: allowed } = await apiJson('/api/artybox/chat', { method: 'POST', body });
  return chatForArtyBox(title, allowed);
}

async function continueInArtyBox() {
  $('exportMenu').hidden = true;
  const shown = visibleMessages(withAnswersTold(withoutStoppedTurns(messages)));
  let outcome = 'empty';
  let cut = {};
  if (shown.length && window.starfireDesktopApp) outcome = 'desktop';
  else if (shown.length) {
    const offer = chatTheServerLetsOut(shown).then(made => {
      cut = made;
      return made.offer.messages.length ? made.offer : null;
    });
    offer.catch(error => console.warn('starfire.ai: the server did not say what may go to ArtyBox', error));
    outcome = await handOverToArtyBox({ page: window, address: artyBoxAddress, offer });
  }
  const told = artyBoxOutcome(outcome, cut);
  showToast(told.text, told.kind);
}

document.querySelectorAll('[data-artybox-continue]').forEach(button => { button.onclick = continueInArtyBox; });

$('saveArtyBoxBtn').onclick = async () => {
  const result = $('artyBoxResult');
  try {
    showArtyBoxAddress((await apiJson('/api/artybox', { method: 'PUT', body: { address: $('artyBoxAddress').value } })).address);
    result.textContent = artyBoxAddress ? 'saved' : 'saved: the button is hidden';
    result.className = 'settings-hint ok';
  } catch (e) {
    result.textContent = 'not saved: ' + e.message;
    result.className = 'settings-hint error';
  }
};

loadArtyBoxAddress();
