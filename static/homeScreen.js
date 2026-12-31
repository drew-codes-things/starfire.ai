'use strict';

const PHONE = phoneKind(navigator);
const IN_INSTALLED_APP = isInstalledApp(window);
const IN_IPHONE_APP = PHONE === 'apple' && IN_INSTALLED_APP;
const HINT_SHOWN_KEY = 'sf_home_screen_hint';
const KEPT_FILES_PREFIX = 'starfire-';
const OFFLINE_PAGE = '/offline.html';
const PAGES_THAT_DO_NOT_SCROLL = '.app, .arty-cli-live';

let installQuestion = null;
let accessCheck = null;

async function forgetKeptFiles() {
  if (!window.caches) return;
  const names = await caches.keys();
  await Promise.all(names.filter(name => name.startsWith(KEPT_FILES_PREFIX)).map(name => caches.delete(name)));
}

async function forgetFilesOfTheChatPage() {
  if (!window.caches) return;
  const filesOfThisPage = [...document.querySelectorAll('script[src], link[rel="stylesheet"], img[src]')].map(part => part.src || part.href);
  const isNeededSignedOut = address => filesOfThisPage.includes(address) || new URL(address).pathname === OFFLINE_PAGE;
  const names = await caches.keys();
  await Promise.all(names.filter(name => name.startsWith(KEPT_FILES_PREFIX)).map(async name => {
    const kept = await caches.open(name);
    const requests = await kept.keys();
    await Promise.all(requests.filter(({ url }) => !isNeededSignedOut(url)).map(request => kept.delete(request)));
  }));
}

async function setUpServiceWorker() {
  if (!navigator.serviceWorker) return;
  const wanted = document.querySelector('meta[name="service-worker"]');
  if (wanted && PHONE) {
    await navigator.serviceWorker.register(wanted.content, { updateViaCache: 'none' });
  } else if (!wanted) {
    const registration = await navigator.serviceWorker.getRegistration('/');
    if (registration) await registration.unregister();
    await forgetKeptFiles();
  }
}

function fitAboveKeyboard() {
  const root = document.documentElement;
  const height = heightAboveKeyboard(root.clientHeight, window.visualViewport);
  root.classList.toggle('keyboard-open', height > 0);
  root.classList.toggle('low-above-keyboard', isLowAboveKeyboard(height));
  if (!height) {
    root.style.removeProperty('--page-height');
    return;
  }
  root.style.setProperty('--page-height', `${height}px`);
  if (window.visualViewport.scale === 1 && document.querySelector(PAGES_THAT_DO_NOT_SCROLL)) window.scrollTo(0, 0);
}

function openOtherSitesOutside(event) {
  const link = event.target.closest ? event.target.closest('a[href]') : null;
  if (!link || link.target || !isOtherSite(link.href, window.location.origin)) return;
  link.target = '_blank';
  link.relList.add('noopener');
}

function openPicture(address, name) {
  if (!IN_INSTALLED_APP) {
    window.open(address, '_blank', 'noopener');
    return;
  }
  const view = document.createElement('dialog');
  view.className = 'picture-view';
  view.setAttribute('aria-label', name);
  const picture = Object.assign(document.createElement('img'), { src: address, alt: name });
  const close = Object.assign(document.createElement('button'), { type: 'button', className: 'btn send', textContent: 'Close' });
  close.onclick = () => view.close();
  view.onclose = () => view.remove();
  view.append(picture, close);
  document.body.appendChild(view);
  view.showModal();
}

async function shareFile(blob, name) {
  const file = new File([blob], name, { type: blob.type });
  if (!navigator.canShare || !navigator.canShare({ files: [file] })) {
    saveByLink(blob, name);
    return;
  }
  try {
    await navigator.share({ files: [file] });
  } catch (error) {
    if (error.name !== 'AbortError') showToast(`Could not save ${name}: ${error.message}`, 'error');
  }
}

async function shareAddress(address, name = '') {
  showToast('Getting the file…');
  try {
    const response = await fetch(address);
    if (!response.ok) {
      const { detail } = await response.json().catch(() => ({}));
      throw new Error(detail || `the server answered ${response.status}`);
    }
    const blob = await response.blob();
    const fileName = name || nameOfDownload(response.headers.get('Content-Disposition'), address);
    if (await showDialog({ title: 'Save this file?', text: fileName, okLabel: 'Save' })) await shareFile(blob, fileName);
  } catch (error) {
    showToast(`Could not download the file: ${error.message}`, 'error');
  }
}

function saveLinkedFile(event) {
  const link = event.target.closest ? event.target.closest('a[download]') : null;
  if (!link || isOtherSite(link.href, window.location.origin)) return;
  event.preventDefault();
  shareAddress(link.href, link.download);
}

function tellAboutVoiceInput(error) {
  const problem = voiceInputProblem(error, PHONE);
  if (problem) showToast(problem, 'error');
}

function showAccessButton() {
  if (document.getElementById('accessBanner')) return;
  const offline = document.getElementById('offlineBanner');
  if (offline) offline.hidden = true;
  const banner = document.createElement('div');
  banner.id = 'accessBanner';
  banner.className = 'access-banner';
  banner.setAttribute('role', 'alert');
  const text = document.createElement('span');
  text.textContent = 'The sign-in page in front of starfire wants you to sign in again.';
  const open = Object.assign(document.createElement('button'), { type: 'button', className: 'btn send', textContent: 'Open the sign-in' });
  open.onclick = () => window.location.reload();
  banner.append(text, open);
  document.body.appendChild(banner);
}

function hideAccessButton() {
  const banner = document.getElementById('accessBanner');
  if (banner) banner.remove();
}

async function lookForAccessPage(plainFetch) {
  const response = await plainFetch('/api/health', { redirect: 'manual', cache: 'no-store' });
  const { type, status } = response;
  if (isAccessPage({ type, status, contentType: response.headers.get('Content-Type') })) showAccessButton();
}

function watchForAccessPage() {
  const plainFetch = window.fetch.bind(window);
  window.fetch = async (input, init) => {
    const address = new URL(typeof input === 'string' ? input : input.url || input, window.location.href);
    try {
      const response = await plainFetch(input, init);
      if (address.origin === window.location.origin && response.ok) hideAccessButton();
      return response;
    } catch (error) {
      if (error.name !== 'AbortError' && address.origin === window.location.origin) {
        accessCheck = accessCheck || lookForAccessPage(plainFetch)
          .catch(problem => console.warn('starfire cannot be reached', problem))
          .finally(() => { accessCheck = null; });
      }
      throw error;
    }
  };
}

function hintWasShown() {
  try {
    return localStorage.getItem(HINT_SHOWN_KEY) === '1';
  } catch {
    return true;
  }
}

function rememberHintWasShown() {
  try {
    localStorage.setItem(HINT_SHOWN_KEY, '1');
    return true;
  } catch {
    return false;
  }
}

function hideHomeScreenHelp() {
  for (const id of ['homeScreenHint', 'homeScreenCard']) document.getElementById(id).hidden = true;
}

async function askToInstall() {
  const question = installQuestion;
  installQuestion = null;
  showHomeScreenHelp();
  document.getElementById('homeScreenHint').hidden = true;
  await question.prompt();
}

function showHomeScreenHelp() {
  const steps = homeScreenSteps({ phone: PHONE, installed: IN_INSTALLED_APP });
  if (!steps) return;
  document.getElementById('homeScreenCard').hidden = false;
  document.getElementById('homeScreenSteps').textContent = steps;
  document.getElementById('homeScreenHintText').textContent = installQuestion ? 'starfire can be an app on this phone.' : `Use starfire as an app: ${steps}`;
  document.querySelectorAll('[data-home-screen-add]').forEach(button => { button.hidden = !installQuestion; });
  if (!showsHomeScreenHint({ phone: PHONE, installed: IN_INSTALLED_APP, wasShown: hintWasShown(), canAsk: !!installQuestion })) return;
  document.getElementById('homeScreenHint').hidden = !rememberHintWasShown();
}

function keepInstallQuestion(event) {
  event.preventDefault();
  installQuestion = event;
  showHomeScreenHelp();
}

function setUpHomeScreenHelp() {
  if (!PHONE || IN_INSTALLED_APP || !document.getElementById('homeScreenHint')) return;
  document.querySelectorAll('[data-home-screen-add]').forEach(button => { button.onclick = askToInstall; });
  document.getElementById('homeScreenHintClose').onclick = () => { document.getElementById('homeScreenHint').hidden = true; };
  if (PHONE === 'android') window.addEventListener('beforeinstallprompt', keepInstallQuestion);
  window.addEventListener('appinstalled', hideHomeScreenHelp);
  showHomeScreenHelp();
}

window.phoneFeatures = {
  soundNeedsTap: PHONE === 'apple',
  shareFile: IN_IPHONE_APP ? shareFile : null,
  shareAddress: IN_IPHONE_APP ? shareAddress : null,
};
watchForAccessPage();
setUpHomeScreenHelp();
if (PHONE && window.visualViewport) {
  for (const change of ['resize', 'scroll']) window.visualViewport.addEventListener(change, fitAboveKeyboard);
}
if (IN_INSTALLED_APP) document.addEventListener('click', openOtherSitesOutside, true);
if (IN_IPHONE_APP) document.addEventListener('click', saveLinkedFile);
setUpServiceWorker()
  .then(() => (document.getElementById('loginForm') ? forgetFilesOfTheChatPage() : null))
  .catch(error => console.warn('starfire could not set up its offline page', error));
