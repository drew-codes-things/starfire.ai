'use strict';

const folderChat = canWorkOnFolder(window.starfireDesktopFiles)
  ? createFolderChat({
    bridge: window.starfireDesktopFiles,
    onChange: () => refreshActiveTools(),
    onNote: text => printLine(text, 'info'),
  })
  : null;

function isFolderOpenHere() {
  return folderChat !== null && folderChat.isOpen() && !isSideChatOpen();
}

function openFolderHere() {
  const model = concreteModel();
  if (!model) {
    showToast('Pick a model first', 'error');
    return;
  }
  if (busy) {
    showToast('Wait for the reply to finish first', 'error');
    return;
  }
  folderChat.open(model, currentSessionId).catch(error => printLine('error: ' + error.message, 'err'));
}

function closeFolderHere() {
  folderChat.close().catch(error => printLine('error: ' + error.message, 'err'));
}

function appendFolderChip(box) {
  if (folderChat && folderChat.isOpening()) box.appendChild(createOpeningChip(document));
  const state = folderChat && folderChat.state();
  if (!state) return;
  box.appendChild(createFolderChip({ document, state, onLookOnly: () => folderChat.toggleLookOnly(), onClose: closeFolderHere }));
}

function followFolderChat() {
  if (folderChat && !isSideChatOpen()) folderChat.follow(currentSessionId, busy);
}

if (folderChat) $('plusFolder').hidden = false;
