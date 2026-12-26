const numbers = new Intl.NumberFormat('de-DE', { maximumFractionDigits: 1 });
const dateTime = new Intl.DateTimeFormat('de-DE', { dateStyle: 'medium', timeStyle: 'short' });
const collator = new Intl.Collator('de', { numeric: true, sensitivity: 'base' });

export function size(bytes) {
  if (bytes === null || bytes === undefined) return '';
  const units = ['Byte', 'KB', 'MB', 'GB', 'TB'];
  let i = 0;
  while (bytes >= 1024 && i < units.length - 1) { bytes /= 1024; i++; }
  return `${numbers.format(i < 2 ? Math.round(bytes) : bytes)} ${units[i]}`;
}
export const date = (seconds) => dateTime.format(new Date(seconds * 1000));
export const count = (n, one, many) => `${n} ${n === 1 ? one : many}`;
export const compareNames = (a, b) => collator.compare(a, b);
export const extension = (name) => (name.lastIndexOf('.') > 0 ? name.slice(name.lastIndexOf('.') + 1).toLowerCase() : '');
export const parentOf = (path) => path.slice(0, path.lastIndexOf('/')) || '/';
export const nameOf = (path) => path.slice(path.lastIndexOf('/') + 1) || 'TabDesk';

const KINDS = {
  folder: 'Ordner', image: 'Bild', video: 'Video', audio: 'Audio', pdf: 'PDF-Dokument', archive: 'Archiv',
  document: 'Dokument', code: 'Quelltext', text: 'Text', file: 'Datei', windows: 'Windows-Programm',
};
export const kind = (k) => KINDS[k] || 'Datei';
export const number = (n) => numbers.format(n);
