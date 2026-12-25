// Dateimanager. Dieselbe Klasse dient als Fenster und als Auswahlfenster.
import * as api from './api.js';
import * as fmt from './format.js';
import { fileIcon, icon } from './icons.js';
import { askText, button, chooseBox, confirmBox, dialog, guard, h, hideMenu, menuBelow, notify, showError, showMenu } from './ui.js';

export const bus = new EventTarget();
export const filesChanged = () => bus.dispatchEvent(new Event('change'));
let clipboard = null; // {op: 'copy'|'move', items: [Pfad]}
let hooks = {}; // von apps.js gesetzt: openFile, openWith, settings, info
export const connect = (h_) => { hooks = h_; };
const LONG_PRESS = 450;
const PAGE = 200;

function setClipboard(value) {
  clipboard = value;
  bus.dispatchEvent(new Event('clipboard'));
}

// --- Aktionen, die auch andere Teile benutzen ----------------------------------------

export async function transfer(op, items, dest) {
  let job;
  try {
    job = await api.post('transfer', { op, items, dest });
  } catch (error) {
    if (error.code !== 'conflict') throw error;
    const { names } = error.data;
    const choice = await chooseBox({
      title: names.length === 1 ? `„${names[0]}“ gibt es dort schon` : `${names.length} Namen gibt es dort schon`,
      text: names.length > 1 ? names.slice(0, 4).join(', ') + (names.length > 4 ? ' …' : '') : '',
      options: [
        { value: 'keep', label: 'Beide behalten', text: 'Die neue Datei bekommt eine Nummer.' },
        { value: 'replace', label: 'Ersetzen', text: 'Die alte Datei kommt in den Papierkorb.' },
        { value: 'skip', label: 'Überspringen', text: 'Die vorhandene Datei bleibt, wie sie ist.' },
      ],
    });
    if (!choice) return null;
    job = await api.post('transfer', { op, items, dest, conflict: choice });
  }
  return runJob(job);
}

/** Entpackt ein Archiv und fragt nach dem Passwort, wenn es geschützt ist. */
async function extract(path, password = '') {
  let locked = null;
  await runJob(await api.post('extract', { path, password }), (error) => { if (error.code === 'encrypted') locked = error; return Boolean(locked); });
  if (!locked) return;
  const given = await askText({ title: locked.message, label: 'Passwort', ok: 'Entpacken', submit: (text) => { if (!text) throw locked; return text; } });
  if (given) await extract(path, given);
}

/** onError darf einen Fehler selbst behandeln und liefert dann true. */
export async function runJob(job, onError = () => false) {
  const note = notify({ title: job.title, running: true, action: { label: 'Abbrechen', run: () => guard(() => api.post(`jobs/${job.id}/cancel`)) } });
  try {
    const result = await api.waitForJob(job, (done, total) => note.update({ done, total, text: total ? `${fmt.size(done)} von ${fmt.size(total)}` : fmt.size(done) }));
    note.update({ running: false, type: 'ok', text: 'Fertig', action: null });
    return result;
  } catch (error) {
    if (onError(error)) { note.update({ running: false, type: 'info', text: error.message, action: null }); note.hide(); return null; }
    note.update({ running: false, type: error.code === 'cancelled' ? 'info' : 'error', text: [error.message, error.hint].join(' '), action: null });
    return null;
  } finally {
    filesChanged();
  }
}

export async function remove(items) {
  const { ids } = await api.post('delete', { items });
  filesChanged();
  notify({
    title: ids.length === 1 ? `„${fmt.nameOf(items[0])}“ ist im Papierkorb` : `${ids.length} Elemente sind im Papierkorb`,
    type: 'ok',
    action: { label: 'Rückgängig', run: () => guard(async () => { await api.post('trash/restore', { ids }); filesChanged(); }) },
  });
}

/** Öffnet den Android-Dateidialog und legt die gewählten Dateien in `dir` ab. */
export function importFiles(dir) {
  return new Promise((resolve) => {
    const input = h('input', { type: 'file', multiple: true, hidden: true });
    input.addEventListener('change', () => { input.remove(); resolve(uploadAll([...input.files], dir)); });
    input.addEventListener('cancel', () => { input.remove(); resolve([]); });
    document.body.append(input);
    input.click();
  });
}

export async function uploadAll(files, dir) {
  const saved = [];
  let current;
  let stopped = false;
  const total = files.reduce((sum, f) => sum + f.size, 0);
  let before = 0;
  if (!files.length) return saved;
  const note = notify({ title: 'Import vom Tablet', running: true, action: { label: 'Abbrechen', run: () => { stopped = true; current?.cancel(); } } });
  const errors = [];
  for (const [i, file] of files.entries()) {
    if (stopped) break;
    current = api.upload(file, dir, (done) => note.update({ done: before + done, total, text: `${file.name} (${i + 1} von ${files.length})` }));
    try { saved.push(await current.promise); } catch (error) { if (error.code !== 'cancelled') errors.push(error); if (error.status === 401) break; }
    before += file.size;
  }
  note.update({
    running: false, action: null, type: errors.length ? 'error' : 'ok',
    title: errors.length ? 'Import nicht vollständig' : 'Import fertig',
    text: errors.length ? `${errors[0].message} ${errors[0].hint}` : `${fmt.count(saved.length, 'Datei', 'Dateien')} in „${fmt.nameOf(dir)}“`,
  });
  filesChanged();
  return saved;
}

// --- Ziehen und Ablegen (Maus, Finger und S Pen gleich) ----------------------------------

function startDrag(event, items, from) {
  const ghost = h('div', { class: 'ghost' }, fileIcon(items[0].kind, items[0].name), h('span', {}, items.length === 1 ? items[0].name : `${items.length} Elemente`));
  document.body.append(ghost);
  document.body.classList.add('dragging-file');
  const paths = items.map((i) => i.path);
  let target = null;
  let last = event;
  const place = () => {
    ghost.style.transform = `translate(${last.clientX + 12}px, ${last.clientY + 12}px)`;
    const hit = document.elementFromPoint(last.clientX, last.clientY)?.closest('[data-drop]');
    const path = hit?.dataset.drop;
    const allowed = hit && path !== from && !paths.some((p) => path === p || path.startsWith(`${p}/`));
    if (target !== (allowed ? hit : null)) {
      target?.classList.remove('drop');
      target = allowed ? hit : null;
      target?.classList.add('drop');
    }
  };
  // Am Rand weiterscrollen, damit auch Ziele außerhalb der Ansicht erreichbar sind.
  const scroll = setInterval(() => {
    const box = document.elementFromPoint(last.clientX, last.clientY)?.closest('.fm-scroll');
    if (!box) return;
    const edge = box.getBoundingClientRect();
    if (last.clientY < edge.top + 40) box.scrollTop -= 12; else if (last.clientY > edge.bottom - 40) box.scrollTop += 12;
  }, 16);
  const stop = () => {
    clearInterval(scroll);
    ghost.remove();
    target?.classList.remove('drop');
    document.body.classList.remove('dragging-file');
    removeEventListener('pointermove', move);
    removeEventListener('pointerup', drop);
    removeEventListener('pointercancel', stop);
    removeEventListener('keydown', key, true);
  };
  const move = (e) => { if (e.pointerId === event.pointerId) { last = e; place(); } };
  const drop = (e) => {
    if (e.pointerId !== event.pointerId) return;
    const dest = target?.dataset.drop;
    stop();
    if (!dest) return;
    guard(() => (dest === 'trash' ? remove(paths) : transfer(e.ctrlKey ? 'copy' : 'move', paths, dest)));
  };
  const key = (e) => { if (e.key === 'Escape') { e.stopPropagation(); stop(); } };
  addEventListener('pointermove', move);
  addEventListener('pointerup', drop);
  addEventListener('pointercancel', stop);
  addEventListener('keydown', key, true);
  place();
}

// --- Dateimanager ---------------------------------------------------------------------------

export class FileManager {
  /** pick: {type: 'file'|'files'|'folder', accept: ['jpg', …]} macht daraus ein Auswahlfenster. */
  constructor({ path = '/', pick = null, onPick = null, onPath = null, onSelection = null }) {
    Object.assign(this, { path, pick, onPick, onPath, onSelection });
    this.settings = hooks.settings();
    this.past = [];
    this.future = [];
    this.entries = [];
    this.shown = [];
    this.selection = new Set();
    this.selecting = pick?.type === 'files';
    this.query = '';
    this.hidden = false;
    this.anyType = false;
    this.load = 0;
    this.#build();
    this.onChange = () => this.refresh(true);
    this.onClip = () => this.#bars();
    bus.addEventListener('change', this.onChange);
    bus.addEventListener('clipboard', this.onClip);
    this.refresh();
  }

  destroy() {
    bus.removeEventListener('change', this.onChange);
    bus.removeEventListener('clipboard', this.onClip);
    this.more?.disconnect();
    clearTimeout(this.typing);
  }

  #build() {
    this.backButton = button('back', 'Zurück', () => this.back());
    this.nextButton = button('forward', 'Vorwärts', () => this.forward());
    this.upButton = button('up', 'Eine Ebene höher', () => this.go(fmt.parentOf(this.path)));
    this.crumbs = h('nav', { class: 'crumbs', 'aria-label': 'Ort' });
    this.searchBox = h('input', { type: 'search', placeholder: 'Suchen', 'aria-label': 'In diesem Ordner suchen', autocomplete: 'off', oninput: () => { clearTimeout(this.typing); this.typing = setTimeout(() => { this.query = this.searchBox.value.trim(); this.refresh(); }, 250); } });
    this.viewButton = button('list', 'Ansicht wechseln', () => this.#set({ view: this.settings.view === 'grid' ? 'list' : 'grid' }));
    this.selectButton = button('select', 'Mehrere auswählen', () => { this.selecting = !this.selecting; if (!this.selecting) this.selection.clear(); this.#paintSelection(); });
    this.side = h('aside', { class: 'fm-side' });
    this.grid = h('div', { class: 'fm-items', role: 'listbox', 'aria-multiselectable': 'true', tabIndex: 0, data: { focus: 1 }, 'aria-label': 'Dateien' });
    this.empty = h('div', { class: 'fm-empty', hidden: true });
    this.scroll = h('div', { class: 'fm-scroll' }, this.grid, this.empty);
    this.bar = h('div', { class: 'fm-bar', hidden: true });
    this.status = h('div', { class: 'fm-status' });
    const picker = Boolean(this.pick);
    this.el = h('div', { class: `fm${picker ? ' picking' : ''}` },
      h('div', { class: 'fm-tools' },
        button('menu', 'Ordnerleiste zeigen', () => this.el.classList.toggle('side-open'), { class: 'icon-button fm-side-toggle' }),
        this.backButton, this.nextButton, this.upButton, this.crumbs, this.searchBox,
        this.viewButton, button('sort', 'Sortieren', (e) => this.#sortMenu(e.currentTarget)),
        picker ? null : this.selectButton,
        button('newfolder', 'Neuer Ordner', () => this.newFolder()),
        button('import', 'Vom Tablet importieren', () => this.import()),
        picker ? null : button('more', 'Mehr', (e) => menuBelow(e.currentTarget, this.#folderMenu()))),
      h('div', { class: 'fm-main' }, this.side, h('div', { class: 'fm-shade', onclick: () => this.el.classList.remove('side-open') }), this.scroll),
      this.bar, this.status);
    this.#bindPointer();
    this.grid.addEventListener('keydown', (e) => this.key(e));
    this.#sidebar();
  }

  #sidebar() {
    const entry = (label, path, picture) => h('button', { type: 'button', class: 'side-item', data: { drop: path }, onclick: () => { this.el.classList.remove('side-open'); if (path === 'trash') hooks.openTrash(); else this.go(path); } }, picture, h('span', {}, label));
    this.side.replaceChildren(
      entry('TabDesk', '/', icon('home')),
      ...hooks.info().folders.map((f) => entry(f, `/${f}`, icon(f))),
      ...(this.pick ? [] : [h('hr'), entry('Papierkorb', 'trash', icon('trash'))]),
    );
  }

  async #set(changes) {
    this.settings = { ...this.settings, ...changes };
    this.#render();
    await guard(() => hooks.saveSettings(changes));
  }

  // --- Ort wechseln ---------------------------------------------------------------------

  go(path) {
    if (path === this.path && !this.query) return this.refresh();
    if (path !== this.path) { this.past.push(this.path); this.future = []; }
    return this.#show(path);
  }

  #show(path) {
    this.path = path;
    this.query = '';
    this.searchBox.value = '';
    this.selection.clear();
    this.selecting = this.pick?.type === 'files';
    this.anchor = null;
    this.scroll.scrollTop = 0;
    return this.refresh();
  }

  back() {
    if (this.query) { this.#show(this.path); return true; }
    if (this.selecting && !this.pick) { this.selecting = false; this.selection.clear(); this.#paintSelection(); return true; }
    if (!this.past.length) return false;
    this.future.push(this.path);
    this.#show(this.past.pop());
    return true;
  }

  forward() {
    if (!this.future.length) return;
    this.past.push(this.path);
    this.#show(this.future.pop());
  }

  async refresh(quiet = false) {
    const load = ++this.load;
    this.#head();
    try {
      let entries;
      if (this.query) {
        const result = await api.get('search', { path: this.path, q: this.query });
        entries = result.entries;
        this.note = result.more ? 'Nur die ersten 500 Treffer.' : '';
      } else {
        const result = await api.get('files', { path: this.path, hidden: this.hidden ? 1 : 0 });
        entries = result.entries;
        this.note = result.free === null ? '' : `${fmt.size(result.free)} frei`;
      }
      if (load !== this.load) return;
      this.entries = entries;
      this.#render();
    } catch (error) {
      if (load !== this.load) return;
      if (error.code === 'not_found' && this.path !== '/') { this.#show(fmt.parentOf(this.path)); return; }
      this.entries = [];
      this.#render();
      if (!quiet) showError(error);
    }
  }

  // --- Anzeige ------------------------------------------------------------------------------

  #head() {
    const parts = this.path.split('/').filter(Boolean);
    const crumbs = [['TabDesk', '/'], ...parts.map((p, i) => [p, `/${parts.slice(0, i + 1).join('/')}`])];
    this.crumbs.replaceChildren(...crumbs.map(([label, path], i) => h('button', { type: 'button', data: { drop: path }, 'aria-current': i === crumbs.length - 1 ? 'location' : undefined, onclick: () => this.go(path) }, label)));
    this.crumbs.scrollLeft = this.crumbs.scrollWidth;
    this.backButton.disabled = !this.past.length;
    this.nextButton.disabled = !this.future.length;
    this.upButton.disabled = this.path === '/';
    this.scroll.dataset.drop = this.path;
    const best = this.path.split('/').slice(0, 2).join('/') || '/';
    this.side.querySelectorAll('.side-item').forEach((el) => el.classList.toggle('current', el.dataset.drop === best));
    this.onPath?.(this.path);
  }

  matches(entry) {
    if (entry.dir) return true;
    if (this.pick?.type === 'folder') return false;
    const accept = this.pick?.accept;
    return !accept?.length || this.anyType || accept.includes(fmt.extension(entry.name));
  }

  #sorted() {
    const { sort, desc } = this.settings;
    const by = {
      name: () => 0,
      mtime: (a, b) => a.mtime - b.mtime,
      size: (a, b) => (a.size ?? -1) - (b.size ?? -1),
      type: (a, b) => fmt.compareNames(a.dir ? '' : fmt.extension(a.name), b.dir ? '' : fmt.extension(b.name)),
    }[sort];
    const sign = desc ? -1 : 1;
    return this.entries.filter((e) => this.matches(e))
      .sort((a, b) => (b.dir - a.dir) || sign * (by(a, b) || fmt.compareNames(a.name, b.name)));
  }

  #render() {
    this.shown = this.#sorted();
    const known = new Set(this.shown.map((e) => e.path));
    for (const path of this.selection) if (!known.has(path)) this.selection.delete(path);
    const list = this.settings.view === 'list';
    this.grid.className = `fm-items ${list ? 'as-list' : 'as-grid'}`;
    this.viewButton.replaceChildren(icon(list ? 'grid' : 'list'));
    this.viewButton.title = list ? 'Als Raster zeigen' : 'Als Liste zeigen';
    this.viewButton.setAttribute('aria-label', this.viewButton.title);
    this.more?.disconnect();
    const keep = this.grid.childElementCount;
    this.grid.replaceChildren();
    // Große Ordner stückweise aufbauen, damit das Tablet flüssig bleibt.
    let drawn = 0;
    const more = h('div', { class: 'fm-more' });
    const draw = (n) => {
      more.remove();
      this.grid.append(...this.shown.slice(drawn, drawn + n).map((e) => this.#item(e)));
      drawn += n;
      if (drawn < this.shown.length) this.grid.append(more);
    };
    this.drawTo = (index) => { while (drawn <= index && drawn < this.shown.length) draw(PAGE); };
    this.more = new IntersectionObserver((seen) => { if (seen.some((s) => s.isIntersecting)) draw(PAGE); }, { root: this.scroll, rootMargin: '800px' });
    draw(Math.max(PAGE, keep));
    this.more.observe(more);
    this.#emptyText();
    this.#paintSelection();
  }

  #emptyText() {
    this.empty.hidden = this.shown.length > 0;
    if (this.shown.length) return;
    const filtered = this.entries.length > 0 && this.pick;
    const text = this.query ? `Nichts gefunden für „${this.query}“.`
      : filtered && this.pick.type === 'folder' ? 'Hier gibt es keine Unterordner. Du kannst diesen Ordner selbst auswählen.'
        : filtered ? 'Hier gibt es keine passenden Dateien.' : 'Dieser Ordner ist leer.';
    this.empty.replaceChildren(h('p', {}, text),
      this.query || (filtered && this.pick.type === 'folder') ? '' : h('button', { type: 'button', class: 'button', onclick: () => this.import() }, icon('import'), 'Vom Tablet importieren'));
  }

  #item(entry) {
    const picture = fileIcon(entry.kind, entry.protected ? entry.name : '');
    if (entry.thumb) {
      const img = h('img', { loading: 'lazy', decoding: 'async', alt: '', draggable: false, src: api.media(entry.thumb) });
      img.addEventListener('error', () => img.remove());
      img.addEventListener('load', () => picture.classList.add('has-thumb'));
      picture.append(img);
    }
    const where = this.query ? fmt.nameOf(fmt.parentOf(entry.path)) : '';
    return h('div', {
      class: `item${clipboard?.op === 'move' && clipboard.items.includes(entry.path) ? ' cut' : ''}`, role: 'option', title: entry.name,
      data: { path: entry.path, ...(entry.dir ? { drop: entry.path } : {}) },
    }, h('span', { class: 'tick' }, icon('check')), picture,
    h('span', { class: 'name' }, entry.name, where ? h('small', {}, `in ${where}`) : null),
    h('span', { class: 'col size' }, entry.dir ? '' : fmt.size(entry.size)),
    h('span', { class: 'col kind' }, fmt.kind(entry.kind)),
    h('span', { class: 'col date' }, fmt.date(entry.mtime)));
  }

  selected() { return this.shown.filter((e) => this.selection.has(e.path)); }
  entryOf(el) { return this.shown.find((e) => e.path === el?.dataset.path); }

  #paintSelection() {
    this.el.classList.toggle('selecting', this.selecting);
    this.selectButton.classList.toggle('on', this.selecting);
    for (const el of this.grid.querySelectorAll('.item')) {
      const on = this.selection.has(el.dataset.path);
      el.classList.toggle('selected', on);
      el.setAttribute('aria-selected', on);
    }
    this.#bars();
    this.onSelection?.(this.selected());
  }

  #bars() {
    const chosen = this.selected();
    const size = chosen.reduce((sum, e) => sum + (e.size || 0), 0);
    this.status.textContent = [
      chosen.length ? `${fmt.count(chosen.length, 'Element', 'Elemente')} ausgewählt${size ? ` (${fmt.size(size)})` : ''}` : fmt.count(this.shown.length, 'Element', 'Elemente'),
      this.note,
    ].filter(Boolean).join(' · ');
    if (this.pick) return;
    const act = (name, label, run, extra = {}) => h('button', { type: 'button', class: 'bar-button', onclick: run, ...extra }, icon(name), h('span', {}, label));
    const fixed = chosen.some((e) => e.protected);
    const bar = [];
    if (chosen.length) {
      bar.push(
        chosen.length === 1 ? act('open', 'Öffnen', () => this.open(chosen[0])) : null,
        act('copy', 'Kopieren', () => this.clip('copy')), act('cut', 'Ausschneiden', () => this.clip('move'), { disabled: fixed }),
        chosen.length === 1 ? act('rename', 'Umbenennen', () => this.rename(), { disabled: fixed }) : null,
        act('trash', 'Löschen', () => this.remove(), { disabled: fixed }),
        this.selecting ? act('select', 'Alle', () => this.selectAll()) : null,
        act('more', 'Mehr', (e) => { const b = e.currentTarget.getBoundingClientRect(); showMenu(b.left, 0, this.#itemMenu(chosen), { above: b.top - 4 }); }),
      );
    } else if (clipboard) {
      bar.push(h('span', { class: 'bar-text' }, `${fmt.count(clipboard.items.length, 'Element', 'Elemente')} ${clipboard.op === 'copy' ? 'kopiert' : 'ausgeschnitten'}`),
        act('paste', 'Hier einfügen', () => this.paste()), act('close', 'Verwerfen', () => { setClipboard(null); this.#render(); }));
    }
    this.bar.hidden = !bar.length;
    this.bar.replaceChildren(...bar.filter(Boolean));
  }

  // --- Menüs -------------------------------------------------------------------------------------

  #itemMenu(chosen) {
    const one = chosen.length === 1 ? chosen[0] : null;
    const fixed = chosen.some((e) => e.protected);
    if (this.pick) {
      return [
        one?.dir ? { label: 'Ordner öffnen', icon: 'open', action: () => this.go(one.path) } : null,
        one && !one.dir ? { label: 'Vorschau', icon: 'open', action: () => hooks.openFile(one, this.shown, true) } : null,
        one && this.#pickable(one) ? { label: 'Auswählen', icon: 'check', action: () => this.onPick([one]) } : null,
        one ? { label: 'Eigenschaften', icon: 'info', action: () => this.details(one) } : null,
      ];
    }
    return [
      one ? { label: 'Öffnen', icon: 'open', action: () => this.open(one) } : null,
      one && !one.dir ? { label: 'Öffnen mit …', icon: 'grid', action: () => hooks.openWith(one, this.shown) } : null,
      one && hooks.canEdit(one) ? { label: 'Bearbeiten', icon: 'rename', action: () => hooks.openEditor(one.path) } : null,
      one?.kind === 'archive' ? { label: 'Entpacken', icon: 'extract', action: () => guard(() => extract(one.path)) } : null,
      '-',
      { label: 'Kopieren', icon: 'copy', action: () => this.clip('copy') },
      { label: 'Ausschneiden', icon: 'cut', disabled: fixed, action: () => this.clip('move') },
      { label: 'Kopieren nach …', icon: 'copy', action: () => this.sendTo('copy', chosen) },
      { label: 'Verschieben nach …', icon: 'move', disabled: fixed, action: () => this.sendTo('move', chosen) },
      one?.dir && clipboard ? { label: 'In diesen Ordner einfügen', icon: 'paste', action: () => this.paste(one.path) } : null,
      '-',
      one ? { label: 'Umbenennen', icon: 'rename', disabled: fixed, action: () => this.rename() } : null,
      { label: 'In den Papierkorb', icon: 'trash', danger: true, disabled: fixed, action: () => this.remove() },
      '-',
      one ? { label: 'Eigenschaften', icon: 'info', action: () => this.details(one) } : null,
    ];
  }

  #folderMenu() {
    if (this.pick) return [{ label: 'Neuer Ordner', icon: 'newfolder', action: () => this.newFolder() }, { label: 'Aktualisieren', icon: 'refresh', action: () => this.refresh() }];
    return [
      { label: 'Einfügen', icon: 'paste', disabled: !clipboard, action: () => this.paste() },
      { label: 'Neuer Ordner', icon: 'newfolder', action: () => this.newFolder() },
      { label: 'Neue Textdatei', icon: 'Dokumente', action: () => hooks.newText(this.path, askText) },
      { label: 'Vom Tablet importieren', icon: 'import', action: () => this.import() },
      '-',
      { label: 'Alles auswählen', icon: 'select', action: () => this.selectAll() },
      { label: 'Aktualisieren', icon: 'refresh', action: () => this.refresh() },
      { label: 'Versteckte Dateien zeigen', checked: this.hidden, action: () => { this.hidden = !this.hidden; this.refresh(); } },
    ];
  }

  #sortMenu(target) {
    const by = (sort, label) => ({ label, checked: this.settings.sort === sort, action: () => this.#set({ sort }) });
    const dir = (desc, label) => ({ label, checked: this.settings.desc === desc, action: () => this.#set({ desc }) });
    menuBelow(target, [by('name', 'Name'), by('mtime', 'Geändert'), by('size', 'Größe'), by('type', 'Typ'), '-', dir(false, 'Aufsteigend'), dir(true, 'Absteigend')]);
  }

  // --- Aktionen -------------------------------------------------------------------------------------

  #pickable(entry) { return this.pick.type === 'folder' ? entry.dir : !entry.dir; }

  open(entry) {
    if (entry.dir) return this.go(entry.path);
    if (this.pick) return this.pick.type === 'file' ? this.onPick([entry]) : undefined;
    return hooks.openFile(entry, this.shown);
  }

  clip(op) {
    const items = this.selected().map((e) => e.path);
    if (!items.length) return;
    this.selection.clear();
    this.selecting = false;
    setClipboard({ op, items });
    this.#render();
  }

  async paste(dest = this.path) {
    if (!clipboard) return;
    const { op, items } = clipboard;
    if (op === 'move') setClipboard(null);
    const done = await guard(() => transfer(op, items, dest));
    if (done && dest === this.path) { await this.refresh(true); this.select(done); }
  }

  select(paths) { this.selection = new Set(paths.filter((p) => this.shown.some((e) => e.path === p))); this.#paintSelection(); }
  selectAll() { this.selecting = true; this.selection = new Set(this.shown.filter((e) => !this.pick || !e.dir).map((e) => e.path)); this.#paintSelection(); }

  async sendTo(op, chosen) {
    const dest = await hooks.pickFiles({ type: 'folder', start: this.path, title: op === 'copy' ? 'Wohin kopieren?' : 'Wohin verschieben?' });
    if (dest) await guard(() => transfer(op, chosen.map((e) => e.path), dest[0]));
  }

  async rename() {
    const [entry] = this.selected();
    if (!entry || entry.protected) return;
    const ext = entry.dir ? '' : fmt.extension(entry.name);
    const done = await askText({
      title: 'Umbenennen', label: 'Neuer Name', value: entry.name, ok: 'Umbenennen', selectTo: ext ? entry.name.length - ext.length - 1 : undefined,
      submit: (name) => api.post('rename', { path: entry.path, name }),
    });
    if (done) { await this.refresh(true); this.select([done.path]); filesChanged(); }
  }

  async newFolder() {
    const done = await askText({ title: 'Neuer Ordner', label: 'Name des Ordners', value: 'Neuer Ordner', ok: 'Anlegen', submit: (name) => api.post('mkdir', { path: this.path, name }) });
    if (done) { filesChanged(); await this.refresh(true); if (!this.pick) this.select([done.path]); }
  }

  async import(files) {
    const saved = files ? await uploadAll(files, this.path) : await importFiles(this.path);
    if (!saved.length) return;
    await this.refresh(true);
    this.select(saved.map((e) => e.path).filter((p) => this.pick?.type !== 'folder' && p));
  }

  remove() {
    const chosen = this.selected();
    if (chosen.length && !chosen.some((e) => e.protected)) guard(() => remove(chosen.map((e) => e.path)));
  }

  details(entry) {
    return guard(async () => {
      const d = await api.get('details', { path: entry.path });
      const rows = [['Art', fmt.kind(d.kind)], ['Größe', fmt.size(d.size)], d.dir ? ['Inhalt', fmt.count(d.count, 'Element', 'Elemente')] : null, ['Geändert', fmt.date(d.mtime)], ['Ort', `TabDesk${fmt.parentOf(d.path) === '/' ? '' : fmt.parentOf(d.path).replaceAll('/', ' › ')}`]].filter(Boolean);
      await dialog((close) => [h('h2', {}, d.name), h('dl', {}, rows.map(([k, v]) => [h('dt', {}, k), h('dd', {}, v)]).flat()),
        h('div', { class: 'dialog-buttons' }, h('button', { type: 'button', class: 'button primary', data: { focus: 1 }, onclick: () => close() }, 'Schließen'))]);
    });
  }

  // --- Bedienung -------------------------------------------------------------------------------------

  #bindPointer() {
    const zone = this.scroll;
    let press = null; // aktueller Druck
    let skipClick = false;
    const clear = () => { clearTimeout(press?.timer); press = null; };
    const track = (e) => { if (press && e.pointerId === press.id) onMove(e); };
    const finish = (e) => { if (press && e.pointerId === press.id) { press.band?.remove(); clear(); } unbind(); };
    const unbind = () => { removeEventListener('pointermove', track); removeEventListener('pointerup', finish); removeEventListener('pointercancel', finish); };

    const chooseForAction = (entry) => {
      if (!this.selection.has(entry.path)) { if (!this.selecting) this.selection.clear(); this.selection.add(entry.path); this.#paintSelection(); }
      return this.selected();
    };
    const menuAt = (x, y, entry) => {
      if (entry) { showMenu(x, y, this.#itemMenu(this.pick ? [entry] : chooseForAction(entry))); return; }
      if (!this.selecting) { this.selection.clear(); this.#paintSelection(); }
      showMenu(x, y, this.#folderMenu());
    };
    const beginDrag = (e) => {
      const items = this.pick ? [] : chooseForAction(press.entry).filter((i) => !i.protected);
      clear();
      unbind();
      skipClick = true;
      if (items.length) startDrag(e, items, this.path);
    };

    zone.addEventListener('pointerdown', (e) => {
      skipClick = false;
      if (press || !e.isPrimary) { clear(); return; }
      const entry = this.entryOf(e.target.closest('.item'));
      if (e.button !== 0 || (!entry && e.target.closest('button'))) return;
      const mouse = e.pointerType === 'mouse';
      // Klick auf die Bildlaufleiste ist keine Auswahl.
      if (mouse && e.offsetX > zone.clientWidth && e.target === zone) return;
      press = { id: e.pointerId, x: e.clientX, y: e.clientY, entry, mouse, long: false };
      addEventListener('pointermove', track);
      addEventListener('pointerup', finish);
      addEventListener('pointercancel', finish);
      if (!mouse) {
        press.timer = setTimeout(() => {
          press.long = true;
          skipClick = true;
          navigator.vibrate?.(15);
          menuAt(press.x, press.y, entry);
        }, LONG_PRESS);
      }
    });

    const onMove = (e) => {
      const far = Math.hypot(e.clientX - press.x, e.clientY - press.y);
      if (press.band) { this.#band(press, e); return; }
      if (press.mouse) {
        if (far < 6) return;
        if (press.entry) beginDrag(e); else if (!this.pick || this.pick.type === 'files') { skipClick = true; this.#startBand(press, e); }
      } else if (!press.long) {
        if (far > 10) clearTimeout(press.timer);
      } else if (far > 12) {
        hideMenu();
        if (press.entry) beginDrag(e); else clear();
      }
    };
    // Nach langem Tippen soll der Finger ziehen und nicht scrollen.
    zone.addEventListener('touchmove', (e) => { if (press?.long || document.body.classList.contains('dragging-file')) e.preventDefault(); }, { passive: false });

    zone.addEventListener('contextmenu', (e) => {
      e.preventDefault();
      if (press?.long || (press && !press.mouse)) return; // langes Tippen macht das schon
      if (skipClick) return;
      menuAt(e.clientX, e.clientY, this.entryOf(e.target.closest('.item')));
    });

    zone.addEventListener('click', (e) => {
      if (skipClick) { skipClick = false; return; }
      if (e.target.closest('button')) return;
      const entry = this.entryOf(e.target.closest('.item'));
      if (!entry) { if (!this.selecting) { this.selection.clear(); this.#paintSelection(); } return; }
      const touch = e.pointerType !== 'mouse' && e.pointerType !== '';
      if (this.pick) {
        if (entry.dir && (touch || this.pick.type === 'files')) { this.go(entry.path); return; }
        if (this.pick.type === 'file' && touch) { this.onPick([entry]); return; }
      } else if (touch && !this.selecting) { this.open(entry); return; }
      if (e.shiftKey && this.anchor && this.pick?.type !== 'file') this.#range(entry.path);
      else if ((this.selecting || e.ctrlKey || e.metaKey) && this.pick?.type !== 'file' && this.pick?.type !== 'folder') {
        if (!this.selection.delete(entry.path)) this.selection.add(entry.path);
        this.anchor = entry.path;
      } else { this.selection = new Set([entry.path]); this.anchor = entry.path; }
      this.cursor = entry.path;
      this.#paintSelection();
    });
    zone.addEventListener('dblclick', (e) => {
      const entry = this.entryOf(e.target.closest('.item'));
      if (entry && !this.selecting) this.open(entry);
    });

    // Dateien aus anderen Fenstern in DeX hineinziehen.
    zone.addEventListener('dragover', (e) => { if (e.dataTransfer?.types.includes('Files')) { e.preventDefault(); zone.classList.add('drop'); } });
    zone.addEventListener('dragleave', () => zone.classList.remove('drop'));
    zone.addEventListener('drop', (e) => { e.preventDefault(); zone.classList.remove('drop'); if (e.dataTransfer?.files.length) this.import([...e.dataTransfer.files]); });
  }

  #startBand(press, e) {
    press.keep = e.ctrlKey ? new Set(this.selection) : new Set();
    press.top = press.y + this.scroll.scrollTop;
    press.band = h('div', { class: 'band' });
    document.body.append(press.band);
    this.#band(press, e);
  }

  #band(press, e) {
    const y0 = press.top - this.scroll.scrollTop;
    const box = { left: Math.min(press.x, e.clientX), right: Math.max(press.x, e.clientX), top: Math.min(y0, e.clientY), bottom: Math.max(y0, e.clientY) };
    Object.assign(press.band.style, { left: `${box.left}px`, top: `${box.top}px`, width: `${box.right - box.left}px`, height: `${box.bottom - box.top}px` });
    this.selection = new Set(press.keep);
    for (const el of this.grid.querySelectorAll('.item')) {
      const r = el.getBoundingClientRect();
      if (r.left < box.right && r.right > box.left && r.top < box.bottom && r.bottom > box.top) this.selection.add(el.dataset.path);
    }
    if (this.pick) for (const entry of this.selected()) if (entry.dir) this.selection.delete(entry.path);
    this.#paintSelection();
  }

  #range(path) {
    const order = this.shown.map((e) => e.path);
    const [a, b] = [order.indexOf(this.anchor), order.indexOf(path)].sort((x, y) => x - y);
    this.selection = new Set(order.slice(Math.max(a, 0), b + 1).filter((p) => !this.pick || !this.shown.find((e) => e.path === p).dir));
  }

  key(e) {
    const ctrl = e.ctrlKey || e.metaKey;
    const one = this.selected()[0];
    const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    const row = { ArrowDown: 1, ArrowUp: -1 }[e.key];
    const letter = e.key.toLowerCase();
    if (step || row || e.key === 'Home' || e.key === 'End') this.#moveCursor(e, step, row);
    else if (e.key === 'Enter' && one) this.open(one);
    else if (e.key === 'Backspace') { if (this.path !== '/') this.go(fmt.parentOf(this.path)); }
    else if (e.key === 'F5') this.refresh();
    else if (ctrl && letter === 'f') this.searchBox.focus();
    else if (this.pick) return;
    else if (e.key === 'Delete') this.remove();
    else if (e.key === 'F2') this.rename();
    else if (e.key === 'Escape') { this.selecting = false; this.selection.clear(); this.#paintSelection(); }
    else if (ctrl && letter === 'a') this.selectAll();
    else if (ctrl && letter === 'c') this.clip('copy');
    else if (ctrl && letter === 'x') { if (!this.selected().some((i) => i.protected)) this.clip('move'); }
    else if (ctrl && letter === 'v') this.paste();
    else return;
    e.preventDefault();
  }

  #moveCursor(e, step, row) {
    if (!this.shown.length) return;
    const at = this.shown.findIndex((i) => i.path === this.cursor);
    const columns = this.settings.view === 'list' ? 1 : getComputedStyle(this.grid).gridTemplateColumns.split(' ').length;
    let next = e.key === 'Home' ? 0 : e.key === 'End' ? this.shown.length - 1 : at < 0 ? 0 : at + (step || row * columns);
    next = Math.max(0, Math.min(next, this.shown.length - 1));
    this.drawTo(next);
    this.cursor = this.shown[next].path;
    if (e.shiftKey && this.anchor && this.pick?.type !== 'file') this.#range(this.cursor); else { this.selection = new Set([this.cursor]); this.anchor = this.cursor; }
    this.#paintSelection();
    this.grid.children[next]?.scrollIntoView({ block: 'nearest' });
  }
}

// --- Papierkorb ---------------------------------------------------------------------------------------

export function trashView() {
  const chosen = new Set();
  let items = [];
  const list = h('div', { class: 'trash-list' });
  const act = (label, run, extra = {}) => h('button', { type: 'button', class: 'button', onclick: run, ...extra }, label);
  const restore = act('Wiederherstellen', () => guard(async () => {
    const { paths } = await api.post('trash/restore', { ids: [...chosen] });
    notify({ title: paths.length === 1 ? `„${fmt.nameOf(paths[0])}“ ist wieder da` : `${paths.length} Elemente sind wieder da`, text: paths.length === 1 ? `Ort: TabDesk${fmt.parentOf(paths[0]).replaceAll('/', ' › ')}` : '', type: 'ok' });
    filesChanged();
  }), { class: 'button primary' });
  const purge = async (ids, title) => {
    if (!await confirmBox({ title, text: 'Das lässt sich nicht rückgängig machen.', ok: 'Endgültig löschen', danger: true })) return;
    await guard(async () => { await api.post('trash/purge', { ids, confirm: true }); });
    filesChanged();
  };
  const erase = act('Endgültig löschen', () => purge([...chosen], `${fmt.count(chosen.size, 'Element', 'Elemente')} endgültig löschen?`));
  const empty = act('Papierkorb leeren', () => purge(items.map((i) => i.id), 'Papierkorb leeren?'), { class: 'button danger' });
  const paint = () => {
    restore.disabled = erase.disabled = !chosen.size;
    empty.disabled = !items.length;
    list.querySelectorAll('.trash-item').forEach((el) => { const on = chosen.has(el.dataset.id); el.classList.toggle('selected', on); el.setAttribute('aria-pressed', on); });
  };
  const load = () => guard(async () => {
    ({ items } = await api.get('trash'));
    for (const id of chosen) if (!items.some((i) => i.id === id)) chosen.delete(id);
    list.replaceChildren(...items.map((i) => h('button', {
      type: 'button', class: 'trash-item', data: { id: i.id }, onclick: () => { if (!chosen.delete(i.id)) chosen.add(i.id); paint(); },
    }, h('span', { class: 'tick' }, icon('check')), fileIcon(i.kind), h('span', { class: 'name' }, i.name, h('small', {}, `aus TabDesk${fmt.parentOf(i.from) === '/' ? '' : fmt.parentOf(i.from).replaceAll('/', ' › ')}, gelöscht ${fmt.date(i.deleted)}`)), h('span', { class: 'col size' }, fmt.size(i.size)))));
    if (!items.length) list.replaceChildren(h('div', { class: 'fm-empty' }, h('p', {}, 'Der Papierkorb ist leer.')));
    paint();
  });
  bus.addEventListener('change', load);
  load();
  return { el: h('div', { class: 'trash' }, h('div', { class: 'trash-tools' }, restore, erase, h('span', { class: 'grow' }), empty), list), destroy: () => bus.removeEventListener('change', load) };
}
