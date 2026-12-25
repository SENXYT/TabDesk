// Auswahlfenster: der Dateimanager als Dialog.
import * as fmt from './format.js';
import { FileManager } from './files.js';
import { dialog, h, button } from './ui.js';
import { icon } from './icons.js';

const MEMORY = 'tabdesk-letzter-ort';

/**
 * Lässt den Nutzer Dateien oder einen Ordner antippen.
 * type: 'file' | 'files' | 'folder', accept: erlaubte Endungen, start: Startordner
 * Ergebnis: Liste von TabDesk-Pfaden oder null bei Abbruch.
 */
export async function pickFiles({ type = 'file', accept = [], title, start } = {}) {
  let manager;
  const result = await dialog((close) => {
    const done = (paths) => { localStorage.setItem(MEMORY, type === 'folder' ? paths[0] : fmt.parentOf(paths[0])); close(paths); };
    const hint = h('span', { class: 'pick-hint' });
    const choose = h('button', { type: 'button', class: 'button primary' });
    let chosen = [];
    const update = () => {
      if (type === 'folder') {
        const target = chosen[0]?.name || fmt.nameOf(manager?.path || '/');
        hint.textContent = '';
        choose.replaceChildren(icon('check'), `„${target}“ auswählen`);
        choose.disabled = false;
      } else {
        const files = chosen.filter((e) => !e.dir);
        hint.textContent = files.length === 1 ? files[0].name : type === 'files' ? 'Tippe alle gewünschten Dateien an.' : 'Tippe die gewünschte Datei an.';
        choose.replaceChildren(icon('check'), files.length > 1 ? `${files.length} Dateien auswählen` : 'Auswählen');
        choose.disabled = !files.length;
      }
    };
    choose.addEventListener('click', () => done(type === 'folder' ? [chosen[0]?.path || manager.path] : chosen.filter((e) => !e.dir).map((e) => e.path)));
    manager = new FileManager({
      path: start || localStorage.getItem(MEMORY) || '/',
      pick: { type, accept: accept.map((a) => a.toLowerCase().replace(/^\*?\./, '')) },
      onPick: (entries) => done(entries.map((e) => e.path)),
      onSelection: (list) => { chosen = list; update(); },
      onPath: () => { chosen = []; update(); },
    });
    update();
    const all = accept.length ? h('label', { class: 'check' }, h('input', { type: 'checkbox', onchange: (e) => { manager.anyType = e.target.checked; manager.refresh(); } }), 'Alle Dateitypen zeigen') : null;
    return [
      h('header', { class: 'pick-head' }, h('h2', {}, title || { file: 'Datei auswählen', files: 'Dateien auswählen', folder: 'Ordner auswählen' }[type]), button('close', 'Abbrechen', () => close(null))),
      manager.el,
      h('footer', { class: 'pick-foot' }, all, hint, h('button', { type: 'button', class: 'button', onclick: () => close(null) }, 'Abbrechen'), choose),
    ];
  }, { className: 'pick' });
  manager.destroy();
  return result;
}
