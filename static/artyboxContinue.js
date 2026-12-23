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

async function continueInArtyBox() {
  $('exportMenu').hidden = true;
  const { offer, leftOut, shortened } = chatForArtyBox(currentChatTitle(), withAnswersTold(messages));
  let outcome = 'empty';
  if (offer.messages.length) {
    outcome = window.starfireDesktopApp ? 'desktop' : await handOverToArtyBox({ page: window, address: artyBoxAddress, offer });
  }
  const told = artyBoxOutcome(outcome, { leftOut, shortened });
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
