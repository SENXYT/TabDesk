// Updates auf einen Blick und Speicherübersicht.
import * as api from './api.js';
import * as fmt from './format.js';
import { appIcon, fileIcon, icon, programIcon } from './icons.js';
import { confirmBox, guard, h, notify, showError } from './ui.js';
import { Win, windows } from './wm.js';

import { add, live, openRun } from './runs.js';
import { changed, goBack, openProgram, programs, startUpdate } from './programs.js';

const act = (label, action, { name, type = '', disabled = false } = {}) => h('button', { type: 'button', class: `button ${type}`, disabled, onclick: () => guard(action) }, name ? icon(name) : null, label);
const wait = (text, cancel) => h('div', { class: 'wait' }, h('div', { class: 'spinner' }), h('p', {}, text), cancel);
let hooks = {};
export const connectCare = (h_) => { hooks = h_; };

function single(app, create) {
  const open = windows.find((w) => w.app === app);
  if (open) { open.z = 0; open.focus(); } else create();
}

/** Fenster, das einen Auftrag abwartet und danach sein Ergebnis zeigt. */
function report({ app, title, waiting, start, paint, ...size }) {
  const body = h('div', { class: 'page care' });
  let job = null;
  let result = null;
  const show = () => { if (result && !job) body.replaceChildren(...[paint(result, load)].flat().filter(Boolean)); };
  async function load(known) {
    if (job) return;
    job = known || {};
    body.replaceChildren(wait(waiting, act('Abbrechen', () => job?.id && api.post(`jobs/${job.id}/cancel`))));
    try {
      job = known || await start();
      result = await api.waitForJob(job);
    } catch (error) {
      if (windows.includes(win)) showError(error);
      if (!result) body.replaceChildren(h('p', {}, error.code === 'cancelled' ? 'Du hast die Prüfung abgebrochen.' : error.message), act('Noch einmal versuchen', () => load(), { name: 'refresh', type: 'primary' }));
    } finally { job = null; }
    show();
  }
  const win = new Win({ app, title, appIcon: () => appIcon(app), content: body, onClose: () => { changed.removeEventListener('change', show); size.onClose?.(); }, ...size, });
  changed.addEventListener('change', show);
  return { load, win };
}

// --- Updates -----------------------------------------------------------------------------------

export const openUpdates = () => single('updates', () => {
  const row = (mark, name, text, ...buttons) => h('div', { class: 'care-row' }, mark, h('div', { class: 'grow' }, h('strong', {}, name), h('span', { class: 'quiet' }, text)), buttons);
  function paint(data, load) {
    const now = new Map(programs().map((p) => [p.id, p]));
    const items = data.programs.filter((p) => now.has(p.id)).map((p) => {
      const program = now.get(p.id);
      const moved = program.version !== p.version; // seit der Prüfung aktualisiert oder zurückgestellt
      return { ...p, name: program.name, program, state: moved ? 'ok' : p.state, text: moved ? 'gerade gewechselt' : p.text };
    });
    const fresh = items.filter((p) => p.state === 'new');
    const total = fresh.length + (data.debian ? 1 : 0) + (data.tabdesk ? 1 : 0);
    const line = (p) => row(programIcon(p.name), p.name, p.text, p.program.previous ? act('Vorige Version', () => goBack(p.program), { name: 'restoreItem', type: 'small' }) : null, p.state === 'new' ? act('Aktualisieren', () => startUpdate(p.id), { type: 'small primary' }) : null);
    const others = items.filter((p) => p.state !== 'new');
    return [
      h('header', { class: 'care-head' }, h('h2', {}, total ? fmt.count(total, 'Update verfügbar', 'Updates verfügbar') : 'Keine Updates gefunden'), act('Erneut prüfen', () => load(), { name: 'refresh', type: 'small' })),
      data.tabdesk ? row(appIcon('store'), 'TabDesk', 'Eine neue Version ist da. Tippe auf dem Startbildschirm im Termux-Widget auf „TabDesk aktualisieren“ oder gib in Termux ein: tabdesk update') : null,
      ...fresh.map(line),
      data.debian ? row(appIcon('desktop'), 'Debian', `${fmt.count(data.debian, 'Baustein hat', 'Bausteine haben')} eine neuere Version. Dazu gehören auch Sicherheits-Updates.`, act('Aktualisieren', async () => openRun(add(await api.post('updates/debian'))), { type: 'small primary' })) : null,
      data.debian === null ? h('p', { class: 'quiet' }, 'Debian ließ sich nicht prüfen. Vielleicht fehlt das Internet.') : null,
      others.length ? h('section', {}, h('h3', {}, 'Ohne Update'), others.map(line)) : null,
      h('p', { class: 'quiet' }, 'Vor jedem Update siehst du noch einmal, was installiert wird. Danach hebt TabDesk die vorige Version auf, damit du zurückkannst. Für Programme aus dem Debian-Katalog geht das nicht.'),
    ];
  }
  const onEnd = ({ detail: run }) => { if (run.program === 'linux.updates' && run.state === 'done') view.load(); };
  live.addEventListener('ended', onEnd);
  const view = report({ app: 'updates', title: 'Updates', width: 48, height: 40, waiting: 'TabDesk sieht für alle Programme nach, ob es etwas Neues gibt. Dabei wird nichts verändert.', start: () => api.post('updates'), paint, onClose: () => live.removeEventListener('ended', onEnd) });
  guard(async () => { const { job } = await api.get('updates'); view.load(job); });
});

// --- Speicher ------------------------------------------------------------------------------------

export const openStorage = () => single('storage', () => {
  function paint(data, load) {
    const bar = (value, max) => h('div', { class: 'meter', 'aria-hidden': 'true' }, h('span', { style: `width:${max ? Math.max(value ? 0.6 : 0, (value / max) * 100) : 0}%` }));
    const { free, total } = data;
    const biggest = Math.max(1, data.debian || 0, data.tools, ...data.programs.map((p) => p.size), ...data.folders.map((f) => f.size));
    const row = (mark, name, value, { note = '', open } = {}) => h(open ? 'button' : 'div', { class: 'use-row', ...(open ? { type: 'button', onclick: open } : {}) }, mark, h('div', { class: 'use-text' }, h('strong', {}, name), h('span', { class: 'use-size' }, fmt.size(value)), bar(value, biggest), note ? h('span', { class: 'quiet use-note' }, note) : null));
    const clean = (what, name, value, text, ask) => (value ? h('div', { class: 'care-row' }, h('div', { class: 'grow' }, h('strong', {}, `${name}: ${fmt.size(value)}`), h('span', { class: 'quiet' }, text)), act('Löschen', async () => {
      if (!await confirmBox({ title: `${name} löschen?`, text: ask, ok: 'Endgültig löschen', danger: true })) return;
      await api.waitForJob(await api.post('storage/clean', { what, confirm: true }));
      notify({ title: `${fmt.size(value)} frei gemacht`, type: 'ok', keep: false });
      load();
    }, { type: 'small' })) : null);
    const old = data.programs.reduce((sum, p) => sum + p.previous, 0);
    const chores = [
      data.trash ? h('div', { class: 'care-row' }, h('div', { class: 'grow' }, h('strong', {}, `Papierkorb: ${fmt.size(data.trash)}`), h('span', { class: 'quiet' }, 'Er leert sich nie von selbst.')), act('Ansehen', () => hooks.openTrash(), { type: 'small' })) : null,
      clean('previous', 'Vorige Versionen', old, 'Sie bleiben nach einem Update für den Rückweg liegen.', 'Du kannst danach nicht mehr zur vorigen Version eines Programms zurück.'),
      clean('debian_cache', 'Debian-Installationsdateien', data.debian_cache, 'Reste vom Installieren, sie werden nicht mehr gebraucht.', 'Deine Programme bleiben installiert.'),
      clean('previews', 'Vorschaubilder', data.previews, 'TabDesk erstellt sie bei Bedarf neu.', 'Deine Bilder bleiben erhalten.'),
    ].filter(Boolean);
    return [
      h('header', { class: 'care-head' }, h('div', {}, h('h2', {}, `${fmt.size(free)} frei`), h('span', { class: 'quiet' }, `von ${fmt.size(total)} auf dem Tablet`)), act('Neu messen', () => load(), { name: 'refresh', type: 'small' })),
      h('div', { class: 'total', role: 'img', 'aria-label': `${Math.round((1 - free / total) * 100)} Prozent belegt` }, bar(total - free, total)),
      h('section', {}, h('h3', {}, 'Platz schaffen'), chores.length ? chores : h('p', { class: 'quiet' }, 'Hier gibt es nichts aufzuräumen.')),
      data.programs.length ? h('section', {}, h('h3', {}, 'Programme'), data.programs.map((p) => row(programIcon(p.name), p.name, p.size, { open: () => openProgram(p.id), note: p.shared && !p.size ? 'Steckt in mehreren Debian-Paketen, siehe „Debian“' : '' }))) : null,
      h('section', {}, h('h3', {}, 'Deine Ordner'), [...data.folders].sort((a, b) => b.size - a.size).map((f) => row(fileIcon('folder', f.name), f.name, f.size, { open: () => hooks.openFiles(f.path) }))),
      h('section', {}, h('h3', {}, 'Grundlage'), data.debian === null ? null : row(appIcon('desktop'), 'Debian', data.debian, { note: 'Linux selbst, der Linux-Desktop und alle Debian-Programme' }),
        row(appIcon('settings'), 'Werkzeuge', data.tools, { note: 'Zum Beispiel Node.js, Go und Rust' }), data.windows ? row(appIcon('windows'), 'Windows', data.windows, { note: 'Wine und alle Windows-Programme. Entfernen kannst du es unter „Windows-Programme“' }) : null, data.logs ? row(appIcon('runs'), 'Protokolle', data.logs) : null),
    ];
  }
  const view = report({ app: 'storage', title: 'Speicher', width: 46, height: 42, waiting: 'TabDesk misst, was wie viel Platz braucht. Bei vielen Dateien dauert das etwas.', start: () => api.post('storage'), paint });
  view.load();
});
