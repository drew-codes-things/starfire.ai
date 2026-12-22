'use strict';

const passkeyButton = document.getElementById('passkeyLogin');
const passkeyNote = document.getElementById('passkeyNote');

async function offerPasskeyLogin() {
  const browser = passkeyBrowserFacts(window);
  const status = browser.secure ? await passkeyRequest('GET', '/api/auth/passkey-login') : null;
  const problem = passkeyProblem(browser, status);
  passkeyButton.hidden = !!problem;
  passkeyNote.hidden = browser.secure;
  passkeyNote.textContent = browser.secure ? '' : problem;
}

async function logInWithPasskey() {
  errorBox.hidden = true;
  passkeyButton.disabled = true;
  try {
    const options = await passkeyRequest('POST', '/api/auth/passkey-login/options');
    const credential = await navigator.credentials.get({ publicKey: passkeyRequestOptions(options) });
    await passkeyRequest('POST', '/api/auth/passkey-login', passkeySignInBody(credential));
    window.location.replace(safeNextPath(window.location.search));
  } catch (error) {
    showError(passkeyErrorText(error));
  } finally {
    passkeyButton.disabled = false;
  }
}

passkeyButton.addEventListener('click', logInWithPasskey);
offerPasskeyLogin().catch(error => console.warn('could not check whether passkeys work here', error));
