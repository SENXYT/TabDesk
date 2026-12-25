// Eingebaute Programme und wie Dateien geöffnet werden.
import * as api from './api.js';
import * as fmt from './format.js';
import { appIcon, fileIcon, icon } from './icons.js';
import { chooseBox, confirmBox, dialog, guard, h, notify } from './ui.js';
import { Win, windows } from './wm.js';
import { FileManager, connect, trashView } from './files.js';
import { pickFiles } from './picker.js';
import { canView, view } from './viewer.js';

const state = { info: null, settings: null, install: null };
export const info = () => state.info;
export const settings = () => state.settings;

export function applySettings() {
  const { theme, scale } = state.settings;
  const dark = theme === 'dark' || (theme === 'auto' && matchMedia('(prefers-color-scheme: dark)').matches);
  document.documentElement.dataset.theme = dark ? 'dark' : 'light';
  document.documentElement.style.fontSize = `${scale * 100}%`;
}
export async function saveSettings(changes) {
  Object.assign(state.settings, changes);
  applySettings();
  state.settings = await api.put('settings', changes);
}
export async function loadInfo() {
  state.info = await api.get('info');
  state.settings = state.info.settings;
  applySettings();
  return state.info;
}
matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => state.settings && applySettings());
addEventListener('beforeinstallprompt', (e) => { e.preventDefault(); state.install = e; dispatchEvent(new Event('tabdesk-install')); });

// --- Dateien öffnen --------------------------------------------------------------------

const external = (entry) => guard(async () => { await api.post('open-external', { path: entry.path }); notify({ title: 'Android fragt, womit geöffnet werden soll', text: 'Erscheint nichts, erlaube Termux „Über anderen Apps einblenden“.', keep: false }); });
const externalButton = (entry) => (state.info.can_open_external ? h('button', { type: 'button', class: 'button primary', onclick: () => external(entry) }, icon('open'), 'Mit Android-App öffnen') : null);

function openViewer(entry, siblings) {
  let win;
  let title = entry.name;
  const viewer = view(entry, siblings, { onTitle: (t) => { title = t; win?.setTitle(t); }, fallback: externalButton });
  win = new Win({ app: 'viewer', title, appIcon: () => fileIcon(entry.kind), width: 58, height: 40, content: viewer.el, onClose: viewer.destroy });
  viewer.el.focus({ preventScroll: true });
}

function previewDialog(entry) {
  let viewer;
  return dialog((close) => {
    viewer = view(entry, [entry], { onTitle: () => {}, fallback: () => null });
    return [h('header', { class: 'pick-head' }, h('h2', {}, entry.name), h('button', { type: 'button', class: 'button', onclick: () => close() }, 'Schließen')), viewer.el];
  }, { className: 'pick' }).then(() => viewer.destroy());
}

function openFile(entry, siblings, inDialog = false) {
  if (inDialog) return previewDialog(entry);
  return openViewer(entry, siblings);
}

async function openWith(entry, siblings) {
  const options = [];
  if (canView(entry)) options.push({ value: 'view', label: 'TabDesk-Vorschau', text: 'Öffnet die Datei in einem Fenster.' });
  if (state.info.can_open_external) options.push({ value: 'android', label: 'Android-App', text: 'Android zeigt alle passenden Apps.' });
  const choice = await chooseBox({
    title: `„${entry.name}“ öffnen mit`,
    text: options.length ? 'Installierte Programme erscheinen hier ab Phase 2.' : 'Dafür gibt es noch kein passendes Programm.',
    options,
  });
  if (choice === 'view') openViewer(entry, siblings);
  if (choice === 'android') external(entry);
}

// --- Programme ----------------------------------------------------------------------------

export function openFiles(path = '/') {
  let win;
  const title = () => fmt.nameOf(manager.path);
  const manager = new FileManager({ path, onPath: () => win?.setTitle(title()) });
  win = new Win({ app: 'files', title: title(), appIcon: () => appIcon('files'), width: 66, height: 42, content: manager.el, onBack: () => manager.back(), onClose: () => manager.destroy() });
  manager.grid.focus({ preventScroll: true });
  return manager;
}

function single(app, create) {
  const open = windows.find((w) => w.app === app);
  if (open) { open.z = 0; open.focus(); } else create();
}

export const openTrash = () => single('trash', () => {
  const trash = trashView();
  new Win({ app: 'trash', title: 'Papierkorb', appIcon: () => appIcon('trash'), width: 48, height: 34, content: trash.el, onClose: trash.destroy });
});

function openPickerDemo() {
  const row = (label, options) => {
    const chosen = h('div', { class: 'picked', 'aria-live': 'polite' }, 'Noch nichts ausgewählt');
    return h('div', { class: 'form-row' }, h('strong', {}, label), h('button', {
      type: 'button', class: 'button primary',
      onclick: () => guard(async () => {
        const paths = await pickFiles(options);
        if (!paths) return;
        const seen = await api.post('pick', { paths });
        chosen.replaceChildren(...paths.map((p, i) => h('div', {}, h('b', {}, fmt.nameOf(p)), h('code', {}, seen.paths[i]))));
      }),
    }, icon(options.type === 'folder' ? 'move' : 'select'), options.type === 'folder' ? 'Ordner auswählen' : options.type === 'files' ? 'Dateien auswählen' : 'Datei auswählen'), chosen);
  };
  single('picker', () => new Win({
    app: 'picker', title: 'Auswahl testen', appIcon: () => appIcon('picker'), width: 40, height: 36,
    content: h('div', { class: 'page' }, h('p', {}, 'So werden Programme ab Phase 2 nach Dateien fragen. Du tippst die Datei an, TabDesk übergibt den Pfad. Darunter steht, was das Programm bekommt.'),
      row('Eine beliebige Datei', { type: 'file' }), row('Ein Bild', { type: 'file', accept: ['jpg', 'jpeg', 'png', 'webp', 'gif'], title: 'Bild auswählen' }),
      row('Mehrere Dateien', { type: 'files' }), row('Ein Ordner', { type: 'folder' })),
  }));
}

function openSettings() {
  single('settings', () => {
    const choice = (label, key, options) => {
      const group = h('div', { class: 'segmented', role: 'group', 'aria-label': label });
      const paint = () => group.replaceChildren(...options.map(([value, text]) => h('button', { type: 'button', 'aria-pressed': state.settings[key] === value, onclick: () => { guard(() => saveSettings({ [key]: value })); paint(); } }, text)));
      paint();
      return h('div', { class: 'form-row' }, h('strong', {}, label), group);
    };
    const checks = h('div', { class: 'checks' });
    const run = h('button', { type: 'button', class: 'button', onclick: () => guard(async () => {
      run.disabled = true;
      checks.replaceChildren(h('p', {}, 'Prüfung läuft …'));
      try {
        const data = await api.get('checks');
        checks.replaceChildren(...data.checks.map((c) => h('div', { class: `check-row ${c.ok === null ? 'unknown' : c.ok ? 'ok' : 'bad'}` }, icon(c.ok ? 'check' : c.ok === null ? 'help' : 'warn'), h('div', {}, h('strong', {}, c.title), h('span', {}, c.detail), c.hint ? h('span', {}, `Lösung: ${c.hint}`) : null))));
      } catch (error) { checks.replaceChildren(); throw error; } finally { run.disabled = false; }
    }) }, 'Jetzt prüfen');
    const install = h('div', { class: 'form-row' });
    const paintInstall = () => {
      const app = matchMedia('(display-mode: fullscreen), (display-mode: standalone)').matches && !document.fullscreenElement;
      install.replaceChildren(h('strong', {}, 'Als App ohne Browserleiste'), app ? h('span', {}, 'TabDesk läuft schon als App.')
        : state.install ? h('button', { type: 'button', class: 'button primary', onclick: async () => { state.install.prompt(); await state.install.userChoice; state.install = null; paintInstall(); } }, 'Installieren')
          : h('span', {}, 'Öffne das Browser-Menü und wähle „App installieren“ oder „Zum Startbildschirm hinzufügen“.'));
    };
    paintInstall();
    addEventListener('tabdesk-install', paintInstall);
    new Win({
      app: 'settings', title: 'Einstellungen', appIcon: () => appIcon('settings'), width: 42, height: 38, onClose: () => removeEventListener('tabdesk-install', paintInstall),
      content: h('div', { class: 'page' }, choice('Aussehen', 'theme', [['auto', 'Wie Android'], ['light', 'Hell'], ['dark', 'Dunkel']]),
        choice('Größe', 'scale', [[0.9, 'Klein'], [1, 'Normal'], [1.15, 'Groß'], [1.3, 'Sehr groß']]), install,
        h('div', { class: 'form-row' }, h('strong', {}, 'Systemcheck'), run, checks),
        h('div', { class: 'form-row' }, h('strong', {}, 'TabDesk beenden'), h('span', {}, 'Spart Akku, wenn du TabDesk länger nicht brauchst.'), h('button', { type: 'button', class: 'button', onclick: async () => {
          if (await confirmBox({ title: 'TabDesk beenden?', text: 'Deine Dateien bleiben erhalten. Zum Starten tippst du wieder auf den Startknopf.', ok: 'Beenden' })) guard(() => api.post('shutdown', { sleep: true })).then(() => setTimeout(() => api.events.dispatchEvent(new Event('offline')), 900));
        } }, 'Beenden')),
        h('p', { class: 'quiet' }, `TabDesk ${state.info.version}`)),
    });
  });
}

function openHelp() {
  const topic = (title, ...lines) => h('section', {}, h('h3', {}, title), lines.map((l) => h('p', {}, l)));
  single('help', () => new Win({
    app: 'help', title: 'Hilfe', appIcon: () => appIcon('help'), width: 42, height: 38,
    content: h('div', { class: 'page help' },
      topic('Mit Finger oder S Pen', 'Antippen öffnet. Lange tippen zeigt das Menü. Lange tippen und dann ziehen verschiebt eine Datei.', 'Mehrere Dateien: Tippe oben auf das Häkchen-Symbol und dann alle Dateien an.'),
      topic('Mit Maus und Tastatur', 'Doppelklick öffnet, Rechtsklick zeigt das Menü. Strg+C, Strg+X und Strg+V funktionieren wie gewohnt, Entf löscht, F2 benennt um.'),
      topic('Fenster', 'Ziehe ein Fenster an den linken oder rechten Rand für eine Bildschirmhälfte, nach oben für die volle Größe.'),
      topic('Wo liegen meine Dateien?', 'Im Ordner „TabDesk“ auf dem Tablet. Du findest ihn auch in der Samsung-App „Eigene Dateien“ unter „Interner Speicher“.'),
      topic('Gut zu wissen: Programme sind nicht eingesperrt', 'Programme laufen in Debian über proot. Das ist keine Sandbox: Ein bösartiges Programm könnte auf alles zugreifen, was Termux darf, auch auf deine Fotos und Dateien. Installiere nur Programme, denen du vertraust.')),
  }));
}

export const apps = [
  { id: 'files', name: 'Dateien', words: 'ordner dateimanager explorer', open: () => openFiles('/') },
  { id: 'trash', name: 'Papierkorb', words: 'gelöscht wiederherstellen müll', open: openTrash },
  { id: 'picker', name: 'Auswahl testen', words: 'datei auswählen formular', open: openPickerDemo },
  { id: 'settings', name: 'Einstellungen', words: 'dunkel hell systemcheck größe theme', open: openSettings },
  { id: 'help', name: 'Hilfe', words: 'anleitung bedienung sicherheit', open: openHelp },
];

/** Öffnet einen Treffer aus der Suche: Ordner im Dateimanager, Dateien in der Vorschau. */
export const openEntry = (entry) => (entry.dir ? openFiles(entry.path) : openViewer(entry, [entry]));

connect({ openFile, openWith, openTrash, pickFiles, info, settings, saveSettings });
