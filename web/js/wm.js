// Fensterverwaltung: verschieben, Größe ändern, minimieren, maximieren, andocken.
import { h, button, hideMenu } from './ui.js';
import { icon } from './icons.js';

export const windows = [];
export const changes = new EventTarget();
const changed = () => changes.dispatchEvent(new Event('change'));
const area = () => document.getElementById('windows').getBoundingClientRect();
const small = () => innerWidth < 720;
let top = 10;
let offset = 0;

export const activeWindow = () => windows.filter((w) => !w.minimized).sort((a, b) => b.z - a.z)[0] || null;

export class Win {
  constructor({ app, title, appIcon, width = 60, height = 38, content, onBack, onKey, onClose }) {
    Object.assign(this, { app, title, appIcon, onBack, onKey, onClose, minimized: false, maximized: false, z: 0 });
    const rem = parseFloat(getComputedStyle(document.documentElement).fontSize);
    const space = area();
    const w = Math.min(width * rem, space.width - 24);
    const ht = Math.min(height * rem, space.height - 24);
    offset = (offset + 1) % 6;
    this.rect = {
      x: Math.max(8, (space.width - w) / 2 + (offset - 2) * 26), y: Math.max(8, (space.height - ht) / 3 + (offset - 2) * 22), w, h: ht,
    };
    this.titleEl = h('span', { class: 'title' }, title);
    this.maxButton = button('max', 'Maximieren', () => this.toggleMax());
    this.bar = h('header', { class: 'titlebar' }, h('span', { class: 'title-icon' }, appIcon()), this.titleEl,
      button('min', 'Minimieren', () => this.minimize()), this.maxButton,
      button('close', 'Schließen', () => this.leave(), { class: 'icon-button close' }));
    this.body = h('div', { class: 'window-body' }, content);
    this.el = h('section', { class: 'window', tabIndex: -1, 'aria-label': title }, this.bar, this.body,
      ['n', 's', 'e', 'w', 'ne', 'nw', 'se', 'sw'].map((d) => h('div', { class: `resize ${d}`, data: { dir: d } })));
    this.el.addEventListener('pointerdown', () => this.focus(), true);
    this.el.addEventListener('focusin', () => this.focus());
    this.bar.addEventListener('pointerdown', (e) => this.#move(e));
    this.bar.addEventListener('dblclick', (e) => { if (!e.target.closest('button')) this.toggleMax(); });
    this.el.querySelectorAll('.resize').forEach((grip) => grip.addEventListener('pointerdown', (e) => this.#resize(e, grip.dataset.dir)));
    document.getElementById('windows').append(this.el);
    windows.push(this);
    if (small()) this.maximized = true;
    this.#apply();
    this.focus();
    this.el.focus({ preventScroll: true });
  }

  setTitle(title) { this.title = title; this.titleEl.textContent = title; this.el.setAttribute('aria-label', title); changed(); }

  focus() {
    if (activeWindow() === this && this.z === top) return;
    this.minimized = false;
    this.el.hidden = false;
    this.z = ++top;
    this.el.style.zIndex = this.z;
    for (const w of windows) w.el.classList.toggle('active', w === this);
    changed();
  }

  minimize() {
    this.minimized = true;
    this.el.hidden = true;
    const next = activeWindow();
    if (next) next.focus();
    for (const w of windows) w.el.classList.toggle('active', w === next);
    changed();
  }

  toggleMax() { this.snapped = null; this.maximized = !this.maximized; this.#apply(); }

  /** Schließen durch den Nutzer. Ein Fenster mit ungespeicherten Änderungen darf vorher fragen. */
  async leave() {
    if (this.asking) return;
    this.asking = true;
    try { if (!this.mayClose || await this.mayClose()) this.close(); } finally { this.asking = false; }
  }

  close() {
    const i = windows.indexOf(this);
    if (i < 0) return;
    windows.splice(i, 1);
    this.el.remove();
    this.onClose?.();
    const next = activeWindow();
    if (next) { next.z = 0; next.focus(); }
    changed();
  }

  #apply() {
    const { style } = this.el;
    this.el.classList.toggle('maximized', this.maximized);
    this.el.classList.toggle('snapped', Boolean(this.snapped));
    this.maxButton.replaceChildren(icon(this.maximized ? 'restore' : 'max'));
    this.maxButton.title = this.maximized ? 'Verkleinern' : 'Maximieren';
    this.maxButton.setAttribute('aria-label', this.maxButton.title);
    if (this.maximized) Object.assign(style, { left: 0, top: 0, width: '100%', height: '100%' });
    else if (this.snapped) Object.assign(style, { left: this.snapped === 'left' ? 0 : '50%', top: 0, width: '50%', height: '100%' });
    else Object.assign(style, { left: `${this.rect.x}px`, top: `${this.rect.y}px`, width: `${this.rect.w}px`, height: `${this.rect.h}px` });
  }

  /** Hält Fenster nach Drehen oder DeX-Wechsel erreichbar. */
  fit(whole = false) {
    const space = area();
    const r = this.rect;
    r.w = Math.min(r.w, space.width);
    r.h = Math.min(r.h, space.height);
    r.x = Math.min(Math.max(r.x, 90 - r.w), space.width - 90);
    r.y = Math.min(Math.max(r.y, 0), space.height - 48);
    if (whole) { r.x = Math.max(0, Math.min(r.x, space.width - r.w)); r.y = Math.max(0, Math.min(r.y, space.height - r.h)); }
    this.#apply();
  }

  #track(e, move, done) {
    e.preventDefault();
    hideMenu();
    const target = e.currentTarget;
    target.setPointerCapture(e.pointerId);
    document.body.classList.add('dragging-window');
    const onMove = (ev) => { if (ev.pointerId === e.pointerId) move(ev); };
    const end = (ev) => {
      if (ev.pointerId !== e.pointerId) return;
      target.removeEventListener('pointermove', onMove);
      target.removeEventListener('pointerup', end);
      target.removeEventListener('pointercancel', end);
      document.body.classList.remove('dragging-window');
      done?.(ev);
    };
    target.addEventListener('pointermove', onMove);
    target.addEventListener('pointerup', end);
    target.addEventListener('pointercancel', end);
  }

  #move(e) {
    if (e.button !== 0 || e.target.closest('button')) return;
    const start = { x: e.clientX, y: e.clientY };
    const space = area();
    const preview = document.getElementById('snap');
    let origin = { ...this.rect };
    let moving = false;
    let snap = null;
    this.#track(e, (ev) => {
      if (!moving && Math.hypot(ev.clientX - start.x, ev.clientY - start.y) < 6) return;
      if (!moving) {
        moving = true;
        if (this.maximized || this.snapped) {
          // Aus dem Vollbild gezogen: Fenster unter den Finger setzen.
          this.maximized = false;
          this.snapped = null;
          origin = { ...this.rect, x: start.x - space.left - this.rect.w / 2, y: 0 };
        }
      }
      this.rect.x = origin.x + ev.clientX - start.x;
      this.rect.y = origin.y + ev.clientY - start.y;
      this.fit();
      snap = ev.clientY <= space.top + 6 ? 'max' : ev.clientX <= space.left + 10 ? 'left' : ev.clientX >= space.right - 10 ? 'right' : null;
      preview.hidden = !snap;
      preview.className = snap || '';
    }, () => {
      preview.hidden = true;
      if (!snap) return;
      this.rect = { ...origin, y: Math.max(origin.y, 8) };
      if (snap === 'max') this.maximized = true; else this.snapped = snap;
      this.#apply();
    });
  }

  #resize(e, dir) {
    if (e.button !== 0 || this.maximized) return;
    if (this.snapped) {
      const space = area();
      const box = this.el.getBoundingClientRect();
      this.rect = { x: box.left - space.left, y: 0, w: box.width, h: box.height };
      this.snapped = null;
    }
    const o = { ...this.rect };
    const minW = 300;
    const minH = 220;
    this.#track(e, (ev) => {
      const dx = ev.clientX - e.clientX;
      const dy = ev.clientY - e.clientY;
      const r = this.rect;
      if (dir.includes('e')) r.w = Math.max(minW, o.w + dx);
      if (dir.includes('s')) r.h = Math.max(minH, o.h + dy);
      if (dir.includes('w')) { r.w = Math.max(minW, o.w - dx); r.x = o.x + o.w - r.w; }
      if (dir.includes('n')) { r.h = Math.max(minH, Math.min(o.h - dy, o.y + o.h)); r.y = o.y + o.h - r.h; }
      this.#apply();
    });
  }
}

export function toggleFromTaskbar(win) {
  if (!win.minimized && activeWindow() === win) win.minimize(); else { win.z = 0; win.focus(); win.el.focus({ preventScroll: true }); }
}

export function showDesktop() {
  const open = windows.filter((w) => !w.minimized);
  if (open.length) open.forEach((w) => w.minimize()); else windows.forEach((w) => w.focus());
}

addEventListener('resize', () => windows.forEach((w) => w.fit(true)));
