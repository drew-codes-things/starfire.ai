const fs = require('node:fs');
const { isMainThread } = require('node:worker_threads');

const realOpen = fs.open;
const realOpenSync = fs.openSync;
const realRead = fs.read;
const realReadSync = fs.readSync;
const realClose = fs.close;
const realCloseSync = fs.closeSync;
const opened = new Map();

function noteOpen(file, handle) {
  opened.set(handle, { file: String(file), times: 0, isMainThread });
}

function noteRead(handle) {
  if (opened.has(handle)) opened.get(handle).times += 1;
}

function noteClose(handle) {
  if (!opened.has(handle)) return;
  const line = `${JSON.stringify(opened.get(handle))}\n`;
  opened.delete(handle);
  fs.appendFileSync(process.env.READS_LOG, line);
}

fs.open = (file, ...rest) => {
  const done = rest.pop();
  return realOpen(file, ...rest, (error, handle) => {
    if (!error) noteOpen(file, handle);
    done(error, handle);
  });
};
fs.openSync = (file, ...rest) => {
  const handle = realOpenSync(file, ...rest);
  noteOpen(file, handle);
  return handle;
};
fs.read = (handle, ...rest) => {
  noteRead(handle);
  return realRead(handle, ...rest);
};
fs.readSync = (handle, ...rest) => {
  noteRead(handle);
  return realReadSync(handle, ...rest);
};
fs.close = (handle, ...rest) => {
  noteClose(handle);
  return realClose(handle, ...rest);
};
fs.closeSync = (handle) => {
  noteClose(handle);
  return realCloseSync(handle);
};
