// Eingebaute Programme und wie Dateien geöffnet werden.
import * as api from './api.js';
import * as fmt from './format.js';
import { appIcon, fileIcon, icon, programIcon } from './icons.js';
import { askText, chooseBox, dialog, guard, h, notify } from './ui.js';
import { Win, windows } from './wm.js';
import { FileManager, connect, trashView } from './files.js';
import { pickFiles } from './picker.js';
import { canView, view } from './viewer.js';
import { live, mayQuit, openRuns, openTerminal } from './runs.js';
import { openProgram, openStore, programs, suitable } from './programs.js';
import { connectDownloads, openDownloads } from './downloads.js';
import { connectDesktop, openDesktop } from './desktop.js';
import { openWindows, runWindowsFile } from './windows.js';
import { canEdit, newText, openEditor } from './editor.js';
import { connectCare, openStorage, openUpdates } from './care.js';

const state = { info: null, settings: null, install: null };
export const info = () => state.info;
export const settings = () => state.settings;

export function applySettings() {
  const { theme, scale, wall } = state.settings;
  document.documentElement.dataset.wall = wall;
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
  const viewer = view(entry, siblings, { onTitle: (t) => { title = t; win?.setTitle(t); }, fallback: externalButton, edit: (e) => { win.close(); openEditor(e.path); } });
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
  if (entry.kind === 'windows') return runWindowsFile(entry.path);
  return openViewer(entry, siblings);
}

async function openWith(entry, siblings) {
  const options = [];
  if (canView(entry)) options.push({ value: 'view', label: 'TabDesk-Vorschau', text: 'Öffnet die Datei in einem Fenster.' });
  if (entry.kind === 'windows') options.push({ value: 'windows', label: 'Als Windows-Programm starten', text: 'Mit Wine und einem Übersetzer.' });
  if (canEdit(entry)) options.push({ value: 'edit', label: 'TabDesk-Texteditor', text: 'Text ändern und speichern.' });
  if (state.info.can_open_external) options.push({ value: 'android', label: 'Android-App', text: 'Android zeigt alle passenden Apps.' });
  try { options.push(...await suitable(entry)); } catch (error) { if (error.code === 'offline') return; }
  const choice = await chooseBox({
    title: `„${entry.name}“ öffnen mit`,
    text: options.length ? '' : 'Dafür gibt es noch kein passendes Programm.',
    options,
  });
  if (choice === 'view') openViewer(entry, siblings);
  if (choice === 'windows') runWindowsFile(entry.path);
  if (choice === 'edit') openEditor(entry.path);
  if (choice === 'android') external(entry);
  if (choice?.id) openProgram(choice.id, { field: choice.field, command: choice.command, paths: [entry.path] });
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

function openSettings() {
  single('settings', () => {
    const choice = (label, key, options) => {
      const group = h('div', { class: 'segmented', role: 'group', 'aria-label': label });
      const paint = () => group.replaceChildren(...options.map(([value, text]) => h('button', { type: 'button', 'aria-pressed': state.settings[key] === value, onclick: () => { guard(() => saveSettings({ [key]: value })); paint(); } }, text)));
      paint();
      return h('div', { class: 'form-row' }, h('strong', {}, label), group);
    };
    const walls = () => {
      const group = h('div', { class: 'walls', role: 'group', 'aria-label': 'Hintergrund' });
      const paint = () => group.replaceChildren(...[['lagune', 'Lagune'], ['abendrot', 'Abendrot'], ['nordlicht', 'Nordlicht'], ['graphit', 'Graphit']].map(([value, text]) => h('button', { type: 'button', 'aria-pressed': state.settings.wall === value, onclick: () => { guard(() => saveSettings({ wall: value })); paint(); } }, h('img', { src: `wallpaper/${value}.svg`, alt: '', draggable: false }), h('span', {}, text))));
      paint();
      return h('div', { class: 'form-row' }, h('strong', {}, 'Hintergrund und Farbe'), group);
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
        choice('Größe', 'scale', [[0.9, 'Klein'], [1, 'Normal'], [1.15, 'Groß'], [1.3, 'Sehr groß']]), walls(), install,
        h('div', { class: 'form-row' }, h('strong', {}, 'Systemcheck'), run, checks),
        h('div', { class: 'form-row' }, h('strong', {}, 'TabDesk beenden'), h('span', {}, 'Spart Akku, wenn du TabDesk länger nicht brauchst.'), h('button', { type: 'button', class: 'button', onclick: async () => {
          if (await mayQuit()) guard(() => api.post('shutdown', { sleep: true })).then(() => setTimeout(() => api.events.dispatchEvent(new Event('offline')), 900));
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
      topic('Programme installieren', 'Suche unter „Programme“ im Katalog von Debian und tippe ein Programm an. Hast du ein Projekt auf GitHub gefunden, kopiere im Browser den Link und füge ihn in dasselbe Feld ein. TabDesk zeigt dir vorher, was installiert wird und ob es auf deinem Tablet läuft.', 'Braucht ein Programm eine Datei, tippst du sie einfach an. Passt das Formular nicht, änderst du es unter „Anpassen“.'),
      topic('Programm fragt im Terminal nach einer Datei?', 'Tippe unter dem Terminal auf „Datei einfügen“, wähle die Datei und tippe auf „Senden“.'),
      topic('Programme mit eigenem Fenster', 'Sie öffnen sich im Linux-Desktop in der App Termux:X11. TabDesk wechselt beim Starten von selbst dorthin. Schließt du das Programm, bist du wieder hier.', 'Unten links steht dort „Zurück zu TabDesk“. Die Zurück-Geste zeigt die Tastatur, Tippen mit zwei Fingern ist ein Rechtsklick.'),
      topic('Windows-Programme (.exe)', 'Richte sie einmal im Fenster „Windows-Programme“ ein. Danach tippst du eine .exe- oder .msi-Datei einfach an. Nicht jedes Programm läuft: Was gute Chancen hat, steht in diesem Fenster.', 'Läuft ein Programm nicht, probiere dort eine andere Startart.'),
      topic('Linux-Desktop bleibt schwarz oder startet nicht?', 'Öffne in TabDesk das Fenster „Linux-Desktop“ und tippe auf „Bericht ansehen“. TabDesk prüft dann, woran es liegt.'),
      topic('Update hat etwas kaputt gemacht?', 'Unter „Updates“ und beim Programm selbst bringt „Vorige Version“ den alten Stand zurück. Das geht für Programme von GitHub.'),
      topic('Fenster', 'Ziehe ein Fenster an den linken oder rechten Rand für eine Bildschirmhälfte, nach oben für die volle Größe.'),
      topic('Wo liegen meine Dateien?', 'Im Ordner „TabDesk“ auf dem Tablet. Du findest ihn auch in der Samsung-App „Eigene Dateien“ unter „Interner Speicher“.'),
      topic('Gut zu wissen: Programme sind nicht eingesperrt', 'Programme laufen in Debian über proot. Das ist keine Sandbox: Ein bösartiges Programm könnte auf alles zugreifen, was Termux darf, auch auf deine Fotos und Dateien. Installiere nur Programme, denen du vertraust.')),
  }));
}

async function startEditor() {
  const choice = await chooseBox({ title: 'Texteditor', options: [{ value: 'new', label: 'Neue Textdatei', text: 'Wird im Ordner „Dokumente“ angelegt.' }, { value: 'open', label: 'Datei öffnen', text: 'Notizen, Skripte, Einstellungen und andere Textdateien.' }] });
  if (choice === 'new') await newText('/Dokumente', askText);
  if (choice === 'open') { const got = await pickFiles({ title: 'Welche Textdatei?', start: '/Dokumente' }); if (got) openEditor(got[0]); }
}

const BUILT_IN = [
  { id: 'files', name: 'Dateien', words: 'ordner dateimanager explorer', pinned: true, open: () => openFiles('/') },
  { id: 'store', name: 'Programme', words: 'installieren github store laden app katalog debian', pinned: true, open: () => openStore() },
  { id: 'terminal', name: 'Terminal', words: 'konsole befehl bash debian linux', pinned: true, open: openTerminal },
  { id: 'runs', name: 'Laufende Programme', words: 'taskmanager prozesse cpu ram stoppen', pinned: true, open: openRuns },
  { id: 'desktop', name: 'Linux-Desktop', words: 'xfce termux x11 fenster ton schwarz', open: () => openDesktop() },
  { id: 'windows', name: 'Windows-Programme', words: 'exe msi wine hangover windows setup', open: () => openWindows() },
  { id: 'editor', name: 'Texteditor', words: 'text notiz schreiben bearbeiten editor', open: startEditor },
  { id: 'updates', name: 'Updates', words: 'aktualisieren neue version vorige zurück', open: openUpdates },
  { id: 'storage', name: 'Speicher', words: 'platz speicherplatz aufräumen voll', open: openStorage },
  { id: 'downloads', name: 'Downloads', words: 'laden link herunterladen', open: openDownloads },
  { id: 'trash', name: 'Papierkorb', words: 'gelöscht wiederherstellen müll', open: openTrash },
  { id: 'settings', name: 'Einstellungen', words: 'dunkel hell systemcheck größe theme hintergrund', open: openSettings },
  { id: 'help', name: 'Hilfe', words: 'anleitung bedienung sicherheit', open: openHelp },
].map((a) => ({ ...a, icon: () => appIcon(a.id) }));

/** Eingebaute und installierte Programme. */
export const apps = () => [...BUILT_IN, ...programs().map((p) => ({
  id: `program:${p.id}`, name: p.name, words: `${p.repo} ${p.about}`, program: p, icon: () => programIcon(p.name), open: () => openProgram(p.id),
}))];

/** Öffnet einen Treffer aus der Suche: Ordner im Dateimanager, Dateien in der Vorschau. */
export const openEntry = (entry) => (entry.dir ? openFiles(entry.path) : openFile(entry, [entry]));

live.addEventListener('show-files', (e) => openFiles(e.detail));
connectDesktop({ saveSettings });
connectDownloads({ openEntry, openStore });
connectCare({ openTrash, openFiles });
connect({ canEdit, openEditor, newText, openFile, openWith, openTrash, pickFiles, info, settings, saveSettings });
