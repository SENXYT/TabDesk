// Einzige Verbindung zum Server.
import { SERVER } from './config.js';

const KEY = 'tabdesk-token';
export const events = new EventTarget();

export class ApiError extends Error {
  constructor(data, status) {
    super(data.error || 'Das hat leider nicht geklappt.');
    this.hint = data.hint || '';
    this.code = data.code || 'error';
    this.data = data;
    this.status = status;
  }
}
const offline = () => new ApiError({
  error: 'TabDesk antwortet nicht.',
  hint: 'Tippe auf dem Startbildschirm auf den TabDesk-Startknopf.',
  code: 'offline',
}, 0);

const headers = () => ({ Authorization: `Bearer ${localStorage.getItem(KEY) || ''}` });

function failed(data, status) {
  const error = new ApiError(data, status);
  if (status === 401) events.dispatchEvent(new Event('login'));
  return error;
}

async function call(method, path, { params, body } = {}) {
  const query = params ? `?${new URLSearchParams(params)}` : '';
  let response;
  try {
    response = await fetch(`${SERVER}/api/${path}${query}`, {
      method,
      headers: { ...headers(), ...(body ? { 'Content-Type': 'application/json' } : {}) },
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    events.dispatchEvent(new Event('offline'));
    throw offline();
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw failed(data, response.status);
  return data;
}

export const get = (path, params) => call('GET', path, { params });
export const post = (path, body = {}) => call('POST', path, { body });
/** Wartet auf Neues von laufenden Programmen. Bricht der Aufrufer ab, kommt null zurück. */
export async function poll(body, signal) {
  try {
    const response = await fetch(`${SERVER}/api/runs/poll`, { method: 'POST', signal, headers: { ...headers(), 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const data = await response.json();
    if (!response.ok) throw failed(data, response.status);
    return data;
  } catch (error) {
    if (signal.aborted) return null;
    if (!(error instanceof ApiError)) events.dispatchEvent(new Event('offline'));
    throw error;
  }
}
export const put = (path, body) => call('PUT', path, { body });
export const media = (link) => SERVER + link;
export const hasToken = () => Boolean(localStorage.getItem(KEY));

export async function login(code) {
  const { token } = await call('POST', 'login', { body: { code } });
  localStorage.setItem(KEY, token);
}

export async function alive() {
  try {
    const response = await fetch(`${SERVER}/api/ping`, { cache: 'no-store' });
    return response.ok && (await response.json()).app === 'tabdesk';
  } catch {
    return false;
  }
}

// XMLHttpRequest, weil fetch keinen Fortschritt beim Senden meldet.
export function upload(file, dir, onProgress) {
  const xhr = new XMLHttpRequest();
  const promise = new Promise((resolve, reject) => {
    xhr.open('POST', `${SERVER}/api/upload?${new URLSearchParams({ dir, name: file.name })}`);
    for (const [key, value] of Object.entries(headers())) xhr.setRequestHeader(key, value);
    xhr.setRequestHeader('Content-Type', 'application/octet-stream');
    xhr.upload.onprogress = (e) => onProgress(e.loaded, e.total);
    xhr.onload = () => {
      let data = {};
      try { data = JSON.parse(xhr.responseText); } catch { /* bleibt leer */ }
      if (xhr.status === 200) resolve(data); else reject(failed(data, xhr.status));
    };
    // Kann auch heißen, dass Android die Datei nicht mehr herausgibt.
    xhr.onerror = () => reject(new ApiError({ error: `„${file.name}“ konnte nicht gelesen werden.`, hint: 'Wähle die Datei noch einmal aus. Liegt sie in einer Cloud, lade sie zuerst auf das Tablet.' }, 0));
    xhr.onabort = () => reject(new ApiError({ error: 'Abgebrochen.', code: 'cancelled' }, 0));
    xhr.send(file);
  });
  return { promise, cancel: () => xhr.abort() };
}

export async function waitForJob(job, onProgress = () => {}) {
  while (job.state === 'running') {
    await new Promise((r) => setTimeout(r, 250));
    job = await get(`jobs/${job.id}`);
    onProgress(job.done, job.total);
  }
  if (job.state === 'cancelled') throw new ApiError({ error: 'Abgebrochen.', code: 'cancelled' }, 0);
  if (job.state === 'error') throw new ApiError(job.error || {}, 0);
  return job.result;
}
/** Startet den Linux-Desktop bei Bedarf und holt Termux:X11 nach vorne. Das kann Minuten dauern. */
export const switchToDesktop = async () => waitForJob(await post('desktop/open'));
/** Holt das Fenster eines laufenden Programms nach vorne: Windows-Programme haben ihren eigenen Schreibtisch. */
export const showRun = async (run) => (['windows', 'winhost'].includes(run.kind) ? waitForJob(await post('windows/open')) : switchToDesktop());
