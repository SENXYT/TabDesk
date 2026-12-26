// Windows-Programme (.exe, .msi): einrichten, starten, verwalten.
import * as api from './api.js';
import * as fmt from './format.js';
import { appIcon, icon, programIcon } from './icons.js';
import { button, chooseBox, confirmBox, dialog, guard, h, notify } from './ui.js';
import { Win, windows } from './wm.js';
import { pickFiles } from './picker.js';
import { act, reportBox } from './desktop.js';
import { add, allRuns, isActive, live, openRun } from './runs.js';

const ENDINGS = ['exe', 'msi', 'bat', 'cmd'];

/** Startet ein Programm. Fehlt noch etwas, öffnet sich das passende Fenster. */
async function start(id, more = {}) {
  try {
    openRun(add(await api.post('windows/start', { id, ...more })));
  } catch (error) {
    if (error.code !== 'windows_setup') throw error;
    openWindows(error.message);
  }
}

/** Angaben für Programme ohne Fenster: Sie erwarten oft eine Datei oder Schalter. */
const askArgs = (name) => dialog((close) => {
  const input = h('input', { type: 'text', autocomplete: 'off', autocapitalize: 'off', spellcheck: false, placeholder: 'Zum Beispiel --help', 'aria-label': 'Angaben' });
  const insert = (type) => guard(async () => {
    const paths = await pickFiles({ type });
    if (!paths) return;
    const text = paths.map((p) => `"T:${p.replaceAll('/', '\\')}"`).join(' ');
    input.value = `${input.value.trimEnd()} ${text}`.trimStart();
  });
  return [h('h2', {}, `„${name}“ starten`), h('p', {}, 'Das Programm hat kein eigenes Fenster und läuft im Terminal. Viele solche Programme brauchen Angaben. Du kannst das Feld auch leer lassen.'),
    h('form', { class: 'form-row', onsubmit: (e) => { e.preventDefault(); close({ args: input.value }); } }, input,
      h('div', { class: 'go-row' }, h('button', { type: 'button', class: 'button small', onclick: () => insert('file') }, icon('file'), 'Datei einfügen'), h('button', { type: 'button', class: 'button small', onclick: () => insert('folder') }, icon('move'), 'Ordner einfügen'))),
    h('div', { class: 'dialog-buttons' }, h('button', { type: 'button', class: 'button', onclick: () => close() }, 'Abbrechen'), h('button', { type: 'button', class: 'button primary', onclick: () => close({ args: input.value }) }, 'Starten'))];
});

/** Eine .exe aus dem Dateimanager: erst erklären, was es ist, dann starten. */
export const runWindowsFile = (path) => guard(async () => {
  const found = await api.post('windows/inspect', { path });
  if (!found.known || found.warning) {
    const ok = await confirmBox({
      title: `„${found.name}“ starten?`, ok: 'Starten',
      text: `${found.about}. ${found.warning ? `${found.warning} ` : ''}Starte nur Programme, denen du vertraust: Sie sind nicht eingesperrt und kommen an deine Dateien heran.`,
    });
    if (!ok) return;
  }
  const more = found.gui ? {} : await askArgs(found.name);
  if (more) await start(found.id, more);
});

async function chooseFile() {
  const paths = await pickFiles({ title: 'Welches Windows-Programm?', start: '/Downloads', accept: ENDINGS });
  if (paths) await runWindowsFile(paths[0]);
}

export function openWindows(reason = '') {
  const open = windows.find((w) => w.app === 'windows');
  if (open) { open.z = 0; open.focus(); open.refresh(); return; }
  const body = h('div', { class: 'page linux' });
  let round = 0;
  const later = async (path, data) => { await api.waitForJob(await api.post(`windows/${path}`, data)); await refresh(); };
  const showRun = (id) => openRun(allRuns().find((r) => r.id === id) || { id, title: 'Einrichten', kind: 'install', state: 'running', started: Date.now() / 1000 });
  const report = async () => { const found = await api.post('windows/report'); await reportBox(found.title, found.hint, found.text); };

  async function chooseWay(p) {
    const way = await chooseBox({
      title: `Startart für „${p.name}“`, text: 'Läuft ein Programm nicht richtig, hilft manchmal ein anderer Übersetzer. TabDesk merkt sich deine Wahl und startet das Programm gleich damit.',
      options: p.ways.names.map((name, i) => ({ value: String(i), label: name, text: i === p.ways.now ? 'Zuletzt benutzt' : '' })),
    });
    if (way) await start(p.id, { way: Number(way) });
  }

  const row = (p) => h('div', { class: 'care-row' }, programIcon(p.name), h('div', { class: 'grow' }, h('strong', {}, p.name), h('span', { class: 'quiet' }, `${p.place} · ${p.about}`)),
    button('settings', `Startart für ${p.name}`, () => guard(() => chooseWay(p))),
    p.id.startsWith('/') ? button('close', `${p.name} aus der Liste nehmen`, () => guard(async () => { await api.post('windows/forget', { id: p.id }); await refresh(); })) : null,
    act('Starten', async () => { const more = p.gui ? {} : await askArgs(p.name); if (more) await start(p.id, more); }, { name: 'play', type: 'small primary' }));

  const step = (number, done, title, ...content) => h('section', { class: `setup-step${done ? ' done' : ''}` }, h('span', { class: 'step-mark' }, done ? icon('check') : number), h('div', {}, h('strong', {}, title), content));

  function setup(s) {
    if (!s.possible) return [h('h2', {}, 'Windows-Programme'), h('p', {}, `Das geht nur auf einem Tablet mit ARM64-Prozessor und TabDesk in Termux. Dieses Gerät meldet: ${s.arch}.`)];
    const app = !s.apk || s.app === true;
    return [h('h2', {}, 'Windows-Programme einrichten'), reason ? h('p', {}, reason) : null, h('p', {}, 'Danach tippst du eine .exe-Datei einfach an. Das Einrichten ist nur einmal nötig. Den Linux-Desktop brauchst du dafür nicht.'),
      s.apk ? step('1', app, 'App „Termux:X11“ installieren', app ? h('p', {}, 'Ist installiert.') : [
        h('p', {}, 'Sie zeigt die Fenster an. Tippe auf „App laden“, öffne die geladene Datei und tippe auf „Installieren“.', s.app === null ? ' Ob sie schon da ist, verrät Android hier nicht.' : ''),
        h('a', { class: 'button primary', href: s.apk, target: '_blank', rel: 'noopener' }, icon('Downloads'), 'App laden')]) : null,
      step(s.apk ? '2' : '1', s.ready, 'Windows-Umgebung installieren', s.ready ? h('p', {}, 'Ist installiert.') : [
        h('p', {}, 'Installiert wird Hangover aus den Paketquellen von Termux. Das ist Wine, ein freier Nachbau von Windows, mit den Übersetzern FEX und Box64 für Intel-Programme. Dazu kommt Wine Mono von GitHub für .NET-Programme.'),
        h('p', {}, `TabDesk lädt bis zu 500 MB und braucht rund 6 GB Platz. Frei sind ${fmt.size(s.space)}. Am besten im WLAN, es dauert einige Minuten.`),
        s.setup ? act('Installation ansehen', () => showRun(s.setup), { name: 'runs' }) : act('Installieren', async () => { openRun(add(await api.post('windows/setup'))); await refresh(); }, { name: 'store', type: 'primary' })]),
      limits()];
  }

  const limits = () => h('div', { class: 'form-row' }, h('strong', {}, 'Was geht und was nicht'), h('ul', {}, [
    'Gute Chancen haben kleine und mittlere Programme: Werkzeuge, Editoren, ältere Spiele ohne viel 3D.',
    'Große Programme und 3D-Spiele laufen langsam oder gar nicht: Das Tablet muss Intel-Befehle übersetzen und 3D ohne Grafikchip rechnen.',
    'Nicht möglich sind Treiber, Programme mit starkem Kopierschutz oder Anti-Cheat, Programme aus dem Microsoft Store und Erweiterungen für Windows selbst, zum Beispiel PowerToys.',
    'Wine ist keine Sandbox: Ein bösartiges Programm könnte an alle Dateien, die Termux sieht. Starte nur, was du kennst.',
  ].map((t) => h('li', {}, t))));

  async function refresh() {
    const mine = ++round;
    const s = await api.get('windows');
    if (mine !== round) return;
    if (!s.ready || (s.apk && s.app === false)) { body.replaceChildren(...setup(s).filter(Boolean)); return; }
    body.replaceChildren(...[h('h2', {}, 'Windows-Programme'), h('p', {}, 'Tippe im Dateimanager eine .exe-Datei an, oder wähle hier eine aus. Auch Installationsprogramme gehen so. Was du installierst, erscheint dann in dieser Liste.'),
      h('div', { class: 'go-row' }, act('Datei auswählen', chooseFile, { name: 'files', type: 'primary big' }),
        s.running ? act('Zum Windows-Schreibtisch', () => later('open'), { name: 'windows' }) : null,
        s.running ? act('Windows beenden', async () => { if (await confirmBox({ title: 'Windows beenden?', text: 'Alle offenen Windows-Programme schließen sich. Speichere vorher, was du bearbeitest.', ok: 'Beenden' })) await later('stop'); }, { name: 'stop' }) : null),
      s.setup ? h('div', { class: 'callout' }, icon('refresh'), h('div', {}, h('p', {}, 'Windows wird gerade geprüft oder geändert.'), act('Ansehen', () => showRun(s.setup), { type: 'small' }))) : null,
      s.programs.length ? h('section', {}, h('h3', {}, 'Deine Windows-Programme'), s.programs.map(row)) : null,
      s.broken.length ? h('div', { class: 'callout warn' }, icon('warn'), h('div', {}, h('p', {}, `Im Selbsttest auf diesem Tablet gingen nicht: ${s.broken.join(', ')}. Andere Programme kannst du benutzen.`), act('Bericht ansehen', report, { type: 'small' }))) : null,
      s.net === false ? h('div', { class: 'callout warn' }, icon('warn'), h('div', {}, h('p', {}, 'Der Baustein für .NET fehlt. Andere Programme gehen trotzdem.'), act('Neu einrichten', async () => { openRun(add(await api.post('windows/setup'))); }, { type: 'small' }))) : null,
      h('div', { class: 'form-row' }, h('strong', {}, 'Ein Programm läuft nicht?'), h('p', { class: 'quiet' }, 'Tippe beim Programm auf das Regler-Symbol und probiere eine andere Startart. Hilft das nicht, schicke den Bericht weiter.'),
        h('div', { class: 'go-row' }, act('Bericht ansehen', report, { name: 'help' }), act('Selbsttest', async () => openRun(add(await api.post('windows/test'))), { name: 'check' }))),
      h('div', { class: 'form-row' }, h('strong', {}, 'Werkzeuge von Windows'), h('div', { class: 'go-row' }, [['uninstaller', 'Programme entfernen'], ['explorer', 'Explorer'], ['taskmgr', 'Task-Manager'], ['winecfg', 'Wine-Einstellungen']].map(([name, label]) => act(label, async () => openRun(add(await api.post('windows/tool', { name }))), { type: 'small' })))),
      h('div', { class: 'form-row' }, h('strong', {}, 'So bedienst du es'), h('ul', {}, ['Unten rechts bringt dich „Zurück zu TabDesk“ hierher. Das Programm läuft dabei weiter.', 'Tippen ist ein Mausklick, Tippen mit zwei Fingern ein Rechtsklick. Die Zurück-Geste zeigt die Tastatur.', 'In Dateifenstern ist T: dein TabDesk-Ordner. „Documents“ und „Downloads“ zeigen auf deine Ordner „Dokumente“ und „Downloads“.', 'Die Menüs von Wine selbst sind auf Englisch. Programme zeigen Deutsch, wenn sie es mitbringen.'].map((t) => h('li', {}, t)))),
      limits(),
      h('div', { class: 'form-row' }, h('strong', {}, 'Windows wieder entfernen'), h('span', { class: 'quiet' }, 'Macht rund 6 GB frei. Deine Dateien in TabDesk bleiben.'), act('Entfernen', async () => {
        if (!await confirmBox({ title: 'Windows entfernen?', text: 'Alle in Windows installierten Programme und ihre Einstellungen werden endgültig gelöscht, nicht in den Papierkorb gelegt. Deine TabDesk-Ordner bleiben.', ok: 'Endgültig löschen', danger: true })) return;
        await later('remove', { confirm: true });
        notify({ title: 'Windows ist entfernt', type: 'ok', keep: false });
      }, { name: 'trash', type: 'small' })),
    ].filter(Boolean));
  }

  const again = () => { if (!document.hidden) refresh().catch(() => {}); };
  let seen = '';
  const onLive = () => {
    const now = allRuns().filter((r) => ['windows', 'winhost'].includes(r.kind) || r.program === 'windows.setup').map((r) => r.id + isActive(r)).join();
    if (now !== seen) { seen = now; again(); }
  };
  document.addEventListener('visibilitychange', again);
  live.addEventListener('change', onLive);
  const win = new Win({ app: 'windows', title: 'Windows-Programme', appIcon: () => appIcon('windows'), width: 46, height: 40, content: body, onClose: () => { document.removeEventListener('visibilitychange', again); live.removeEventListener('change', onLive); } });
  win.refresh = again;
  guard(refresh);
}
