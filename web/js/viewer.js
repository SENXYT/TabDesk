// Vorschau für Bilder, PDF, Text, Audio und Video.
import * as api from './api.js';
import * as fmt from './format.js';
import { button, guard, h } from './ui.js';
import { fileIcon, icon } from './icons.js';

const TEXT_KINDS = ['text', 'code'];
export const canView = (e) => ['image', 'video', 'audio', 'pdf', ...TEXT_KINDS].includes(e.kind);

const message = (entry, text, actions) => h('div', { class: 'view-message' }, fileIcon(entry.kind), h('strong', {}, entry.name), h('p', {}, text), actions);

/** Liefert {el, destroy}. `fallback` ist der Knopf „Mit Android-App öffnen“. */
export function view(entry, siblings, { onTitle, fallback, edit = null }) {
  const box = h('div', { class: 'viewer', tabIndex: 0 });
  let clean = () => {};
  const problem = (e, text) => { clean(); clean = () => {}; box.replaceChildren(message(e, text, fallback(e))); };
  const show = (e) => {
    clean();
    clean = () => {};
    onTitle(e.name);
    const kind = { image, pdf, video: player, audio: player, text, code: text }[e.kind] || ((x) => problem(x, 'Für diese Datei hat TabDesk keine Vorschau.'));
    clean = kind(e) || clean;
  };

  function image(e) {
    const images = siblings.filter((s) => s.kind === 'image');
    const at = images.findIndex((s) => s.path === e.path);
    const img = h('img', { src: api.media(e.raw), alt: e.name, draggable: false });
    let scale = 1; let x = 0; let y = 0;
    const paint = () => { img.style.transform = `translate(${x}px, ${y}px) scale(${scale})`; };
    const zoom = (to, cx = 0, cy = 0) => {
      const next = Math.max(1, Math.min(8, to));
      x = cx - (cx - x) * (next / scale); y = cy - (cy - y) * (next / scale);
      scale = next;
      if (scale === 1) { x = 0; y = 0; }
      paint();
    };
    const step = (n) => { const next = images[at + n]; if (next) show(next); };
    const stage = h('div', { class: 'stage' }, img);
    const center = (ev) => { const r = stage.getBoundingClientRect(); return [ev.clientX - r.left - r.width / 2, ev.clientY - r.top - r.height / 2]; };
    img.addEventListener('error', () => problem(e, 'Dieses Bild kann der Browser nicht anzeigen.'));
    const points = new Map();
    let start = null;
    stage.addEventListener('pointerdown', (ev) => { stage.setPointerCapture(ev.pointerId); points.set(ev.pointerId, center(ev)); start = points.size === 1 ? { at: center(ev), scale } : null; });
    stage.addEventListener('pointermove', (ev) => {
      if (!points.has(ev.pointerId)) return;
      const old = [...points.values()];
      const before = points.get(ev.pointerId);
      const now = center(ev);
      points.set(ev.pointerId, now);
      if (points.size === 2) {
        const dist = ([a, b]) => Math.hypot(a[0] - b[0], a[1] - b[1]) || 1;
        const pts = [...points.values()];
        zoom(scale * (dist(pts) / dist(old)), (pts[0][0] + pts[1][0]) / 2, (pts[0][1] + pts[1][1]) / 2);
      } else if (scale > 1) { x += now[0] - before[0]; y += now[1] - before[1]; paint(); }
    });
    const up = (ev) => {
      const end = points.get(ev.pointerId);
      points.delete(ev.pointerId);
      // Wischen blättert, solange nicht vergrößert ist.
      if (start && end && start.scale === 1 && scale === 1 && Math.abs(end[0] - start.at[0]) > 70) step(end[0] < start.at[0] ? 1 : -1);
    };
    stage.addEventListener('pointerup', up);
    stage.addEventListener('pointercancel', (ev) => points.delete(ev.pointerId));
    stage.addEventListener('dblclick', (ev) => zoom(scale > 1 ? 1 : 2.5, ...center(ev)));
    stage.addEventListener('wheel', (ev) => { ev.preventDefault(); zoom(scale * (ev.deltaY < 0 ? 1.2 : 1 / 1.2), ...center(ev)); }, { passive: false });
    box.onkeydown = (ev) => { if (ev.key === 'ArrowRight') step(1); if (ev.key === 'ArrowLeft') step(-1); };
    box.replaceChildren(stage, h('div', { class: 'view-tools' },
      button('back', 'Vorheriges Bild', () => step(-1), { disabled: at <= 0 }), h('span', {}, `${Math.max(at, 0) + 1} von ${Math.max(images.length, 1)}`), button('forward', 'Nächstes Bild', () => step(1), { disabled: at < 0 || at >= images.length - 1 }),
      button('minus', 'Verkleinern', () => zoom(scale / 1.4)), button('plus', 'Vergrößern', () => zoom(scale * 1.4))));
    return () => { box.onkeydown = null; };
  }

  function player(e) {
    const el = h(e.kind, { controls: true, autoplay: true, src: api.media(e.raw), playsInline: true });
    el.addEventListener('error', () => problem(e, 'Dieses Format kann der Browser nicht abspielen.'));
    box.replaceChildren(h('div', { class: `play ${e.kind}` }, e.kind === 'audio' ? [fileIcon('audio'), h('strong', {}, e.name)] : null, el));
    return () => { el.pause(); el.removeAttribute('src'); el.load(); };
  }

  function text(e) {
    guard(async () => {
      try {
        const data = await api.get('text', { path: e.path });
        box.replaceChildren(data.truncated ? h('p', { class: 'view-note' }, 'Die Datei ist lang. Hier siehst du den Anfang (1 MB).') : '', h('pre', {}, data.text || '(leer)'),
          edit && !data.truncated ? h('div', { class: 'view-tools' }, h('button', { type: 'button', class: 'button', onclick: () => edit(e) }, icon('rename'), 'Bearbeiten')) : '');
      } catch (error) {
        if (error.code !== 'binary') throw error;
        problem(e, error.message);
      }
    });
  }

  function pdf(e) {
    let stop = false;
    let doc;
    let seen;
    const pages = h('div', { class: 'pdf-pages' }, h('p', { class: 'view-note' }, 'PDF wird geöffnet …'));
    const info = h('span', {}, '');
    let zoom = 1;
    const draw = async (holder) => {
      if (holder.dataset.zoom === String(zoom)) return;
      holder.dataset.zoom = zoom;
      const page = await doc.getPage(Number(holder.dataset.page));
      const width = holder.clientWidth;
      const viewport = page.getViewport({ scale: width / page.getViewport({ scale: 1 }).width });
      // Begrenzt, damit große Seiten nicht den Speicher füllen.
      const ratio = Math.min(devicePixelRatio || 1, 2, Math.sqrt(1.2e7 / (viewport.width * viewport.height)));
      const canvas = h('canvas', { width: Math.floor(viewport.width * ratio), height: Math.floor(viewport.height * ratio) });
      await page.render({ canvas, canvasContext: canvas.getContext('2d'), viewport, transform: [ratio, 0, 0, ratio, 0, 0] }).promise;
      if (!stop) holder.replaceChildren(canvas);
    };
    const layout = (to) => {
      zoom = Math.max(0.5, Math.min(3, to));
      pages.style.setProperty('--zoom', zoom);
      seen?.disconnect();
      seen = new IntersectionObserver((list) => {
        for (const s of list) {
          if (s.isIntersecting) draw(s.target).catch(() => {});
          else if (s.target.dataset.zoom) { delete s.target.dataset.zoom; s.target.replaceChildren(); } // Speicher freigeben
        }
      }, { root: pages, rootMargin: '900px' });
      pages.querySelectorAll('.pdf-page').forEach((p) => seen.observe(p));
    };
    box.replaceChildren(pages, h('div', { class: 'view-tools' }, info, button('minus', 'Verkleinern', () => layout(zoom / 1.25)), button('plus', 'Vergrößern', () => layout(zoom * 1.25))));
    (async () => {
      try {
        const lib = await import('../vendor/pdfjs/pdf.min.mjs');
        const base = new URL('../vendor/pdfjs/', import.meta.url).href;
        lib.GlobalWorkerOptions.workerSrc = `${base}pdf.worker.min.mjs`;
        doc = await lib.getDocument({ url: api.media(e.raw), cMapUrl: `${base}cmaps/`, cMapPacked: true, standardFontDataUrl: `${base}standard_fonts/`, wasmUrl: `${base}wasm/`, iccUrl: `${base}iccs/`, isEvalSupported: false }).promise;
        if (stop) { doc.loadingTask.destroy(); return; }
        const first = (await doc.getPage(1)).getViewport({ scale: 1 });
        info.textContent = fmt.count(doc.numPages, 'Seite', 'Seiten');
        pages.replaceChildren(...Array.from({ length: doc.numPages }, (_, i) => h('div', { class: 'pdf-page', data: { page: i + 1 }, style: `aspect-ratio:${first.width}/${first.height}` })));
        layout(1);
      } catch (error) {
        if (stop) return;
        console.error(error);
        problem(e, error?.name === 'PasswordException' ? 'Dieses PDF ist mit einem Passwort geschützt.' : 'Dieses PDF lässt sich nicht anzeigen. Vielleicht ist es beschädigt.');
      }
    })();
    return () => { stop = true; seen?.disconnect(); doc?.loadingTask.destroy(); };
  }

  show(entry);
  return { el: box, destroy: () => clean() };
}
