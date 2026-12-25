// Start, Anmeldung, Taskleiste und Startmenü.
import * as api from './api.js';
import { fileIcon, icon } from './icons.js';
import { button, clearNotes, closeTopLayer, guard, h, hasLayer, noteHistory, notes, notify, pushLayer, renderNote, showMenu } from './ui.js';
import { activeWindow, changes, showDesktop, toggleFromTaskbar, windows } from './wm.js';
import { apps, loadInfo, openEntry, openFiles, saveSettings } from './apps.js';
import { changed as programsChanged, loadPrograms, uninstall } from './programs.js';
import { connectRuns } from './runs.js';
import { bus } from './files.js';

const $ = (id) => document.getElementById(id);

// --- Sperrbild: Laden, nicht angemeldet, Server aus ------------------------------------------

function gate(title, text, extra) {
  $('gate').hidden = false;
  $('gate').replaceChildren(h('div', { class: 'gate-card' }, h('img', { src: 'icons/icon-192.png', alt: '', width: 72, height: 72 }), h('h1', {}, title), h('p', {}, text), extra));
}
let waiting = false;
async function serverGone() {
  if (waiting) return;
  waiting = true;
  // Kurze Aussetzer nicht sofort melden.
  if (!await api.alive()) {
    gate('TabDesk schläft', 'Gehe zum Startbildschirm und tippe auf den TabDesk-Startknopf. Hier geht es dann von selbst weiter.', h('p', { class: 'quiet' }, 'Warte auf TabDesk …'));
    while (!await api.alive()) await new Promise((r) => setTimeout(r, 1500));
  }
  waiting = false;
  if (!started) { start(); return; }
  $('gate').hidden = true;
  loadPrograms().catch(() => {});
  bus.dispatchEvent(new Event('change'));
}
function needLogin() {
  gate('Bitte über den Startknopf öffnen', 'Zu deinem Schutz öffnet sich TabDesk nur über den Startknopf auf dem Startbildschirm oder mit dem Befehl „tabdesk“ in Termux.');
}
api.events.addEventListener('offline', serverGone);
api.events.addEventListener('login', needLogin);

// --- Start --------------------------------------------------------------------------------------

let started = false;
async function takeStartCode() {
  const code = new URLSearchParams(location.hash.slice(1)).get('start');
  if (!code) return false;
  history.replaceState(history.state, '', location.pathname);
  try { await api.login(code); return true; } catch (error) {
    // Abgelaufener Link, aber der Browser ist schon angemeldet: einfach weitermachen.
    if (error.status === 401 && api.hasToken()) return true;
    return false;
  }
}

async function start() {
  const fresh = await takeStartCode();
  if (waiting) return;
  if (!fresh && !api.hasToken()) { if (await api.alive()) needLogin(); else serverGone(); return; }
  let info;
  try { info = await loadInfo(); } catch (error) {
    if (error.code !== 'offline' && error.code !== 'login') gate(error.message, error.hint);
    return;
  }
  $('gate').hidden = true;
  if (started) return;
  started = true;
  buildDesktop();
  buildTaskbar();
  loadPrograms().catch(() => {});
  connectRuns();
  if (info.storage_error) notify({ title: 'TabDesk darf noch nicht auf den Speicher zugreifen', text: 'Öffne Termux, tippe „termux-setup-storage“ ein und wähle „Erlauben“. Danach TabDesk neu öffnen.', type: 'error' });
}
addEventListener('hashchange', async () => { if (await takeStartCode()) start(); });
document.addEventListener('visibilitychange', async () => { if (!document.hidden && started && !await api.alive()) serverGone(); });

// --- Schreibtisch -----------------------------------------------------------------------------------

function buildDesktop() {
  const paint = () => $('icons').replaceChildren(...apps().map((app) => h('button', {
    type: 'button', class: 'desk-icon', data: app.id === 'trash' ? { drop: 'trash' } : {}, onclick: app.open,
    oncontextmenu: app.program ? (e) => { e.stopPropagation(); e.preventDefault(); showMenu(e.clientX, e.clientY, [{ label: 'Öffnen', icon: 'open', action: app.open }, { label: 'Deinstallieren', icon: 'trash', danger: true, action: () => guard(() => uninstall(app.program)) }]); } : null,
  }, app.icon(), h('span', {}, app.name))));
  paint();
  programsChanged.addEventListener('change', paint);
  $('desktop').addEventListener('contextmenu', (e) => {
    if (e.target.closest('.window')) return;
    showMenu(e.clientX, e.clientY, [
      { label: 'Dateien öffnen', icon: 'home', action: () => openFiles('/') },
      { label: 'Einstellungen', icon: 'settings', action: () => apps().find((a) => a.id === 'settings').open() },
    ]);
  });
}

// --- Taskleiste ---------------------------------------------------------------------------------------

function buildTaskbar() {
  const running = h('div', { class: 'tasks' });
  const clock = h('button', { type: 'button', class: 'clock', title: 'Benachrichtigungen', onclick: toggleNotes });
  const bell = button('bell', 'Benachrichtigungen', toggleNotes);
  const theme = button('moon', 'Hell oder dunkel', () => guard(async () => { await saveSettings({ theme: document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark' }); paintTheme(); }));
  const paintTheme = () => theme.replaceChildren(icon(document.documentElement.dataset.theme === 'dark' ? 'sun' : 'moon'));
  new MutationObserver(paintTheme).observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
  paintTheme();
  const startButton = h('button', { type: 'button', class: 'start', 'aria-label': 'Startmenü', onclick: toggleStart }, icon('grid'), h('span', {}, 'Start'));
  const pins = h('div', { class: 'pins' });
  $('taskbar').replaceChildren(h('div', { class: 'dock' }, startButton, pins, running),
    h('div', { class: 'tray' }, theme, bell, clock, h('button', { type: 'button', class: 'show-desktop', title: 'Schreibtisch zeigen', 'aria-label': 'Schreibtisch zeigen', onclick: showDesktop })));
  const paintPins = () => pins.replaceChildren(...apps().filter((a) => a.pinned && !windows.some((w) => w.app === a.id)).map((a) => h('button', { type: 'button', class: 'pin', title: a.name, 'aria-label': a.name, onclick: a.open }, a.icon())));
  changes.addEventListener('change', paintPins);
  paintPins();

  const paintTasks = () => running.replaceChildren(...windows.map((w) => h('button', {
    type: 'button', class: `task${activeWindow() === w ? ' active' : ''}${w.minimized ? ' minimized' : ''}`, title: w.title, onclick: () => toggleFromTaskbar(w),
    oncontextmenu: (e) => { e.preventDefault(); showMenu(e.clientX, 0, [{ label: 'Schließen', icon: 'close', action: () => w.leave() }], { above: $('taskbar').getBoundingClientRect().top - 4 }); },
  }, w.appIcon(), h('span', {}, w.title))));
  changes.addEventListener('change', paintTasks);
  const tick = () => {
    const now = new Date();
    clock.replaceChildren(h('b', {}, now.toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit' })), h('span', {}, now.toLocaleDateString('de-DE', { day: '2-digit', month: '2-digit', year: 'numeric' })));
  };
  tick();
  setInterval(tick, 5000);
  let unread = false;
  notes.addEventListener('change', () => {
    unread = noteHistory().length > 0;
    bell.classList.toggle('badge', unread);
    if (panel) paintNotes();
  });
}

function popup(className, content) {
  const cover = h('div', { class: 'menu-cover' });
  const el = h('div', { class: `popup ${className}` }, content);
  const close = () => { drop(); cover.remove(); el.remove(); };
  cover.addEventListener('pointerdown', (e) => { e.preventDefault(); close(); });
  el.addEventListener('keydown', (e) => { if (e.key === 'Escape') { e.stopPropagation(); close(); } });
  const drop = pushLayer(close);
  $('layers').append(cover, el);
  return { el, close };
}

// --- Benachrichtigungen -----------------------------------------------------------------------------------

let panel = null;
function paintNotes() {
  const list = noteHistory();
  panel.list.replaceChildren(...(list.length ? list.map(renderNote) : [h('p', { class: 'quiet' }, 'Keine Benachrichtigungen')]));
}
function toggleNotes() {
  if (panel?.el.isConnected) { panel.close(); panel = null; return; }
  const list = h('div', { class: 'note-list' });
  const shown = popup('notes', [h('header', {}, h('h2', {}, 'Benachrichtigungen'), h('button', { type: 'button', class: 'button small', onclick: clearNotes }, 'Alle löschen')), list]);
  panel = { ...shown, list };
  paintNotes();
}

// --- Startmenü ----------------------------------------------------------------------------------------------

let menu = null;
function toggleStart() {
  if (menu?.el.isConnected) { menu.close(); return; }
  const run = (action) => () => { menu.close(); action(); };
  const results = h('div', { class: 'start-results' });
  const input = h('input', { type: 'search', placeholder: 'Programme und Dateien suchen', 'aria-label': 'Programme und Dateien suchen', autocomplete: 'off' });
  let round = 0;
  let timer;
  const appList = (list) => h('div', { class: 'start-apps' }, list.map((a) => h('button', { type: 'button', class: 'start-app', onclick: run(a.open) }, a.icon(), h('span', {}, a.name))));
  const paint = async () => {
    const mine = ++round;
    const query = input.value.trim().toLowerCase();
    const found = apps().filter((a) => !query || `${a.name} ${a.words}`.toLowerCase().includes(query));
    const files = h('div', { class: 'start-files' });
    results.replaceChildren(found.length ? appList(found) : '', files);
    if (!query) return;
    clearTimeout(timer);
    await new Promise((r) => { timer = setTimeout(r, 200); });
    let entries = [];
    try { ({ entries } = await api.get('search', { path: '/', q: query })); } catch { /* offline zeigt sich selbst */ }
    if (mine !== round) return;
    files.replaceChildren(...entries.slice(0, 8).map((e) => h('button', { type: 'button', class: 'side-item', onclick: run(() => openEntry(e)) }, fileIcon(e.kind), h('span', {}, e.name))));
    if (!entries.length && !found.length) files.replaceChildren(h('p', { class: 'quiet' }, `Nichts gefunden für „${input.value.trim()}“.`));
  };
  input.addEventListener('input', paint);
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter') results.querySelector('button')?.click(); });
  menu = popup('start-menu', [input, results]);
  paint();
  // Mit Maus und Tastatur direkt lostippen; bei Touch soll die Bildschirmtastatur nicht aufspringen.
  if (matchMedia('(pointer: fine)').matches) input.focus();
}

// --- Allgemeines ----------------------------------------------------------------------------------------------

// Die Zurück-Geste soll Menüs schließen oder einen Ordner zurückgehen, nicht TabDesk beenden.
addEventListener('pointerdown', () => { if (!history.state?.tabdesk) history.pushState({ tabdesk: true }, ''); }, true);
addEventListener('popstate', () => { if (!hasLayer() || !closeTopLayer()) activeWindow()?.onBack?.(); });
// Android zeigt bei langem Tippen sonst sein eigenes Menü.
addEventListener('contextmenu', (e) => { if (!e.target.closest('input, textarea, pre')) e.preventDefault(); });
addEventListener('dragover', (e) => e.preventDefault());
addEventListener('drop', (e) => e.preventDefault());

if ('serviceWorker' in navigator) navigator.serviceWorker.register('sw.js').catch(() => {});
start();
