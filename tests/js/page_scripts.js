'use strict';

const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const STATIC_DIR = path.join(__dirname, '..', '..', 'static');
const { releasingOnFailure, failedRequest, failedReply, plainFailure } = require(path.join(STATIC_DIR, 'uiLogic.js'));

class PageElement {
  constructor(tag = 'div') {
    this.tag = tag;
    this.childNodes = [];
    this.attributes = {};
    this.listeners = {};
    this.dataset = {};
    this.style = {};
    this.className = '';
    this.textContent = '';
    this.value = '';
    this.selectedOptions = [];
    this.classList = { add() {}, remove() {}, toggle() {}, contains: () => false };
  }

  appendChild(child) { child.remove(); child.parent = this; this.childNodes.push(child); return child; }
  append(...children) { children.forEach(child => this.appendChild(child)); }
  insertBefore(child) { return this.appendChild(child); }
  remove() {
    if (this.parent) this.parent.childNodes = this.parent.childNodes.filter(node => node !== this);
    this.parent = null;
  }
  setAttribute(name, value) { this.attributes[name] = value; }
  addEventListener(name, listener) { this.listeners[name] = listener; }
  focus() {}
  all() { return [this, ...this.childNodes.flatMap(child => child.all())]; }
  texts() { return this.all().map(node => node.textContent).filter(Boolean); }
  querySelector(selector) { return this.all().find(node => `.${node.className}` === selector) || null; }
  set innerHTML(value) { this.childNodes = []; this.html = value; }
  get innerHTML() { return this.html || ''; }
}

function newPage(overrides = {}) {
  const output = new PageElement();
  const named = { output };
  const els = new Proxy(named, { get: (target, name) => (target[name] ||= new PageElement()) });
  const line = text => { const element = new PageElement('p'); element.textContent = text; output.appendChild(element); };
  const nothing = () => {};
  const page = {
    console, setTimeout, clearTimeout, URL, Date, performance, crypto: globalThis.crypto, TextDecoder,
    document: { createElement: tag => new PageElement(tag), addEventListener: nothing, activeElement: null, body: new PageElement() },
    localStorage: { getItem: () => null, setItem: nothing, removeItem: nothing },
    els, $: () => null,
    messages: [], models: [], busy: false, currentTurn: null, currentSessionId: 'chat-1', leavingPage: false,
    activeSpeaker: null, sideChat: null, prefs: {},
    isTemporaryChat: () => false, temporaryChatField: () => ({}), endTemporaryChat: nothing, setWhetherTypedTextComesBack: nothing,
    printLine: line,
    rerenderAll() { output.innerHTML = ''; page.messages.forEach(message => line(message.content)); },
    rerenderInPlace() { page.rerenderAll(); }, scrollToNewest: nothing, followTheEnd: nothing, keepThePlaceOfAReaderAbove: nothing,
    refreshSidebar: nothing, onChatChanged: nothing, currentChatControls: () => ({}), closeSettings: nothing,
    showSessionControls: nothing, showModelChoice: nothing, offersArty: () => false, modelIsArty: model => model.is_arty === true, isAutoChoice: () => false,
    removedAnswers: new Set(), addKeptAnswers: () => false, currentProjectId: () => '', takePendingFolderId: () => '', chosenFolderId: () => '',
    releasingOnFailure, failedRequest, failedReply, plainFailure, printFailure: line, citedSources: () => [], linkCitations: nothing, showSavedSteps: nothing,
    showLiveSteps: () => ({ take: nothing, takeFolderStep: nothing, moveInto: nothing, record: () => null, end: nothing }), closePreview: nothing, toolsSwitchedOnHere: new Set(),
    ...overrides,
  };
  page.window = { addEventListener: (name, listener) => { page.windowListeners[name] = listener; } };
  page.windowListeners = {};
  page.output = output;
  vm.createContext(page);
  page.load = (...files) => files.forEach(file =>
    vm.runInContext(fs.readFileSync(path.join(STATIC_DIR, file), 'utf8'), page, { filename: file }));
  return page;
}

module.exports = { PageElement, newPage };
