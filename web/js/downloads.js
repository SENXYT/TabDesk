// Dateien über einen Link laden.
import * as api from './api.js';
import * as fmt from './format.js';
import { appIcon, icon } from './icons.js';
import { button, guard, h } from './ui.js';
import { Win, windows } from './wm.js';
import { runJob } from './files.js';

/** Eingabezeile für Links mit Einfügen-Knopf. */
export function linkForm({ label, placeholder, ok, submit }) {
  const input = h('input', { type: 'text', inputMode: 'url', autocomplete: 'off', autocapitalize: 'off', spellcheck: false, placeholder, 'aria-label': label, enterKeyHint: 'go' });
  const note = h('p', { class: 'field-error', role: 'alert', hidden: true });
  const go = h('button', { class: 'button primary' }, ok);
  const say = (error) => { note.hidden = !error; note.textContent = error ? [error.message, error.hint].filter(Boolean).join(' ') : ''; };
  const form = h('form', { class: 'link-form', onsubmit: async (e) => {
    e.preventDefault();
    say(null);
    go.disabled = true;
    try { if (await submit(input.value) !== false) input.value = ''; } catch (error) { if (error.code !== 'offline') say(error); } finally { go.disabled = false; }
  } }, h('div', { class: 'link-line' }, input,
    navigator.clipboard?.readText ? button('paste', 'Link einfügen', async () => { try { input.value = (await navigator.clipboard.readText()).trim(); } catch { input.focus(); } }) : null, go), note);
  return { form, input, say };
}

let open_ = () => {};
export const connectDownloads = (hooks) => { open_ = hooks.openEntry; repo = hooks.openStore; };
let repo = () => {};

export function openDownloads() {
  const open = windows.find((w) => w.app === 'downloads');
  if (open) { open.z = 0; open.focus(); return; }
  const list = h('div', { class: 'run-list' });
  let timer;
  let closed = false;
  async function paint() {
    clearTimeout(timer);
    let jobs;
    try { ({ jobs } = await api.get('downloads')); } catch { return; }
    if (closed) return;
    list.replaceChildren(...(jobs.length ? jobs.map((job) => {
      const running = job.state === 'running';
      const text = running ? (job.total ? `${fmt.size(job.done)} von ${fmt.size(job.total)}` : fmt.size(job.done))
        : job.state === 'done' ? `Fertig · ${fmt.size(job.done)}` : job.state === 'cancelled' ? 'Abgebrochen' : `${job.error.error} ${job.error.hint}`;
      return h('div', { class: 'run-row' }, h('div', { class: 'run-open' }, icon(running ? 'Downloads' : job.state === 'done' ? 'check' : 'warn'),
        h('span', { class: 'grow' }, h('strong', {}, job.state === 'done' ? fmt.nameOf(job.result) : job.title), h('span', { class: 'quiet' }, text), running ? h('progress', job.total ? { max: job.total, value: job.done } : {}) : null)),
      running ? button('close', 'Abbrechen', () => guard(() => api.post(`jobs/${job.id}/cancel`))) : null,
      job.state === 'done' ? h('button', { type: 'button', class: 'button small', onclick: () => guard(async () => open_(await api.get('details', { path: job.result }))) }, 'Öffnen') : null);
    }) : [h('div', { class: 'fm-empty' }, h('p', {}, 'Füge oben einen Link zu einer Datei ein. Sie landet im Ordner „Downloads“.'))]));
    if (jobs.some((j) => j.state === 'running')) timer = setTimeout(paint, 500);
  }
  const { form } = linkForm({
    label: 'Link zur Datei', placeholder: 'https://…', ok: 'Laden',
    submit: async (url) => {
      let job;
      try { job = await api.post('downloads', { url }); } catch (error) {
        if (error.code !== 'repo') throw error;
        repo(error.data.url);
        return true;
      }
      runJob(job).then(() => paint());
      paint();
      return true;
    },
  });
  new Win({
    app: 'downloads', title: 'Downloads', appIcon: () => appIcon('downloads'), width: 44, height: 30, onClose: () => { closed = true; clearTimeout(timer); },
    content: h('div', { class: 'runs' }, h('div', { class: 'top-form' }, form), list, h('div', { class: 'run-system' }, h('button', { type: 'button', class: 'button small', onclick: () => open_({ dir: true, path: '/Downloads' }) }, icon('files'), 'Ordner „Downloads“ öffnen'))),
  });
  paint();
}
