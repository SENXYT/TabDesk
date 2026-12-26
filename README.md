# TabDesk

Eine Desktop-Oberfläche für dein Android-Tablet: Dateien verwalten, Programme aus Debian und von GitHub installieren und bedienen, alles per Finger, S Pen, Maus oder Tastatur. Gebaut für das Samsung Galaxy Tab S10+ mit Termux und Debian, ohne Root.

Enthalten sind Desktop, Dateimanager, Texteditor, ein Programmkatalog, Programme von GitHub, Terminal, Downloads, Updates, eine Speicherübersicht, die Liste der laufenden Programme und ein Linux-Desktop mit Ton für Programme mit eigenem Fenster. Auch viele Windows-Programme (.exe) laufen.

## Wichtig zur Sicherheit

**proot ist keine Sandbox.** Programme laufen in Debian über proot. Das hält Ordnung, sperrt aber nichts ein: Ein bösartiges Programm könnte auf alles zugreifen, was Termux darf, auch auf deine Fotos und Dateien. Das gilt schon beim Installieren. Installiere nur Programme, denen du vertraust.

## Installation

### 1. Termux und Termux:Widget installieren

Beide Apps müssen **aus derselben Quelle** kommen. Android prüft die Unterschrift der Apps, gemischt arbeiten sie nicht zusammen. Nimm entweder F-Droid oder GitHub, nicht den Play Store.

| Quelle | Termux | Termux:Widget |
|---|---|---|
| F-Droid | [Termux](https://f-droid.org/packages/com.termux/) | [Termux:Widget](https://f-droid.org/packages/com.termux.widget/) |
| GitHub | [Termux](https://github.com/termux/termux-app/releases) | [Termux:Widget](https://github.com/termux/termux-widget/releases) |

- **Termux ist schon installiert?** Behalte es und nimm Termux:Widget aus derselben Quelle. Woher eine App kommt, steht unter Einstellungen → Apps → Termux ganz unten.
- **Du fängst neu an?** GitHub hat einen Vorteil für Programme mit eigenem Fenster: Nur damit gibt es eine Termux:X11-Variante, die Android im Hintergrund nicht ausbremst.
- Die Quelle später zu wechseln heißt, Termux zu löschen, und damit auch alles, was darin liegt.
- Fragt Android nach „Unbekannte Apps installieren“, erlaube es für deinen Browser.

### 2. Android einstellen

**Untergeordnete Prozesse erlauben.** Sonst beendet Android laufende Programme plötzlich, in Termux steht dann `signal 9`.
1. Einstellungen → Info zu Tablet → Softwareinformationen: siebenmal auf **Buildnummer** tippen.
2. Einstellungen → Entwickleroptionen: **Beschränkungen für untergeordnete Prozesse deaktivieren** einschalten.
3. Tablet neu starten.

**Akku-Optimierung ausschalten.** Einstellungen → Apps → Termux → Akku → **Nicht eingeschränkt**.

**Startknopf erlauben.** Einstellungen → Apps → Termux → **Über anderen Apps einblenden** erlauben. Ohne das darf Termux den Browser nicht öffnen.

Je nach Android-Version heißen die Punkte etwas anders. Die Suche in den Einstellungen hilft.

### 3. TabDesk installieren

Öffne Termux, füge diese Zeile ein (lange tippen → Paste) und drücke Enter:

```
pkg install -y git && git clone https://github.com/SENXYT/TabDesk ~/TabDesk && bash ~/TabDesk/install.sh
```

- Tippe auf **Erlauben**, wenn Android nach dem Speicherzugriff fragt.
- Das dauert beim ersten Mal einige Minuten und braucht WLAN. Lass Termux solange offen.
- Eine vorhandene Debian-Installation namens `debian` wird weiterbenutzt.
- Bricht etwas ab: `bash ~/TabDesk/install.sh` einfach noch einmal starten.

### 4. Startknopf auf den Startbildschirm

1. Lange auf eine freie Stelle des Startbildschirms tippen → **Widgets** → **Termux:Widget** → auf den Startbildschirm ziehen.
2. In der Liste stehen **TabDesk** (starten) und **TabDesk aktualisieren**.
3. Fehlen sie, tippe auf das Aktualisieren-Symbol des Widgets.

### 5. TabDesk als App

TabDesk im Browser öffnen → Browser-Menü → **App installieren** oder **Zum Startbildschirm hinzufügen**. Danach startet TabDesk im Vollbild ohne Browserleiste.

Das App-Symbol kann den Server nicht selbst starten, das erlaubt Android nicht. Nach einem Neustart des Tablets tippst du deshalb zuerst auf den Startknopf im Widget. Vergisst du es, sagt TabDesk Bescheid und macht von selbst weiter, sobald der Server läuft.

Benutze immer denselben Browser. Die Anmeldung gilt nur für den Browser, den der Startknopf öffnet. Das ist dein Standardbrowser.

## Bedienung

| | Finger / S Pen | Maus / Tastatur |
|---|---|---|
| Öffnen | antippen | Doppelklick, Enter |
| Menü | lange tippen | Rechtsklick |
| Verschieben | lange tippen, dann ziehen | ziehen (mit Strg: kopieren) |
| Mehrere auswählen | Häkchen-Symbol oben, dann antippen | Strg oder Umschalt + Klick, Rahmen ziehen |
| Löschen | lange tippen → In den Papierkorb | Entf |
| Umbenennen | lange tippen → Umbenennen | F2 |

Deine Dateien liegen im Ordner `TabDesk` im internen Speicher. Du siehst ihn auch in Samsungs „Eigene Dateien“. Gelöschtes kommt immer in den Papierkorb, endgültig gelöscht wird nur nach Nachfrage.

**Texte bearbeiten.** Lange auf eine Textdatei tippen → **Bearbeiten**. Eine neue Datei legst du über das Menü **Mehr** (drei Punkte) → **Neue Textdatei** an. Der Editor öffnet Dateien bis 1 MB und fragt nach, bevor Änderungen verloren gehen.

**Archive entpacken.** Lange tippen → **Entpacken**. Das geht mit ZIP, 7Z, RAR, TAR, GZ, BZ2 und XZ, auch mit Passwort. Bei mehrteiligen RAR-Archiven müssen alle Teile im selben Ordner liegen.

## Programme

**Aus dem Katalog.** Öffne **Programme** und tippe einmal auf **Katalog laden**. Danach siehst du ausgesuchte Programme und kannst in der ganzen Paketsammlung von Debian suchen. Tippe ein Programm an, sieh dir an, was geladen wird, und tippe auf **Installieren**. Die Suche findet auch englische Wörter, denn nicht jede Beschreibung ist übersetzt.

**Von GitHub.** Öffne das Projekt auf github.com, kopiere den Link aus der Adresszeile und füge ihn unter **Programme** in dasselbe Feld ein. TabDesk lädt das Projekt und zeigt dir, woher es kommt, wie es gestartet wird und was installiert würde. Erst wenn du auf **Installieren** tippst, geht es los. Für die Prüfung lädt TabDesk nur ein paar kleine Dateien, auch bei riesigen Projekten. Läuft etwas nicht auf ARM64-Linux, steht das dort mit Grund.

**Starten.** Jedes Programm bekommt ein Symbol auf dem Schreibtisch. TabDesk versucht zu erkennen, welche Angaben es braucht, und baut daraus ein Formular: Dateien tippst du an, einen Pfad musst du nie schreiben. Deine Angaben werden pro Programm gespeichert. Passt das Formular nicht, ändere es unter **Anpassen**.

**Fragt ein Programm im Terminal nach einer Datei,** tippe unter dem Terminal auf **Datei einfügen**, wähle die Datei und tippe auf **Senden**.

**Bricht ein Programm ab,** erklärt TabDesk bekannte Fehler über der Ausgabe. Fehlt nur ein Paket, kannst du es dort mit einem Tipp nachinstallieren.

**Updates.** Das Symbol **Updates** prüft alle Programme, Debian und TabDesk selbst, sobald du es öffnest. Aktualisiert wird nur, was du antippst. Macht ein Update Ärger, bringt **Vorige Version** den alten Stand zurück. Das geht für Programme von GitHub, nicht für Debian-Pakete.

**Speicher.** Das Symbol **Speicher** zeigt, was wie viel Platz braucht, und was du gefahrlos löschen kannst.

**Einstellungen und Zugangsschlüssel** erwarten viele Server als Umgebungsvariable, zum Beispiel `API_KEY`. Nennt das Projekt sie in einer Beispieldatei, stehen sie im Formular. Sonst legst du unter **Anpassen** ein Textfeld an und schreibst den Namen bei „Option“ groß hin. TabDesk speichert die Werte unverschlüsselt in seinem privaten Ordner.

**Webprogramme** (zum Beispiel mit Streamlit, Gradio oder Flask) bekommen den Knopf **Im Browser öffnen**. Andere Apps auf dem Tablet können so ein Programm auch erreichen, solange es läuft.

**Laufende Programme** zeigt Laufzeit, CPU und RAM. Was Android sperrt, steht dort als „nicht verfügbar“. **Stoppen** beendet auch alle Unterprozesse. Schließt du nur das Fenster, läuft das Programm weiter; ein Terminal endet mit seinem Fenster.

| Art | Klappt das? |
|---|---|
| Python-Programme | Ja, jedes in seiner eigenen Umgebung |
| Node.js-Programme, Shell-Skripte | Ja |
| Fertige Linux-Programme für ARM64 aus GitHub-Releases, auch AppImage | Ja |
| Programme mit eigenem Fenster | Ja, im Linux-Desktop. 3D läuft ohne Grafikchip und ist deshalb langsam |
| Windows-Programme (.exe, .msi) | Viele, siehe „Windows-Programme“. Du öffnest sie als Datei, nicht über den GitHub-Link |
| Programme nur für macOS, Linux auf Intel/AMD oder Docker | Nein |
| .deb-Pakete für ARM64 und Java-Programme (.jar) aus GitHub-Releases | Ja |
| Quelltext in Go oder Rust | Ja, TabDesk baut ihn. Rust dauert oft 5 bis 30 Minuten |
| Quelltext in C, C++, Java und anderen Sprachen ohne fertige Datei | Nur wenn Debian das Programm hat |
| Server, die zwingend eine Datenbank wie PostgreSQL brauchen | Nur wenn du sie selbst einrichtest |
| Programme, die sich selbst abschotten (Sandbox, eigene Benutzer) | Meist nein, das geht ohne Root nicht |

## Programme mit eigenem Fenster

Sie laufen im Linux-Desktop XFCE. Angezeigt wird er von der App **Termux:X11**. TabDesk startet beides bei Bedarf und wechselt dorthin.

**Einmal einrichten:** Symbol **Linux-Desktop** auf dem Schreibtisch antippen.
1. **App laden** antippen, die geladene Datei öffnen und **Installieren** wählen. TabDesk nimmt von selbst die Variante, die zu deinem Termux passt.
2. **Installieren** antippen. Das lädt etwa 150 MB und braucht rund 600 MB Platz.

**Benutzen:** Starte das Programm wie jedes andere über sein Symbol.

| Im Linux-Desktop | So geht es |
|---|---|
| Klicken | antippen |
| Rechtsklick | mit zwei Fingern tippen |
| Scrollen | mit zwei Fingern wischen |
| Tastatur zeigen | Zurück-Geste |
| Fenster ragt heraus | doppelt auf die Titelleiste tippen |
| Zurück zu TabDesk | unten links, das Programm läuft weiter |

Schließt du das Programm, landest du wieder in TabDesk. In den Fenstern zum Öffnen und Speichern stehen deine TabDesk-Ordner links in der Leiste. Ist alles zu klein oder zu groß, ändere es im Fenster **Linux-Desktop**.

**Ton.** Im Fenster **Linux-Desktop** spielt **Testton abspielen** drei Töne. Steht dort **Ton einrichten**, tippe das zuerst an. Das geht auch, wenn der Linux-Desktop nicht läuft. TabDesk fragt danach, ob du etwas gehört hast. Tippst du auf **Nein**, probiert es den nächsten von mehreren Ausgabewegen und merkt sich den, der klappt. Solange der Linux-Desktop läuft, bleibt der Ton bereit und braucht etwas Akku.

**Der Linux-Desktop startet nicht oder bleibt schwarz?** Hängt XFCE beim Start, merkt TabDesk das und probiert von selbst bis zu drei Startarten. Die erste, die klappt, merkt es sich. Klappt keine, sucht TabDesk die Ursache. Tippe im Fenster **Linux-Desktop** auf **Bericht ansehen**: Dort steht, was passiert ist, und oft der nächste Schritt. Der Bericht enthält technische Angaben zum Tablet, aber keine deiner Dateien.

Der Linux-Desktop läuft weiter, bis du ihn unter **Laufende Programme** stoppst oder TabDesk beendest.

## Windows-Programme

TabDesk startet .exe- und .msi-Dateien mit **Hangover**. Das ist Wine, ein freier Nachbau von Windows, zusammen mit den Übersetzern FEX und Box64 für Intel-Programme. Es läuft direkt in Termux und braucht weder Debian noch den Linux-Desktop, nur die App **Termux:X11**.

**Einmal einrichten:** Symbol **Windows-Programme** antippen, dann **Installieren**. TabDesk lädt bis zu 500 MB und braucht rund 6 GB Platz. Am Ende prüft ein Selbsttest, welcher Übersetzer auf deinem Tablet geht.

**Benutzen:** Tippe im Dateimanager eine .exe-Datei an. Ist es ein Installationsprogramm, steht das installierte Programm danach im Fenster **Windows-Programme**. Unten rechts bringt dich **Zurück zu TabDesk** hierher, das Programm läuft weiter. In Dateifenstern ist **T:** dein TabDesk-Ordner.

**Läuft ein Programm nicht,** tippe im Fenster **Windows-Programme** auf das Regler-Symbol daneben und probiere eine andere Startart. TabDesk merkt sich deine Wahl.

| Art | Klappt das? |
|---|---|
| Kleine und mittlere Programme, 32 und 64 Bit | Oft ja |
| Installationsprogramme (.exe, .msi) | Oft ja |
| .NET Framework | Oft ja, TabDesk startet sie wenn möglich als 32-Bit-Programm |
| Neues .NET (ab Version 5) | Nur Versionen, die .NET schon mitbringen („self-contained“) |
| 3D-Spiele, große Programme wie Photoshop oder Office | Langsam oder gar nicht |
| Treiber, Kopierschutz, Anti-Cheat, Microsoft Store, Erweiterungen für Windows wie PowerToys | Nein |

**Wine ist keine Sandbox.** Ein Windows-Programm kommt an alle Dateien, die Termux sieht. Starte nur Programme, denen du vertraust.

## Wenn etwas nicht klappt

| Problem | Lösung |
|---|---|
| Startknopf macht nichts | „Über anderen Apps einblenden“ für Termux erlauben. Danach Termux öffnen und `tabdesk` eingeben, dort steht der Grund. |
| `signal 9` in Termux | Schritt 2, „Untergeordnete Prozesse“. |
| „Android erlaubt den Zugriff nicht“ | Einstellungen → Apps → Termux → Berechtigungen → Dateien erlauben, sonst `termux-setup-storage` in Termux. |
| Pakete laden nicht | In Termux `termux-change-repo` eingeben, anderen Server wählen, `install.sh` neu starten. |
| „Bitte über den Startknopf öffnen“ | Genau das tun. Der Browser wurde gewechselt oder seine Daten wurden gelöscht. |
| Installation bricht ab | Im Fenster steht der Grund. Es bleibt nichts Halbes zurück. |
| Programm wird „von Android beendet“ | Schritt 2, „Untergeordnete Prozesse“, oder das Programm braucht zu viel RAM. |
| Linux-Desktop startet nicht oder bleibt schwarz | Fenster „Linux-Desktop“ → „Bericht ansehen“. |
| Linux-Programm hat keinen Ton | Fenster „Linux-Desktop“ → „Testton abspielen“ und die Frage beantworten. |
| Der Wechsel zu Termux:X11 klappt nicht | „Über anderen Apps einblenden“ für Termux erlauben. |
| Windows-Programm startet nicht | Fenster „Windows-Programme“ → Regler-Symbol → andere Startart. Hilft das nicht: „Bericht ansehen“. |
| Unklar, was fehlt | TabDesk → Einstellungen → Systemcheck, oder `tabdesk check` in Termux. |

Befehle in Termux: `tabdesk` (starten), `tabdesk stop`, `restart`, `status`, `check`, `log`, `update`.

## Bekannte Grenzen

- Ob ein Programm wirklich läuft, zeigt erst der Versuch. Die Prüfung vorher erkennt nur bekannte Hindernisse.
- Programme im Linux-Desktop haben keine Grafikbeschleunigung und kein Mikrofon.
- Nicht jedes Programm aus dem Katalog ist auf dem Tablet getestet. Manche brauchen Rechte, die es ohne Root nicht gibt.
- Browser und Electron-Programme laufen ohne ihre eigene Abschottung, die geht ohne Root nicht. Besuche damit keine fremden Webseiten, nimm dafür den Browser von Android.
- Private GitHub-Projekte gehen nicht.
- Protokolle: die letzten 20 pro Programm, höchstens 10 MB je Start.
- HEIC-Fotos und Videos haben kein Vorschaubild. Welche Videoformate laufen, entscheidet der Browser.
- Läuft TabDesk nicht, könnte theoretisch eine bösartige App auf dem Tablet dessen lokale Adresse übernehmen. TabDesk prüft das beim Start und warnt dann.

## Für Entwickler

```
web/                  Oberfläche, nur statische Dateien, spricht ausschließlich über /api und /media
tabdesk/api.py        HTTP-Schnittstelle          tabdesk/files.py     Dateien und Pfadprüfung
tabdesk/security.py   Token und signierte Links   tabdesk/platforms/   alles Termux-Spezifische
tabdesk/analyze.py    Projekte untersuchen        tabdesk/forms.py     Formulare aus argparse, click, typer
tabdesk/programs.py   Installieren, Starten       tabdesk/runner.py    Terminal, Ausgabe, Protokolle
tabdesk/toolchains.py Node.js, Go, Rust laden     tabdesk/diagnose.py  Fehlermeldungen erklären
tabdesk/desktop.py    XFCE und Termux:X11         tabdesk/x11session.py  X-Server und XFCE zusammen
tabdesk/catalog.py    Programmkatalog             tabdesk/upkeep.py    Updates und Speicherübersicht
tabdesk/x11probe.py   Prüft das Bild              tabdesk/archives.py  Entpacken
tabdesk/procs.py      Prozesse, CPU und RAM       tabdesk/web.py       Downloads
tabdesk/sound.py      Ton über PulseAudio         tabdesk/guestcheck.py  Sucht, was beim Start hängt
tabdesk/windows.py    Windows-Programme mit Wine  tabdesk/winsession.py  X-Server und Windows-Schreibtisch
tabdesk/pefile.py     Liest .exe und .lnk         windows/             kleine Hilfsprogramme samt Quelltext
tabdesk/winpatch.py   Rüstet Funktionen in Wine nach
install.sh, scripts/  Einrichtung und Befehl      tests/               pytest und Bedienungstests
```

Auf normalem Linux: `pip install -r requirements-dev.txt`, dann `python -m tabdesk`. Alle Tests: `tests/all.sh` (braucht Node.js mit Playwright). Für eine spätere APK steht die Serveradresse in `web/js/config.js`.

Enthält [pdf.js](https://mozilla.github.io/pdf.js/) (Apache-2.0) und [xterm.js](https://xtermjs.org/) (MIT).
