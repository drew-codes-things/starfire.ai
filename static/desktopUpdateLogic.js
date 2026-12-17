'use strict';

const DESKTOP_UPDATE_FIRST_CHECK_MS = 5000;
const DESKTOP_UPDATE_EVERY_MS = 24 * 60 * 60 * 1000;
const DESKTOP_UPDATE_DISMISSED_KEY = 'sf_desktop_update_dismissed';
const DESKTOP_RELEASE_PAGE = 'https://github.com/drew-codes-things/starfire.ai/releases/tag/desktop-v';
const DESKTOP_PLATFORMS = new Set(['darwin', 'win32', 'linux']);
const DESKTOP_ARCHITECTURES = new Set(['x64', 'arm64', 'ia32', 'arm']);
const DESKTOP_APPIMAGE_ARCHITECTURES = { x64: ['x86_64', 'x64'], arm64: ['arm64', 'aarch64'] };
const DESKTOP_ASSET_VERSION = '(\\d{1,6}(?:\\.\\d{1,6}){0,3})';
const DESKTOP_VERSION_TEXT = /^(?:desktop-)?v?(\d{1,6}(?:\.\d{1,6}){0,3})$/;

function desktopVersionParts(text) {
  if (typeof text !== 'string') return null;
  const match = DESKTOP_VERSION_TEXT.exec(text);
  return match ? match[1].split('.').map(Number) : null;
}

function isNewerDesktopVersion(latest, current) {
  const latestParts = desktopVersionParts(latest);
  const currentParts = desktopVersionParts(current);
  if (!latestParts || !currentParts) return false;
  for (let index = 0; index < Math.max(latestParts.length, currentParts.length); index += 1) {
    const difference = (latestParts[index] || 0) - (currentParts[index] || 0);
    if (difference !== 0) return difference > 0;
  }
  return false;
}

function desktopAppVersion(win) {
  const desktopApp = win ? win.starfireDesktopApp : null;
  const version = desktopApp ? desktopApp.version : null;
  return desktopVersionParts(version) ? version : '';
}

function desktopAppTarget(win) {
  const desktopApp = win ? win.starfireDesktopApp : null;
  if (!desktopApp || !DESKTOP_PLATFORMS.has(desktopApp.platform)) return null;
  if (!DESKTOP_ARCHITECTURES.has(desktopApp.arch)) return null;
  return { platform: desktopApp.platform, arch: desktopApp.arch };
}

function desktopAssetPattern(target) {
  if (target.platform === 'darwin') return new RegExp(`^starfire-${DESKTOP_ASSET_VERSION}-${target.arch}(?:\\.dmg|-mac\\.zip)$`);
  if (target.platform === 'win32') return new RegExp(`^starfire-Setup-${DESKTOP_ASSET_VERSION}\\.exe$`);
  const names = DESKTOP_APPIMAGE_ARCHITECTURES[target.arch] || [];
  return new RegExp(`^starfire-${DESKTOP_ASSET_VERSION}-(?:${names.join('|')})\\.AppImage$`);
}

function hasBuildFor(answer, target) {
  if (!target) return true;
  if (!Array.isArray(answer.assets)) return false;
  const pattern = desktopAssetPattern(target);
  return answer.assets.some((name) => {
    const found = typeof name === 'string' ? pattern.exec(name) : null;
    return found !== null && found[1] === answer.version;
  });
}

function isDesktopReleasePage(url, version) {
  return typeof url === 'string' && url === DESKTOP_RELEASE_PAGE + version;
}

function desktopUpdateToShow(answer, currentVersion, dismissedVersion, target) {
  if (!answer || answer.check !== true || !isNewerDesktopVersion(answer.version, currentVersion)) return null;
  if (!isDesktopReleasePage(answer.url, answer.version) || answer.version === dismissedVersion) return null;
  if (!hasBuildFor(answer, target)) return null;
  return { version: answer.version, url: answer.url };
}

function readDismissedVersion(storage) {
  try {
    return storage.getItem(DESKTOP_UPDATE_DISMISSED_KEY) || '';
  } catch (_) {
    return '';
  }
}

function saveDismissedVersion(storage, version) {
  try {
    storage.setItem(DESKTOP_UPDATE_DISMISSED_KEY, version);
  } catch (_) {
    return false;
  }
  return true;
}

function createDesktopUpdateNotice({ document, writeDismissed }) {
  let notice = null;
  let shownVersion = '';

  function build() {
    const box = document.getElementById('toasts');
    if (!box) return null;
    const element = document.createElement('div');
    element.className = 'toast desktop-update';
    element.setAttribute('role', 'status');
    const text = document.createElement('span');
    const link = document.createElement('a');
    link.setAttribute('target', '_blank');
    link.setAttribute('rel', 'noopener noreferrer');
    link.textContent = 'Open the release page';
    const dismiss = document.createElement('button');
    dismiss.setAttribute('type', 'button');
    dismiss.className = 'desktop-update-dismiss';
    dismiss.textContent = 'Dismiss';
    dismiss.addEventListener('click', () => {
      writeDismissed(shownVersion);
      hide();
    });
    element.append(text, link, dismiss);
    box.appendChild(element);
    return { element, text, link };
  }

  function hide() {
    if (notice) notice.element.remove();
    notice = null;
  }

  function show(update) {
    if (!notice) notice = build();
    if (!notice) return;
    shownVersion = update.version;
    notice.text.textContent = `Version ${update.version} is available`;
    notice.link.setAttribute('href', update.url);
  }

  return { show };
}

async function checkDesktopUpdate({ fetchLatest, currentVersion, target, storage, notice, log }) {
  try {
    const update = desktopUpdateToShow(await fetchLatest(), currentVersion, readDismissedVersion(storage), target);
    if (update) notice.show(update);
    return update;
  } catch (error) {
    log(`Could not check for a new starfire Desktop: ${error && error.message ? error.message : error}`);
    return null;
  }
}

function startDesktopUpdateCheck({ win, document, fetchLatest, storage, timers, log }) {
  const currentVersion = desktopAppVersion(win);
  const target = desktopAppTarget(win);
  if (!currentVersion) return false;
  const notice = createDesktopUpdateNotice({ document, writeDismissed: (version) => saveDismissedVersion(storage, version) });
  const check = () => checkDesktopUpdate({ fetchLatest, currentVersion, target, storage, notice, log });
  timers.setTimeout(check, DESKTOP_UPDATE_FIRST_CHECK_MS);
  timers.setInterval(check, DESKTOP_UPDATE_EVERY_MS);
  return true;
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = {
    DESKTOP_UPDATE_FIRST_CHECK_MS, DESKTOP_UPDATE_EVERY_MS, DESKTOP_UPDATE_DISMISSED_KEY,
    isNewerDesktopVersion, desktopAppVersion, desktopAppTarget, desktopUpdateToShow, createDesktopUpdateNotice, startDesktopUpdateCheck,
  };
}
