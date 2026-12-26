// Texteditor für Notizen, Skripte und Einstellungsdateien.
import * as api from './api.js';
import * as fmt from './format.js';
import { appIcon, icon } from './icons.js';
import { button, dialog, guard, h } from './ui.js';
import { Win, windows } from './wm.js';
import { filesChanged } from './files.js';

export const canEdit = (e) => ['text', 'code'].includes(e.kind) || /\.(bat|cmd)$/i.test(e.name);
const unsaved = new Set();
addEventListener('beforeunload', (e) => { if (unsaved.size) e.preventDefault(); });

const ask = (title, text, ...options) => dialog((close) => [h('h2', {}, title), h('p', {}, text),
  h('div', { class: 'dialog-buttons' }, options.map(([value, label, type = '']) => h('button', { type: 'button', class: `button ${type}`, onclick: () => close(value) }, label)))]);

export async function openEditor(path) {
  const open = windows.find((w) => w.app === 'editor' && w.path === path);
  if (open) { open.z = 0; open.focus(); return; }
  const got = await guard(() => api.get('text', { path }));
  if (!got) return;
  const name = fmt.nameOf(path);
  if (got.truncated) { await ask('Diese Datei ist zu groß für den Editor.', 'Er kann Texte bis 1 MB bearbeiten. Die Vorschau zeigt dir den Anfang.', [null, 'Verstanden', 'primary']); return; }
  let { stamp, encoding } = got;
  let last = got.text.replaceAll('\r\n', '\n');
  let hits = [];
  let at = -1;

  const area = h('textarea', { class: 'edit-area', spellcheck: false, autocapitalize: 'off', autocomplete: 'off', 'aria-label': `Text von ${name}` });
  area.value = last;
  const mirror = h('div', { class: 'edit-area edit-mirror', 'aria-hidden': 'true' });
  const mark = h('div', { class: 'edit-hit', hidden: true });
  const state = h('span', { class: 'quiet', role: 'status' });
  const save = h('button', { type: 'button', class: 'button small primary', onclick: () => guard(() => store()) }, icon('save'), 'Speichern');
  const query = h('input', { type: 'search', placeholder: 'Im Text suchen', autocomplete: 'off', autocapitalize: 'off', spellcheck: false, 'aria-label': 'Im Text suchen' });
  const found = h('span', { class: 'quiet' });

  const dirty = () => area.value !== last;
  const paint = () => {
    const changed = dirty();
    save.disabled = !changed;
    state.textContent = changed ? 'Nicht gespeichert' : 'Gespeichert';
    if (changed) unsaved.add(area); else unsaved.delete(area);
    win?.setTitle(`${changed ? '● ' : ''}${name}`);
  };

  async function store(force = false) {
    const text = area.value;
    try {
      ({ stamp, encoding } = await api.put('text', { path, text, stamp: force ? null : stamp, encoding, eol: got.eol }));
    } catch (error) {
      if (error.code !== 'changed') throw error;
      const choice = await ask(error.message, 'Vielleicht hat ein Programm sie verändert. Überschreibst du sie, gilt nur noch dein Text.', [null, 'Abbrechen'], ['load', 'Neu laden'], ['write', 'Überschreiben', 'danger']);
      if (choice === 'write') return store(true);
      if (choice === 'load') {
        const fresh = await api.get('text', { path });
        ({ stamp, encoding } = fresh);
        last = fresh.text.replaceAll('\r\n', '\n');
        area.value = last;
        paint();
      }
      return false;
    }
    last = text;
    paint();
    filesChanged();
    return true;
  }

  // Die Fundstelle wird gezeichnet statt markiert: Eine Markierung würde der nächste Tastendruck löschen.
  const place = () => { mark.style.transform = `translateY(${-area.scrollTop}px)`; };
  function show() {
    const word = query.value;
    found.textContent = word ? (hits.length ? `${at + 1} von ${hits.length}` : 'Nichts gefunden') : '';
    mark.hidden = at < 0;
    if (at < 0) return;
    const start = hits[at];
    const spot = h('span', {}, area.value.slice(start, start + word.length));
    mirror.style.width = `${area.clientWidth}px`;
    mirror.replaceChildren(area.value.slice(0, start), spot, area.value.slice(start + word.length));
    Object.assign(mark.style, { left: `${spot.offsetLeft}px`, top: `${spot.offsetTop}px`, width: `${Math.max(spot.offsetWidth, 4)}px`, height: `${spot.offsetHeight}px` });
    if (spot.offsetTop < area.scrollTop || spot.offsetTop + spot.offsetHeight > area.scrollTop + area.clientHeight) area.scrollTop = spot.offsetTop - area.clientHeight / 3;
    mirror.replaceChildren();
    place();
  }
  function search() {
    hits = [];
    const word = query.value.toLowerCase();
    const text = area.value.toLowerCase();
    if (word && text.length === area.value.length) for (let i = text.indexOf(word); i >= 0 && hits.length < 10000; i = text.indexOf(word, i + word.length)) hits.push(i);
    at = hits.length ? 0 : -1;
    show();
  }
  const step = (n) => { if (hits.length) { at = (at + n + hits.length) % hits.length; show(); } };
  let timer;
  query.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(search, 150); });
  query.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); step(e.shiftKey ? -1 : 1); } });
  area.addEventListener('scroll', place);
  area.addEventListener('input', () => { paint(); if (hits.length) { hits = []; at = -1; show(); } });
  area.addEventListener('keydown', (e) => {
    if (e.key !== 'Tab' || e.shiftKey || e.ctrlKey) return;
    e.preventDefault();
    document.execCommand('insertText', false, '    '); // bleibt mit „Rückgängig“ umkehrbar
  });
  const size = new ResizeObserver(() => show());

  const el = h('div', { class: 'editor' },
    h('div', { class: 'edit-tools' }, save, button('undo', 'Rückgängig', () => { area.focus(); document.execCommand('undo'); }), button('redo', 'Wiederholen', () => { area.focus(); document.execCommand('redo'); }),
      h('div', { class: 'grow' }), found, query, button('up', 'Vorherige Fundstelle', () => step(-1)), button('down', 'Nächste Fundstelle', () => step(1))),
    h('div', { class: 'edit-body' }, area, mark, mirror), h('div', { class: 'fm-status' }, state, h('span', { class: 'grow' }), h('span', { class: 'quiet' }, `TabDesk${path.replaceAll('/', ' › ')}`)));
  el.addEventListener('keydown', (e) => {
    if (!(e.ctrlKey || e.metaKey)) return;
    if (e.key === 's') { e.preventDefault(); if (dirty()) guard(() => store()); }
    if (e.key === 'f') { e.preventDefault(); query.focus(); query.select(); }
  });
  let win = null;
  win = new Win({ app: 'editor', title: name, appIcon: () => appIcon('editor'), width: 58, height: 42, content: el, onClose: () => { unsaved.delete(area); size.disconnect(); clearTimeout(timer); } });
  win.path = path;
  win.mayClose = async () => {
    if (!dirty()) return true;
    const choice = await ask(`Änderungen an „${name}“ speichern?`, 'Sonst gehen sie verloren.', [null, 'Abbrechen'], ['no', 'Nicht speichern', 'danger'], ['yes', 'Speichern', 'primary']);
    return choice === 'no' || (choice === 'yes' && await guard(() => store()) === true);
  };
  size.observe(area);
  paint();
  if (matchMedia('(pointer: fine)').matches) { area.focus(); area.setSelectionRange(0, 0); }
}

/** Fragt nach dem Namen und legt eine leere Textdatei an. */
export async function newText(path, askText) {
  const done = await askText({ title: 'Neue Textdatei', label: 'Name der Datei', value: 'Neuer Text.txt', selectTo: 10, ok: 'Anlegen', submit: (name) => api.post('text', { path, name: /\.[^.\s]+$/.test(name.trim()) ? name : `${name.trim()}.txt` }) });
  if (!done) return null;
  filesChanged();
  await openEditor(done.path);
  return done;
}
