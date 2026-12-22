'use strict';

const PREVIEW_LANGUAGES = {
  html: 'html', htm: 'html', xhtml: 'html', svg: 'svg',
  jsx: 'react', tsx: 'react', react: 'react',
  mermaid: 'mermaid', dot: 'dot', graphviz: 'dot',
};
const SNIFFED_LANGUAGES = ['', 'xml', 'markup'];
const PREVIEW_RUNNABLE = ['html', 'svg'];
const PREVIEW_MISSING = {
  react: 'React previews cannot run: starfire does not ship React, ReactDOM or a JSX compiler.',
  mermaid: 'Mermaid diagrams cannot run: starfire does not ship Mermaid.',
  dot: 'Graphviz diagrams cannot run: starfire does not ship a Graphviz renderer.',
};
const PREVIEW_READY = 'starfire-preview-ready';
const PREVIEW_RUN = 'starfire-preview-run';
const PREVIEW_ALIVE = 'starfire-preview-alive';
const PREVIEW_OFFLINE_NOTE = 'Running isolated. This code cannot see your chat or your account, but it may still contact the internet ' +
  'and devices in your home network.';
const PREVIEW_ONLINE_NOTE = 'Running with network access. This code cannot see your chat or your account, but it can send and load ' +
  'data over https.';
const PREVIEW_USE_HINT = 'Click the preview or press Use the preview to work in it. It starts again when you go back to the page. ' +
  'While you use it, it can replace what is on your clipboard.';
const PREVIEW_RUNS_IN_USE = 'This browser or app version would let a preview take the keyboard, so it runs only while you use it. ' +
  'Press Use the preview to run it.';
const PREVIEW_NETWORK_REACH = 'Allowing the network also lets the code reach this computer, devices in your home network and starfire ' +
  'itself, without your sign-in.';
const SVG_PAGE_HEAD = '<!DOCTYPE html><meta charset="utf-8"><style>html,body{margin:0;height:100%}' +
  'body{display:flex;align-items:center;justify-content:center}svg{max-width:100%;max-height:100%}</style>';

function sealPreviewRealm() {
  const call = Function.prototype.call.bind(Function.prototype.call);
  const Observer = MutationObserver;
  const observe = Observer.prototype.observe;
  const remove = Element.prototype.remove;
  const attach = Element.prototype.attachShadow;
  const insert = Element.prototype.insertAdjacentHTML;
  const assign = Object.assign;
  const watch = (root, find) => {
    const observer = new Observer(() => {
      let frame;
      while ((frame = call(find, root, 'iframe,frame'))) call(remove, frame);
    });
    call(observe, observer, root, { childList: true, subtree: true });
  };
  watch(document, Document.prototype.querySelector);
  Element.prototype.attachShadow = function (options) {
    const root = call(attach, this, assign({}, options, { clonable: false }));
    watch(root, DocumentFragment.prototype.querySelector);
    return root;
  };
  const writeBesideScript = (...parts) => {
    const script = document.currentScript;
    const inBody = script && document.body && document.body.contains(script);
    call(insert, inBody ? script : document.body || document.documentElement, inBody ? 'beforebegin' : 'beforeend', parts.join(''));
  };
  Document.prototype.write = writeBesideScript;
  Document.prototype.writeln = (...parts) => writeBesideScript(...parts, '\n');
  for (const name of ['alert', 'confirm', 'prompt', 'print', 'open', 'focus', 'blur']) window[name] = () => null;
  History.prototype.pushState = History.prototype.replaceState;
  delete window.RTCPeerConnection;
  delete window.webkitRTCPeerConnection;
  for (const owner of [Element.prototype, ShadowRoot.prototype, Document]) {
    for (const name of Object.getOwnPropertyNames(owner)) {
      if (name.endsWith('HTMLUnsafe')) delete owner[name];
    }
  }
  document.currentScript.remove();
}

const PREVIEW_OFFLINE_GUARD = `<script>(${sealPreviewRealm})();</script>`;

function previewKind(lang, code) {
  const name = String(lang || '').toLowerCase();
  if (Object.hasOwn(PREVIEW_LANGUAGES, name)) return PREVIEW_LANGUAGES[name];
  if (!SNIFFED_LANGUAGES.includes(name)) return null;
  const start = String(code || '').replace(/^(\s|<\?xml[^>]*>|<!--[\s\S]*?-->|<!doctype svg[^>]*>)+/i, '');
  if (/^<svg[\s/>]/i.test(start)) return 'svg';
  return /^(<!doctype html|<html[\s>])/i.test(start) ? 'html' : null;
}

function previewRuns(kind) {
  return PREVIEW_RUNNABLE.includes(kind);
}

function previewDocument(kind, code, network) {
  const guard = network ? '' : PREVIEW_OFFLINE_GUARD;
  const body = network ? code : code.replace(/shadowrootmode/gi, 'data-shadowrootmode')
    .replace(/<link\b[^>]*>/gi, tag => tag.replace(/preconnect|dns-prefetch/gi, 'blocked'));
  if (kind === 'svg') return SVG_PAGE_HEAD + guard + body;
  const doctype = (body.match(/^\s*<!doctype[^>]*>/i) || [''])[0];
  return doctype + guard + body.slice(doctype.length);
}

function previewFrameUrl(network) {
  return network ? '/preview-frame?network=on' : '/preview-frame';
}

function isPreviewMessage(event, frameWindow, type) {
  return !!frameWindow && event.source === frameWindow && event.origin === 'null' &&
    !!event.data && event.data.type === type;
}

function fencedBlock(lang, code) {
  const runs = code.match(/`{3,}/g) || [];
  const fence = '`'.repeat(Math.max(3, ...runs.map(run => run.length + 1)));
  return `${fence}${lang}\n${code.replace(/\n+$/, '')}\n${fence}`;
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = {
    previewKind, previewRuns, previewDocument, previewFrameUrl, isPreviewMessage, fencedBlock,
    PREVIEW_MISSING, PREVIEW_OFFLINE_NOTE, PREVIEW_ONLINE_NOTE, PREVIEW_OFFLINE_GUARD, PREVIEW_READY, PREVIEW_RUN, PREVIEW_ALIVE,
  };
}
