// Bausteine: Elemente, Menüs, Dialoge, Benachrichtigungen.
import { icon } from './icons.js';

export function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key.startsWith('aria-') && value !== undefined && value !== null) { el.setAttribute(key, String(value)); continue; }
    if (value === undefined || value === null || (value === false && !['draggable', 'spellcheck'].includes(key))) continue;
    if (key.startsWith('on')) el.addEventListener(key.slice(2), value);
    else if (key === 'class') el.className = value;
    else if (key === 'data') Object.assign(el.dataset, value);
    else if (key in el && key !== 'list' && key !== 'form') el[key] = value;
    else el.setAttribute(key, value === true ? '' : value);
  }
  el.append(...children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false));
  return el;
}

export const button = (iconName, label, onclick, extra = {}) =>
  h('button', { type: 'button', title: label, 'aria-label': label, class: 'icon-button', onclick, ...extra }, icon(iconName));

// --- Ebenen: Die Zurück-Geste schließt immer die oberste ------------------------

const root = () => document.getElementById('layers');
const layers = [];
export function pushLayer(close) {
  layers.push(close);
  return () => { const i = layers.indexOf(close); if (i >= 0) layers.splice(i, 1); };
}
export function closeTopLayer() {
  const close = layers.at(-1);
  if (close) close();
  return Boolean(close);
}
export const hasLayer = () => layers.length > 0;

// --- Menü ------------------------------------------------------------------------

let closeMenu = null;
export const hideMenu = () => closeMenu?.();

/** items: {label, icon, action, danger, disabled, checked} oder '-' als Trennlinie */
export function showMenu(x, y, items, { above } = {}) {
  hideMenu();
  const opener = document.activeElement;
  const menu = h('div', { class: 'menu', role: 'menu' });
  const cover = h('div', { class: 'menu-cover' });
  const close = () => {
    if (closeMenu !== close) return;
    closeMenu = null;
    drop();
    menu.remove();
    cover.remove();
    if (opener?.isConnected) opener.focus?.({ preventScroll: true });
  };
  for (const item of items) {
    if (!item) continue;
    if (item === '-') { if (menu.lastChild && menu.lastChild.tagName !== 'HR') menu.append(h('hr')); continue; }
    menu.append(h('button', {
      type: 'button', role: 'menuitem', disabled: item.disabled, class: item.danger ? 'danger' : '',
      onclick: () => { close(); item.action(); },
    }, item.icon ? icon(item.icon) : h('span', { class: 'icon' }), h('span', {}, item.label), item.checked ? icon('check') : null));
  }
  if (menu.lastChild?.tagName === 'HR') menu.lastChild.remove();
  cover.addEventListener('pointerdown', (e) => { e.preventDefault(); close(); });
  cover.addEventListener('contextmenu', (e) => e.preventDefault());
  menu.addEventListener('keydown', (e) => {
    const all = [...menu.querySelectorAll('button:not(:disabled)')];
    const at = all.indexOf(document.activeElement);
    if (e.key === 'ArrowDown') all[(at + 1) % all.length].focus();
    else if (e.key === 'ArrowUp') all[(at - 1 + all.length) % all.length].focus();
    else if (e.key === 'Escape') close();
    else return;
    e.preventDefault();
    e.stopPropagation();
  });
  const drop = pushLayer(close);
  closeMenu = close;
  root().append(cover, menu);
  const box = menu.getBoundingClientRect();
  const top = above ? above - box.height : y;
  menu.style.left = `${Math.max(8, Math.min(x, innerWidth - box.width - 8))}px`;
  menu.style.top = `${Math.max(8, Math.min(top, innerHeight - box.height - 8))}px`;
  menu.querySelector('button:not(:disabled)')?.focus({ preventScroll: true });
}

export function menuBelow(target, items) {
  const box = target.getBoundingClientRect();
  showMenu(box.left, box.bottom + 4, items);
}

// --- Dialoge -----------------------------------------------------------------------

/** Zeigt einen Dialog. `build(close)` liefert den Inhalt. Ergebnis: Wert aus close(). */
export function dialog(build, { className = '', onCancel = null } = {}) {
  return new Promise((resolve) => {
    const opener = document.activeElement;
    const close = (value = onCancel) => {
      if (!cover.isConnected) return;
      drop();
      cover.remove();
      if (opener?.isConnected) opener.focus?.({ preventScroll: true });
      resolve(value);
    };
    const card = h('div', { class: `dialog ${className}`, role: 'dialog', 'aria-modal': 'true', tabIndex: -1 });
    const cover = h('div', { class: 'cover' }, card);
    card.append(...[build(close)].flat().filter(Boolean));
    cover.addEventListener('pointerdown', (e) => { if (e.target === cover) { e.preventDefault(); close(); } });
    cover.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') { e.stopPropagation(); close(); }
      if (e.key === 'Tab') {
        const all = [...card.querySelectorAll('button:not(:disabled), input, select, textarea, a[href]')].filter((n) => n.offsetParent);
        const edge = e.shiftKey ? all[0] : all.at(-1);
        if (document.activeElement === edge || document.activeElement === card) {
          e.preventDefault();
          (e.shiftKey ? all.at(-1) : all[0])?.focus();
        }
      }
    });
    const drop = pushLayer(close);
    root().append(cover);
    (card.querySelector('[data-focus]') || card).focus({ preventScroll: true });
  });
}

const buttons = (...list) => h('div', { class: 'dialog-buttons' }, list);
const plain = (label, onclick, extra = {}) => h('button', { type: 'button', class: 'button', onclick, ...extra }, label);

export const confirmBox = ({ title, text, ok = 'OK', danger = false, cancel = 'Abbrechen' }) => dialog((close) => [
  h('h2', {}, title), text ? h('p', {}, text) : null,
  buttons(plain(cancel, () => close(false), { data: { focus: 1 } }), plain(ok, () => close(true), { class: `button ${danger ? 'danger' : 'primary'}` })),
], { onCancel: false });

export const chooseBox = ({ title, text, options }) => dialog((close) => [
  h('h2', {}, title), text ? h('p', {}, text) : null,
  h('div', { class: 'dialog-choices' }, options.map((o) => h('button', { type: 'button', class: 'choice', onclick: () => close(o.value) }, h('strong', {}, o.label), h('span', {}, o.text)))),
  buttons(plain('Abbrechen', () => close(null), { data: { focus: 1 } })),
]);

/** Fragt nach einem Text. `submit` darf Fehler werfen, sie erscheinen im Dialog. */
export const askText = ({ title, label, value = '', ok = 'OK', selectTo, submit }) => dialog((close) => {
  const input = h('input', { type: 'text', value, autocomplete: 'off', spellcheck: false, maxLength: 200, data: { focus: 1 }, 'aria-label': label });
  const note = h('p', { class: 'field-error', role: 'alert' });
  const form = h('form', {
    onsubmit: async (e) => {
      e.preventDefault();
      try { close((await submit(input.value)) ?? true); } catch (error) { note.textContent = [error.message, error.hint].filter(Boolean).join(' '); input.focus(); }
    },
  }, h('label', {}, h('span', {}, label), input), note, buttons(plain('Abbrechen', () => close(null)), h('button', { class: 'button primary' }, ok)));
  setTimeout(() => input.setSelectionRange(0, selectTo ?? value.length));
  return [h('h2', {}, title), form];
});

export function showError(error) {
  if (error.code === 'offline' || error.code === 'login' || error.code === 'cancelled') return null; // eigene Anzeige
  if (!('hint' in error)) console.error(error);
  return dialog((close) => [
    h('h2', {}, error.message), h('p', {}, error.hint || 'Versuche es noch einmal.'),
    buttons(plain('Verstanden', () => close(), { class: 'button primary', data: { focus: 1 } })),
  ]);
}
/** Führt eine Aktion aus und zeigt Fehler verständlich an. */
export async function guard(action) {
  try { return await action(); } catch (error) { showError(error); return undefined; }
}

// --- Benachrichtigungen ---------------------------------------------------------------

export const notes = new EventTarget();
const history = [];
export const noteHistory = () => history;
export function clearNotes() {
  for (let i = history.length - 1; i >= 0; i--) if (!history[i].running) history.splice(i, 1);
  notes.dispatchEvent(new Event('change'));
}

function card(note) {
  const bar = note.running ? h('progress', note.total ? { max: note.total, value: note.done } : {}) : null;
  return h('div', { class: `note ${note.type}` }, icon(note.type === 'error' ? 'warn' : note.running ? 'refresh' : note.type === 'ok' ? 'check' : 'info'),
    h('div', { class: 'note-body' }, h('strong', {}, note.title), note.text ? h('span', {}, note.text) : null, bar),
    note.action ? h('button', { type: 'button', class: 'button small', onclick: () => { const { run } = note.action; note.action = null; note.hide(); run(); } }, note.action.label) : null);
}
export const renderNote = card;

export function notify({ title, text = '', type = 'info', action = null, running = false, keep = true }) {
  const note = { title, text, type, action, running, done: 0, total: 0, time: Date.now() };
  let el = null;
  let timer;
  note.hide = () => { clearTimeout(timer); el?.remove(); el = null; };
  const paint = () => {
    const fresh = card(note);
    if (el) el.replaceWith(fresh); else document.getElementById('toasts').append(fresh);
    el = fresh;
  };
  const later = () => { clearTimeout(timer); timer = setTimeout(note.hide, note.action || note.type === 'error' ? 8000 : 4000); };
  note.update = (changes) => {
    Object.assign(note, changes);
    if (el || 'running' in changes) paint();
    if (!note.running) later();
    notes.dispatchEvent(new Event('change'));
  };
  if (keep) { history.unshift(note); history.splice(50); }
  paint();
  if (!running) later();
  notes.dispatchEvent(new Event('change'));
  return note;
}
