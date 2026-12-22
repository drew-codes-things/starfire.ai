const byId = (id) => document.getElementById(id);

function say(text) {
  byId('status').textContent = text;
}

function parentOf(place) {
  return place.includes('/') ? place.slice(0, place.lastIndexOf('/')) : '.';
}

function entryButton(text, onClick) {
  const button = document.createElement('button');
  button.type = 'button';
  button.textContent = text;
  button.addEventListener('click', onClick);
  return button;
}

async function showFile(place) {
  const file = await window.starfireViewer.read(place);
  if (!file.ok) {
    say(file.error);
    return;
  }
  say('');
  byId('place').textContent = file.place;
  byId('content').replaceChildren(...file.lines.map((pieces) => lineNode(pieces)));
  byId('content').scrollTop = 0;
}

async function showFolder(place) {
  const folder = await window.starfireViewer.list(place);
  if (!folder.ok) {
    say(folder.error);
    return;
  }
  const inside = (name) => (folder.place === '.' ? name : `${folder.place}/${name}`);
  const up = folder.place === '.' ? [] : [entryButton('Up one folder', () => showFolder(parentOf(folder.place)))];
  const entries = folder.entries.map((entry) => entryButton(entry.isFolder ? `${entry.name}/` : entry.name, () => (entry.isFolder ? showFolder : showFile)(inside(entry.name))));
  byId('entries').replaceChildren(...up, ...entries);
  say(folder.leftOut > 0 ? `${folder.leftOut} left out here (secrets, links or too many).` : '');
}

window.starfireViewer.about().then(({ name }) => { byId('title').textContent = name; });
showFolder('.');
