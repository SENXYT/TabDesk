// Laufende Programme: Terminalfenster, Übersicht und die Verbindung zur Live-Ausgabe.
import * as api from './api.js';
import * as fmt from './format.js';
import { appIcon, icon, programIcon } from './icons.js';
import { button, confirmBox, dialog, guard, h, notify } from './ui.js';
import { Win, windows } from './wm.js';
import { filesChanged } from './files.js';
import { pickFiles } from './picker.js';

export const live = new EventTarget(); // „change“: Liste geändert, „ended“: ein Programm ist fertig
let runs = new Map();
let rev = null;
let request = null;
const watchers = new Map(); // Kennung → {offset, write}
export const allRuns = () => [...runs.values()];
export const isActive = (run) => run?.state === 'running';

// --- Verbindung: eine einzige wartende Anfrage für alle Fenster ------------------------------

const bytes = (text) => Uint8Array.from(atob(text), (c) => c.charCodeAt(0));

export async function connectRuns() {
  for (;;) {
    request = new AbortController();
    const seen = Object.fromEntries([...watchers].map(([id, w]) => [id, w.offset]));
    let data;
    try { data = await api.poll({ seen, rev }, request.signal); } catch {
      rev = null;
      await new Promise((r) => setTimeout(r, 1500));
      continue;
    }
    if (!data) continue;
    for (const [id, part] of Object.entries(data.out)) {
      const watcher = watchers.get(id);
      if (!watcher || part.to <= watcher.offset) continue;
      watcher.offset = part.to;
      watcher.write(bytes(part.data));
    }
    data.gone.forEach((id) => watchers.delete(id));
    if (data.rev === rev) continue;
    rev = data.rev;
    const before = runs;
    runs = new Map(data.runs.map((r) => [r.id, r]));
    for (const run of runs.values()) if (isActive(before.get(run.id)) && !isActive(run)) live.dispatchEvent(new CustomEvent('ended', { detail: run }));
    live.dispatchEvent(new Event('change'));
  }
}
function watch(id, write) {
  watchers.set(id, { offset: 0, write });
  request?.abort();
  return () => watchers.delete(id);
}
/** Trägt ein gerade gestartetes Programm sofort ein, ohne auf die nächste Meldung zu warten. */
export function add(run) {
  if (!runs.has(run.id)) runs.set(run.id, run);
  live.dispatchEvent(new Event('change'));
  return run;
}

// --- Texte ---------------------------------------------------------------------------------------

export function duration(run) {
  const s = Math.max(0, Math.round((run.ended || Date.now() / 1000) - run.started));
  const two = (n) => String(n).padStart(2, '0');
  return s >= 3600 ? `${Math.floor(s / 3600)}:${two(Math.floor(s / 60) % 60)}:${two(s % 60)} Std.` : `${Math.floor(s / 60)}:${two(s % 60)} Min.`;
}
export function stateText(run) {
  if (run.state === 'running') return run.step ? `${run.step} …` : 'Läuft';
  if (run.state === 'done') return 'Fertig';
  if (run.state === 'stopped') return 'Gestoppt';
  if (run.state === 'lost') return 'Unterbrochen';
  if (run.code === 137 || run.code === -9) return 'Von Android beendet (signal 9)';
  return run.code ? `Mit Fehler beendet (${run.code})` : 'Mit Fehler beendet';
}
const badge = (run) => h('span', { class: `state ${run.state}` }, stateText(run));
const usageText = (usage) => [`CPU ${!usage || usage.measuring ? 'wird gemessen' : usage.cpu == null ? 'nicht verfügbar' : `${fmt.number(usage.cpu)} %`}`, `RAM ${!usage ? 'wird gemessen' : usage.ram == null ? 'nicht verfügbar' : fmt.size(usage.ram)}`];
const runIcon = (run) => (run.kind === 'terminal' ? appIcon('terminal') : run.kind === 'install' ? appIcon('store') : ['desktop', 'sound'].includes(run.kind) ? appIcon('desktop') : run.kind === 'winhost' ? appIcon('windows') : programIcon(run.title));

// Verbrauch nur abfragen, solange ihn jemand anzeigt.
const usageViews = new Set();
let usageTimer = null;
async function pollUsage() {
  if (usageTimer || !usageViews.size) return;
  usageTimer = true;
  try { const data = await api.get('runs/usage'); usageViews.forEach((view) => view(data)); } catch { /* offline zeigt sich selbst */ }
  usageTimer = setTimeout(() => { usageTimer = null; pollUsage(); }, 2000);
}
function showUsage(view) {
  usageViews.add(view);
  pollUsage();
  return () => usageViews.delete(view);
}

// --- Aktionen ---------------------------------------------------------------------------------------

export const stop = (run) => guard(() => api.post(`runs/${run.id}/stop`));
async function restart(run) {
  const next = add(await api.post(`runs/${run.id}/restart`));
  const open = windows.find((w) => w.runId === run.id);
  if (open) open.attach(next); else openRun(next);
}
/** Android trennt Adressen nicht nach Programmen, deshalb öffnet der Link in einem neuen Tab. */
const openWeb = (run) => window.open(run.url, '_blank', 'noopener');

async function saveFiles(run) {
  const job = await api.post(`runs/${run.id}/save-files`);
  const [path, count] = await api.waitForJob(job);
  filesChanged();
  notify({ title: `${fmt.count(count, 'Datei ist', 'Dateien sind')} in „Ergebnisse“`, type: 'ok', action: { label: 'Zeigen', run: () => live.dispatchEvent(new CustomEvent('show-files', { detail: path })) } });
}

// --- Terminalfenster -----------------------------------------------------------------------------------

const THEME = {
  background: '#12151c', foreground: '#e6eaf2', cursor: '#8ec5ff', cursorAccent: '#12151c', selectionBackground: '#3a5a8c',
  black: '#2a2f3a', red: '#ff7b72', green: '#6fdba5', yellow: '#f2c063', blue: '#74b4ff', magenta: '#d3a6ff', cyan: '#66d9e8', white: '#d5dbe6',
  brightBlack: '#7d8799', brightRed: '#ffa198', brightGreen: '#93eec0', brightYellow: '#ffd98a', brightBlue: '#a5d0ff', brightMagenta: '#e4c8ff', brightCyan: '#9beef8', brightWhite: '#ffffff',
};
const quote = (path) => (/^[\w./-]+$/.test(path) ? path : `'${path.replaceAll("'", "'\\''")}'`);

export async function openRun(run) {
  const open = windows.find((w) => w.runId === run.id);
  if (open) { open.z = 0; open.focus(); return; }
  const host = h('div', { class: 'term-host' });
  const status = h('div', { class: 'run-status' });
  const usage = h('span', { class: 'quiet usage' });
  const tools = h('div', { class: 'run-tools' });
  const input = h('input', { type: 'text', autocomplete: 'off', autocapitalize: 'off', spellcheck: false, placeholder: 'Eingabe', 'aria-label': 'Eingabe an das Programm', enterKeyHint: 'send' });
  const terminal = run.kind === 'terminal';

  // Tastendrücke gesammelt und in der richtigen Reihenfolge senden.
  let pending = '';
  let sending = false;
  async function send(text) {
    pending += text;
    if (sending) return;
    sending = true;
    try {
      while (pending) {
        const now = pending;
        pending = '';
        await api.post(`runs/${win.runId}/input`, { text: now });
      }
    } catch (error) {
      pending = '';
      if (error.code !== 'offline') notify({ title: error.message, text: error.hint, type: 'error', keep: false });
    } finally { sending = false; }
  }
  const key = (label, text, title) => h('button', { type: 'button', class: 'key', title, 'aria-label': title, onpointerdown: (e) => e.preventDefault(), onclick: () => send(text) }, label);
  async function insert(type) {
    const paths = await pickFiles({ type });
    if (!paths) return;
    const seen = await api.post('pick', { paths });
    const text = seen.paths.map((p) => (terminal ? quote(p) : p)).join(' ');
    const at = input.selectionStart ?? input.value.length;
    const gap = at && !/\s$/.test(input.value.slice(0, at)) ? ' ' : '';
    input.setRangeText(gap + text, at, input.selectionEnd ?? at, 'end');
    input.focus();
  }
  const line = h('form', { class: 'term-input', onsubmit: (e) => { e.preventDefault(); send(`${input.value}\r`); input.value = ''; } },
    h('div', { class: 'keys' },
      h('button', { type: 'button', class: 'key wide', onclick: () => guard(() => insert('file')) }, icon('file'), 'Datei einfügen'),
      h('button', { type: 'button', class: 'key wide', onclick: () => guard(() => insert('folder')) }, icon('move'), 'Ordner einfügen'),
      key('Strg+C', '\x03', 'Abbrechen, Strg+C'), key('Tab', '\t', 'Tabulator'), key('Esc', '\x1b', 'Escape'),
      key('↑', '\x1b[A', 'Pfeil hoch'), key('↓', '\x1b[B', 'Pfeil runter'), key('←', '\x1b[D', 'Pfeil links'), key('→', '\x1b[C', 'Pfeil rechts')),
    h('div', { class: 'line' }, input, h('button', { class: 'button primary', 'aria-label': 'Senden' }, icon('send'), h('span', {}, 'Senden'))));

  // Verständliche Erklärung, wenn TabDesk die Fehlermeldung kennt.
  const advice = h('div', { class: 'callout bad run-advice', role: 'status', hidden: true });
  let advised = null;
  function paintAdvice(r) {
    const a = isActive(r) ? null : r.advice;
    if (a === advised || (a && advised && a.title === advised.title)) return;
    advised = a || null;
    advice.hidden = !a;
    if (!a) return;
    const fix = a.fix && h('button', { type: 'button', class: 'button small primary', onclick: () => guard(async () => {
      fix.disabled = true;
      try { const next = add(await api.post(`runs/${win.runId}/fix`)); win.close(); openRun(next); } catch (error) {
        if (error.code !== 'desktop_setup') throw error;
        live.dispatchEvent(new Event('desktop-setup'));
      } finally { fix.disabled = false; }
    }) }, ['gui', 'windows'].includes(a.fix.kind) ? a.fix.name : `„${a.fix.name}“ installieren`);
    advice.replaceChildren(icon('warn'), h('div', {}, h('strong', {}, a.title), h('p', {}, a.text), fix || null));
  }

  let term = null;
  let unwatch = () => {};
  const current = () => runs.get(win.runId) || win.run;
  function paint() {
    const r = win.run = current();
    const active = isActive(r);
    const tool = (name, label, action, extra = '') => h('button', { type: 'button', class: `button small ${extra}`, onclick: () => guard(action) }, icon(name), label);
    status.replaceChildren(badge(r), h('span', { class: 'quiet' }, duration(r)), usage);
    tools.replaceChildren(...[
      r.url && active && tool('globe', 'Im Browser öffnen', () => openWeb(r), 'primary'),
      (r.gui || ['desktop', 'winhost'].includes(r.kind)) && active && tool('desktop', 'Zum Fenster wechseln', () => api.showRun(r), 'primary'),
      r.files > 0 && tool('Ergebnisse', `${fmt.count(r.files, 'neue Datei', 'neue Dateien')} in „Ergebnisse“ kopieren`, () => saveFiles(r), 'primary'),
      tool('copy', 'Text kopieren', copyText),
      r.restart && tool('refresh', active ? 'Neustarten' : 'Noch einmal starten', () => restart(r)),
      active && tool('stop', 'Stoppen', () => stop(r)),
    ].filter(Boolean));
    line.hidden = !active || ['install', 'desktop', 'sound', 'winhost'].includes(r.kind);
    paintAdvice(r);
    if (!active) usage.replaceChildren();
  }
  async function copyText() {
    let text = term.getSelection();
    if (!text) {
      const buffer = term.buffer.active;
      const lines = [];
      for (let i = 0; i < buffer.length; i++) {
        const row = buffer.getLine(i);
        if (row.isWrapped) lines[lines.length - 1] += row.translateToString(true); else lines.push(row.translateToString(true));
      }
      text = lines.join('\n').trimEnd();
    }
    await navigator.clipboard.writeText(text);
    notify({ title: 'Text ist kopiert', type: 'ok', keep: false });
  }

  const win = new Win({
    app: `run:${run.id}`, title: run.title, appIcon: () => runIcon(run), width: 60, height: 38,
    content: h('div', { class: 'run' }, h('div', { class: 'run-head' }, status, tools), advice, host, line),
    onClose: () => {
      unwatch(); unusage(); clearInterval(clock); live.removeEventListener('change', paint); size.disconnect(); term?.dispose();
      const r = current();
      if (!isActive(r)) return;
      if (r.kind === 'terminal') stop(r);
      else notify({ title: `„${r.title}“ läuft weiter`, text: 'Du findest es unter „Laufende Programme“.', keep: false, action: { label: 'Stoppen', run: () => stop(r) } });
    },
  });
  win.runId = run.id;
  win.run = run;
  const clock = setInterval(() => { if (isActive(current())) status.children[1].textContent = duration(current()); }, 1000);
  const unusage = showUsage((data) => { if (isActive(current())) usage.textContent = usageText(data.runs[win.runId]).join(' · '); });
  live.addEventListener('change', paint);

  let fitTimer;
  let fit = () => {};
  const size = new ResizeObserver(() => { clearTimeout(fitTimer); fitTimer = setTimeout(() => fit(), 60); });
  paint();

  const [{ Terminal }, { FitAddon }] = await Promise.all([import('../vendor/xterm/xterm.mjs'), import('../vendor/xterm/addon-fit.mjs')]);
  if (!windows.includes(win)) return;
  term = new Terminal({ theme: THEME, fontFamily: 'ui-monospace, "Roboto Mono", "DejaVu Sans Mono", monospace', fontSize: 14, lineHeight: 1.15, scrollback: 5000, cursorBlink: false });
  const addon = new FitAddon();
  term.loadAddon(addon);
  term.open(host);
  term.onData((text) => { if (isActive(current()) && current().kind !== 'install') send(text); });
  term.textarea.setAttribute('aria-label', 'Terminal');
  // Bildschirmtastaturen vertragen sich schlecht mit Terminals: Bei Touch dient die Eingabezeile.
  if (matchMedia('(pointer: coarse)').matches) term.textarea.inputMode = 'none';
  let last = '';
  fit = () => {
    if (win.minimized || !host.clientWidth) return;
    addon.fit();
    const now = `${win.runId} ${term.rows} ${term.cols}`;
    if (now === last || !isActive(current())) return;
    last = now;
    api.post(`runs/${win.runId}/resize`, { rows: term.rows, cols: term.cols }).catch(() => {});
  };
  // Mit dem Finger durch die Ausgabe wischen.
  let from = null;
  host.addEventListener('pointerdown', (e) => { if (e.pointerType !== 'mouse') from = { y: e.clientY, id: e.pointerId }; });
  host.addEventListener('pointermove', (e) => {
    if (from?.id !== e.pointerId) return;
    const row = host.clientHeight / term.rows;
    const lines = Math.trunc((from.y - e.clientY) / row);
    if (!lines) return;
    from.y -= lines * row;
    term.scrollLines(lines);
  });
  for (const type of ['pointerup', 'pointercancel']) host.addEventListener(type, () => { from = null; });

  win.attach = (next) => {
    unwatch();
    if (next.id !== win.runId) { term.reset(); Object.assign(win, { runId: next.id, run: next, app: `run:${next.id}` }); }
    unwatch = watch(next.id, (data) => term?.write(data));
    paint();
    fit();
  };
  win.attach(run);
  size.observe(host);
  if (matchMedia('(pointer: fine)').matches && run.kind !== 'install') term.focus();
}

export const openTerminal = () => guard(async () => openRun(add(await api.post('terminal'))));

// --- Übersicht --------------------------------------------------------------------------------------------

export function openRuns() {
  const open = windows.find((w) => w.app === 'runs');
  if (open) { open.z = 0; open.focus(); return; }
  const list = h('div', { class: 'run-list' });
  const system = h('div', { class: 'run-system quiet' });
  let usage = {};
  function paint() {
    const all = allRuns().sort((a, b) => isActive(b) - isActive(a) || b.started - a.started);
    list.replaceChildren(...(all.length ? all.map((run) => {
      const active = isActive(run);
      return h('div', { class: 'run-row' }, h('button', { type: 'button', class: 'run-open', onclick: () => openRun(run) }, runIcon(run),
        h('span', { class: 'grow' }, h('strong', {}, run.title), h('span', { class: 'run-facts' }, badge(run), h('span', {}, duration(run)), active ? usageText(usage[run.id]).map((t) => h('span', {}, t)) : null))),
      active && (run.gui || ['desktop', 'winhost'].includes(run.kind)) ? button('desktop', 'Zum Fenster wechseln', () => guard(() => api.showRun(run))) : null,
      active ? button('stop', `${run.title} stoppen`, () => stop(run)) : null,
      run.restart ? button('refresh', `${run.title} neu starten`, () => guard(() => restart(run))) : null,
      active ? null : button('close', `${run.title} aus der Liste entfernen`, () => guard(() => api.post(`runs/${run.id}/forget`))));
    }) : [h('div', { class: 'fm-empty' }, h('p', {}, 'Gerade läuft kein Programm.'))]));
  }
  const unusage = showUsage((data) => {
    usage = data.runs;
    const { ram, cpu } = data.system;
    system.textContent = `Tablet: RAM ${ram ? `${fmt.size(ram.available)} von ${fmt.size(ram.total)} frei` : 'nicht verfügbar'} · CPU ${cpu === null ? 'nicht verfügbar' : `${fmt.number(cpu)} %`}`;
    paint();
  });
  live.addEventListener('change', paint);
  paint();
  new Win({ app: 'runs', title: 'Laufende Programme', appIcon: () => appIcon('runs'), width: 48, height: 32, content: h('div', { class: 'runs' }, list, system), onClose: () => { unusage(); live.removeEventListener('change', paint); } });
}

// --- Gespeicherte Protokolle -----------------------------------------------------------------------------------

export async function openLogs(name, title) {
  const { logs } = await api.get(`logs/${name}`);
  return dialog((close) => {
    const text = h('pre', { class: 'log-text' }, logs.length ? 'Tippe links ein Protokoll an.' : 'Es gibt noch keine Protokolle. Starte das Programm zuerst.');
    const show = (log, target) => guard(async () => {
      const data = await api.get(`logs/${name}/${log.log}`);
      target.parentElement.querySelectorAll('.current').forEach((n) => n.classList.remove('current'));
      target.classList.add('current');
      text.textContent = (data.truncated ? '[Anfang gekürzt]\n' : '') + (data.text || '(keine Ausgabe)');
      text.scrollTop = text.scrollHeight;
    });
    const items = logs.map((log) => h('button', { type: 'button', class: 'log-item', onclick: (e) => show(log, e.currentTarget) }, h('strong', {}, fmt.date(log.started)), h('span', {}, `${log.kind === 'install' ? 'Installation · ' : ''}${stateText(log)}`)));
    setTimeout(() => items[0]?.click());
    return [h('header', { class: 'pick-head' }, h('h2', {}, `Protokolle: ${title}`), button('close', 'Schließen', () => close())), h('div', { class: 'logs' }, h('div', { class: 'log-list' }, items), text)];
  }, { className: 'pick' });
}

/** Fragt nach, bevor TabDesk beendet wird und Programme mit beendet. */
export async function mayQuit() {
  const active = allRuns().filter(isActive);
  return confirmBox({
    title: 'TabDesk beenden?', ok: 'Beenden', danger: active.length > 0,
    text: active.length ? `Diese Programme werden dabei gestoppt: ${active.map((r) => r.title).join(', ')}. Nicht Gespeichertes geht verloren.` : 'Deine Dateien bleiben erhalten. Zum Starten tippst du wieder auf den Startknopf.',
  });
}
