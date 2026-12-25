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
  extract: '<path d="M5 9.500V18a1.500 1.500 0 001.500 1.500h11A1.500 1.500 0 0019 18V9.500M3.500 5.500h17v4h-17zM12 17v-5M9.800 14L12 11.800l2.200 2.200"/>',
  bell: '<path d="M6 16.500h12l-1.500-2.500v-3.500a4.500 4.500 0 00-9 0V14L6 16.500zM10 19.500h4"/>', sun: '<circle cx="12" cy="12" r="4"/><path d="M12 3.500v1.500M12 19v1.500M3.500 12H5M19 12h1.500M6 6l1 1M17 17l1 1M18 6l-1 1M7 17l-1 1"/>',
  moon: '<path d="M19.500 14.500A8 8 0 019.500 4.500a8 8 0 1010 10z"/>', check: '<path d="M5 12.500l4.500 4.500L19 7.500"/>', plus: '<path d="M12 5v14M5 12h14"/>', minus: '<path d="M5 12h14"/>',
  move: '<path d="M3.500 17.500v-11A1.500 1.500 0 015 5h4l2 2.500h8A1.500 1.500 0 0120.500 9v8.500A1.500 1.500 0 0119 19H5a1.500 1.500 0 01-1.500-1.500zM8.500 13.200h6.500M12.700 10.700l2.500 2.500-2.500 2.500"/>',
  settings: '<path d="M5 7h7M16 7h3M5 12h2M11 12h8M5 17h8M17 17h2"/><circle cx="14" cy="7" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="15" cy="17" r="2"/>',
  warn: '<path d="M12 4.500L3.500 19h17L12 4.500zM12 10v4M12 16.500h.01"/>', help: '<circle cx="12" cy="12" r="8.500"/><path d="M9.700 9.500a2.400 2.400 0 114 1.800c-1 .800-1.700 1.200-1.700 2.400M12 16.500h.01"/>',
  Downloads: '<path d="M12 4v10M8 10.500l4 4 4-4M5 18.500h14"/>', Dokumente: '<path d="M7 4h7l4 4v12H7zM14 4v4h4M10 12.500h5M10 16h5"/>',
  Bilder: '<rect x="4" y="5" width="16" height="14" rx="2"/><circle cx="9" cy="10" r="1.500"/><path d="M5 17l5-4.500 3 2.500 3-3 4 4"/>', Videos: '<rect x="4" y="6" width="11" height="12" rx="2"/><path d="M15 11l5-3v8l-5-3"/>',
  Musik: '<path d="M9 17.500V6l10-2v11.500"/><circle cx="6.500" cy="17.500" r="2.500"/><circle cx="16.500" cy="15.500" r="2.500"/>', Ergebnisse: '<path d="M12 4l2.400 5 5.600.700-4.100 3.800 1.100 5.500-5-2.800L7 19l1.100-5.500L4 9.700 9.600 9z"/>', home: '<path d="M4 11.500L12 5l8 6.500M6.500 10v9h11v-9"/>',
};
const KIND_COLOR = { image: '#2f9e6e', video: '#8a5cd1', audio: '#d1609a', pdf: '#d64545', archive: '#b07a1e', document: '#3b7dd8', code: '#4d6a7f', text: '#6d7a83', file: '#7f8b92' };
const KIND_GLYPH = {
  image: '<path d="M11 34l8-9 6 6 4-4 8 9"/><circle cx="31" cy="21" r="2.500"/>', video: '<path d="M19 20l12 7.500L19 35z" fill="#fff"/>',
  audio: '<path d="M20 35V20l11-2.500V32"/><circle cx="17.500" cy="35" r="2.500" fill="#fff"/><circle cx="28.500" cy="32" r="2.500" fill="#fff"/>', pdf: '<path d="M15 36c5-4 9-12 8-18-3 5 3 13 10 13-6-1.500-13 0-18 5z"/>',
  archive: '<path d="M24 8v5M24 17v4M24 25v4"/><rect x="20.500" y="31" width="7" height="6" rx="1.500"/>', document: '<path d="M15 20h18M15 26h18M15 32h11"/>',
  code: '<path d="M19 21l-6 6 6 6M29 21l6 6-6 6"/>', text: '<path d="M15 20h18M15 26h18M15 32h11"/>', file: '',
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
  if (kind === 'folder') {
    const mark = LINE[name] && /^[A-Z]/.test(name)
      ? `<g transform="translate(15 17.500) scale(.75)" fill="none" stroke="var(--folder-mark)" stroke-width="2.200" stroke-linecap="round" stroke-linejoin="round">${LINE[name]}</g>` : '';
    return svg(48, `<path d="M5 12a3 3 0 013-3h10l4 4.500h18a3 3 0 013 3V20H5z" fill="var(--folder-back)"/><path d="M4 18.500h40V37a3 3 0 01-3 3H7a3 3 0 01-3-3z" fill="var(--folder)"/>${mark}`, 'file-icon');
  }
  return svg(48, `<path d="M11 5h18l9 9v26a3 3 0 01-3 3H11a3 3 0 01-3-3V8a3 3 0 013-3z" fill="${KIND_COLOR[kind] || KIND_COLOR.file}"/><path d="M29 5l9 9h-7a2 2 0 01-2-2z" fill="#fff" opacity=".35"/><g fill="none" stroke="#fff" stroke-width="2.400" stroke-linecap="round" stroke-linejoin="round">${KIND_GLYPH[kind] || ''}</g>`, 'file-icon');
}

const APP_COLOR = { files: '#e0982f', trash: '#6d7a83', picker: '#2f9e6e', settings: '#3f6f8f', help: '#1f8a8a', viewer: '#8a5cd1' };
const APP_GLYPH = { files: 'home', trash: 'trash', picker: 'select', settings: 'settings', help: 'help', viewer: 'Bilder' };
export function appIcon(id) {
  return svg(48, `<rect x="3" y="3" width="42" height="42" rx="11" fill="${APP_COLOR[id] || '#4d6a7f'}"/><g transform="translate(10 10) scale(1.167)" fill="none" stroke="#fff" stroke-width="1.700" stroke-linecap="round" stroke-linejoin="round">${LINE[APP_GLYPH[id]] || LINE.open}</g>`, 'app-icon');
}
