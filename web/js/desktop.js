// Der Linux-Desktop für Programme mit eigenem Fenster: einrichten, öffnen, beenden.
import * as api from './api.js';
import { appIcon, icon } from './icons.js';
import { confirmBox, dialog, guard, h, notify } from './ui.js';
import { Win, windows } from './wm.js';
import { add, live, openRun, stop, allRuns } from './runs.js';

export const act = (label, action, { name, type = '' } = {}) => h('button', { type: 'button', class: `button ${type}`, onclick: (e) => guard(async () => {
  const el = e.currentTarget;
  el.disabled = true;
  try { await action(); } finally { el.disabled = false; }
}) }, name ? icon(name) : null, label);

/** Zeigt einen Bericht zum Kopieren. Liefert true, wenn der zusätzliche Knopf gedrückt wurde. */
export const reportBox = (title, hint, text, wide = null) => dialog((close) => [h('h2', {}, title), h('p', {}, hint),
  h('details', {}, h('summary', {}, 'Bericht'), h('pre', { class: 'report' }, text)),
  h('div', { class: 'dialog-buttons' }, h('button', { type: 'button', class: 'button', onclick: () => close() }, 'Schließen'),
    h('button', { type: 'button', class: 'button', onclick: () => guard(async () => { await navigator.clipboard.writeText(text); notify({ title: 'Bericht kopiert', type: 'ok', keep: false }); }) }, icon('copy'), 'Bericht kopieren'),
    wide ? h('button', { type: 'button', class: 'button primary', onclick: () => close(true) }, wide) : null)], { className: 'wide' });

const NO_SOUND = 'Android nimmt den Ton an, gibt ihn aber nicht hörbar aus. Kopiere den Bericht und schicke ihn weiter.';
let connected = null;
export const connectDesktop = (parts) => { connected = parts; };

export function openDesktop(reason = '') {
  const open = windows.find((w) => w.app === 'desktop');
  if (open) { open.z = 0; open.focus(); open.refresh(); return; }
  const body = h('div', { class: 'page linux' });
  const step = (number, done, title, ...content) => h('section', { class: `setup-step${done ? ' done' : ''}` }, h('span', { class: 'step-mark' }, done ? icon('check') : number), h('div', {}, h('strong', {}, title), content));
  let round = 0;

  const choice = (label, key, now, options, note) => {
    const group = h('div', { class: 'segmented', role: 'group', 'aria-label': label }, options.map(([value, text]) => h('button', { type: 'button', 'aria-pressed': value === now, onclick: () => guard(async () => { await connected.saveSettings({ [key]: value }); await refresh(); }) }, text)));
    return h('div', { class: 'form-row' }, h('strong', {}, label), group, note ? h('span', { class: 'quiet' }, note) : null);
  };

  /** Wartet auf den Desktop und zeigt dabei, was gerade passiert. */
  async function waitFor(path) {
    const note = notify({ title: 'Der Linux-Desktop startet', text: 'TabDesk wechselt von selbst dorthin, sobald er fertig ist.', running: true, keep: false });
    let shown = '';
    const watch = setInterval(async () => {
      const s = await api.get('desktop').catch(() => null);
      if (!s?.stage || s.stage === shown) return;
      shown = s.stage;
      note.update({ text: shown });
      refresh().catch(() => {});
    }, 2000);
    try {
      const job = await api.post(path);
      refresh().catch(() => {});
      await api.waitForJob(job);
    } finally { clearInterval(watch); note.hide(); await refresh(); }
  }
  const restartNow = () => waitFor('desktop/restart');

  const restart = async () => {
    if (!await confirmBox({ title: 'Linux-Desktop neu starten?', text: 'Offene Linux-Programme werden dabei beendet. Speichere vorher, was du dort bearbeitest.', ok: 'Neu starten' })) return;
    await restartNow();
  };

  /** Selbstprüfung: Zeichnet XFCE nichts, oder zeigt Termux:X11 es nur nicht an? */
  async function black(display) {
    const found = await api.post('desktop/report');
    if (!await reportBox(found.title, found.hint, found.text, found.state === 'anzeige' ? 'Andere Anzeigeart probieren' : null)) return;
    await connected.saveSettings({ display: display === 'schnell' ? 'sicher' : 'schnell' });
    await restartNow();
  }

  /** Spielt den Testton und fragt nach: Ob wirklich etwas zu hören ist, weiß nur ein Mensch. */
  async function testSound() {
    const silent = new Set(); // Ausgabewege, bei denen nichts zu hören war
    for (;;) {
      const note = notify({ title: 'Testton', text: 'Gleich hörst du drei Töne. Das kann eine halbe Minute dauern.', running: true, keep: false });
      let found;
      try { found = await api.waitForJob(await api.post('desktop/sound', { other: silent.size > 0 })); } catch (error) {
        if (!error.data?.text) throw error;
        await reportBox(error.message, error.hint, error.data.text);
        return;
      } finally { note.hide(); }
      if (silent.has(found.variant)) { await reportBox('Alle Ausgabewege sind probiert', NO_SOUND, found.text); return; }
      const last = silent.add(found.variant).size >= found.of;
      const heard = await dialog((close) => [h('h2', {}, 'Hast du drei Töne gehört?'), h('p', {}, 'Wenn nicht: Stell zuerst die Medienlautstärke lauter.'),
        h('p', { class: 'quiet' }, `Ausgabeweg ${found.variant} von ${found.of}: ${found.title}`),
        h('div', { class: 'dialog-buttons' }, h('button', { type: 'button', class: 'button', onclick: () => close('no') }, last ? 'Nein' : 'Nein, anderen Weg probieren'), h('button', { type: 'button', class: 'button primary', onclick: () => close('yes') }, 'Ja'))]);
      if (heard === 'yes') notify({ title: 'Der Ton ist eingerichtet', type: 'ok', keep: false });
      if (heard !== 'no') return;
      if (last) { await reportBox('Alle Ausgabewege sind probiert', NO_SOUND, found.text); return; }
    }
  }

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
        h('div', { class: 'go-row' }, s.running && !s.ready ? null : act(s.running ? 'Zum Linux-Desktop wechseln' : 'Linux-Desktop öffnen', () => (s.running ? api.switchToDesktop() : waitFor('desktop/open')), { name: 'desktop', type: 'primary big' }),
          s.running ? act('Beenden', async () => { await stop(allRuns().find((r) => r.id === s.running) || { id: s.running }); }, { name: 'stop' }) : null),
        s.running && !s.ready ? h('div', { class: 'callout' }, icon('refresh'), h('div', {}, h('p', {}, s.stage), h('p', { class: 'quiet' }, 'Du kannst TabDesk solange weiter benutzen.'))) : null,
        s.app === null && s.apk ? h('p', { class: 'quiet' }, 'Bleibt der Wechsel aus, fehlt vielleicht die App Termux:X11: ', h('a', { href: s.apk, target: '_blank', rel: 'noopener' }, 'App laden')) : null,
        s.running && s.stale ? h('div', { class: 'callout' }, icon('info'), h('div', {}, h('p', {}, 'Die neue Einstellung gilt erst nach einem Neustart des Linux-Desktops.'), h('div', {}, act('Neu starten', restart, { name: 'refresh', type: 'small' })))) : null,
        h('div', { class: 'form-row' }, h('strong', {}, 'Nichts zu sehen, oder er startet nicht?'), act('Bericht ansehen', () => black(s.display), { name: 'help' })),
        choice('Anzeige', 'display', s.display, [['sicher', 'Sicher'], ['schnell', 'Schnell']], '„Sicher“ hilft Geräten, die sonst schwarz bleiben. „Schnell“ kann flüssiger sein.'),
        s.has_sound ? choice('Ton', 'sound', s.sound, [['an', 'An'], ['aus', 'Aus']]) : null,
        s.has_sound ? (s.sound === 'aus' ? null : h('div', {}, act('Testton abspielen', testSound, { name: 'sound' }), h('p', { class: 'quiet' }, 'Geht auch, wenn der Linux-Desktop nicht läuft. TabDesk sucht dabei selbst den passenden Ausgabeweg.')))
          : h('div', { class: 'form-row' }, h('strong', {}, 'Ton'), h('span', { class: 'quiet' }, 'Damit Linux-Programme Ton ausgeben, fehlen noch ein paar kleine Pakete.'), s.setup ? act('Installation ansehen', () => openRun(allRuns().find((r) => r.id === s.setup)), { name: 'runs' }) : act('Ton einrichten', async () => { openRun(add(await api.post('desktop/setup'))); await refresh(); }, { name: 'sound' })),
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
