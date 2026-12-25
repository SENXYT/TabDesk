// Programme installieren, bedienen, anpassen und entfernen.
import * as api from './api.js';
import * as fmt from './format.js';
import { appIcon, icon, programIcon } from './icons.js';
import { button, confirmBox, dialog, guard, h, notify, showError } from './ui.js';
import { Win, windows } from './wm.js';
import { filesChanged, runJob } from './files.js';
import { pickFiles } from './picker.js';
import { add, allRuns, isActive, live, openLogs, openRun, openRuns } from './runs.js';
import { linkForm } from './downloads.js';
import { openDesktop } from './desktop.js';

export const changed = new EventTarget();
let installed = [];
export const programs = () => installed;
export async function loadPrograms() {
  ({ programs: installed } = await api.get('programs'));
  changed.dispatchEvent(new Event('change'));
}

const KIND = { python: 'Python-Programm', node: 'Node.js-Programm', script: 'Shell-Skript', binary: 'Fertiges Linux-Programm', apt: 'Debian-Programm', go: 'Go-Programm', rust: 'Rust-Programm' };
const act = (label, action, { name, type = '', disabled = false } = {}) => h('button', { type: 'button', class: `button ${type}`, disabled, onclick: () => guard(action) }, name ? icon(name) : null, label);

live.addEventListener('desktop-setup', () => openDesktop('Dieses Programm hat ein eigenes Fenster. Dafür braucht TabDesk noch den Linux-Desktop.'));
live.addEventListener('ended', async ({ detail: run }) => {
  if (run.program === 'linux.desktop') {
    if (run.state !== 'stopped') notify({ title: run.state === 'done' ? 'Der Linux-Desktop ist bereit' : 'Der Linux-Desktop ließ sich nicht einrichten', type: run.state === 'done' ? 'ok' : 'error', action: { label: 'Zeigen', run: () => (run.state === 'done' ? openDesktop() : openRun(run)) } });
    return;
  }
  if (run.program === 'linux.updates') {
    if (run.state !== 'stopped') notify({ title: run.state === 'done' ? 'Debian ist aktuell' : 'Debian ließ sich nicht ganz aktualisieren', text: run.state === 'done' ? '' : 'Versuche es noch einmal. TabDesk setzt dann dort fort.', type: run.state === 'done' ? 'ok' : 'error', action: run.state === 'done' ? null : { label: 'Zeigen', run: () => openRun(run) } });
    return;
  }
  const shown = windows.some((w) => w.runId === run.id && !w.minimized);
  if (run.kind === 'install') {
    await loadPrograms().catch(() => {});
    const open = windows.find((w) => w.runId === run.id && !w.minimized);
    if (run.installed && open) {
      // Der Nutzer hat zugesehen: gleich weiter zum fertigen Programm.
      open.close();
      openProgram(run.installed);
      notify({ title: `„${installed.find((p) => p.id === run.installed)?.name}“ ist bereit`, type: 'ok' });
    } else if (run.installed) notify({ title: `„${installed.find((p) => p.id === run.installed)?.name || run.title}“ ist bereit`, type: 'ok', action: { label: 'Öffnen', run: () => openProgram(run.installed) } });
    else if (run.state === 'error') notify({ title: 'Die Installation hat nicht geklappt', text: 'Es wurde nichts verändert.', type: 'error', action: shown ? null : { label: 'Zeigen', run: () => openRun(run) } });
  } else if (run.kind === 'program') {
    filesChanged();
    if (!shown && run.state !== 'stopped') notify({ title: `„${run.title}“ ${run.state === 'done' ? 'ist fertig' : 'wurde mit einem Fehler beendet'}`, type: run.state === 'done' ? 'ok' : 'error', action: { label: 'Zeigen', run: () => openRun(run) } });
  }
});

// --- Laden: Link einfügen, prüfen, bestätigen --------------------------------------------------------

const LINK = /github\.com[/:][^/\s]+\/[^/\s]+/i;

export function openStore(url = '') {
  const open = windows.find((w) => w.app === 'store');
  if (open) { open.z = 0; open.focus(); if (url) open.check(url); return; }
  const body = h('div', { class: 'page store' });
  let plan = null;
  let job = null;
  const drop = () => { if (plan?.plan) api.post('programs/discard', { plan: plan.plan }).catch(() => {}); plan = null; };

  async function check(body_) {
    const cancel = act('Abbrechen', () => api.post(`jobs/${job.id}/cancel`));
    body.replaceChildren(h('div', { class: 'wait' }, h('div', { class: 'spinner' }), h('p', {}, 'TabDesk sieht nach, ob das Programm auf deinem Tablet läuft und was es braucht. Installiert oder gestartet wird noch nichts.'), cancel));
    try {
      job = await api.post('programs/inspect', body_);
      plan = await api.waitForJob(job);
    } catch (error) {
      home();
      if (error.code === 'installed') openProgram(error.data.program); else showError(error);
      return;
    } finally { job = null; }
    if (!windows.includes(win)) { drop(); return; }
    if (plan.current) { plan = null; home(); notify({ title: 'Schon aktuell', text: 'Es gibt keine neuere Version.', type: 'ok', keep: false }); return; }
    showPlan();
  }

  let search = '';
  let round = 0;

  function home() {
    const results = h('div', { class: 'store-results' });
    const { form, input } = linkForm({
      label: 'Programm suchen oder GitHub-Link einfügen', placeholder: 'Suchen oder https://github.com/…', ok: 'Weiter',
      submit: async (text) => {
        if (LINK.test(text)) { search = ''; check({ url: text }); return false; }
        if (/^https?:|github\.com/i.test(text.trim())) throw Object.assign(new Error('Das ist kein Link zu einem GitHub-Projekt.'), { hint: 'Er sieht so aus: https://github.com/name/projekt' });
        await paint();
        return false;
      },
    });
    input.value = search;
    input.inputMode = 'search';
    let timer;
    input.addEventListener('input', () => { clearTimeout(timer); search = input.value; timer = setTimeout(() => guard(paint), 250); });

    const offer = (p) => h('button', { type: 'button', class: 'choice program', onclick: () => (p.installed ? openProgram(p.installed) : check({ debian: p.package })) }, programIcon(p.name), h('strong', {}, p.name),
      h('span', {}, p.text, h('small', {}, p.installed ? 'Installiert' : p.window ? 'Eigenes Fenster' : 'Terminal')));
    const mine = (list) => h('div', { class: 'program-list' }, list.map((p) => h('button', { type: 'button', class: 'choice program', onclick: () => openProgram(p.id) }, programIcon(p.name), h('strong', {}, p.name), h('span', {}, p.about || KIND[p.kind]))));
    const refresh = async () => {
      results.replaceChildren(h('div', { class: 'wait' }, h('div', { class: 'spinner' }), h('p', {}, 'Die Programmliste von Debian wird geladen. Das kann eine Minute dauern.')));
      try { await api.waitForJob(await api.post('catalog/refresh')); } finally { if (results.isConnected) await paint(); }
    };
    async function paint() {
      const mark = ++round;
      const text = LINK.test(search) ? '' : search.trim();
      const { age, results: found, groups } = await api.get('catalog', { q: text });
      if (mark !== round || !results.isConnected) return;
      const own = installed.filter((p) => !text || `${p.name} ${p.repo}`.toLowerCase().includes(text.toLowerCase()));
      const old = age === null ? null : Math.floor(age / 86400);
      results.replaceChildren(...[
        own.length ? h('section', {}, h('h2', {}, 'Installiert'), mine(own)) : null,
        age === null ? h('section', {}, h('h2', {}, 'Programmkatalog'), h('p', { class: 'quiet' }, 'Debian bietet Tausende geprüfte Programme, die auf deinem Tablet laufen können. TabDesk lädt dafür einmal die Liste, etwa 20 MB.'), h('div', {}, act('Katalog laden', refresh, { name: 'Downloads', type: 'primary' }))) : null,
        text && age !== null ? h('section', {}, h('h2', {}, 'Im Katalog'), found.length ? h('div', { class: 'program-list' }, found.map(offer)) : h('p', { class: 'quiet' }, 'Nichts gefunden. Versuche ein anderes oder englisches Wort. Auf GitHub gibt es noch mehr, füge dafür den Link hier oben ein.')) : null,
        ...groups.map((g) => h('section', {}, h('h2', {}, g.title), h('div', { class: 'program-list' }, g.programs.map(offer)))),
        age === null ? null : h('p', { class: 'quiet store-age' }, `Liste von Debian, ${old ? `${fmt.count(old, 'Tag', 'Tage')} alt` : 'von heute'}. `, h('button', { type: 'button', class: 'button small', onclick: () => guard(refresh) }, icon('refresh'), 'Neu laden')),
      ].filter(Boolean));
    }
    repaint = () => { if (results.isConnected) guard(paint); };
    body.replaceChildren(h('section', {}, h('h2', {}, 'Programm finden'), form), results);
    guard(paint);
    if (matchMedia('(pointer: fine)').matches) input.focus();
  }
  let repaint = () => {};
  const onChange = () => { if (!plan && !job) repaint(); };
  changed.addEventListener('change', onChange);

  function showPlan() {
    const head = h('header', { class: 'plan-head' }, programIcon(plan.name), h('div', {}, h('h2', {}, plan.update ? `${plan.name} aktualisieren` : plan.name), plan.about ? h('p', {}, plan.about) : null,
      h('p', { class: 'quiet' }, ['Quelle: ', h('a', { href: plan.source, target: '_blank', rel: 'noopener noreferrer' }, plan.source.replace('https://', '')), typeof plan.stars === 'number' ? ` · ${fmt.number(plan.stars)} Sterne` : ''])));
    const blockers = plan.blockers.length ? h('div', { class: 'callout bad' }, icon('warn'), h('div', {}, h('strong', {}, 'Das läuft auf deinem Tablet nicht'), plan.blockers.map((b) => h('p', {}, b)))) : null;
    const back = act('Zurück', () => { drop(); home(); });
    if (!plan.kind) { body.replaceChildren(head, blockers, h('div', { class: 'plan-foot' }, back)); body.scrollTop = 0; plan = null; return; }

    const name = h('input', { type: 'text', value: plan.name, maxLength: 60, autocomplete: 'off', 'aria-label': 'Name' });
    let start = 0;
    const starts = h('div', { class: 'radio-list', role: 'radiogroup', 'aria-label': 'Startbefehl' }, plan.starts.map((s, i) => h('label', { class: 'radio' }, h('input', { type: 'radio', name: `start-${plan.plan}`, checked: i === 0, onchange: () => { start = i; } }), h('code', {}, s.label))));
    if (plan.starts.length > 4) [...starts.children].slice(4).forEach((n) => { n.hidden = true; });
    const more = plan.starts.length > 4 ? h('button', { type: 'button', class: 'button small', onclick: () => { [...starts.children].forEach((n) => { n.hidden = false; }); more.remove(); } }, 'Alle zeigen') : null;
    const apt = new Set(plan.apt.filter((a) => a.on).map((a) => a.name));
    const ready = ['binary', 'apt'].includes(plan.kind);
    const pack = (p) => h('li', { class: p.state }, h('strong', {}, p.name), h('span', {}, [p.version || p.spec, p.size ? fmt.size(p.size) : '', p.note].filter(Boolean).join(' · ')));
    const list = plan.packages.length ? h('details', { open: plan.packages.length <= 6 || plan.packages.some((p) => p.state !== 'ok') }, h('summary', {}, ready ? 'Fertiges Programm' : fmt.count(plan.packages.length, 'Zusatzpaket', 'Zusatzpakete')), h('ul', { class: 'packs' }, plan.packages.map(pack))) : null;
    const aptList = plan.apt.length ? h('details', { open: true }, h('summary', {}, 'Debian-Pakete'), plan.apt.map((a) => h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: a.on, onchange: (e) => (e.target.checked ? apt.add(a.name) : apt.delete(a.name)) }), h('span', {}, h('code', {}, a.name), ` ${a.why}`)))) : null;
    const install = act(plan.blockers.length ? 'Trotzdem versuchen' : plan.update ? 'Aktualisieren' : 'Installieren', async () => {
      install.disabled = true;
      try {
        const run = await api.post('programs/install', { plan: plan.plan, start, apt: [...apt], name: name.value });
        plan = null;
        home();
        openRun(add(run));
      } finally { install.disabled = false; }
    }, { type: plan.blockers.length ? '' : 'primary' });
    body.replaceChildren(...[head, blockers,
      plan.notes.length ? h('div', { class: 'callout' }, icon('info'), h('div', {}, plan.notes.map((n) => h('p', {}, n)))) : null,
      plan.update ? null : h('label', { class: 'form-row' }, h('strong', {}, 'Name'), name),
      h('div', { class: 'form-row' }, h('strong', {}, 'Startbefehl'), plan.starts.length > 1 ? h('span', { class: 'quiet' }, 'TabDesk schlägt den ersten vor. Du kannst das später ändern.') : null, starts, more),
      h('div', { class: 'form-row' }, h('strong', {}, 'Das wird installiert'), h('span', { class: 'quiet' }, `${plan.debian ? 'Aus der Paketsammlung von Debian' : KIND[plan.kind]}${ready ? '' : `, ${fmt.count(plan.files, 'Datei', 'Dateien')} von GitHub, Stand ${plan.commit.slice(0, 7)}`}.`), plan.tools.map((t) => h('p', { class: 'quiet' }, `Dazu: ${t}`)), list, aptList),
      h('div', { class: 'callout warn' }, icon('warn'), h('div', {}, h('strong', {}, 'Vertraust du diesem Programm?'), h('p', {}, plan.debian ? 'Debian prüft und unterschreibt seine Pakete. Trotzdem gilt: ' : '', 'proot ist keine Sandbox. Ein bösartiges Programm könnte auf alles zugreifen, was Termux darf, auch auf deine Fotos und Dateien. Das gilt schon beim Installieren.'))),
      h('div', { class: 'plan-foot' }, back, install)].filter(Boolean));
    body.scrollTop = 0;
  }

  const win = new Win({
    app: 'store', title: 'Programme', appIcon: () => appIcon('store'), width: 50, height: 42, content: body,
    onClose: () => { changed.removeEventListener('change', onChange); if (job) api.post(`jobs/${job.id}/cancel`).catch(() => {}); drop(); },
  });
  win.check = (text) => { if (!job) { drop(); check({ url: text }); } };
  win.update = (id) => { if (!job) { drop(); check({ update: id }); } };
  home();
  if (url) win.check(url);
}

// --- Formular ------------------------------------------------------------------------------------------

function fieldInput(field, value, set) {
  if (['file', 'files', 'folder'].includes(field.type)) {
    let paths = Array.isArray(value) ? value : [];
    const chosen = h('div', { class: 'chosen' });
    const label = { file: 'Datei auswählen', files: 'Dateien auswählen', folder: 'Ordner auswählen' }[field.type];
    const paint = () => chosen.replaceChildren(...paths.map((p) => h('span', { class: 'chip' }, icon(field.type === 'folder' ? 'files' : 'file'), h('span', { title: p }, fmt.nameOf(p)), button('close', `${fmt.nameOf(p)} entfernen`, () => { paths = paths.filter((x) => x !== p); set(paths); paint(); }))));
    paint();
    return h('div', { class: 'pick-row' }, h('button', { type: 'button', class: 'button', onclick: () => guard(async () => {
      const got = await pickFiles({ type: field.type, accept: field.accept, title: `${field.label}: ${label}` });
      if (got) { paths = got; set(paths); paint(); }
    }) }, icon(field.type === 'folder' ? 'move' : 'select'), label), chosen);
  }
  if (field.type === 'save') {
    let { folder = '/Ergebnisse', name = '' } = value || {};
    const where = h('span', {});
    const tell = () => { where.textContent = `in „${fmt.nameOf(folder)}“`; set({ folder, name }); };
    const input = h('input', { type: 'text', value: name, autocomplete: 'off', spellcheck: false, placeholder: field.default ? fmt.nameOf(field.default) : 'Dateiname, z. B. ergebnis.txt', 'aria-label': field.label, oninput: (e) => { name = e.target.value; tell(); } });
    tell();
    return h('div', { class: 'pick-row' }, input, h('button', { type: 'button', class: 'button', onclick: () => guard(async () => { const got = await pickFiles({ type: 'folder', title: 'Wohin speichern?', start: folder }); if (got) { [folder] = got; tell(); } }) }, icon('move'), where));
  }
  if (field.type === 'switch') return h('label', { class: 'switch' }, h('input', { type: 'checkbox', role: 'switch', checked: value === true, 'aria-label': field.label, onchange: (e) => set(e.target.checked) }), h('span', {}));
  if (field.type === 'choice') {
    return h('select', { 'aria-label': field.label, onchange: (e) => set(e.target.value) }, field.required && !field.default ? h('option', { value: '' }, 'Bitte wählen') : h('option', { value: '' }, field.default ? `Standard (${field.default})` : 'Nicht angeben'),
      field.choices.map((c) => h('option', { value: c, selected: c === value }, c)));
  }
  return h('input', { type: 'text', inputMode: field.type === 'number' ? 'decimal' : 'text', value: value ?? '', autocomplete: 'off', autocapitalize: 'off', spellcheck: false, placeholder: field.default ? `Standard: ${field.default}` : field.multiple ? 'Mehrere mit Leerzeichen trennen. Gehört Text zusammen: "so schreiben"' : '', 'aria-label': field.label, oninput: (e) => set(e.target.value) });
}

/** prefill: {field, command, paths} aus „Öffnen mit“ */
export async function openProgram(id, prefill = null) {
  let program;
  try { program = await api.get(`programs/${id}`); } catch (error) { showError(error); return; }
  const open = windows.find((w) => w.app === `program:${id}`);
  if (open) { open.z = 0; open.focus(); if (prefill) open.prefill(prefill); return; }
  const body = h('div', { class: 'page program-page' });
  let values = { ...program.values };
  let extra = program.extra;
  let editing = false;
  const fill = (p) => { values[p.field] = p.paths; if (p.command) values[':command'] = p.command; };
  if (prefill) fill(prefill);

  function main() {
    editing = false;
    const commands = [...new Set(program.fields.map((f) => f.command).filter(Boolean))];
    if (commands.length && !commands.includes(values[':command'])) values[':command'] = commands[0];
    const form = h('div', { class: 'fields' });
    const paintFields = () => {
      const shown = program.fields.filter((f) => !f.command || f.command === values[':command']);
      const row = (f) => h('div', { class: `field f-${f.type}`, data: { field: f.id } }, h('div', { class: 'field-text' }, h('strong', {}, f.label, f.required ? h('em', {}, ' nötig') : null), f.help ? h('span', { class: 'quiet' }, f.help) : null), fieldInput(f, values[f.id], (v) => { values[f.id] = v; const note = [...form.querySelectorAll('.field')].find((n) => n.dataset.field === f.id)?.querySelector('.field-error'); if (note) note.hidden = true; }), h('p', { class: 'field-error', role: 'alert', hidden: true }));
      const important = shown.filter((f) => f.required || !f.flag || ['file', 'files', 'folder', 'save'].includes(f.type));
      const others = shown.filter((f) => !important.includes(f));
      const direct = others.length <= 6 || !important.length;
      form.replaceChildren(...important.map(row), ...(direct ? others.map(row) : []),
        ...(direct ? [] : [h('details', { open: others.some((f) => values[f.id] && !important.includes(f)) }, h('summary', {}, `Weitere Einstellungen (${others.length})`), others.map(row))]));
    };
    paintFields();
    const extraRow = h('details', { open: Boolean(extra) }, h('summary', {}, 'Zusätzliche Angaben'), h('div', { class: 'field' }, h('span', { class: 'quiet' }, 'Für Fortgeschrittene: wird unverändert an den Startbefehl gehängt.'), h('input', { type: 'text', value: extra, autocomplete: 'off', autocapitalize: 'off', spellcheck: false, 'aria-label': 'Zusätzliche Angaben', oninput: (e) => { extra = e.target.value; } })));
    const go = act('Starten', async () => {
      form.querySelectorAll('.field-error').forEach((n) => { n.hidden = true; });
      go.disabled = true;
      try { openRun(add(await api.post(`programs/${id}/start`, { values, extra }))); } catch (error) {
        if (error.code === 'desktop_setup') { openDesktop(`„${program.name}“ hat ein eigenes Fenster. Dafür braucht TabDesk noch den Linux-Desktop.`); return; }
        const at = error.data?.field && [...form.querySelectorAll('.field')].find((n) => n.dataset.field === error.data.field);
        if (!at) throw error;
        at.closest('details')?.setAttribute('open', '');
        const note = at.querySelector('.field-error');
        note.hidden = false;
        note.textContent = `${error.message} ${error.hint}`;
        at.scrollIntoView({ block: 'center' });
      } finally { go.disabled = false; }
    }, { name: 'play', type: 'primary big' });
    const running = h('span', { class: 'quiet' });
    paintRunning = () => { const n = allRuns().filter((r) => r.program === id && r.kind === 'program' && isActive(r)).length; running.replaceChildren(...(n ? [h('button', { type: 'button', class: 'button small', onclick: openRuns }, icon('runs'), n === 1 ? 'Läuft gerade' : `Läuft ${n}-mal`)] : [])); };
    paintRunning();
    body.replaceChildren(...[
      h('header', { class: 'plan-head' }, programIcon(program.name), h('div', {}, h('h2', {}, program.name), program.about ? h('p', {}, program.about) : null, h('code', { class: 'quiet' }, program.command))),
      program.gui ? h('div', { class: 'callout' }, icon('info'), h('div', {}, h('strong', {}, 'Dieses Programm hat ein eigenes Fenster'), h('p', {}, 'Beim Starten wechselt TabDesk zum Linux-Desktop. Zurück geht es dort unten links. Stimmt das mit dem Fenster nicht, ändere es unter „Anpassen“.'))) : null,
      commands.length ? h('label', { class: 'field' }, h('strong', {}, 'Was soll das Programm tun?'), h('select', { onchange: (e) => { values[':command'] = e.target.value; paintFields(); } }, commands.map((c) => h('option', { value: c, selected: c === values[':command'] }, c)))) : null,
      program.fields.length ? form : h('p', { class: 'quiet' }, 'Dieses Programm braucht keine Angaben. Fehlt etwas? Unter „Anpassen“ kannst du Felder anlegen.'),
      extraRow, h('div', { class: 'go-row' }, go, running),
      h('div', { class: 'program-tools' }, act('Anpassen', edit, { name: 'settings' }), act('Aktualisieren', () => startUpdate(id), { name: 'refresh' }), program.previous ? act('Vorige Version', () => goBack(program), { name: 'restoreItem' }) : null,
        act('Protokolle', () => openLogs(id, program.name), { name: 'log' }), act('Deinstallieren', () => uninstall(program), { name: 'trash' })),
    ].filter(Boolean));
  }
  let paintRunning = () => {};

  // --- Anpassen ---

  const TYPES = [['file', 'Datei'], ['files', 'Mehrere Dateien'], ['folder', 'Ordner'], ['save', 'Datei speichern unter'], ['text', 'Text'], ['number', 'Zahl'], ['choice', 'Auswahlliste'], ['switch', 'Schalter']];
  function edit() {
    editing = true;
    let fields = structuredClone(program.fields);
    const name = h('input', { type: 'text', value: program.name, maxLength: 60, autocomplete: 'off', 'aria-label': 'Name' });
    const command = h('input', { type: 'text', value: program.command, autocomplete: 'off', autocapitalize: 'off', spellcheck: false, 'aria-label': 'Startbefehl' });
    const starts = program.starts.length > 1 ? h('select', { 'aria-label': 'Startbefehl auswählen', onchange: (e) => guard(async () => { if (!e.target.value) return; program = await put({ start: Number(e.target.value) }); values = { ...program.values }; edit(); }) }, h('option', { value: '' }, 'Anderen Vorschlag benutzen …'), program.starts.map((s, i) => h('option', { value: i }, s.label))) : null;
    const cwd = h('select', { 'aria-label': 'Arbeitsordner' }, h('option', { value: 'code', selected: program.cwd === 'code' }, 'Programmordner'), h('option', { value: 'results', selected: program.cwd !== 'code' }, 'Ordner „Ergebnisse“'));
    const gui = h('input', { type: 'checkbox', checked: Boolean(program.gui) });
    const list = h('div', { class: 'edit-fields' });
    const paint = () => list.replaceChildren(...fields.map((f, i) => {
      const text = (label, key, extra_ = {}) => h('label', {}, h('span', {}, label), h('input', { type: 'text', value: f[key] ?? '', autocomplete: 'off', autocapitalize: 'off', spellcheck: false, onchange: (e) => { f[key] = e.target.value; }, ...extra_ }));
      const move = (to) => { [fields[i], fields[to]] = [fields[to], fields[i]]; paint(); };
      return h('div', { class: 'edit-field' }, text('Name', 'label'),
        h('label', {}, h('span', {}, 'Art'), h('select', { onchange: (e) => { f.type = e.target.value; if (f.type !== 'files') f.multiple = null; paint(); } }, TYPES.map(([v, l]) => h('option', { value: v, selected: v === f.type }, l)))),
        text('Option', 'flag', { placeholder: f.type === 'switch' ? '--schnell' : 'leer = ohne' }),
        f.type === 'choice' ? h('label', { class: 'wide' }, h('span', {}, 'Möglichkeiten, mit Komma getrennt'), h('input', { type: 'text', value: f.choices.join(', '), onchange: (e) => { f.choices = e.target.value.split(',').map((c) => c.trim()).filter(Boolean); } })) : null,
        h('div', { class: 'edit-foot' }, f.type === 'switch' ? h('span', { class: 'grow' }) : h('label', { class: 'check grow' }, h('input', { type: 'checkbox', checked: f.required, onchange: (e) => { f.required = e.target.checked; } }), 'Muss ausgefüllt sein'),
          button('up', 'Nach oben', () => move(i - 1), { disabled: i === 0 }), button('trash', `Feld „${f.label}“ entfernen`, () => { fields.splice(i, 1); paint(); })));
    }));
    paint();
    const detect = act('Aus Hilfetext erkennen', async () => {
      if (!await confirmBox({ title: 'Programm kurz starten?', text: 'TabDesk startet das Programm einmal mit „--help“ und liest seine Eingaben aus. Die Felder unten werden ersetzt.', ok: 'Starten' })) return;
      detect.disabled = true;
      try { ({ fields } = await api.waitForJob(await api.post(`programs/${id}/help`))); paint(); } finally { detect.disabled = false; }
    }, { name: 'search' });
    const put = (changes) => api.put(`programs/${id}`, changes);
    body.replaceChildren(h('h2', {}, `${program.name} anpassen`), h('label', { class: 'form-row' }, h('strong', {}, 'Name'), name),
      h('div', { class: 'form-row' }, h('strong', {}, 'Startbefehl'), command, starts),
      h('label', { class: 'form-row' }, h('strong', {}, 'Programm arbeitet im'), cwd),
      h('label', { class: 'check' }, gui, 'Das Programm hat ein eigenes Fenster'),
      h('div', { class: 'form-row' }, h('strong', {}, 'Formular'), h('span', { class: 'quiet' }, 'Jedes Feld wird beim Starten an das Programm übergeben. Bei „Option“ steht, wie: --name für eine Option, API_KEY (groß geschrieben) für eine Umgebungsvariable.'), list,
        h('div', { class: 'program-tools' }, act('Feld hinzufügen', () => { fields.push({ label: '', type: 'file', flag: '', choices: [], accept: [], required: false }); paint(); list.lastChild.querySelector('input').focus(); }, { name: 'plus' }), detect)),
      h('div', { class: 'plan-foot' }, act('Abbrechen', main), act('Speichern', async () => {
        const changes = { name: name.value, cwd: cwd.value, gui: gui.checked };
        if (command.value.trim() !== program.command) changes.command = command.value;
        if (JSON.stringify(fields) !== JSON.stringify(program.fields)) changes.fields = fields;
        program = await put(changes);
        win.setTitle(program.name);
        await loadPrograms();
        main();
      }, { type: 'primary' })));
    body.scrollTop = 0;
  }

  const win = new Win({ app: `program:${id}`, title: program.name, appIcon: () => programIcon(program.name), width: 46, height: 45, content: body, onBack: () => { if (editing) main(); }, onClose: () => { changed.removeEventListener('change', onChange); live.removeEventListener('change', onLive); } });
  win.prefill = (p) => { fill(p); main(); };
  const onLive = () => paintRunning();
  const onChange = async () => {
    const now = installed.find((p) => p.id === id);
    if (!now) { win.close(); return; }
    if (now.version !== program.version) { program = now; if (!editing) main(); }
  };
  changed.addEventListener('change', onChange);
  live.addEventListener('change', onLive);
  main();
}

export function startUpdate(id) {
  openStore();
  windows.find((w) => w.app === 'store').update(id);
}

/** Wechselt zwischen der jetzigen und der vorigen Version hin und her. */
export async function goBack(program) {
  if (!await confirmBox({ title: `„${program.name}“ zurückstellen?`, text: 'Danach startet wieder die vorige Version. Die jetzige bleibt liegen, du kannst genauso zurückwechseln. Hat das Programm eigene Dateien seitdem geändert, gelten wieder die alten.', ok: 'Vorige Version nehmen' })) return;
  await api.post(`programs/${program.id}/back`);
  await loadPrograms();
  notify({ title: `„${program.name}“ nutzt jetzt die andere Version`, type: 'ok', keep: false });
}

export async function uninstall(program) {
  const { count } = await api.get(`programs/${program.id}/own-files`);
  let keep = count > 0;
  const ok = await dialog((close) => [h('h2', {}, `„${program.name}“ deinstallieren?`), h('p', {}, 'Das Programm und seine Zusatzpakete werden endgültig gelöscht. Deine Dateien im TabDesk-Ordner bleiben.'),
    count ? h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: true, onchange: (e) => { keep = e.target.checked; } }), `${fmt.count(count, 'Datei', 'Dateien')}, die das Programm angelegt hat, in „Ergebnisse“ sichern`) : null,
    h('div', { class: 'dialog-buttons' }, h('button', { type: 'button', class: 'button', data: { focus: 1 }, onclick: () => close(false) }, 'Abbrechen'), h('button', { type: 'button', class: 'button danger', onclick: () => close(true) }, 'Deinstallieren'))], { onCancel: false });
  if (!ok) return;
  await runJob(await api.post(`programs/${program.id}/uninstall`, { confirm: true, keep }));
  await loadPrograms();
}

/** Einträge für „Öffnen mit“. */
export async function suitable(entry) {
  const { programs: list } = await api.get('suitable', { name: entry.name });
  return list.map((p) => ({ value: p, label: p.name, text: p.exact ? 'Installiertes Programm' : 'Installiertes Programm, nimmt beliebige Dateien' }));
}
