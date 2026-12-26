// Eigene, einfache Symbole. Nur feste Texte, daher ist innerHTML hier unbedenklich.
const LINE = {
  back: '<path d="M15 5l-7 7 7 7"/>', forward: '<path d="M9 5l7 7-7 7"/>', up: '<path d="M12 19V6M6 11l6-6 6 6"/>',
  close: '<path d="M6 6l12 12M18 6L6 18"/>', min: '<path d="M6 17h12"/>', max: '<rect x="6" y="6" width="12" height="12" rx="1.5"/>',
  restore: '<rect x="5" y="9" width="10" height="10" rx="1.5"/><path d="M9 9V6.5A1.5 1.5 0 0110.500 5h7A1.500 1.500 0 0119 6.500v7a1.500 1.500 0 01-1.500 1.500H15"/>',
  search: '<circle cx="11" cy="11" r="6"/><path d="M15.500 15.500L20 20"/>', grid: '<rect x="4" y="4" width="6.500" height="6.500" rx="1.500"/><rect x="13.500" y="4" width="6.500" height="6.500" rx="1.500"/><rect x="4" y="13.500" width="6.500" height="6.500" rx="1.500"/><rect x="13.500" y="13.500" width="6.500" height="6.500" rx="1.500"/>',
  list: '<path d="M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01"/>', sort: '<path d="M7 5v14M4 16l3 3 3-3M13 7h7M13 12h5M13 17h3"/>',
  more: '<circle cx="12" cy="5" r="1.200"/><circle cx="12" cy="12" r="1.200"/><circle cx="12" cy="19" r="1.200"/>', menu: '<path d="M4 7h16M4 12h16M4 17h16"/>',
  newfolder: '<path d="M3.500 18V6.500A1.500 1.500 0 015 5h4l2 2.500h8A1.500 1.500 0 0120.500 9v9a1.500 1.500 0 01-1.500 1.500H5A1.500 1.500 0 013.500 18zM12 11v5M9.500 13.500h5"/>',
  import: '<path d="M12 4v11M7.500 10.500L12 15l4.500-4.500M4.500 19.500h15"/>', select: '<rect x="4" y="4" width="16" height="16" rx="3"/><path d="M8 12.500l2.800 2.800L16.500 9"/>',
  copy: '<rect x="8.500" y="8.500" width="11" height="11" rx="2"/><path d="M5.500 15.500h-.300A1.200 1.200 0 014 14.300V5.700A1.700 1.700 0 015.700 4h8.600a1.200 1.200 0 011.200 1.200v.300"/>',
  cut: '<circle cx="6.500" cy="17.500" r="2.500"/><circle cx="17.500" cy="17.500" r="2.500"/><path d="M8 15.500L17 4M16 15.500L7 4"/>',
  paste: '<rect x="5" y="5" width="14" height="15.500" rx="2"/><path d="M9 5V4.200A1.200 1.200 0 0110.200 3h3.600A1.200 1.200 0 0115 4.200V5M9 11h6M9 15h4"/>',
  rename: '<path d="M4.500 19.500l1-4L16 5a1.800 1.800 0 012.600 0l.400.400a1.800 1.800 0 010 2.600L8.500 18.500l-4 1z"/>',
  trash: '<path d="M4.500 7h15M9.500 7V4.500h5V7M6.500 7l.800 12a1.500 1.500 0 001.500 1.500h6.400a1.500 1.500 0 001.500-1.500l.800-12M10 11v5.500M14 11v5.500"/>',
  restoreItem: '<path d="M4.500 12a7.500 7.500 0 107.500-7.500c-2.500 0-4.500 1-6 2.800M5.500 3.500v4h4"/>', refresh: '<path d="M19.500 12a7.500 7.500 0 11-2.200-5.300L19.500 9M19.500 4.500V9H15"/>',
  info: '<circle cx="12" cy="12" r="8.500"/><path d="M12 11v5.500M12 7.700h.01"/>', open: '<path d="M13.500 4.500h6v6M19.500 4.500L11 13M17 14v4a1.500 1.500 0 01-1.500 1.500H6A1.500 1.500 0 014.500 18V8.500A1.500 1.500 0 016 7h4"/>',
  save: '<path d="M5 4.500h11l3.500 3.500v11.500H5zM8.500 4.500v4.500h6V4.500M8 19.500v-6h8v6"/>', undo: '<path d="M8 5L4 9l4 4M4 9h9.500a5.500 5.500 0 010 11H9"/>', redo: '<path d="M16 5l4 4-4 4M20 9h-9.500a5.500 5.500 0 000 11H15"/>',
  sound: '<path d="M4 9.500v5h3.500L12 18.500v-13L7.500 9.500zM15.500 9a4.200 4.200 0 010 6M18 6.500a7.800 7.800 0 010 11"/>', disk: '<ellipse cx="12" cy="6.500" rx="7.500" ry="2.800"/><path d="M4.500 6.500v11c0 1.500 3.400 2.800 7.500 2.800s7.500-1.300 7.500-2.800v-11M4.500 12c0 1.500 3.400 2.800 7.500 2.800s7.500-1.300 7.500-2.800"/>',
  extract: '<path d="M5 9.500V18a1.500 1.500 0 001.500 1.500h11A1.500 1.500 0 0019 18V9.500M3.500 5.500h17v4h-17zM12 17v-5M9.800 14L12 11.800l2.200 2.200"/>',
  bell: '<path d="M6 16.500h12l-1.500-2.500v-3.500a4.500 4.500 0 00-9 0V14L6 16.500zM10 19.500h4"/>', sun: '<circle cx="12" cy="12" r="4"/><path d="M12 3.500v1.500M12 19v1.500M3.500 12H5M19 12h1.500M6 6l1 1M17 17l1 1M18 6l-1 1M7 17l-1 1"/>',
  moon: '<path d="M19.500 14.500A8 8 0 019.500 4.500a8 8 0 1010 10z"/>', check: '<path d="M5 12.500l4.500 4.500L19 7.500"/>', plus: '<path d="M12 5v14M5 12h14"/>', minus: '<path d="M5 12h14"/>',
  move: '<path d="M3.500 17.500v-11A1.500 1.500 0 015 5h4l2 2.500h8A1.500 1.500 0 0120.500 9v8.500A1.500 1.500 0 0119 19H5a1.500 1.500 0 01-1.500-1.500zM8.500 13.200h6.500M12.700 10.700l2.500 2.500-2.500 2.500"/>',
  files: '<path d="M3.500 18V7A2 2 0 015.500 5H9l2.200 2.500h7.300a2 2 0 012 2V17a2 2 0 01-2 2h-13a2 2 0 01-2-2zM3.500 11h17"/>',
  windows: '<path d="M4 6.500l6.800-1v5.800H4zM13 5.200l7-1.100v7.200h-7zM4 13.500h6.800v5.800l-6.800-1zM13 13.500h7v7.200l-7-1.100z"/>',
  desktop: '<rect x="3.500" y="5" width="17" height="11.500" rx="2"/><path d="M9 20h6M12 16.500V20"/>',
  store: '<path d="M12 3.800l7.300 4.100v8.200L12 20.200l-7.300-4.100V7.900zM4.700 7.900L12 12l7.300-4.100M12 12v8.200"/>', terminal: '<path d="M5.500 7.500l4.500 4.500-4.500 4.500M12.500 17h6"/>',
  runs: '<path d="M3.500 12.500h4L10 6l4 12 2.500-5.500h4"/>', play: '<path d="M8 5.500v13l10.500-6.500z"/>', stop: '<rect x="6.500" y="6.500" width="11" height="11" rx="2" fill="currentColor"/>',
  send: '<path d="M5 12h13M12.500 6.500L18 12l-5.500 5.500"/>', file: '<path d="M7 4h7l4 4v12H7zM14 4v4h4"/>', globe: '<circle cx="12" cy="12" r="8.500"/><path d="M3.500 12h17M12 3.500c3 2.500 3.500 6 3.500 8.500s-.500 6-3.500 8.500c-3-2.500-3.500-6-3.500-8.500s.500-6 3.500-8.500z"/>',
  down: '<path d="M7 10l5 5 5-5"/>', log: '<path d="M6 4h12v16H6zM9 9h6M9 13h6M9 17h3"/>',
  settings: '<path d="M5 7h7M16 7h3M5 12h2M11 12h8M5 17h8M17 17h2"/><circle cx="14" cy="7" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="15" cy="17" r="2"/>',
  warn: '<path d="M12 4.500L3.500 19h17L12 4.500zM12 10v4M12 16.500h.01"/>', help: '<circle cx="12" cy="12" r="8.500"/><path d="M9.700 9.500a2.400 2.400 0 114 1.800c-1 .800-1.700 1.200-1.700 2.400M12 16.500h.01"/>',
  Downloads: '<path d="M12 4v10M8 10.500l4 4 4-4M5 18.500h14"/>', Dokumente: '<path d="M7 4h7l4 4v12H7zM14 4v4h4M10 12.500h5M10 16h5"/>',
  Bilder: '<rect x="4" y="5" width="16" height="14" rx="2"/><circle cx="9" cy="10" r="1.500"/><path d="M5 17l5-4.500 3 2.500 3-3 4 4"/>', Videos: '<rect x="4" y="6" width="11" height="12" rx="2"/><path d="M15 11l5-3v8l-5-3"/>',
  Musik: '<path d="M9 17.500V6l10-2v11.500"/><circle cx="6.500" cy="17.500" r="2.500"/><circle cx="16.500" cy="15.500" r="2.500"/>', Ergebnisse: '<path d="M12 4l2.400 5 5.600.700-4.100 3.800 1.100 5.500-5-2.800L7 19l1.100-5.500L4 9.700 9.600 9z"/>', home: '<path d="M4 11.500L12 5l8 6.500M6.500 10v9h11v-9"/>',
};
let count = 0;
const KIND_COLOR = {
  image: ['#5fd6a0', '#1c9a72'], video: ['#b48bff', '#6d43d8'], audio: ['#ff8cc0', '#d13c86'], pdf: ['#ff8a75', '#dd3b3b'], archive: ['#ffc66b', '#dd8420'],
  document: ['#74b4ff', '#2e6be0'], code: ['#7d8ca6', '#3f4d66'], text: ['#a3afc0', '#66748a'], file: ['#b3bdca', '#7b8798'], windows: ['#5cc3f5', '#1c6fd1'],
};
const KIND_GLYPH = {
  image: '<path d="M11 34l8-9 6 6 4-4 8 9"/><circle cx="31" cy="21" r="2.500"/>', video: '<path d="M19 20l12 7.500L19 35z" fill="#fff"/>',
  audio: '<path d="M20 35V20l11-2.500V32"/><circle cx="17.500" cy="35" r="2.500" fill="#fff"/><circle cx="28.500" cy="32" r="2.500" fill="#fff"/>', pdf: '<path d="M15 36c5-4 9-12 8-18-3 5 3 13 10 13-6-1.500-13 0-18 5z"/>',
  archive: '<path d="M24 8v5M24 17v4M24 25v4"/><rect x="20.500" y="31" width="7" height="6" rx="1.500"/>', document: '<path d="M15 20h18M15 26h18M15 32h11"/>',
  code: '<path d="M19 21l-6 6 6 6M29 21l6 6-6 6"/>', text: '<path d="M15 20h18M15 26h18M15 32h11"/>', file: '', windows: '<path d="M14 20.500l8-1.200v7h-8zM25 19l9-1.400v8.700h-9zM14 29h8v7l-8-1.200zM25 29h9v8.700L25 36.300z" fill="#fff" stroke="none"/>',
};

function svg(box, inner, className) {
  const holder = document.createElement('span');
  holder.className = className;
  holder.setAttribute('aria-hidden', 'true');
  holder.innerHTML = `<svg viewBox="0 0 ${box} ${box}">${inner}</svg>`;
  return holder;
}
export const icon = (name) => svg(24, LINE[name] || LINE.info, 'icon');

export function fileIcon(kind, name = '') {
  const id = `v${++count}`;
  if (kind === 'folder') {
    const mark = LINE[name] && /^[A-Z]/.test(name)
      ? `<g transform="translate(15 18.5) scale(.75)" fill="none" stroke="#fff" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" opacity=".95">${LINE[name]}</g>` : '';
    return svg(48, `<defs><linearGradient id="${id}" x2="0" y2="1"><stop stop-color="#7cc4ff"/><stop offset="1" stop-color="#3d8bfd"/></linearGradient></defs><path d="M4 13a5 5 0 015-5h9.200a5 5 0 013.700 1.600L25 13h14a5 5 0 015 5v8H4z" fill="#2b6fdc"/><path d="M4 21a4 4 0 014-4h32a4 4 0 014 4v14a6 6 0 01-6 6H10a6 6 0 01-6-6z" fill="url(#${id})"/><path d="M8 17.500h32" stroke="#fff" stroke-opacity=".5" stroke-linecap="round"/>${mark}`, 'file-icon');
  }
  const [light, dark] = KIND_COLOR[kind] || KIND_COLOR.file;
  return svg(48, `<defs><linearGradient id="${id}" x2=".4" y2="1"><stop stop-color="${light}"/><stop offset="1" stop-color="${dark}"/></linearGradient></defs><path d="M14 4h14.500a4 4 0 012.800 1.200l7.500 7.500A4 4 0 0140 15.500V38a6 6 0 01-6 6H14a6 6 0 01-6-6V10a6 6 0 016-6z" fill="url(#${id})"/><path d="M30 5v6a4 4 0 004 4h5.800" fill="#fff" opacity=".35"/><g fill="none" stroke="#fff" stroke-width="2.500" stroke-linecap="round" stroke-linejoin="round">${KIND_GLYPH[kind] || ''}</g>`, 'file-icon');
}

const APPS = {
  editor: ['#ffd166', '#e08a1e', 'rename'], updates: ['#7ddc8a', '#1f9d55', 'refresh'], storage: ['#8fa8ff', '#4a56d8', 'disk'],
  files: ['#5bb8ff', '#2566e8', 'files'], trash: ['#98a4b5', '#5a6678', 'trash'], settings: ['#8d9bb5', '#46526b', 'settings'], help: ['#5ad6c0', '#0f8f95', 'help'],
  windows: ['#5cc3f5', '#1c6fd1', 'windows'],
  viewer: ['#c08cff', '#7440dd', 'Bilder'], store: ['#ffb35c', '#f0562f', 'store'], terminal: ['#4a5468', '#171c28', 'terminal'], desktop: ['#5ec8f2', '#3b4fd0', 'desktop'], runs: ['#6fe08f', '#138a5c', 'runs'], downloads: ['#ff8fb0', '#d43a78', 'Downloads'],
};
const tile = (light, dark, inner) => {
  const id = `v${++count}`;
  return svg(48, `<defs><linearGradient id="${id}" x2=".5" y2="1"><stop stop-color="${light}"/><stop offset="1" stop-color="${dark}"/></linearGradient></defs><path d="M24 2C40 2 46 8 46 24S40 46 24 46 2 40 2 24 8 2 24 2z" fill="url(#${id})"/><path d="M24 3C39 3 45 9 45 24" fill="none" stroke="#fff" stroke-opacity=".35" stroke-width="1"/>${inner}`, 'app-icon');
};
export function appIcon(id) {
  const [light, dark, glyph] = APPS[id] || ['#98a4b5', '#5a6678', 'open'];
  return tile(light, dark, `<g transform="translate(10.800 10.800) scale(1.100)" fill="none" stroke="#fff" stroke-width="1.900" stroke-linecap="round" stroke-linejoin="round">${LINE[glyph]}</g>`);
}
/** Symbol für installierte Programme: Anfangsbuchstabe, Farbe aus dem Namen. */
export function programIcon(name) {
  let n = 7;
  for (const c of name) n = (n * 31 + c.codePointAt(0)) % 360;
  const icon_ = tile(`hsl(${n} 75% 64%)`, `hsl(${(n + 35) % 360} 65% 42%)`, '<text x="24" y="32" text-anchor="middle" font-size="22" font-weight="700" fill="#fff" font-family="system-ui, sans-serif"></text>');
  icon_.querySelector('text').textContent = (name.match(/[\p{L}\p{N}]/u)?.[0] || '?').toUpperCase();
  return icon_;
}
