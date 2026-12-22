'use strict';

const PASSKEYS_NEED_HTTPS = 'Passkeys only work on an https address or on localhost. Use your password here.';
const PASSKEYS_NEED_BROWSER = "This browser can't use passkeys. Use your password here.";

function passkeyBytesToText(buffer) {
  const bytes = new Uint8Array(buffer);
  let binary = '';
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary).replaceAll('+', '-').replaceAll('/', '_').replaceAll('=', '');
}

function passkeyTextToBytes(text) {
  const plain = text.replaceAll('-', '+').replaceAll('_', '/');
  return Uint8Array.from(atob(plain), char => char.charCodeAt(0));
}

function passkeyProblem(browser, status) {
  if (!browser.secure) return PASSKEYS_NEED_HTTPS;
  if (!browser.supported) return PASSKEYS_NEED_BROWSER;
  if (!status || !status.available) return (status && status.detail) || 'Passkeys are off on this server.';
  if (status.origin === browser.origin) return '';
  if (status.address_is_set === false && browser.origin.startsWith('https://')) {
    return `Passkeys are not set up for this address. An admin can turn them on by setting PUBLIC_BASE_URL=${browser.origin} and restarting starfire (a host name works, an IP address does not).`;
  }
  return `Passkeys only work at ${status.origin}. Use your password here.`;
}

function passkeyBrowserFacts(win) {
  return {
    secure: win.isSecureContext === true,
    supported: typeof win.PublicKeyCredential === 'function' && !!(win.navigator && win.navigator.credentials),
    origin: win.location.origin,
  };
}

function passkeyCreationOptions(options) {
  return {
    ...options,
    challenge: passkeyTextToBytes(options.challenge),
    user: { ...options.user, id: passkeyTextToBytes(options.user.id) },
    excludeCredentials: options.excludeCredentials.map(known => ({ ...known, id: passkeyTextToBytes(known.id) })),
  };
}

function passkeyRequestOptions(options) {
  return { ...options, challenge: passkeyTextToBytes(options.challenge) };
}

function newPasskeyBody(credential, name) {
  return {
    name,
    client_data: passkeyBytesToText(credential.response.clientDataJSON),
    attestation: passkeyBytesToText(credential.response.attestationObject),
  };
}

function passkeySignInBody(credential) {
  const answer = credential.response;
  return {
    credential_id: passkeyBytesToText(credential.rawId),
    client_data: passkeyBytesToText(answer.clientDataJSON),
    authenticator_data: passkeyBytesToText(answer.authenticatorData),
    signature: passkeyBytesToText(answer.signature),
    user_handle: answer.userHandle ? passkeyBytesToText(answer.userHandle) : '',
  };
}

const PASSWORD_CHANGED = 'password changed - other browsers have been logged out';

function countedPasskeys(count) {
  return `${count} ${count === 1 ? 'passkey' : 'passkeys'}`;
}

function passwordChangedText(passkeys) {
  if (!passkeys) return `${PASSWORD_CHANGED}, but your passkeys could not be checked and may still log in`;
  return passkeys.length ? `${PASSWORD_CHANGED}, but ${countedPasskeys(passkeys.length)} can still log in` : PASSWORD_CHANGED;
}

function passkeysRemovedText(removed, oneIsKept) {
  return `${PASSWORD_CHANGED} and ${countedPasskeys(removed)} removed${oneIsKept ? '; the one in use here was kept' : ''}`;
}

function passkeyChoiceText(removable) {
  if (!removable.length) return 'It is the one you logged in with.';
  if (removable.some(passkey => passkey.is_new)) {
    return 'At least one passkey was added after your old password was set. Someone who knew that password could have added it, so remove them unless you know every one.';
  }
  return "Remove them if there is one you don't know.";
}

const PASSKEY_DEVICE_ERRORS = {
  NotAllowedError: 'the passkey request was cancelled or took too long',
  InvalidStateError: 'this device already has a passkey for this account',
  NotSupportedError: "this device can't make the kind of passkey starfire needs",
  SecurityError: 'the browser refused to use passkeys at this address',
};

function passkeyErrorText(error) {
  return PASSKEY_DEVICE_ERRORS[error && error.name] || (error && error.message) || 'something went wrong';
}

async function passkeyRequest(method, url, body) {
  const response = await fetch(url, {
    method,
    headers: { 'X-Starfire-Client': '1', ...(body ? { 'Content-Type': 'application/json' } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await response.json().catch(() => ({}));
  if (response.ok) return data;
  const error = new Error(typeof data.detail === 'string' ? data.detail : `failed (${response.status})`);
  error.status = response.status;
  throw error;
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = {
    PASSKEYS_NEED_HTTPS, PASSKEYS_NEED_BROWSER, passkeyBytesToText, passkeyTextToBytes, passkeyProblem,
    passkeyBrowserFacts, passkeyCreationOptions, passkeyRequestOptions, newPasskeyBody, passkeySignInBody,
    passkeyErrorText, passkeyRequest, passwordChangedText, passkeysRemovedText, passkeyChoiceText,
  };
}
