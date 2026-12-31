'use strict';

const LEAST_KEYBOARD_PX = 120;
const LEAST_HEIGHT_FOR_SUGGESTIONS_PX = 500;
const MICROPHONE_REFUSALS = ['not-allowed', 'service-not-allowed'];
const APPLE_STEPS = 'In Safari, tap Share (on newer iPhones it is under ···), then Add to Home Screen. starfire then opens full screen from its own icon.';
const ANDROID_STEPS = 'In Chrome, open the menu (⋮), then tap Add to Home screen. starfire then opens full screen from its own icon.';

function phoneKind({ userAgent = '', platform = '', maxTouchPoints = 0 }) {
  if (/iPhone|iPad|iPod/.test(userAgent) || (platform === 'MacIntel' && maxTouchPoints > 1)) return 'apple';
  return /Android/.test(userAgent) ? 'android' : '';
}

function isInstalledApp(win) {
  return win.navigator.standalone === true || win.matchMedia('(display-mode: standalone)').matches;
}

function homeScreenSteps({ phone, installed }) {
  if (!phone || installed) return '';
  return phone === 'apple' ? APPLE_STEPS : ANDROID_STEPS;
}

function showsHomeScreenHint({ phone, installed, wasShown, canAsk }) {
  if (installed || wasShown) return false;
  return phone === 'apple' || (phone === 'android' && canAsk);
}

function heightAboveKeyboard(pageHeight, { height, scale }) {
  const visible = Math.round(height * scale);
  return pageHeight - visible > LEAST_KEYBOARD_PX ? visible : 0;
}

function isLowAboveKeyboard(height) {
  return height > 0 && height < LEAST_HEIGHT_FOR_SUGGESTIONS_PX;
}

function isAccessPage({ type, status, contentType }) {
  if (type === 'opaqueredirect' || status === 401 || status === 403) return true;
  return status === 200 && !(contentType || '').startsWith('application/json');
}

function isOtherSite(href, origin) {
  if (!URL.canParse(href)) return false;
  const url = new URL(href);
  return /^https?:$/.test(url.protocol) && url.origin !== origin;
}

function decodedName(text) {
  try {
    return decodeURIComponent(text);
  } catch {
    return '';
  }
}

function nameOfDownload(disposition, address) {
  const encoded = /filename\*=UTF-8''([^;]+)/i.exec(disposition || '');
  const plain = /filename="([^"]+)"/i.exec(disposition || '');
  const lastPart = address.split(/[?#]/)[0].split('/').pop();
  return decodedName(encoded ? encoded[1] : '') || (plain ? plain[1] : '') || decodedName(lastPart) || 'download';
}

function voiceInputProblem(error, phone) {
  if (!MICROPHONE_REFUSALS.includes(error)) return '';
  if (phone !== 'apple') return 'Voice input needs microphone permission.';
  return 'The iPhone did not allow voice input here. Allow the microphone, use the microphone on the keyboard, or open starfire in Safari.';
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = {
    phoneKind, isInstalledApp, homeScreenSteps, showsHomeScreenHint, heightAboveKeyboard, isLowAboveKeyboard, isAccessPage, isOtherSite,
    nameOfDownload, voiceInputProblem,
  };
}
