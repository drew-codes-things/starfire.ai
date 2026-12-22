'use strict';

const CITATION_PATTERN = /\[(\d{1,3}(?:\s*,\s*\d{1,3})*)\]/g;
const CITATION_SKIPPED_TAGS = new Set(['A', 'BUTTON', 'CODE', 'PRE']);
const CITATION_KINDS = new Set(['document', 'web', 'snippet']);
const AS_IT_WAS = 'Below is the passage cited, as it was then.';
const PAGE_STATUS = {
  same: 'The page still contains this passage.',
  changed: 'The page has changed since the reply was written. ' + AS_IT_WAS,
  gone: 'The page has been removed since the reply was written. ' + AS_IT_WAS,
  unreachable: 'The page could not be checked, so it may have changed. ' + AS_IT_WAS,
};
const SNIPPET_STATUS = 'This is the search result summary the reply was given. The page itself was not read.';
const DOCUMENT_GONE = 'This document has been deleted, or it does not belong to this account. ' + AS_IT_WAS;
const DOCUMENT_CHANGED = 'This source has changed since the reply was written. ' + AS_IT_WAS;
const NO_POSITION = 'The position of this passage in the document was not recorded. ' + AS_IT_WAS;

function usableSources(sources) {
  return new Map((Array.isArray(sources) ? sources : [])
    .filter(s => s && Number.isInteger(s.n) && s.n > 0 && CITATION_KINDS.has(s.kind)
      && typeof s.text === 'string' && typeof s.title === 'string')
    .map(s => [s.n, s]));
}

function citedSources(content, sources) {
  const known = usableSources(sources);
  const cited = new Set();
  for (const found of String(content).matchAll(CITATION_PATTERN)) {
    for (const number of found[1].split(',')) cited.add(Number(number));
  }
  return [...known.values()].filter(s => cited.has(s.n));
}

function citationParts(text, known) {
  const parts = [];
  let done = 0;
  for (const found of text.matchAll(CITATION_PATTERN)) {
    const numbers = found[1].split(',').map(Number);
    if (!numbers.every(n => known.has(n))) continue;
    parts.push(text.slice(done, found.index), ...numbers.map(n => known.get(n)));
    done = found.index + found[0].length;
  }
  if (done) parts.push(text.slice(done));
  return parts.filter(part => part !== '');
}

function sourceLabel(source) {
  const page = Number.isInteger(source.page) ? `, page ${source.page}` : '';
  return `Source ${source.n}: ${source.title || 'untitled'}${page}`;
}

function webAddress(url) {
  return typeof url === 'string' && /^https?:\/\//i.test(url) ? url : null;
}

function citationButton(source) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'cite';
  button.textContent = `[${source.n}]`;
  button.title = sourceLabel(source);
  button.setAttribute('aria-label', sourceLabel(source));
  button.setAttribute('aria-haspopup', 'dialog');
  button.onclick = () => openCitation(source, button);
  return button;
}

function linkTextNode(node, known) {
  const parts = citationParts(node.textContent, known);
  if (!parts.length) return;
  node.replaceWith(...parts.map(part => typeof part === 'string' ? document.createTextNode(part) : citationButton(part)));
}

function linkWithin(element, known) {
  for (const node of [...element.childNodes]) {
    if (node.nodeType === 3) linkTextNode(node, known);
    else if (node.nodeType === 1 && !CITATION_SKIPPED_TAGS.has(node.tagName)) linkWithin(node, known);
  }
}

function linkCitations(container, sources) {
  const known = usableSources(sources);
  if (known.size) linkWithin(container, known);
}

let citationPanel = null;
let citationRequest = 0;

function citationElement(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function closeCitation() {
  citationRequest += 1;
  citationPanel.overlay.hidden = true;
  citationPanel.body.replaceChildren();
}

function buildCitationPanel() {
  const overlay = citationElement('div', 'modal-overlay');
  overlay.id = 'citationModal';
  overlay.hidden = true;
  const modal = citationElement('div', 'modal cite-modal');
  modal.tabIndex = -1;
  modal.setAttribute('role', 'dialog');
  modal.setAttribute('aria-modal', 'true');
  modal.setAttribute('aria-labelledby', 'citationTitle');
  const header = citationElement('div', 'modal-header');
  const title = citationElement('span');
  title.id = 'citationTitle';
  const close = citationElement('button', 'btn ghost', 'close');
  close.type = 'button';
  close.onclick = closeCitation;
  header.append(title, close);
  const body = citationElement('div', 'modal-body');
  modal.append(header, body);
  overlay.append(modal);
  overlay.onclick = event => { if (event.target === overlay) closeCitation(); };
  overlay.onkeydown = event => {
    if (event.key !== 'Escape') return;
    event.preventDefault();
    closeCitation();
  };
  document.body.appendChild(overlay);
  return { overlay, title, close, body };
}

function externalLink(href, text) {
  const link = citationElement('a', 'cite-link', text);
  link.href = href;
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  return link;
}

function passageView(text, before = '', after = '') {
  const view = citationElement('div', 'cite-passage');
  view.append(citationElement('span', 'cite-around', before), citationElement('mark', '', text), citationElement('span', 'cite-around', after));
  return view;
}

function showPassage(status, message, text, before, after) {
  status.textContent = message;
  const view = passageView(text, before, after);
  status.after(view);
  view.querySelector('mark').scrollIntoView({ block: 'center' });
}

function documentAddress(source) {
  return `${documentsUrl(source.project_id)}/${encodeURIComponent(source.document_id)}`;
}

function showPdf(source, page) {
  const address = `${documentAddress(source)}/file#page=${page}`;
  const frame = citationElement('iframe', 'cite-pdf');
  frame.title = `${source.title}, page ${page}`;
  frame.src = address;
  citationPanel.body.append(externalLink(address, `Open PDF at page ${page}`), frame);
}

async function fetchPassage(source) {
  const range = Number.isInteger(source.start) && Number.isInteger(source.end)
    ? `?start=${source.start}&end=${source.end}` : '';
  const response = await fetch(`${documentAddress(source)}/passage${range}`);
  if (response.status === 404) return null;
  if (!response.ok) throw new Error('server error ' + response.status);
  return response.json();
}

async function showDocumentSource(source, status, request) {
  const held = await fetchPassage(source);
  if (request !== citationRequest) return;
  if (!held) return showPassage(status, DOCUMENT_GONE, source.text);
  if (!Number.isInteger(source.start)) return showPassage(status, NO_POSITION, source.text);
  if (held.text !== source.text) return showPassage(status, DOCUMENT_CHANGED, source.text);
  const where = held.pdf ? `The passage cited is highlighted below, from page ${held.page}.` : 'The passage cited is highlighted below.';
  showPassage(status, where, held.text, held.before, held.after);
  if (held.pdf) showPdf(source, held.page);
}

async function showWebSource(source, status, request) {
  const url = webAddress(source.url);
  if (url) citationPanel.body.append(externalLink(url, 'Open the web page'));
  if (source.kind === 'snippet' || !url) return showPassage(status, source.kind === 'snippet' ? SNIPPET_STATUS : PAGE_STATUS.unreachable, source.text);
  const response = await fetch('/api/citations/check-page', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ url, text: source.text }),
  });
  if (!response.ok) throw new Error('server error ' + response.status);
  const { status: found } = await response.json();
  if (request !== citationRequest) return;
  showPassage(status, PAGE_STATUS[found] || PAGE_STATUS.unreachable, source.text);
}

async function openCitation(source, opener) {
  if (!citationPanel) citationPanel = buildCitationPanel();
  const request = ++citationRequest;
  const status = citationElement('p', 'cite-status', 'Checking the source…');
  status.setAttribute('role', 'status');
  citationPanel.title.textContent = sourceLabel(source);
  citationPanel.body.replaceChildren(status);
  opener.focus();
  citationPanel.overlay.hidden = false;
  citationPanel.close.focus();
  try {
    await (source.kind === 'document' ? showDocumentSource : showWebSource)(source, status, request);
  } catch (error) {
    if (request === citationRequest) showPassage(status, `The source could not be checked (${error.message}). ${AS_IT_WAS}`, source.text);
  }
}

if (typeof document !== 'undefined' && document.body) {
  citationPanel = buildCitationPanel();
}

if (typeof module !== 'undefined') {
  module.exports = { citedSources, citationParts, usableSources, sourceLabel, webAddress, linkCitations, openCitation };
}
