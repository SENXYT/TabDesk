// Bedienungstests in Chromium: node tests/e2e/run.cjs [Python] [Ordner für Bildschirmfotos] [Teil/Teile]
// NUR=Wort startet nur Tests mit diesem Wort im Namen.
// Mit „1/3“, „2/3“, „3/3“ laufen die Tests aufgeteilt, jeder Teil mit eigenem Server.
const { chromium } = require('playwright');
const { spawn, spawnSync } = require('child_process');
const fs = require('fs');
const path = require('path');
const assert = require('assert');

const python = process.argv[2] || 'python3';
const shots = process.argv[3];
const [part, parts] = (process.argv[4] || '1/1').split('/').map(Number);
const PORT = 8700 + part * 10;
const tests = [];
const test = (name, touch, run) => tests.push({ name, touch, run });
const TABLET = { width: 1400, height: 876 };

const win = (p, title) => p.locator('.window', { has: p.locator('.title', { hasText: new RegExp(`^${title}$`) }) });
const item = (p, name) => p.locator('.item', { has: p.locator('.name', { hasText: new RegExp(`^${name.replace(/[.()]/g, '\\$&')}$`) }) });
const go = (p, folder) => p.locator('.window.active .side-item', { hasText: folder }).first().click();
const menuItem = (p, label) => p.locator('.menu button', { hasText: new RegExp(`^${label}$`) });
const shot = (p, name) => shots && p.screenshot({ path: path.join(shots, `${name}.png`) });

// Echte Fingergesten über das Chrome-Protokoll.
async function finger(page) {
  const cdp = await page.context().newCDPSession(page);
  const send = (type, x, y) => cdp.send('Input.dispatchTouchEvent', { type, touchPoints: type === 'touchEnd' ? [] : [{ x, y }] });
  const mid = async (l) => { const b = await l.boundingBox(); return [b.x + b.width / 2, b.y + b.height / 2]; };
  return {
    async longPress(l, hold = 650) { const [x, y] = await mid(l); await send('touchStart', x, y); await page.waitForTimeout(hold); await send('touchEnd'); },
    async longDrag(from, to) {
      const [x, y] = await mid(from); const [a, b] = await mid(to);
      await send('touchStart', x, y); await page.waitForTimeout(650);
      for (let i = 1; i <= 10; i++) { await send('touchMove', x + (a - x) * i / 10, y + (b - y) * i / 10); await page.waitForTimeout(16); }
      await send('touchEnd');
    },
    async swipe(l, dy) { const [x, y] = await mid(l); await send('touchStart', x, y); for (let i = 1; i <= 10; i++) { await send('touchMove', x, y + dy * i / 10); await page.waitForTimeout(16); } await send('touchEnd'); },
  };
}

test('Anmeldung entfernt den Startcode aus der Adresse', false, async (p) => {
  assert.equal(new URL(p.url()).hash, '');
  assert.equal(await p.locator('.desk-icon').count(), 13);
  await shot(p, 'schreibtisch');
  await p.reload();
  await p.locator('.start').waitFor();
});

test('Fenster: verschieben, Größe, andocken, maximieren, minimieren', false, async (p) => {
  await p.locator('.desk-icon', { hasText: 'Dateien' }).click();
  const w = win(p, 'TabDesk');
  const bar = await w.locator('.titlebar').boundingBox();
  const before = await w.boundingBox();
  await p.mouse.move(bar.x + 200, bar.y + 20); await p.mouse.down(); await p.mouse.move(bar.x + 140, bar.y + 70, { steps: 5 }); await p.mouse.up();
  let now = await w.boundingBox();
  assert.ok(Math.abs(now.x - before.x + 60) < 2 && Math.abs(now.y - before.y - 50) < 2);
  await p.mouse.move(now.x + now.width + 1, now.y + 200); await p.mouse.down(); await p.mouse.move(now.x + now.width - 99, now.y + 200, { steps: 4 }); await p.mouse.up();
  assert.ok(Math.abs((await w.boundingBox()).width - now.width + 100) < 3);
  now = await w.boundingBox();
  await p.mouse.move(now.x + 200, now.y + 20); await p.mouse.down(); await p.mouse.move(2, 300, { steps: 8 }); await p.mouse.up();
  assert.ok(Math.abs((await w.boundingBox()).width - TABLET.width / 2) < 3, 'angedockt');
  await w.getByRole('button', { name: 'Maximieren' }).click();
  assert.ok((await w.boundingBox()).width >= TABLET.width - 1);
  await w.getByRole('button', { name: 'Minimieren' }).click();
  assert.equal(await w.isVisible(), false);
  await p.locator('.task').click();
  assert.equal(await w.isVisible(), true);
  await w.getByRole('button', { name: 'Schließen' }).click();
  assert.equal(await p.locator('.window').count(), 0);
});

test('Maus: Auswahl, Rechtsklick, Kopieren, Einfügen, Umbenennen, Rückgängig', false, async (p, root) => {
  await p.locator('.desk-icon', { hasText: 'Dateien' }).click();
  await go(p, 'Bilder');
  await item(p, 'Foto 1.jpg').click();
  await item(p, 'Foto 2.jpg').click({ modifiers: ['Control'] });
  assert.equal(await p.locator('.item.selected').count(), 2);
  await shot(p, 'dateien-hell');
  await p.keyboard.press('Control+c');
  await go(p, 'Musik');
  await p.locator('.fm-items').focus();
  await p.keyboard.press('Control+v');
  await item(p, 'Foto 2.jpg').waitFor();
  assert.ok(fs.existsSync(`${root}/Musik/Foto 1.jpg`));
  // Eingefügtes ist markiert: Das Menü gilt dann für beide Dateien.
  await item(p, 'Foto 1.jpg').click({ button: 'right' });
  await menuItem(p, 'In den Papierkorb').waitFor();
  assert.equal(await menuItem(p, 'Umbenennen').count(), 0);
  await p.keyboard.press('Escape');
  await item(p, 'Foto 1.jpg').click();
  await item(p, 'Foto 1.jpg').click({ button: 'right' });
  await menuItem(p, 'Umbenennen').click();
  await p.locator('.dialog input').fill('a/b');
  await p.keyboard.press('Enter');
  await p.locator('.field-error', { hasText: 'nicht erlaubte Zeichen' }).waitFor();
  await p.locator('.dialog input').fill('Strand.jpg');
  await p.keyboard.press('Enter');
  await item(p, 'Strand.jpg').waitFor();
  await item(p, 'Strand.jpg').click();
  await p.keyboard.press('Delete');
  await item(p, 'Strand.jpg').waitFor({ state: 'detached' });
  await p.getByRole('button', { name: 'Rückgängig' }).click();
  await item(p, 'Strand.jpg').waitFor();
});

test('Maus: Ziehen auf Ordner und Gummiband', false, async (p, root) => {
  await p.locator('.desk-icon', { hasText: 'Dateien' }).click();
  await go(p, 'Bilder');
  const from = await item(p, 'Foto 3.jpg').boundingBox();
  const to = await p.locator('.side-item', { hasText: 'Videos' }).boundingBox();
  await p.mouse.move(from.x + 40, from.y + 40); await p.mouse.down(); await p.mouse.move(to.x + 40, to.y + 20, { steps: 8 }); await p.mouse.up();
  await item(p, 'Foto 3.jpg').waitFor({ state: 'detached' });
  assert.ok(fs.existsSync(`${root}/Videos/Foto 3.jpg`));
  const area = await p.locator('.fm-scroll').boundingBox();
  await p.mouse.move(area.x + area.width - 20, area.y + area.height - 20); await p.mouse.down(); await p.mouse.move(area.x + 5, area.y + 5, { steps: 6 }); await p.mouse.up();
  assert.ok(await p.locator('.item.selected').count() >= 2);
});

test('Konfliktfrage beim Kopieren', false, async (p, root) => {
  fs.writeFileSync(`${root}/Ergebnisse/gleich.txt`, 'neu'); fs.writeFileSync(`${root}/Downloads/gleich.txt`, 'alt');
  await p.locator('.desk-icon', { hasText: 'Dateien' }).click();
  await go(p, 'Ergebnisse');
  await item(p, 'gleich.txt').click();
  await p.keyboard.press('Control+c');
  await go(p, 'Downloads');
  await p.getByRole('button', { name: 'Hier einfügen' }).click();
  await p.locator('.choice', { hasText: 'Beide behalten' }).click();
  await item(p, 'gleich (2).txt').waitFor();
  assert.equal(fs.readFileSync(`${root}/Downloads/gleich.txt`, 'utf8'), 'alt');
});

test('Suche, Listenansicht, große Ordner, Tastatur', false, async (p) => {
  await p.locator('.desk-icon', { hasText: 'Dateien' }).click();
  await p.locator('.window input[type=search]').fill('notiz');
  await item(p, 'Notizen.txt').or(p.locator('.item', { hasText: 'Notizen.txt' })).first().waitFor();
  await go(p, 'Ergebnisse');
  await item(p, 'Viele').dblclick();
  await item(p, 'Datei 0.txt').waitFor();
  await p.locator('.fm-status', { hasText: '450 Elemente' }).waitFor();
  await p.locator('.fm-items').focus();
  await p.keyboard.press('End');
  await p.locator('.item.selected', { hasText: 'Datei 449.txt' }).waitFor();
  await p.getByRole('button', { name: 'Als Liste zeigen' }).click();
  await p.locator('.as-list').waitFor();
  await shot(p, 'liste');
  await p.getByRole('button', { name: 'Als Raster zeigen' }).click();
  await p.locator('.as-grid').waitFor();
});

test('Vorschau: Bild, PDF, Text, Audio, Unbekanntes', false, async (p) => {
  await p.locator('.desk-icon', { hasText: 'Dateien' }).click();
  await go(p, 'Bilder');
  await item(p, 'Foto 1.jpg').dblclick();
  await win(p, 'Foto 1.jpg').locator('.stage img').waitFor();
  await p.getByRole('button', { name: 'Nächstes Bild' }).click();
  await win(p, 'Foto 2.jpg').getByRole('button', { name: 'Schließen' }).click();
  await go(p, 'Dokumente');
  await item(p, 'Anleitung.pdf').dblclick();
  await p.locator('.pdf-page canvas').first().waitFor({ timeout: 15000 });
  await p.locator('.view-tools', { hasText: '2 Seiten' }).waitFor();
  const dark = await p.locator('.pdf-page canvas').first().evaluate((c) => { const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let n = 0; for (let i = 0; i < d.length; i += 4) if (d[i] < 100) n++; return n; });
  assert.ok(dark > 1000, 'PDF-Text ist sichtbar');
  await shot(p, 'pdf');
  await win(p, 'Anleitung.pdf').getByRole('button', { name: 'Schließen' }).click();
  await item(p, 'Notizen.txt').dblclick();
  await p.locator('pre', { hasText: 'Grüße aus TabDesk' }).waitFor();
  await win(p, 'Notizen.txt').getByRole('button', { name: 'Schließen' }).click();
  await item(p, 'Tabelle.xlsx').dblclick();
  await p.locator('.view-message', { hasText: 'keine Vorschau' }).waitFor();
  await win(p, 'Tabelle.xlsx').getByRole('button', { name: 'Schließen' }).click();
  await go(p, 'Musik');
  await item(p, 'Ton.wav').dblclick();
  await p.waitForFunction(() => document.querySelector('audio')?.duration > 0.9);
});

test('Import, Entpacken, Papierkorb leeren nur nach Nachfrage', false, async (p, root) => {
  await p.locator('.desk-icon', { hasText: 'Dateien' }).click();
  await go(p, 'Downloads');
  const [chooser] = await Promise.all([p.waitForEvent('filechooser'), p.getByRole('button', { name: 'Vom Tablet importieren' }).first().click()]);
  await chooser.setFiles([{ name: 'Rechnung ü.txt', mimeType: 'text/plain', buffer: Buffer.from('1') }, { name: 'zwei.bin', mimeType: '', buffer: Buffer.alloc(3e6) }]);
  await item(p, 'zwei.bin').waitFor();
  assert.equal(fs.statSync(`${root}/Downloads/zwei.bin`).size, 3e6);
  await item(p, 'paket.zip').click({ button: 'right' });
  await menuItem(p, 'Entpacken').click();
  await item(p, 'paket').waitFor();
  await item(p, 'zwei.bin').click();
  await p.keyboard.press('Delete');
  await go(p, 'Papierkorb');
  await p.locator('.trash-item', { hasText: 'zwei.bin' }).waitFor();
  await p.getByRole('button', { name: 'Papierkorb leeren' }).click();
  await p.locator('.dialog').getByRole('button', { name: 'Abbrechen' }).click();
  assert.ok(await p.locator('.trash-item').count() >= 1);
  await p.getByRole('button', { name: 'Papierkorb leeren' }).click();
  await p.getByRole('button', { name: 'Endgültig löschen' }).last().click();
  await p.locator('.trash', { hasText: 'Der Papierkorb ist leer.' }).waitFor();
});

test('Startmenü sucht Programme und Dateien, Dunkelmodus bleibt', false, async (p) => {
  await p.locator('.start').click();
  await shot(p, 'startmenue');
  await p.locator('.start-menu input').fill('anleitung');
  await p.locator('.start-files .side-item', { hasText: 'Anleitung.pdf' }).click();
  await win(p, 'Anleitung.pdf').waitFor();
  await p.getByRole('button', { name: 'Hell oder dunkel' }).click();
  const theme = await p.evaluate(() => document.documentElement.dataset.theme);
  await p.waitForTimeout(200);
  await p.reload();
  await p.locator('.start').waitFor();
  assert.equal(await p.evaluate(() => document.documentElement.dataset.theme), theme);
  await p.getByRole('button', { name: 'Hell oder dunkel' }).click();
});

test('Finger: Tippen öffnet, langes Tippen zeigt Menü, Ziehen verschiebt', true, async (p, root) => {
  const f = await finger(p);
  await p.locator('.desk-icon', { hasText: 'Dateien' }).tap();
  await item(p, 'Dokumente').tap();
  await item(p, 'Notizen.txt').waitFor();
  await f.longPress(item(p, 'Notizen.txt'));
  await menuItem(p, 'Kopieren').waitFor();
  await shot(p, 'touch-menue');
  assert.equal(await p.locator('.viewer').count(), 0, 'langes Tippen darf nicht öffnen');
  await p.mouse.click(5, 5);
  await p.locator('.menu').waitFor({ state: 'detached' });
  await f.longDrag(item(p, 'Notizen.txt'), p.locator('.side-item', { hasText: 'Ergebnisse' }));
  await item(p, 'Notizen.txt').waitFor({ state: 'detached' });
  assert.ok(fs.existsSync(`${root}/Ergebnisse/Notizen.txt`));
  fs.renameSync(`${root}/Ergebnisse/Notizen.txt`, `${root}/Dokumente/Notizen.txt`);
});

test('Finger: Wischen scrollt und öffnet nichts', true, async (p) => {
  const f = await finger(p);
  await p.locator('.desk-icon', { hasText: 'Dateien' }).tap();
  await p.locator('.side-item', { hasText: 'Ergebnisse' }).tap();
  await item(p, 'Viele').tap();
  await item(p, 'Datei 8.txt').waitFor();
  await f.swipe(item(p, 'Datei 8.txt'), -250);
  await p.waitForFunction(() => document.querySelector('.fm-scroll').scrollTop > 100);
  assert.equal(await p.locator('.viewer').count() + await p.locator('.menu').count(), 0);
});

test('Finger: Mehrfachauswahl', true, async (p) => {
  await p.locator('.desk-icon', { hasText: 'Dateien' }).tap();
  await p.locator('.side-item', { hasText: 'Bilder' }).tap();
  await p.getByRole('button', { name: 'Mehrere auswählen' }).tap();
  await item(p, 'Foto 1.jpg').tap();
  await item(p, 'Foto 2.jpg').tap();
  await p.locator('.fm-status', { hasText: '2 Elemente ausgewählt' }).waitFor();
  await shot(p, 'touch-auswahl');
});

test('Texteditor: neu, bearbeiten, suchen, ungespeichert schließen', false, async (p, root) => {
  await p.locator('.desk-icon', { hasText: 'Dateien' }).click();
  await go(p, 'Dokumente');
  await item(p, 'Notizen.txt').click({ button: 'right' });
  await menuItem(p, 'Bearbeiten').click();
  const w = p.locator('.window', { has: p.locator('.editor') });
  const area = w.locator('textarea');
  await area.fill(`${'Zeile mit Text\n'.repeat(300)}Nadel im Heu\nEnde`);
  await w.locator('.title', { hasText: '●' }).waitFor();
  await w.getByLabel('Im Text suchen').fill('nadel');
  await w.getByText('1 von 1').waitFor();
  assert.ok(await area.evaluate((a) => a.scrollTop) > 1000, 'springt zur Fundstelle');
  const [hit, box] = [await w.locator('.edit-hit').boundingBox(), await area.boundingBox()];
  assert.ok(hit.y > box.y && hit.y < box.y + box.height && hit.width > 30);
  await shot(p, 'editor');
  await area.press('Control+s');
  await w.getByText('Gespeichert', { exact: true }).waitFor();
  assert.ok(fs.readFileSync(path.join(root, 'Dokumente/Notizen.txt'), 'utf8').endsWith('Nadel im Heu\nEnde'));
  // Von außen geändert, dann ungespeichert schließen.
  await area.press('Control+End');
  await area.pressSequentially('!');
  fs.writeFileSync(path.join(root, 'Dokumente/Notizen.txt'), 'von außen');
  await w.getByRole('button', { name: 'Schließen' }).click();
  await p.locator('.dialog').getByRole('button', { name: 'Speichern', exact: true }).click();
  await p.locator('.dialog', { hasText: 'woanders geändert' }).getByRole('button', { name: 'Neu laden' }).click();
  await p.waitForFunction(() => document.querySelector('.editor textarea').value === 'von außen');
  await w.getByRole('button', { name: 'Schließen' }).click();
  await w.waitFor({ state: 'detached' });
});

test('Archiv mit Passwort entpacken', true, async (p, root) => {
  const tool = ['7zz', '7z'].find((n) => spawnSync(n, ['i']).status === 0);
  if (!tool) return;
  fs.writeFileSync(path.join(root, 'Dokumente/geheimtext.txt'), 'geheim');
  spawnSync(tool, ['a', '-pabc', '-mhe=on', path.join(root, 'Downloads/geheim.7z'), path.join(root, 'Dokumente/geheimtext.txt')]);
  await p.locator('.desk-icon', { hasText: 'Dateien' }).tap();
  await go(p, 'Downloads');
  await (await finger(p)).longPress(item(p, 'geheim.7z'));
  await menuItem(p, 'Entpacken').tap();
  const ask = p.locator('.dialog');
  await ask.locator('h2', { hasText: 'mit einem Passwort' }).waitFor();
  await ask.getByLabel('Passwort').fill('falsch');
  await ask.getByRole('button', { name: 'Entpacken' }).tap();
  await ask.locator('h2', { hasText: 'stimmt nicht' }).waitFor();
  await ask.getByLabel('Passwort').fill('abc');
  await ask.getByRole('button', { name: 'Entpacken' }).tap();
  await item(p, 'geheim').waitFor();
  assert.equal(fs.readFileSync(path.join(root, 'Downloads/geheim/geheimtext.txt'), 'utf8'), 'geheim');
});

test('Programmkatalog: laden, suchen, Plan ansehen', false, async (p) => {
  await p.locator('.desk-icon', { hasText: /^Programme$/ }).click();
  const w = win(p, 'Programme');
  await w.getByRole('button', { name: 'Katalog laden' }).click();
  await w.locator('.choice', { hasText: 'GIMP' }).waitFor();
  await shot(p, 'katalog');
  const field_ = w.getByLabel('Programm suchen oder GitHub-Link einfügen');
  await field_.fill('passwörter');
  await w.locator('h2', { hasText: 'Im Katalog' }).waitFor();
  assert.equal(await w.locator('.choice').count(), 1);
  await field_.fill('gibtesnicht');
  await w.getByText('Nichts gefunden').waitFor();
  if (spawnSync('apt-cache', ['show', 'geany']).status !== 0) return;
  await field_.fill('geany');
  await w.locator('.choice', { hasText: 'Geany' }).click();
  await w.getByText('Aus der Paketsammlung von Debian').waitFor();
  await shot(p, 'katalog-plan');
  await w.getByRole('button', { name: 'Zurück' }).click();
  await w.locator('.choice', { hasText: 'Geany' }).waitFor();
});

test('Updates: prüfen, aktualisieren, zurück zur vorigen Version. Speicher', false, async (p, root) => {
  await installDemo(p);
  const repo = path.join(root, '../github/ich/bild-info');
  fs.appendFileSync(path.join(repo, 'main.py'), '# neu\n');
  spawnSync('git', ['-C', repo, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qam', 'neu']);
  while (await p.locator('.window').count()) await p.locator('.window.active').getByRole('button', { name: 'Schließen' }).click();
  await p.locator('.desk-icon', { hasText: 'Updates' }).click();
  const w = win(p, 'Updates');
  await w.locator('h2', { hasText: 'Update' }).waitFor({ timeout: 20000 });
  const row = w.locator('.care-row', { hasText: 'bild-info' });
  await shot(p, 'updates');
  await row.getByRole('button', { name: 'Aktualisieren' }).click();
  await win(p, 'Programme').getByRole('button', { name: 'Aktualisieren', exact: true }).click();
  const page = win(p, 'bild-info');
  await page.getByRole('button', { name: 'Vorige Version' }).click({ timeout: 30000 });
  await p.locator('.dialog').getByRole('button', { name: 'Vorige Version nehmen' }).click();
  await p.locator('.note', { hasText: 'andere Version' }).waitFor();
  await row.getByText('neuer Stand auf GitHub').waitFor({ state: 'attached' });
  while (await p.locator('.window').count()) await p.locator('.window.active').getByRole('button', { name: 'Schließen' }).click();
  await p.locator('.desk-icon', { hasText: 'Speicher' }).click();
  const s = win(p, 'Speicher');
  await s.locator('.use-row', { hasText: 'bild-info' }).waitFor({ timeout: 20000 });
  await shot(p, 'speicher');
  await s.locator('.care-row', { hasText: 'Vorige Versionen' }).getByRole('button', { name: 'Löschen' }).click();
  await p.locator('.dialog').getByRole('button', { name: 'Endgültig löschen' }).click();
  await s.locator('.care-row', { hasText: 'Vorige Versionen' }).waitFor({ state: 'detached' });
  await s.locator('.use-row', { hasText: 'bild-info' }).click();
  await page.getByRole('button', { name: 'Deinstallieren' }).click();
  await p.locator('.dialog').getByRole('button', { name: 'Deinstallieren' }).click();
  await p.locator('.desk-icon', { hasText: 'bild-info' }).waitFor({ state: 'detached' });
});

// Installiert das Beispielprogramm und lässt sein Fenster offen.
async function installDemo(p) {
  await p.locator('.desk-icon', { hasText: /^Programme$/ }).click();
  const store = win(p, 'Programme');
  await store.getByLabel('Programm suchen oder GitHub-Link einfügen').fill('https://github.com/ich/bild-info');
  await store.getByRole('button', { name: 'Weiter' }).click();
  await store.getByRole('button', { name: 'Installieren', exact: true }).waitFor();
  await shot(p, 'pruefung');
  await store.getByRole('button', { name: 'Installieren', exact: true }).click();
  await win(p, 'bild-info').getByRole('button', { name: 'Starten' }).waitFor({ timeout: 30000 });
}
const field = (p, label) => p.locator('.field', { has: p.locator('strong', { hasText: label }) });
const termText = (p) => p.locator('.window.active .xterm-rows');

test('Programm: prüfen, installieren, Datei antippen, starten, stoppen, anpassen, entfernen', true, async (p, root) => {
  await p.locator('.desk-icon', { hasText: /^Programme$/ }).tap();
  await p.getByLabel('Programm suchen oder GitHub-Link einfügen').fill('https://github.com/ich/fehlt');
  await p.getByRole('button', { name: 'Weiter' }).tap();
  await p.locator('.dialog', { hasText: 'Dieses Projekt gibt es nicht' }).getByRole('button', { name: 'Verstanden' }).tap();
  await win(p, 'Programme').getByRole('button', { name: 'Schließen' }).tap();
  await installDemo(p);
  await p.locator('.desk-icon', { hasText: 'bild-info' }).waitFor({ state: 'attached' });
  const w = win(p, 'bild-info').filter({ has: p.locator('.program-page') });
  await w.getByRole('button', { name: 'Starten' }).tap();
  await w.locator('.field-error', { hasText: 'fehlt noch' }).waitFor();
  await field(p, 'Bild').getByRole('button', { name: 'Datei auswählen' }).tap();
  await p.locator('.pick .side-item', { hasText: 'Dokumente' }).tap();
  await p.locator('.pick .fm-empty', { hasText: 'keine passenden Dateien' }).waitFor();
  await p.locator('.pick .side-item', { hasText: 'Bilder' }).tap();
  await item(p, 'Foto 1.jpg').waitFor();
  await shot(p, 'auswahlfenster');
  await item(p, 'Foto 1.jpg').tap();
  await w.locator('.chip', { hasText: 'Foto 1.jpg' }).waitFor();
  await field(p, 'Art').locator('select').selectOption('lang');
  await field(p, 'Warten').locator('input').tap();
  await shot(p, 'formular');
  await w.getByRole('button', { name: 'Starten' }).tap();
  await termText(p).getByText('Bilder/Foto 1.jpg True lang').waitFor();
  await p.locator('.window.active').getByRole('button', { name: 'Datei einfügen' }).tap();
  await p.locator('.pick .side-item', { hasText: 'Musik' }).tap();
  await item(p, 'Ton.wav').tap();
  await p.locator('.window.active').getByRole('button', { name: 'Senden' }).tap();
  await termText(p).getByText('/Musik/Ton.wav').last().waitFor();
  await p.locator('.usage', { hasText: 'RAM' }).waitFor();
  await shot(p, 'terminal-programm');
  await p.locator('.window.active').getByRole('button', { name: 'Schließen' }).tap();
  await p.locator('.pin[aria-label="Laufende Programme"]').tap();
  const runs = win(p, 'Laufende Programme');
  await runs.locator('.run-row', { hasText: 'Läuft' }).waitFor();
  await p.waitForTimeout(2200);
  await shot(p, 'laufende-programme');
  await runs.getByRole('button', { name: 'bild-info stoppen' }).tap();
  await runs.locator('.run-row', { hasText: 'Gestoppt' }).waitFor();
  await runs.locator('.run-row', { hasText: 'Gestoppt' }).locator('.run-open').tap();
  await p.getByRole('button', { name: /neue Datei in „Ergebnisse“ kopieren/ }).tap();
  await p.locator('.note', { hasText: '1 Datei ist in „Ergebnisse“' }).waitFor();
  assert.equal(fs.readFileSync(`${root}/Ergebnisse/bild-info/bericht.txt`, 'utf8'), 'ok');
  await p.locator('.window.active').getByRole('button', { name: 'Schließen' }).tap();
  await runs.getByRole('button', { name: 'Schließen' }).tap();
  // Werte sind gespeichert, Protokolle auch.
  await w.getByRole('button', { name: 'Protokolle' }).tap();
  await p.locator('.log-text', { hasText: 'Foto 1.jpg' }).waitFor();
  await shot(p, 'protokolle');
  await p.locator('.dialog').getByRole('button', { name: 'Schließen' }).tap();
  await w.getByRole('button', { name: 'Anpassen' }).tap();
  await w.getByRole('button', { name: 'Feld hinzufügen' }).tap();
  await w.locator('.edit-field').last().getByLabel('Name').fill('Notiz');
  await w.locator('.edit-field').last().getByLabel('Art').selectOption('text');
  await shot(p, 'anpassen');
  await w.getByRole('button', { name: 'Speichern' }).tap();
  await field(p, 'Notiz').waitFor();
  await w.getByRole('button', { name: 'Aktualisieren' }).tap();
  await p.locator('.note', { hasText: 'Schon aktuell' }).waitFor();
  await win(p, 'Programme').getByRole('button', { name: 'Schließen' }).tap();
  await w.getByRole('button', { name: 'Deinstallieren' }).tap();
  await p.locator('.dialog').getByRole('button', { name: 'Deinstallieren' }).tap();
  await p.locator('.desk-icon', { hasText: 'bild-info' }).waitFor({ state: 'detached' });
  await w.waitFor({ state: 'detached' });
});

test('Öffnen mit: installiertes Programm bekommt die Datei', false, async (p) => {
  await installDemo(p);
  for (const w of await p.locator('.window .close').all()) await w.click({ force: true }).catch(() => {});
  while (await p.locator('.window').count()) await p.locator('.window.active').getByRole('button', { name: 'Schließen' }).click();
  await p.locator('.desk-icon', { hasText: 'Dateien' }).click();
  await go(p, 'Bilder');
  await item(p, 'Foto 2.jpg').click({ button: 'right' });
  await menuItem(p, 'Öffnen mit …').click();
  await p.locator('.dialog .choice', { hasText: 'bild-info' }).click();
  await p.locator('.chip', { hasText: 'Foto 2.jpg' }).waitFor();
  const cleanup = p.locator('.program-page').getByRole('button', { name: 'Deinstallieren' });
  await cleanup.click();
  await p.locator('.dialog').getByRole('button', { name: 'Deinstallieren' }).click();
  await p.locator('.desk-icon', { hasText: 'bild-info' }).waitFor({ state: 'detached' });
});

test('Terminal: tippen, Größe, Strg+C, Datei einfügen, Fenster schließen beendet es', false, async (p, root) => {
  await p.locator('.desk-icon', { hasText: 'Terminal' }).click();
  const w = p.locator('.window.active');
  await w.locator('.xterm-rows').waitFor();
  await p.waitForTimeout(400);
  await p.keyboard.type('echo "Summe $((40+2)) $(stty size)"\n');
  await termText(p).getByText(/^Summe 42 (?!24 80)\d+ \d+/).waitFor();
  await p.keyboard.type('sleep 500\n');
  await w.getByRole('button', { name: 'Abbrechen, Strg+C' }).click();
  await w.getByLabel('Eingabe an das Programm').fill('ls -l');
  await w.getByRole('button', { name: 'Datei einfügen' }).click();
  await p.locator('.pick .side-item', { hasText: 'Bilder' }).click();
  await item(p, 'Foto 1.jpg').dblclick();
  await p.waitForFunction(() => /^ls -l '.*\/Bilder\/Foto 1\.jpg'$/.test(document.querySelector('.term-input input').value));
  await p.keyboard.press('Enter');
  await termText(p).getByText('-rw').first().waitFor();
  await p.keyboard.press('Shift+Tab');
  await shot(p, 'terminal');
  await w.getByRole('button', { name: 'Schließen' }).click();
  await p.locator('.pin[aria-label="Laufende Programme"]').click();
  await p.locator('.run-row', { hasText: 'Gestoppt' }).waitFor();
});

test('Finger: Terminal lässt sich wischen', true, async (p) => {
  const f = await finger(p);
  await p.locator('.desk-icon', { hasText: 'Terminal' }).tap();
  await p.locator('.xterm-rows').waitFor();
  await p.getByLabel('Eingabe an das Programm').fill('seq 1 300');
  await p.getByRole('button', { name: 'Senden' }).tap();
  await termText(p).getByText('300', { exact: true }).waitFor();
  await f.swipe(p.locator('.term-host'), 250);
  await termText(p).getByText('300', { exact: true }).waitFor({ state: 'detached' });
});

test('Download über Link', false, async (p, root) => {
  const server = require('http').createServer((q, r) => {
    if (q.url.startsWith('/seite')) { r.setHeader('Content-Type', 'text/html'); r.end('<p>x'); return; }
    r.setHeader('Content-Length', 6e6);
    r.write(Buffer.alloc(3e6)); setTimeout(() => r.end(Buffer.alloc(3e6)), q.url.includes('langsam') ? 60000 : 900);
  }).listen(PORT + 5, '127.0.0.1');
  try {
    await p.locator('.desk-icon', { hasText: 'Downloads' }).click();
    const w = win(p, 'Downloads');
    const load = async (url) => { await w.getByLabel('Link zur Datei').fill(url); await w.getByRole('button', { name: 'Laden' }).click(); };
    await load('quatsch');
    await w.locator('.field-error', { hasText: 'kein gültiger Link' }).waitFor();
    await load(`http://127.0.0.1:${PORT + 5}/Mein%20Video.bin`);
    await w.locator('.run-row progress[max]').waitFor();
    await shot(p, 'downloads');
    await w.locator('.run-row', { hasText: 'Fertig' }).waitFor();
    assert.equal(fs.statSync(`${root}/Downloads/Mein Video.bin`).size, 6e6);
    await load(`http://127.0.0.1:${PORT + 5}/langsam.bin`);
    await w.locator('.run-row', { hasText: 'langsam' }).getByRole('button', { name: 'Abbrechen' }).click();
    await load(`http://127.0.0.1:${PORT + 5}/seite`);
    await w.locator('.run-row', { hasText: 'Webseite, nicht zu einer Datei' }).waitFor();
    await load('https://github.com/ich/bild-info');
    await win(p, 'Programme').getByRole('button', { name: 'Installieren', exact: true }).waitFor();
  } finally { server.closeAllConnections(); server.close(); }
});

test('Linux-Desktop: einrichten, öffnen, wechseln, beenden', false, async (p) => {
  const status = { app: false, installed: false, running: null, setup: null, apk: 'https://example.org/x.apk', size: 'normal' };
  await p.route('**/api/desktop', (r) => r.fulfill({ json: status }));
  await p.locator('.desk-icon', { hasText: 'Linux-Desktop' }).click();
  const w = win(p, 'Linux-Desktop');
  await w.locator('.setup-step').nth(1).waitFor();
  assert.equal(await w.locator('a.button').getAttribute('href'), status.apk);
  await shot(p, 'linux-einrichten');
  // App installiert, zurück aus Android: Die Anzeige merkt es selbst.
  status.app = true;
  await p.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
  await w.locator('.setup-step.done').waitFor();
  await p.unroute('**/api/desktop');
  await p.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
  const start = w.locator('button', { hasText: 'Linux-Desktop öffnen' });
  if (!await start.waitFor({ timeout: 4000 }).then(() => true, () => false)) return; // ohne XFCE auf diesem Rechner
  await shot(p, 'linux-desktop');
  await start.click();
  await w.locator('.callout', { hasText: 'weiter benutzen' }).waitFor();
  await w.getByRole('button', { name: 'Bericht ansehen' }).click();
  await p.locator('.dialog h2', { hasText: 'startet noch' }).waitFor();
  await p.locator('.dialog').getByRole('button', { name: 'Schließen' }).click();
  await w.locator('button', { hasText: 'Zum Linux-Desktop wechseln' }).waitFor({ timeout: 60000 });
  await p.locator('.note', { hasText: 'Der Linux-Desktop startet' }).waitFor({ state: 'detached', timeout: 60000 });
  await w.getByRole('button', { name: 'Bericht ansehen' }).click();
  await p.locator('.dialog h2', { hasText: 'XFCE läuft und zeichnet richtig' }).waitFor();
  await p.locator('.dialog summary').click();
  await shot(p, 'linux-bericht');
  await p.locator('.dialog').getByRole('button', { name: 'Schließen' }).click();
  await w.getByRole('button', { name: 'Schnell' }).click();
  await w.locator('.callout', { hasText: 'nach einem Neustart' }).waitFor();
  await w.getByRole('button', { name: 'Sicher' }).click();
  await w.locator('.callout').waitFor({ state: 'detached' });
  await p.locator('.pin[title="Laufende Programme"]').click();
  const row = win(p, 'Laufende Programme').locator('.run-row', { hasText: 'Linux-Desktop' });
  await row.locator('button[aria-label="Zum Fenster wechseln"]').waitFor();
  await shot(p, 'linux-laeuft');
  await win(p, 'Laufende Programme').locator('button[aria-label="Schließen"]').click();
  await w.locator('button', { hasText: 'Beenden' }).click();
  await start.waitFor();
});

test('Windows-Programme: einrichten, Datei antippen, Startart wählen', false, async (p, root) => {
  const status = { possible: true, arch: 'aarch64', ready: false, app: true, apk: 'https://example.org/x.apk', setup: null, running: null, programs: [], broken: [], net: true, space: 50e9 };
  await p.route('**/api/windows', (r) => r.fulfill({ json: status }));
  await p.locator('.desk-icon', { hasText: 'Windows-Programme' }).click();
  const w = win(p, 'Windows-Programme');
  await w.locator('.setup-step.done', { hasText: 'Termux:X11' }).waitFor();
  assert.match(await w.innerText(), /6 GB[\s\S]*keine Sandbox/);
  await shot(p, 'windows-einrichten');
  status.ready = true;
  status.broken = ['.NET-Programme'];
  status.programs = [{ id: 'menu:1', name: 'Notepad++', place: 'In Windows installiert', about: 'Windows-Programm, 32 Bit', gui: true, last: 0, ways: { names: ['FEX', 'Box64'], now: 0 } },
    { id: '/Downloads/werkzeug.exe', name: 'werkzeug', place: 'Datei in „Downloads“', about: 'Windows-Programm ohne eigenes Fenster, 64 Bit', gui: false, last: 0, ways: { names: ['FEX'], now: 0 } }];
  await p.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
  await w.locator('.care-row').nth(1).waitFor();
  await shot(p, 'windows');
  const asked = [];
  await p.route('**/api/windows/start', (r) => { asked.push(r.request().postDataJSON()); r.fulfill({ status: 400, json: { error: 'Nur ein Test', hint: '' } }); });
  await w.getByRole('button', { name: 'Startart für Notepad++' }).click();
  await p.locator('.dialog button', { hasText: 'Box64' }).click();
  await p.locator('.dialog', { hasText: 'Nur ein Test' }).getByRole('button', { name: 'Verstanden' }).click();
  // Ohne Fenster: erst nach Angaben fragen
  await w.locator('.care-row').nth(1).getByRole('button', { name: 'Starten' }).click();
  await p.locator('.dialog input').fill('--hilfe');
  await p.locator('.dialog').getByRole('button', { name: 'Starten' }).click();
  await p.locator('.dialog', { hasText: 'Nur ein Test' }).getByRole('button', { name: 'Verstanden' }).click();
  assert.deepEqual(asked, [{ id: 'menu:1', way: 1 }, { id: '/Downloads/werkzeug.exe', args: '--hilfe' }]);
  await w.locator('button[aria-label="Schließen"]').click();
  // Eine .exe im Dateimanager
  fs.copyFileSync(path.join(__dirname, '../../windows/pruefung64.exe'), path.join(root, 'Downloads/pruefung64.exe'));
  await p.locator('.desk-icon', { hasText: 'Dateien' }).click();
  await go(p, 'Downloads');
  await item(p, 'pruefung64.exe').dblclick();
  await p.locator('.dialog', { hasText: '64 Bit' }).locator('p', { hasText: 'nicht eingesperrt' }).waitFor();
  await shot(p, 'windows-nachfrage');
  await p.locator('.dialog').getByRole('button', { name: 'Abbrechen' }).click();
  fs.unlinkSync(path.join(root, 'Downloads/pruefung64.exe'));
});

test('Testton: fragt nach und probiert andere Ausgabewege', false, async (p) => {
  const status = { app: true, installed: true, running: null, setup: null, apk: '', size: 'normal', display: 'sicher', sound: 'an', has_sound: true };
  const asked = [];
  await p.route('**/api/desktop', (r) => r.fulfill({ json: status }));
  await p.route('**/api/desktop/sound', (r) => {
    asked.push(r.request().postDataJSON().other);
    r.fulfill({ json: { id: 'x', state: 'done', result: { variant: asked.length, of: 2, title: 'Weg', text: 'Ton über Weg: abgespielt' } } });
  });
  await p.locator('.desk-icon', { hasText: 'Linux-Desktop' }).click();
  await win(p, 'Linux-Desktop').getByRole('button', { name: 'Testton abspielen' }).click();
  await p.locator('.dialog h2', { hasText: 'Hast du drei Töne gehört?' }).waitFor();
  await shot(p, 'testton');
  await p.locator('.dialog').getByRole('button', { name: 'Nein, anderen Weg probieren' }).click();
  await p.locator('.dialog').getByRole('button', { name: 'Nein', exact: true }).click();
  await p.locator('.dialog h2', { hasText: 'Alle Ausgabewege sind probiert' }).waitFor();
  assert.deepEqual(asked, [false, true]);
});

test('Abfragen liegen immer vor den Fenstern', false, async (p) => {
  await p.locator('.desk-icon', { hasText: 'Dateien' }).click();
  await p.locator('.desk-icon', { hasText: 'Einstellungen' }).click({ force: true, position: { x: 5, y: 5 } }).catch(() => {});
  if (!await win(p, 'Einstellungen').count()) { await p.locator('.start').click(); await p.locator('.start-app', { hasText: 'Einstellungen' }).click(); }
  // Jeder Wechsel hebt das Fenster eine Ebene höher, früher irgendwann über die Abfrage.
  for (let i = 0; i < 30; i++) await p.locator('.task').nth(i % 2).click();
  await win(p, 'Einstellungen').getByRole('button', { name: 'Beenden' }).click();
  const top = await p.locator('.dialog').evaluate((d) => { const b = d.getBoundingClientRect(); return d.contains(document.elementFromPoint(b.x + b.width / 2, b.y + b.height / 2)); });
  assert.ok(top, 'Abfrage ist verdeckt');
  await shot(p, 'abfrage');
  await p.locator('.dialog').getByRole('button', { name: 'Abbrechen' }).click();
  await p.getByRole('button', { name: 'Abendrot' }).click();
  await shot(p, 'einstellungen');
  assert.equal(await p.evaluate(() => document.documentElement.dataset.wall), 'abendrot');
  await p.getByRole('button', { name: 'Lagune' }).click();
  await p.waitForTimeout(200);
});

test('Zurück-Geste schließt Menü und geht im Ordner zurück', true, async (p) => {
  await p.locator('.desk-icon', { hasText: 'Dateien' }).tap();
  await item(p, 'Bilder').tap();
  await item(p, 'Foto 1.jpg').waitFor();
  await p.locator('.start').tap();
  await p.evaluate(() => history.back());
  await p.locator('.start-menu').waitFor({ state: 'detached' });
  await item(p, 'Foto 1.jpg').tap({ trial: true });
  await p.locator('.fm-status').tap();
  await p.evaluate(() => history.back());
  await win(p, 'TabDesk').waitFor();
});

test('Hochformat: Fenster füllt den Bildschirm, nichts ragt heraus', true, async (p) => {
  await p.setViewportSize({ width: 600, height: 960 });
  await p.locator('.desk-icon', { hasText: 'Dateien' }).tap();
  await p.getByRole('button', { name: 'Ordnerleiste zeigen' }).tap();
  await p.locator('.side-item', { hasText: 'Bilder' }).tap();
  await item(p, 'Foto 1.jpg').waitFor();
  await shot(p, 'hochformat');
  assert.ok(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await win(p, 'Bilder').getByRole('button', { name: 'Schließen' }).tap();
  await p.locator('.desk-icon', { hasText: 'Einstellungen' }).tap();
  await p.getByRole('button', { name: 'Dunkel', exact: true }).tap();
  await p.locator('.segmented [aria-pressed=true]', { hasText: 'Dunkel' }).waitFor();
  await p.getByRole('button', { name: 'Jetzt prüfen' }).tap();
  await p.locator('.check-row', { hasText: 'Speicherzugriff' }).waitFor({ timeout: 45000 });
  await shot(p, 'einstellungen-dunkel');
  await p.getByRole('button', { name: 'Wie Android' }).tap();
  await p.waitForTimeout(200);
});

test('Fehler wird erklärt', true, async (p) => {
  await p.locator('.desk-icon', { hasText: /^Programme$/ }).tap();
  await win(p, 'Programme').getByLabel('Programm suchen oder GitHub-Link einfügen').fill('https://github.com/ich/abbruch');
  await win(p, 'Programme').getByRole('button', { name: 'Weiter' }).tap();
  await win(p, 'Programme').getByRole('button', { name: 'Installieren', exact: true }).tap();
  const form = p.locator('.window.active .program-page');
  await form.getByRole('button', { name: 'Starten' }).waitFor({ timeout: 30000 });
  await form.getByLabel('Mein api key').waitFor();
  await form.getByRole('button', { name: 'Starten' }).tap();
  await p.locator('.run-advice').getByText('Dem Programm fehlt das Zusatzpaket „yaml“').waitFor({ timeout: 15000 });
  await p.locator('.run-advice').getByRole('button', { name: /PyYAML.* installieren/ }).waitFor();
  await shot(p, 'erklaerung');
});

test('Drehen: Fenster bleiben ganz sichtbar', true, async (p) => {
  await p.locator('.desk-icon', { hasText: 'Hilfe' }).tap();
  await p.setViewportSize({ width: 876, height: 1400 });
  await p.waitForFunction(() => { const b = document.querySelector('.window').getBoundingClientRect(); return b.left >= 0 && b.right <= innerWidth; });
});

test('Als App installierbar', false, async (p) => {
  await p.evaluate(() => navigator.serviceWorker.ready);
  const cdp = await p.context().newCDPSession(p);
  const { errors } = await cdp.send('Page.getAppManifest');
  assert.deepEqual(errors, []);
  const { installabilityErrors } = await cdp.send('Page.getInstallabilityErrors');
  // Das Testfenster ist wie ein privates Fenster, nur das darf stören.
  assert.deepEqual(installabilityErrors.map((e) => e.errorId).filter((e) => e !== 'in-incognito'), []);
});

test('Ohne Anmeldung kein Zugriff', false, async (p) => {
  await p.evaluate(() => localStorage.clear());
  await p.reload();
  await p.locator('#gate', { hasText: 'Startknopf' }).waitFor();
  assert.equal(await p.locator('.desk-icon').count(), 0);
});

// Als Letztes, weil der Server dabei beendet wird.
test('Server aus: Hinweis statt Fehlerseite, danach geht es weiter', false, async (p, root, ctl) => {
  await p.evaluate(() => navigator.serviceWorker.ready);
  await p.reload();
  await p.locator('.start').waitFor();
  await p.locator('.desk-icon', { hasText: 'Einstellungen' }).click();
  await p.getByRole('button', { name: 'Beenden' }).click();
  await p.locator('.dialog').getByRole('button', { name: 'Beenden' }).click();
  await p.locator('#gate', { hasText: 'TabDesk schläft' }).waitFor();
  await p.reload(); // auch neu geöffnet, wie nach einem Tablet-Neustart
  await p.locator('#gate', { hasText: 'TabDesk schläft' }).waitFor();
  await shot(p, 'schlaeft');
  await ctl.start();
  await p.locator('#gate').waitFor({ state: 'visible' });
});

async function startServer() {
  const child = spawn(python, [path.join(__dirname, 'server.py'), String(PORT)], { stdio: ['ignore', 'pipe', 'inherit'] });
  let out = '';
  await new Promise((ok, bad) => { child.stdout.on('data', (d) => { out += d; if (out.split('\n').length > 2) ok(); }); child.on('exit', () => bad(new Error('Server startet nicht'))); });
  const [root, url] = out.trim().split('\n');
  const ping = `${new URL(url).origin}/api/ping`;
  for (let i = 0; i < 100 && !await fetch(ping).then(() => true, () => false); i++) await new Promise((r) => setTimeout(r, 50));
  return { child, root, url };
}

(async () => {
  let server = await startServer();
  const first = server;
  const browser = await chromium.launch();
  const ctl = {
    stop: () => new Promise((r) => { server.child.removeAllListeners('exit'); server.child.on('exit', r); server.child.kill(); }),
    start: async () => { server = await startServer(); },
  };
  let failed = 0;
  let state;
  const mine = tests.filter((_, i) => i % parts === part - 1).filter((t) => t.name.includes(process.env.NUR || ''));
  for (const { name, touch, run } of mine) {
    const context = await browser.newContext({ viewport: TABLET, hasTouch: touch, isMobile: touch, locale: 'de-DE', reducedMotion: 'reduce', storageState: state });
    const page = await context.newPage();
    page.setDefaultTimeout(7000);
    const errors = [];
    page.on('pageerror', (e) => errors.push(e.message));
    page.on('console', (m) => { if (m.type() === 'error' && !/Failed to load resource|ERR_/.test(m.text())) errors.push(m.text()); });
    try {
      await page.goto(state ? new URL(first.url).origin : first.url);
      await page.locator('.start').waitFor();
      if (!state) state = await context.storageState();
      await run(page, first.root, ctl);
      assert.deepEqual(errors, []);
      console.log(`ok    ${name}`);
    } catch (error) {
      failed++;
      console.log(`FEHLER ${name}\n${error.message.split('\n').slice(0, 12).join('\n')}\n${errors.join('\n')}`);
      await shot(page, `fehler-${failed}`);
    }
    await context.close();
  }
  await browser.close();
  await ctl.stop();
  for (const s of [first, server]) fs.rmSync(path.dirname(s.root), { recursive: true, force: true });
  console.log(failed ? `${failed} von ${mine.length} fehlgeschlagen` : `Alle ${mine.length} Bedienungstests bestanden`);
  process.exit(failed ? 1 : 0);
})();
