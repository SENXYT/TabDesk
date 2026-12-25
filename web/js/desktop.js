// Der Linux-Desktop für Programme mit eigenem Fenster: einrichten, öffnen, beenden.
import * as api from './api.js';
import { appIcon, icon } from './icons.js';
import { guard, h } from './ui.js';
import { Win, windows } from './wm.js';
import { add, live, openRun, stop, allRuns } from './runs.js';

const act = (label, action, { name, type = '' } = {}) => h('button', { type: 'button', class: `button ${type}`, onclick: (e) => guard(async () => {
  const el = e.currentTarget;
  el.disabled = true;
  try { await action(); } finally { el.disabled = false; }
}) }, name ? icon(name) : null, label);

/** Startet den Desktop bei Bedarf und holt Termux:X11 nach vorne. */
export const switchToDesktop = () => api.post('desktop/open');

let connected = null;
export const connectDesktop = (parts) => { connected = parts; };

export function openDesktop(reason = '') {
  const open = windows.find((w) => w.app === 'desktop');
  if (open) { open.z = 0; open.focus(); open.refresh(); return; }
  const body = h('div', { class: 'page linux' });
  const step = (number, done, title, ...content) => h('section', { class: `setup-step${done ? ' done' : ''}` }, h('span', { class: 'step-mark' }, done ? icon('check') : number), h('div', {}, h('strong', {}, title), content));
  let round = 0;

  function sizes(now) {
    const group = h('div', { class: 'segmented', role: 'group', 'aria-label': 'Größe im Linux-Desktop' });
    const paint = (value) => group.replaceChildren(...[['klein', 'Klein'], ['normal', 'Normal'], ['gross', 'Groß']].map(([v, text]) => h('button', { type: 'button', 'aria-pressed': v === value, onclick: () => { paint(v); guard(() => connected.saveSettings({ desktop: v })); } }, text)));
    paint(now);
    return h('div', { class: 'form-row' }, h('strong', {}, 'Größe von Schrift und Knöpfen'), group, h('span', { class: 'quiet' }, 'Gilt ab dem nächsten Wechsel zum Linux-Desktop.'));
  }

  async function refresh() {
    const mine = ++round;
    const s = await api.get('desktop');
    if (mine !== round) return;
    const app = !s.apk || s.app === true;
    if (s.installed && (app || s.app === null)) {
      body.replaceChildren(...[h('h2', {}, 'Linux-Desktop'), h('p', {}, 'Hier öffnen sich Programme, die ein eigenes Fenster haben. TabDesk startet ihn von selbst, wenn du so ein Programm startest.'),
        h('div', { class: 'go-row' }, act(s.running ? 'Zum Linux-Desktop wechseln' : 'Linux-Desktop öffnen', async () => { await switchToDesktop(); await refresh(); }, { name: 'desktop', type: 'primary big' }),
          s.running ? act('Beenden', async () => { await stop(allRuns().find((r) => r.id === s.running) || { id: s.running }); }, { name: 'stop' }) : null),
        s.app === null && s.apk ? h('p', { class: 'quiet' }, 'Bleibt der Wechsel aus, fehlt vielleicht die App Termux:X11: ', h('a', { href: s.apk, target: '_blank', rel: 'noopener' }, 'App laden')) : null,
        sizes(s.size),
        h('div', { class: 'form-row' }, h('strong', {}, 'So bedienst du ihn'), h('ul', {}, ['Tippen ist ein Mausklick, Tippen mit zwei Fingern ein Rechtsklick. Mit zwei Fingern wischst du durch lange Seiten.', 'Die Zurück-Geste zeigt die Bildschirmtastatur.', '„Zurück zu TabDesk“ steht unten in der Leiste. Die Linux-Programme laufen dabei weiter.', 'Ragt ein Fenster unten heraus, tippe doppelt auf seine Titelleiste. Dann füllt es den Bildschirm.', 'Beim Öffnen und Speichern stehen deine TabDesk-Ordner links in der Leiste, zum Beispiel „Bilder“ und „Downloads“.'].map((t) => h('li', {}, t))))].filter(Boolean));
      return;
    }
    body.replaceChildren(...[h('h2', {}, 'Linux-Desktop einrichten'), reason ? h('p', {}, reason) : null, h('p', {}, 'Das ist nur einmal nötig. Danach öffnen sich Programme mit eigenem Fenster von selbst.'),
      s.apk ? step('1', app, 'App „Termux:X11“ installieren', app ? h('p', {}, 'Ist installiert.') : [
        h('p', {}, 'Sie zeigt die Fenster an. Tippe auf „App laden“, öffne die geladene Datei und tippe auf „Installieren“. Fragt Android, ob der Browser Apps installieren darf, erlaube es.', s.app === null ? ' Ob sie schon da ist, verrät Android hier nicht.' : ''),
        h('a', { class: 'button primary', href: s.apk, target: '_blank', rel: 'noopener' }, icon('Downloads'), 'App laden')]) : null,
      step(s.apk ? '2' : '1', s.installed, 'Linux-Desktop XFCE installieren', s.installed ? h('p', {}, 'Ist installiert.') : [
        h('p', {}, 'TabDesk lädt etwa 150 MB aus den Paketquellen von Debian und Termux und braucht rund 600 MB Platz. Installiert werden XFCE, die Anzeige für Termux:X11 und übliche Bausteine für Programmfenster.'),
        s.setup ? act('Installation ansehen', () => openRun(allRuns().find((r) => r.id === s.setup)), { name: 'runs' }) : act('Installieren', async () => { openRun(add(await api.post('desktop/setup'))); await refresh(); }, { name: 'store', type: 'primary' })]),
    ].filter(Boolean));
  }

  // Nach dem Installieren der App kommt man aus Android zurück: neu nachsehen.
  const again = () => { if (!document.hidden) refresh().catch(() => {}); };
  let seen = '';
  const onLive = () => {
    const now = allRuns().filter((r) => r.kind === 'desktop' || r.program === 'linux.desktop').map((r) => r.id + r.state).join();
    if (now !== seen) { seen = now; again(); }
  };
  document.addEventListener('visibilitychange', again);
  live.addEventListener('change', onLive);
  const win = new Win({ app: 'desktop', title: 'Linux-Desktop', appIcon: () => appIcon('desktop'), width: 42, height: 38, content: body, onClose: () => { document.removeEventListener('visibilitychange', again); live.removeEventListener('change', onLive); } });
  win.refresh = again;
  guard(refresh);
}
