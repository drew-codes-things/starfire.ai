'use strict';

const KEY_THAT_HELD_TEMPORARY_CHATS = 'sf_draft_messages';

function saveDraft() {
  if (isTemporaryChat()) return;
  try { localStorage.setItem(UNSAVED_CHAT_KEY, JSON.stringify(messages)); } catch (_) {}
}

function openChat() {
  return {
    messages, sessionId: currentSessionId, isTemporary: isTemporaryChat(), project_id: currentProjectId(), sideChat,
    folderId: chosenFolderId(),
  };
}

function isShown(chat) {
  return messages === chat.messages;
}

function modelAndControls() {
  const model = currentModel();
  return { endpoint_id: model ? model.endpoint_id : '', model: model ? model.id : '', ...currentChatControls() };
}

async function persistSession(chat = openChat()) {
  if (chat.isTemporary) return;
  const chosenHere = isShown(chat) ? modelAndControls() : {};
  const isNewSession = !chat.sessionId;
  const folderId = isNewSession ? chat.folderId : '';
  try {
    if (isNewSession) {
      const r = await fetch('/api/chat/sessions', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ title: (chat.messages[0]?.content || 'New chat').slice(0, 60), project_id: chat.project_id }),
      });
      if (!r.ok) throw new Error('the chat was not made');
      const session = await r.json();
      chat.sessionId = session.id;
      if (isShown(chat)) {
        currentSessionId = session.id;
        try { localStorage.setItem('sf_current_session', currentSessionId); } catch (_) {}
        onChatChanged();
      }
    }
    const removed = [...removedAnswers];
    const r = await fetch('/api/chat/sessions/' + chat.sessionId, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        messages: chat.messages, removed_answers: removed, ...chosenHere,
        ...(folderId ? { folder_id: folderId } : {}),
      }),
    });
    if (r.status === 409) {
      if (isShown(chat)) setTimeout(showRefusedSave, 0);
      return;
    }
    if (isShown(chat)) {
      try { localStorage.removeItem(UNSAVED_CHAT_KEY); } catch (_) {}
    }
    refreshSidebar();
    if (!r.ok) return;
    removed.forEach(id => removedAnswers.delete(id));
    const { kept_answers: kept } = await r.json();
    if (addKeptAnswers(chat.messages, kept) && isShown(chat)) rerenderInPlace();
  } catch (_) {}
}

async function restoreSession() {
  try { localStorage.removeItem(KEY_THAT_HELD_TEMPORARY_CHATS); } catch (_) {}
  if (currentSessionId) {
    try {
      const r = await fetch('/api/chat/sessions/' + currentSessionId);
      if (r.ok) {
        const session = await r.json();
        messages = session.messages || [];
        showSessionControls(session);
        showModelChoice(session);
        rerenderAll();
        onChatChanged();
        followSession(session);
        return;
      }
    } catch (_) {}
  }
  try {
    const draft = JSON.parse(localStorage.getItem(UNSAVED_CHAT_KEY) || 'null');
    if (Array.isArray(draft) && draft.length) {
      messages = draft;
      rerenderAll();
    }
  } catch (_) {}
}

function warmModel(model) {
  if (!model || isAutoModel(model)) return;
  fetch('/api/warm', {
    method:  'POST',
    headers: { 'Content-Type': 'application/json' },
    body:    JSON.stringify({ endpoint_id: model.endpoint_id, model: model.id }),
  }).catch(() => {});
}

function isAutoModel(model) {
  return isAutoChoice(model);
}

function currentModel() {
  const opt = els.modelList.selectedOptions[0];
  if (!opt) return null;
  if (isAutoChoice({ endpoint_id: opt.dataset.endpointId, id: opt.value })) return autoModelEntry();
  return models.find(m => m.endpoint_id === opt.dataset.endpointId && m.id === opt.value) || null;
}

function everydayModel() {
  const pick = autoEverydayModel;
  return pick ? models.find(m => m.endpoint_id === pick.endpoint_id && m.id === pick.model) || null : null;
}

function concreteModel() {
  const model = currentModel();
  return isAutoModel(model) ? everydayModel() : model;
}

function modelOption(m) {
  const opt              = document.createElement('option');
  opt.value              = m.id;
  opt.dataset.endpointId = m.endpoint_id;
  if (isAutoModel(m)) {
    opt.textContent = AUTO_MODEL_NAME + ' - ' + AUTO_MODEL_HINT;
    return opt;
  }
  const label            = window.providerLabel ? window.providerLabel(m.provider) : m.provider;
  opt.textContent        = m.id + (m.size ? ' (' + (m.size / 1073741824).toFixed(1) + ' GB)' : '') + ' - ' + label;
  return opt;
}

async function loadAccountModelChoice() {
  try {
    return await apiJson('/api/model-choice');
  } catch (e) {
    printLine('could not load your model choice, so Auto is used: ' + e.message, 'err');
    return AUTO_CHOICE;
  }
}

async function loadModels({ quiet = false } = {}) {
  if (!quiet) setStatus('loading', 'connecting...');
  try {
    const r                       = await fetch('/api/models');
    const { models: list = [], auto_everyday: everyday = null } = await r.json();
    const shownBefore = currentModel();
    models = list;
    autoEverydayModel = everyday;
    accountModelChoice = await loadAccountModelChoice();
    try { localStorage.removeItem('sf_default_model'); } catch (_) {}

    els.modelList.innerHTML = '';
    if (offersArty(models)) els.modelList.appendChild(modelOption(autoModelEntry()));
    for (const m of models) els.modelList.appendChild(modelOption(m));

    showModelChoice(shownBefore ? choiceOf(shownBefore) : null);
    renderModelPicker();
    if (!messages.length) renderWelcome();

    if (busy) return;
    if (!models.length) {
      setStatus('error', 'no models configured');
      els.input.disabled   = true;
      els.sendBtn.disabled = true;
      return;
    }

    showModelStatus();
    setOffline(false);
    warmModel(currentModel());
    els.input.disabled   = false;
    els.sendBtn.disabled = false;
    if (!quiet) els.input.focus();
  } catch (e) {
    if (quiet) return;
    setStatus('error', 'cannot reach starfire backend');
    setOffline(true);
    printLine('error: ' + e.message, 'err');
  }
}

function assistantMessage(text, model, readUntrusted, record) {
  const message = { role: 'assistant', content: text, model: model.id, endpointId: model.endpoint_id, created: new Date().toISOString(), ...record };
  if (readUntrusted) message.untrustedRead = true;
  return message;
}

function replyAsWritten(message) {
  const text = withoutCutOffNote(message.content);
  return message.plugins ? withoutPluginFooter(message.plugins, text) : text;
}

function sourceSessionId() {
  return (sideChat ? sideChat.mainSessionId : currentSessionId) || '';
}

function apiMessages(list) {
  return withAnswersTold(list).map(m => (m.plugins ? { ...m, content: replyAsWritten(m) } : m)).map(m => {
    const message = { role: m.role, content: m.role === 'assistant' ? withoutCutOffNote(m.content) : m.content };
    if (m.attachments && m.attachments.length) message.attachments = m.attachments.map(a => a.id);
    const sent = sentSeconds(m.created);
    if (sent !== null) message.time = sent;
    return message;
  });
}

async function send(text, overrideModel, extra = {}) {
  if (busy) return;
  const model = overrideModel || currentModel();
  if (!model) return;
  if (isOfflineModel(model) && await refuseOfflineModel(model)) return;

  busy = true;
  return releasingOnFailure(() => sendWhileBusy(text, model, extra), releaseAfterFailure);
}

function releaseAfterFailure(failure) {
  releaseComposer();
  hideArtyWait();
  setStatus('error', 'error');
  printFailure(plainFailure(failure), failure.original);
}

async function sendWhileBusy(text, model, extra) {
  const chat = openChat();
  const turn = beginTurn({ turnId: newTurnId(crypto), isTemporary: chat.isTemporary });
  clearFollowUps();
  showArtyWait(model);
  els.sendBtn.disabled = true;
  els.input.disabled   = true;
  els.stopBtn.hidden    = false;

  const userIdx = messages.length;
  const userMessage = { role: 'user', content: extra.content || text, created: new Date().toISOString() };
  if (extra.content || extra.files) Object.assign(userMessage, { display: text, files: extra.files || [] });
  if (extra.attachments && extra.attachments.length) userMessage.attachments = extra.attachments;
  if (extra.untrusted) userMessage.untrustedRead = true;
  messages.push(userMessage);
  const userRow = appendMessageRow('user', userIdx, null, userMessage.files, userMessage.attachments);
  userRow.content.textContent = text;
  userRow.row.classList.add('fresh');
  addActionButtons('user', userRow.row, userRow.actions, userIdx);
  saveDraft();
  const sentFromComposer = els.input.value.trim() === text;
  if (sentFromComposer) {
    els.input.value = '';
    composerHoldsUntrustedText = composerUndoHoldsUntrustedText = false;
    els.input.style.height = 'auto';
  }

  const startsNewChat = !chat.sessionId && !chat.isTemporary;
  const isInFolder = isFolderOpenHere();
  const answering = isInFolder ? concreteModel() : null;
  const sourceId = sourceSessionId();
  const askedHere = {
    system: els.sysPrompt.value.trim() || undefined,
    options: chatOptions(),
    memory_commands: !isTemporaryChat(),
    project_id: currentProjectId(),
    ...switchedOnToolsField(toolsSwitchedOnHere),
    ...temporaryChatField(),
    ...(chat.isTemporary && extra.attachments ? { temporary_attachments: extra.attachments.map(a => a.id) } : {}),
  };
  await persistSession(chat);
  if (turn.stopped) return endTurnStoppedBeforeReply(model, chat);
  const sessionId = chat.isTemporary ? '' : chat.sessionId || '';
  const aiIdx = chat.messages.length;
  const giveBack = () => {
    const sentAt = messages.indexOf(userMessage);
    if (sentAt < 0) return;
    messages.splice(sentAt, 1);
    rerenderAll();
    if (sentFromComposer && !els.input.value) {
      els.input.value = text;
      composerHoldsUntrustedText = extra.untrusted === true;
      els.input.style.height = Math.min(els.input.scrollHeight, COMPOSER_MAX_HEIGHT_PX) + 'px';
    }
    if (sessionId) persistSession();
  };
  if (isInFolder) {
    const hasPictures = Boolean(extra.attachments && extra.attachments.length);
    await streamReply({
      turn, chat, model: answering, aiIdx, startsNewChat, giveBack,
      open: signal => folderChat.ask({ text: extra.content || text, model: answering, signal, hasPictures }),
    });
    return;
  }
  const desktopScreen = await desktopScreenOffered();
  if (turn.stopped) return endTurnStoppedBeforeReply(model, chat);
  const desktopBrowser = await desktopBrowserOffered();
  if (turn.stopped) return endTurnStoppedBeforeReply(model, chat);
  const desktopControl = await desktopControlForThisChat();
  if (turn.stopped) return endTurnStoppedBeforeReply(model, chat);

  await streamReply({
    turn, chat, model, aiIdx, startsNewChat, giveBack,
    open: signal => fetch('/api/chat_stream', {
      method:  'POST',
      headers: { 'Content-Type': 'application/json' },
      signal,
      body:    JSON.stringify({
        endpoint_id: model.endpoint_id,
        model:       model.id,
        messages:    apiMessages(sideChatContext(chat.sideChat, chat.messages)),
        ...askedHere,
        enabled_mcp_servers: modelHasOwnTools(model) ? [] : [...enabledMcpServers],
        enabled_builtin_tools: modelHasOwnTools(model) ? [] : [...enabledBuiltinTools],
        earlier_untrusted_content: sideChatContext(chat.sideChat, chat.messages).some(m => m.untrustedRead === true),
        names_a_model: true,
        show_steps:  true,
        turn_id:     turn.turnId,
        ...(desktopScreen ? { desktop_screen: true } : {}),
        ...(desktopBrowser ? { desktop_browser: true } : {}),
        ...(desktopControl.offered ? { desktop_control: true } : {}),
        ...(desktopControl.off ? { desktop_control_off: desktopControl.off } : {}),
        ...(sessionId ? { session_id: sessionId, reply_index: aiIdx } : { source_session_id: sourceId }),
      }),
    }),
  });
}

function followRunningReply(running, runningMs = 0) {
  if (busy || !running || running.reply_index !== messages.length) return;
  busy = true;
  els.sendBtn.disabled = true;
  els.input.disabled   = true;
  els.stopBtn.hidden    = false;
  releasingOnFailure(() => showRunningReply(running, runningMs), releaseAfterFailure);
}

async function showRunningReply(running, runningMs) {
  keepThePlaceOfAReaderAbove();
  await streamReply({
    turn: beginTurn({ replyId: running.id }),
    model: currentModel() || autoModelEntry(), aiIdx: running.reply_index, startsNewChat: running.reply_index === 1,
    earlierMs: runningMs,
    open: signal => fetch(`/api/chat/replies/${encodeURIComponent(running.id)}/events`, { signal }),
    giveBack: () => printLine('this reply is no longer kept on the server; ask again', 'err'),
  });
}

async function readReplyFrames(reader, onEvent) {
  const dec = new TextDecoder();
  let buf = '';
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let sep;
    while ((sep = buf.indexOf('\n\n')) >= 0) {
      const frame = buf.slice(0, sep);
      buf = buf.slice(sep + 2);
      const line = frame.trim();
      if (!line.startsWith('data:')) continue;
      try {
        onEvent(JSON.parse(line.slice(5).trim()));
      } catch (_) {}
    }
  }
}

function showToolResult(toolResult, liveSteps) {
  const toolName = toolResult.name;
  if (toolName === 'ask_user') return;
  if (toolResult.failure) {
    printFailure(toolResult.failure, toolResult.error_detail);
  } else if (toolName === 'edit_file') {
    renderDiffCard(toolResult.result);
  } else if (toolName === 'generate_image' || toolName === 'generate_audio' || toolName === 'generate_document' || toolName === 'find_image') {
    renderGeneratedFileCard(toolName, toolResult.result);
  } else if (toolName === 'generate_video') {
    renderGeneratedVideoCard(toolResult.result);
  } else if (toolName === 'run_shell') {
    renderShellResultCard(toolResult.result);
  } else if (liveSteps.record()) {
    liveSteps.endTool(shortReason(toolOutcome(toolResult.result).reason));
  } else {
    const outcome = toolOutcomeLine(toolName, toolResult.result);
    printLine(outcome.text, outcome.cls);
  }
}

function pickedModel(choice) {
  return models.find(m => m.endpoint_id === choice.endpoint_id && m.id === choice.model)
    || { id: choice.model, endpoint_id: choice.endpoint_id, provider: '' };
}

function beginTurn(ids) {
  currentTurn = createReplyTurn({ ...ids, post: fetch });
  return currentTurn;
}

function releaseComposer() {
  busy                   = false;
  currentTurn            = null;
  els.input.disabled     = false;
  els.sendBtn.disabled   = false;
  els.stopBtn.hidden     = true;
  els.input.focus();
}

function endTurnStoppedBeforeReply(model, chat) {
  releaseComposer();
  setStatus('ready', modelDisplayName(model));
  if (isShown(chat)) printLine('- stopped -', 'info');
  hideArtyWait();
}

function showReplyWithoutText(index, message) {
  messages[index] = message;
  rerenderInPlace();
}

function leaveRunningReply() {
  if (!currentTurn) return;
  currentTurn.leave();
  stopServerSpeech();
  forgetOpenQuestions();
  liveChatStats.stop();
  hideArtyWait();
}

function leaveOutGoneFiles(chat, ids) {
  const names = [];
  for (const message of [...(chat.sideChat ? chat.sideChat.mainMessages : []), ...chat.messages]) {
    const gone = (message.attachments || []).filter(a => ids.includes(a.id));
    if (!gone.length) continue;
    names.push(...gone.map(a => a.name));
    message.attachments = message.attachments.filter(a => !gone.includes(a));
    message.files = [...new Set([...(message.files || []), ...gone.map(a => a.name)])];
  }
  if (names.length && isShown(chat)) printLine(goneFilesNote([...new Set(names)]), 'info');
}

const EVENTS_FOR_A_SHOWN_CHAT = ['question', 'question_closed', 'tool_start', 'tool_result', 'shell_pending', 'screen_request',
  'browser_request', 'control_request'];

async function streamReply({ turn, chat = openChat(), model, aiIdx, startsNewChat, open, giveBack, earlierMs = 0 }) {
  const typing = showTypingIndicator(modelDisplayName(model));
  if (!isShown(chat)) typing.remove();
  const liveSteps = showLiveSteps(isShown(chat) ? els.output : document.createElement('div'), aiIdx, earlierMs, () => isAnsweredByArty(replyModel));

  let replyModel = model;
  let autoRole = null;
  let aiLine = null;
  let aiActions = null;
  let aiRow = null;
  let renderer = null;
  let written = '';
  let gotToken = false;
  let replyStarted = false;
  stopServerSpeech();
  let speaker = null;
  activeSpeaker = null;
  const startSpeaker = chosen => {
    if ((callModeActive() || prefs.autoSpeak) && modelHasServerVoice(chosen)) {
      speaker = createServerSpeaker(chosen, () => { if (callModeActive()) setCallState('speaking'); });
    }
    activeSpeaker = speaker;
  };
  if (!isAutoModel(model)) startSpeaker(model);
  const replyLabel = () => autoPickLabel(modelDisplayName(replyModel), autoRole);

  setStatus('loading', 'waiting...');
  const replyMeter = createReplyMeter({ countsSteps: !modelHasOwnTools(model) });
  const followMeter = () => { if (isShown(chat)) liveChatStats.follow(replyMeter); };
  followMeter();
  liveChatStats.redraw();
  let readUntrusted = false;
  let streamError = null;
  let failedAfterTools = null;
  const sources = [];
  let sawDone = false;
  let stoppedElsewhere = false;
  const asked = {};
  let plugins = null;

  const onEvent = obj => {
    if (turn.stopped) return;
    if (!isShown(chat) && EVENTS_FOR_A_SHOWN_CHAT.some(name => obj[name])) return;
    if (obj.files_gone) {
      leaveOutGoneFiles(chat, obj.files_gone);
    } else if (obj.done) {
      sawDone = true;
    } else if (obj.stopped) {
      stoppedElsewhere = true;
    } else if (obj.question) {
      replyStarted = true;
      hideArtyWait();
      typing.remove();
      noteQuestionOnRecord(asked, obj);
      showQuestion(obj.question, closed => noteQuestionOnRecord(asked, closed));
    } else if (obj.question_closed) {
      noteQuestionOnRecord(asked, obj);
      closeQuestion(obj.question_closed);
    } else if (obj.reply) {
      turn.setReplyId(obj.reply.id);
      replyStarted = true;
    } else if (obj.model_choice) {
      replyModel = pickedModel(obj.model_choice);
      autoRole = obj.model_choice.role || null;
      replyMeter.countsSteps = !modelHasOwnTools(replyModel);
      if (!isShown(chat)) return;
      if (persistedChoice(obj.model_choice)) pickModel(replyModel);
      if (!speaker) startSpeaker(replyModel);
      setStatus('loading', replyLabel());
    } else if (obj.delta) {
      replyStarted = true;
      written += obj.delta;
      if (!isShown(chat)) return;
      if (!gotToken) { gotToken = true; hideArtyWait(); setStatus('ready', replyLabel()); }
      if (!aiLine) {
        typing.remove();
        const created = appendMessageRow('ai', aiIdx, replyLabel(), null, [], new Date().toISOString());
        aiLine = created.content; aiActions = created.actions; aiRow = created.row;
        liveSteps.moveInto(aiRow, aiLine);
        if (plugins) showPluginNote(aiRow, aiLine, { plugins });
        aiRow.classList.add('fresh');
        aiLine.classList.add('streaming');
        renderer = createStreamRenderer(aiLine, { render: markdownRender });
      }
      renderer.push(obj.delta);
      if (speaker && !isCutOffNote(obj.delta)) speaker.push(obj.delta);
      scrollToNewest();
      noteText(replyMeter, obj.delta.length, performance.now());
      followMeter();
    } else if (obj.tool_start) {
      noteStep(replyMeter);
      followMeter();
      if (liveSteps.record()) liveSteps.startTool();
      else printLine('» calling ' + obj.tool_start.replace(/^mcp__[^_]+__/, '') + '…', 'info');
    } else if (obj.step || obj.steps) {
      liveSteps.take(obj);
    } else if (obj.folder_step) {
      if (!liveSteps.takeFolderStep(obj.folder_step) && isShown(chat)) printLine('» ' + obj.folder_step, 'info');
    } else if (obj.tool_result) {
      showToolResult(obj.tool_result, liveSteps);
    } else if (obj.shell_pending) {
      renderShellApprovalCard(obj.shell_pending);
    } else if (obj.screen_request) {
      startScreenLook(obj.screen_request);
    } else if (obj.browser_request) {
      startBrowserOpen(obj.browser_request);
    } else if (obj.control_request) {
      startControlStep(obj.control_request);
    } else if (obj.usage) {
      noteRoundUsage(replyMeter, obj.usage);
      followMeter();
    } else if (obj.sources) {
      sources.push(...obj.sources);
    } else if (obj.untrusted_read) {
      readUntrusted = true;
    } else if (obj.plugins) {
      plugins = obj.plugins;
      if (aiRow) showPluginNote(aiRow, aiLine, { plugins });
    } else if (obj.error) {
      streamError = failedReply(obj);
    } else if (obj.failed_after_tools) {
      failedAfterTools = obj;
    }
  };
  const replyRecordNow = () => {
    const cited = citedSources(written, sources);
    const stepList = liveSteps.record();
    return { ...replyRecord(replyMeter), ...(autoRole ? { auto: autoRole } : {}),
      ...(cited.length ? { sources: cited } : {}), ...(stepList ? { stepList } : {}), ...(plugins ? { plugins } : {}), ...asked };
  };
  const keepWhatWasStopped = () => {
    if (written) messages[aiIdx] = { ...assistantMessage(written, replyModel, readUntrusted, replyRecordNow()), stopped: true };
    rerenderInPlace();
    setStatus('ready', replyLabel());
    printLine('- stopped -', 'info');
    persistSession();
  };
  const keepInItsOwnChat = async ({ isStopped = false } = {}) => {
    if (written && !turn.replyId) {
      const reply = assistantMessage(written, replyModel, readUntrusted, replyRecordNow());
      if (isStopped) reply.stopped = true;
      chat.messages[aiIdx] = reply;
      await persistSession(chat);
    }
    setTimeout(() => { showModelStatus(); listenForCallTurn(); }, 0);
  };

  try {
    const r = await open(turn.signal);
    if (!r.ok) {
      throw failedRequest(await r.json().catch(() => ({})));
    }
    await readReplyFrames(r.body.getReader(), onEvent);
    if (leavingPage) return;

    if (streamError) throw streamError;
    if (stoppedElsewhere) throw Object.assign(new Error('stopped'), { name: 'AbortError' });
    if (!isShown(chat)) return await keepInItsOwnChat();
    if (turn.replyId && !turn.stopped && !sawDone) {
      await recoverBrokenReply(aiIdx, renderer ? renderer.text() : '', keepWhatWasStopped);
      return;
    }

    if (aiLine) {
      renderer.finish();
      aiLine.classList.remove('streaming');
      decorateCodeBlocks(aiLine, renderer.text());
      showInlineMedia(aiLine);
      linkCitations(aiLine, sources);
    }
    setStatus('ready', replyLabel());
    if (failedAfterTools) printFailure(failedAfterTools.failed_after_tools, failedAfterTools.error_detail);
    const fullText = renderer ? renderer.text() : '';
    if (fullText) {
      messages[aiIdx] = assistantMessage(fullText, replyModel, readUntrusted, replyRecordNow());
      if (plugins) showPluginNote(aiRow, aiLine, messages[aiIdx]);
      if (aiActions) addActionButtons('ai', aiRow, aiActions, aiIdx);
      if (speaker) speaker.finish().then(() => { if (callModeActive() && activeSpeaker === speaker) setTimeout(listenForCallTurn, 250); });
      else if (callModeActive()) speakThenListen(withoutCutOffNote(fullText));
      else if (prefs.autoSpeak) speakText(withoutCutOffNote(fullText));
      if (prefs.followUps && aiRow && !callModeActive()) showFollowUps(aiRow, replyModel);
    } else if (wasAnswered(asked.question)) {
      showReplyWithoutText(aiIdx, assistantMessage(ANSWER_KEPT_NOTE, replyModel, readUntrusted, replyRecordNow()));
    }
    await persistSession();
    if (fullText) tellDesktopTheReplyIsReady(window);
    if (startsNewChat && fullText && currentSessionId) describeNewSession(currentSessionId, replyModel);
    if (aiLine && fullText) verifyCodeBlocks(aiLine, aiIdx, replyModel);
  } catch (e) {
    if (leavingPage) return;
    const aborted = e.name === 'AbortError';
    if (!isShown(chat)) return await keepInItsOwnChat({ isStopped: aborted });
    if (speaker && aborted) speaker.stop();
    if (!aborted && !e.fromServer && replyStarted && turn.replyId) {
      setStatus('error', 'connection lost');
      await recoverBrokenReply(aiIdx, renderer ? renderer.text() : '', keepWhatWasStopped);
      return;
    }
    if (gotToken && aiLine) {
      renderer.finish();
      aiLine.classList.remove('streaming');
      decorateCodeBlocks(aiLine, renderer.text());
      showInlineMedia(aiLine);
      linkCitations(aiLine, sources);
      const fullText = renderer.text();
      if (fullText) {
        messages[aiIdx] = assistantMessage(fullText, replyModel, readUntrusted,
          { ...replyRecordNow(), ...(aborted ? { stopped: true } : {}) });
        if (aiActions) addActionButtons('ai', aiRow, aiActions, aiIdx);
      }
    } else if (wasAnswered(asked.question)) {
      showReplyWithoutText(aiIdx, assistantMessage(ANSWER_KEPT_NOTE, replyModel, readUntrusted, replyRecordNow()));
    } else if (!aborted) {
      giveBack();
    }
    if (aborted) {
      setStatus('ready', replyLabel());
      printLine('- stopped -', 'info');
      persistSession();
    } else {
      setStatus('error', 'error');
      printFailure(plainFailure(e), e.original);
    }
    if (callModeActive()) setTimeout(() => speakThenListen("Sorry, that didn't work. Try again."), 0);
  } finally {
    releaseComposer();
    followTheEnd();
    typing.remove();
    liveSteps.end();
    forgetOpenQuestions();
    liveChatStats.stop();
    hideArtyWait();
    watchArtyHeld(replyModel);
  }
}

const CONTINUE_INSTRUCTION = 'Continue your previous reply exactly where it stopped. Do not repeat anything or add a preamble.';
const CHARS_PER_TOKEN_ESTIMATE = 4;
const COMPOSER_MAX_HEIGHT_PX = 240;

function modelThatWrote(message) {
  return models.find(m => m.id === message.model) || concreteModel();
}

async function continueResponse(idx) {
  const target = messages[idx];
  const shown = currentModel();
  const model = isAutoModel(shown) && target ? modelThatWrote(target) : shown;
  if (busy || !target || target.role !== 'assistant' || !model) return;
  const contentEl = els.output.querySelector(`[data-msg-index="${idx}"]`);
  if (!contentEl) return;

  busy = true;
  els.sendBtn.disabled = true;
  els.stopBtn.hidden = false;
  const chat = openChat();
  const turn = beginTurn({ isTemporary: chat.isTemporary });
  contentEl.classList.add('streaming');
  setStatus('loading', 'continuing...');
  let streamError = null;
  const kept = replyAsWritten(target);
  let plugins = null;
  const separator = /\s$/.test(kept) ? '' : ' ';
  let added = '';
  const continueMeter = createReplyMeter({ countsSteps: false });
  liveChatStats.follow(continueMeter);
  try {
    const r = await fetch('/api/chat_stream', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      signal: turn.signal,
      body: JSON.stringify({
        endpoint_id: model.endpoint_id, model: model.id,
        messages: [...apiMessages(sideChatContext(sideChat, [...messages.slice(0, idx), { ...target, content: kept }])),
          { role: 'user', content: CONTINUE_INSTRUCTION }],
        system: els.sysPrompt.value.trim() || undefined,
        options: chatOptions(),
        project_id: currentProjectId(),
        source_session_id: sourceSessionId(),
        ...temporaryChatField(),
      }),
    });
    if (!r.ok) {
      throw failedRequest(await r.json().catch(() => ({})));
    }
    await readProgressStream(r, obj => {
      if (obj.error) { streamError = failedReply(obj); return; }
      if (obj.usage) noteRoundUsage(continueMeter, obj.usage);
      if (obj.plugins) plugins = obj.plugins;
      if (obj.files_gone) leaveOutGoneFiles(chat, obj.files_gone);
      if (!obj.delta) return;
      noteText(continueMeter, obj.delta.length, performance.now());
      if (isShown(chat)) liveChatStats.follow(continueMeter);
      added += obj.delta;
      contentEl.innerHTML = markdownRender(kept + separator + added);
      linkCitations(contentEl, target.sources);
    });
    showInlineMedia(contentEl);
    if (streamError) throw streamError;
    delete target.stopped;
    setStatus('ready', modelDisplayName(model));
  } catch (e) {
    if (e.name !== 'AbortError' && isShown(chat)) {
      setStatus('error', 'error');
      printFailure(plainFailure(e), e.original);
    } else {
      setStatus('ready', modelDisplayName(model));
    }
  } finally {
    if (added) {
      target.content = kept + separator + added;
      delete target.code_checks;
      if (target.plugins || plugins) target.plugins = joinedPlugins(target.plugins, plugins);
      const { usage } = replyRecord(continueMeter);
      if (usage) target.usage = usage;
    }
    liveChatStats.stop();
    busy = false;
    currentTurn = null;
    els.sendBtn.disabled = false;
    els.stopBtn.hidden = true;
    const isStillShown = isShown(chat);
    if (isStillShown) rerenderAll();
    else showModelStatus();
    persistSession(isStillShown ? openChat() : chat);
    const refreshed = isStillShown && els.output.querySelector(`[data-msg-index="${idx}"]`);
    if (added && refreshed) verifyCodeBlocks(refreshed, idx, model);
  }
}

function downloadText(filename, text, type) {
  return saveFile(new Blob([text], { type }), filename);
}

function shownChat() {
  const model = currentModel();
  return { title: currentChatTitle(), messages, model: model ? model.id : '', project_id: currentProjectId() };
}

async function exportChat(format = 'md') {
  if (!messages.length) return;
  try {
    downloadChatAs(format, currentSessionId ? await apiJson('/api/chat/sessions/' + currentSessionId + '/export') : shownChat());
  } catch (e) {
    showToast('not exported: ' + e.message, 'error');
  }
}

function downloadChatAs(format, chat) {
  const base = 'starfire-' + Date.now();
  if (format === 'json') {
    downloadText(base + '.json', JSON.stringify([chat], null, 2), 'application/json');
    return;
  }
  const separator = format === 'md' ? '\n\n---\n\n' : '\n\n';
  const heading = m => format === 'md' ? '### ' + m.role : m.role.toUpperCase() + ':';
  const text = withAnswersTold(chat.messages).map(m => heading(m) + '\n\n' + (m.display ?? m.content)).join(separator);
  downloadText(base + '.' + format, text, 'text/plain');
}

function clearChat() {
  leaveRunningReply();
  discardSideChat();
  endTemporaryChat('chat');
  takePendingFolderId();
  toolsSwitchedOnHere.clear();
  messages = [];
  currentSessionId = null;
  noteChatProject('');
  showChatControls(defaultChatControls());
  showModelChoice(null);
  try {
    localStorage.removeItem('sf_current_session');
    localStorage.removeItem(UNSAVED_CHAT_KEY);
  } catch (_) {}
  rerenderAll();
  closePreview();
  onChatChanged();
}

function isSideChatOpen() {
  return sideChat !== null;
}

function isChatOpen(sessionId) {
  return sessionId === currentSessionId || (isSideChatOpen() && sessionId === sideChat.mainSessionId);
}

function enterSideChat() {
  sideChat = createSideChat(messages, currentSessionId);
  messages = [];
  currentSessionId = null;
  $('sideBanner').hidden = false;
  setWhetherTypedTextComesBack();
  rerenderAll();
  closePreview();
}

function startSideChat(question, overrideModel, extra) {
  if (busy) return;
  if (!isSideChatOpen()) enterSideChat();
  if (question) send(question, overrideModel, extra);
}

function discardSideChat() {
  sideChat = null;
  $('sideBanner').hidden = true;
  endTemporaryChat('side');
  setWhetherTypedTextComesBack();
}

function leaveSideChat() {
  if (busy || !isSideChatOpen()) return;
  messages = sideChat.mainMessages;
  currentSessionId = sideChat.mainSessionId;
  discardSideChat();
  rerenderAll();
  closePreview();
  onChatChanged();
}

function toggleSideChat() {
  if (isSideChatOpen()) leaveSideChat();
  else startSideChat('');
}

async function submitSideChatCommand(question) {
  if (question && await refuseOfflineModel(mentionModel || currentModel())) return;
  els.input.value = question;
  els.input.style.height = 'auto';
  if (!question) {
    startSideChat('');
    return;
  }
  const { overrideModel, extra } = takeComposerExtras(question);
  startSideChat(question, overrideModel, extra);
}

$('sideChatCloseBtn').onclick = leaveSideChat;

async function stopReply() {
  if (!currentTurn) return;
  const failure = await currentTurn.stop();
  if (failure) printLine(failure, 'err');
}

els.stopBtn.onclick = stopReply;

els.modelList.addEventListener('change', () => {
  warmModel(currentModel());
  renderModelPicker();
  if (!messages.length) renderWelcome();
  showModelStatus();
  checkModelToolCapability();
});

function modelHasOwnTools(model) {
  return !!model && model.own_tools === true;
}

function isAnsweredByArty(model) {
  return modelIsArty(model) || modelHasOwnTools(model);
}

async function checkModelToolCapability() {
  const model = currentModel();
  const ownTools = modelHasOwnTools(model);
  document.body.classList.toggle('own-tools', ownTools);
  const anyToolsEnabled = enabledMcpServers.size > 0 || enabledBuiltinTools.size > 0;
  if (!model || ownTools || isAutoModel(model) || !anyToolsEnabled) {
    els.capabilityWarning.hidden = true;
    return;
  }
  try {
    const r = await fetch(`/api/model-capabilities?provider=${encodeURIComponent(model.provider)}&model=${encodeURIComponent(model.id)}&endpoint_id=${encodeURIComponent(model.endpoint_id || '')}`);
    const { supports_tools, tool_tier, basic_tools, note: levelNote } = await r.json();
    if (levelNote) {
      els.capabilityWarning.textContent = `ℹ️ ${levelNote}`;
      els.capabilityWarning.hidden = false;
    } else if (supports_tools === false) {
      els.capabilityWarning.textContent =
        `⚠️ ${model.id} likely doesn't support tool-calling - enabled tools may be silently ignored.`;
      els.capabilityWarning.hidden = false;
    } else if (tool_tier === 'basic') {
      const basic = new Set(basic_tools || []);
      const heldBack = [...enabledBuiltinTools].filter(name => !basic.has(name));
      const note = heldBack.length ? ` Held back for this model: ${heldBack.map(n => n.replace(/_/g, ' ')).join(', ')}.` : '';
      els.capabilityWarning.textContent =
        `ℹ️ ${model.id} is a smaller model, so it gets the basic tool set only (web search, knowledge, memory, notes, images, scheduled tasks; at most 8 tools). A good check does not change that: only models of 12B and up get everything.${note}`;
      els.capabilityWarning.hidden = false;
    } else {
      els.capabilityWarning.hidden = true;
    }
  } catch (_) {
    els.capabilityWarning.hidden = true;
  }
}

els.clearBtn.onclick  = clearChat;

els.form.addEventListener('submit', async e => {
  e.preventDefault();
  const t = els.input.value.trim();
  if (!t || busy) return;
  if (prefs.autoSpeak) allowSpokenAnswers();
  const sideCommand = parseSideChatCommand(t);
  if (sideCommand) {
    submitSideChatCommand(sideCommand.question);
    return;
  }
  if (await refuseOfflineModel(mentionModel || currentModel())) return;
  const { overrideModel, extra } = takeComposerExtras(t);
  send(t, overrideModel, extra);
});

els.input.addEventListener('keydown', e => {
  if (e.key !== 'Enter' || e.shiftKey || e.isComposing) return;
  const wantsSend = prefs.ctrlEnterSends ? (e.ctrlKey || e.metaKey) : !(e.ctrlKey || e.metaKey);
  if (!wantsSend) return;
  e.preventDefault();
  els.form.requestSubmit();
});

function trackUntrustedComposerText({ inputType, data }) {
  if (!inputType) {
    if (!els.input.value) composerHoldsUntrustedText = composerUndoHoldsUntrustedText = false;
  } else if (inputType.startsWith('history')) {
    composerHoldsUntrustedText = composerHoldsUntrustedText || composerUndoHoldsUntrustedText;
  } else if (TYPED_INPUT_TYPES.includes(inputType) && els.input.value === data) {
    composerUndoHoldsUntrustedText = composerUndoHoldsUntrustedText || composerHoldsUntrustedText;
    composerHoldsUntrustedText = false;
  }
}

els.input.addEventListener('input', event => {
  trackUntrustedComposerText(event);
  els.input.style.height = 'auto';
  els.input.style.height = Math.min(els.input.scrollHeight, COMPOSER_MAX_HEIGHT_PX) + 'px';
});

try { els.sysPrompt.value = localStorage.getItem('sf_sys') || ''; } catch (_) {}
els.sysPrompt.addEventListener('input', () => onChatControlsEdited());

async function openSession(id) {
  if (busy) return;
  try {
    const r = await fetch('/api/chat/sessions/' + id);
    if (!r.ok) return;
    const session = await r.json();
    if (busy) return;
    currentSessionId = id;
    try { localStorage.setItem('sf_current_session', id); } catch (_) {}
    discardSideChat();
    endTemporaryChat('chat');
    toolsSwitchedOnHere.clear();
    messages = session.messages || [];
    showSessionControls(session);
    showModelChoice(session);
    rerenderAll();
    closePreview();
    closeSettings();
    onChatChanged();
    followSession(session);
  } catch (e) {
    printLine('error: could not open chat - ' + e.message, 'err');
  }
}
