# TabDesk

Desktop-Oberfläche für ein Samsung Galaxy Tab S10+ (SM-X820, ARM64, ohne Root) mit Termux und Debian in proot. Aufbau und Dateien stehen in `README.md` unter „Für Entwickler“.

## Zusammenarbeit

- Auf Deutsch antworten, einfach und ohne Fachjargon. Der Nutzer ist kein Profi-Entwickler, kennt sich aber mit Programmen und Dateipfaden aus und liest sehr gut Englisch.
- Pfade und Befehle darf man ihm direkt geben. In TabDesk selbst soll trotzdem alles per Antippen gehen, weil es angenehmer ist.
- Die Oberfläche ist Deutsch. Wo Deutsch nur mit Umwegen ginge, ist Englisch in Ordnung.
- Nach jeder Änderung genaue Testschritte nennen und ehrlich sagen, was nur das Tablet zeigen kann.

## Feste Regeln

- Immer nur in `main` arbeiten und dorthin hochladen. Keinen Pull Request, außer er bittet darum.
- Der Server läuft nur auf 127.0.0.1 und mit Zugangstoken.
- Dateizugriff nur in erlaubten Ordnern. Schutz gegen Path Traversal und Shell-Injection.
- Löschen heißt immer Papierkorb. Endgültig löschen nur nach Nachfrage.
- Programme erst nach seinem OK installieren und vorher zeigen, was installiert wird.
- Klar sagen, wenn etwas nicht auf ARM64-Linux läuft.
- Sperrt Android Werte, „nicht verfügbar“ anzeigen. Nichts erfinden.
- Darauf hinweisen, dass proot und Wine keine Sandbox sind.
- Termux-Spezifisches bleibt in `tabdesk/platforms/`. Oberfläche und Server bleiben getrennt, für eine spätere APK.

## Tests

`tests/all.sh` startet pytest und die Bedienungstests (Node.js mit Playwright). Zu jeder Änderung gehören Tests.
