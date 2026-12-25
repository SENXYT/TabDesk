#!/usr/bin/env bash
# Richtet TabDesk in Termux ein. Darf beliebig oft laufen, deine Dateien bleiben erhalten.
#   bash install.sh               alles einrichten und TabDesk öffnen
#   bash install.sh --ohne-start  nur einrichten
#   bash install.sh --nur-python  nur die Python-Umgebung reparieren
set -uo pipefail

DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
STATE="${TABDESK_STATE:-$HOME/.tabdesk}"
SHARED="${TABDESK_SHARED:-/storage/emulated/0}"
VENV="$STATE/venv"
STEP=0

step() { STEP=$((STEP + 1)); printf '\n[%s/6] %s\n' "$STEP" "$1"; }
ok() { printf '      OK: %s\n' "$1"; }
fail() {
  printf '\nFehler: %s\nLösung: %s\n' "$1" "$2" >&2
  exit 1
}

check_termux() {
  if [ -z "${TERMUX_VERSION:-}" ] || [ -z "${PREFIX:-}" ]; then
    fail "Dieses Skript läuft nur in Termux auf dem Tablet." \
      "Öffne die App Termux und starte es dort. Tippe vorher „exit“, falls du in Debian bist."
  fi
  if [ "$(id -u)" = 0 ] && [ -z "${TABDESK_TEST:-}" ]; then
    fail "Bitte nicht als root ausführen." "Öffne Termux neu und starte das Skript normal."
  fi
  case "$(uname -m)" in
    aarch64) ;;
    *) echo "Hinweis: TabDesk ist für ARM64-Tablets gedacht, hier läuft $(uname -m)." ;;
  esac
}

storage_ok() {
  local probe="$SHARED/.tabdesk-test-$$"
  (: >"$probe") 2>/dev/null && rm -f "$probe"
}

setup_storage() {
  step "Speicherzugriff"
  if ! storage_ok; then
    echo "      Android fragt gleich nach dem Zugriff. Tippe auf „Erlauben“."
    yes 2>/dev/null | termux-setup-storage >/dev/null 2>&1
    local _
    for _ in $(seq "${TABDESK_WAIT:-90}"); do
      storage_ok && break
      sleep 1
    done
    storage_ok || fail "Termux darf nicht auf den Tablet-Speicher zugreifen." \
      "Android-Einstellungen → Apps → Termux → Berechtigungen → Dateien erlauben. Danach install.sh noch einmal starten."
  fi
  ok "Termux darf auf den Speicher zugreifen."
}

setup_packages() {
  step "Termux-Pakete (dauert beim ersten Mal einige Minuten)"
  export DEBIAN_FRONTEND=noninteractive
  # Erst alles aktualisieren: Halb veraltete Termux-Pakete passen oft nicht zusammen.
  if ! pkg upgrade -y -o Dpkg::Options::=--force-confold; then
    echo "      Aktualisieren hat nicht geklappt, ich versuche es mit den vorhandenen Paketen."
  fi
  if ! pkg install -y -o Dpkg::Options::=--force-confold \
    python python-pip python-psutil python-pillow git proot-distro termux-tools 7zip; then
    fail "Die Termux-Pakete konnten nicht geladen werden." \
      "Prüfe das Internet. Hilft das nicht, tippe „termux-change-repo“, wähle einen anderen Server und starte install.sh noch einmal."
  fi
  ok "Alle Pakete sind da."
}

python_works() { "$VENV/bin/python" -c 'import flask, packaging, psutil' 2>/dev/null; }

setup_python() {
  step "Python-Umgebung für TabDesk"
  mkdir -p "$STATE" && chmod 700 "$STATE"
  if ! python_works; then
    # --clear baut nur diese Umgebung neu, Einstellungen und Dateien liegen woanders.
    python -m venv --clear --system-site-packages --without-pip "$VENV" ||
      fail "Die Python-Umgebung konnte nicht angelegt werden." "Prüfe den freien Speicher und starte install.sh noch einmal."
  fi
  if ! "$VENV/bin/python" -m pip install --quiet --disable-pip-version-check -r "$DIR/requirements.txt"; then
    # Ohne Internet reicht es, wenn schon alles vorhanden ist.
    python_works || fail "Flask konnte nicht installiert werden." "Prüfe die Internetverbindung und starte install.sh noch einmal."
  fi
  python_works || fail "Die Python-Pakete lassen sich nicht laden." "Tippe „pkg reinstall python-psutil“ und starte install.sh noch einmal."
  ok "Python ist bereit."
}

tabdesk() { (cd "$DIR" && "$VENV/bin/python" -m tabdesk "$@"); }

setup_folders() {
  step "Deine Ordner"
  tabdesk setup-folders || exit 1
}

setup_debian() {
  step "Debian für deine Programme"
  tabdesk setup-debian || exit 1
}

setup_launcher() {
  step "Befehl „tabdesk“ und Startknopf"
  local command="$PREFIX/bin/tabdesk" tasks="$HOME/.shortcuts/tasks" icons="$HOME/.shortcuts/icons" name
  printf '#!%s/bin/bash\nexec "%s/bin/bash" "%s/scripts/tabdesk.sh" "$@"\n' "$PREFIX" "$PREFIX" "$DIR" >"$command.neu" &&
    chmod 700 "$command.neu" && mv "$command.neu" "$command" ||
    fail "Der Befehl „tabdesk“ konnte nicht angelegt werden." "Prüfe den freien Speicher und starte install.sh noch einmal."
  mkdir -p "$tasks" "$icons" && chmod 700 "$HOME/.shortcuts" "$tasks" "$icons"
  cat >"$tasks/TabDesk" <<EOF
#!$PREFIX/bin/bash
# Von TabDesk angelegt. Startet den Server und öffnet TabDesk.
export PATH="$PREFIX/bin:\$PATH"
log="$STATE/startknopf.txt"
if ! "$command" start >"\$log" 2>&1; then
  # Hier gibt es kein Terminal, deshalb die Fehlermeldung als Text anzeigen.
  termux-open --content-type text/plain "\$log"
fi
EOF
  chmod 700 "$tasks/TabDesk"
  # Direkt in .shortcuts: läuft sichtbar im Terminal, damit man den Fortschritt sieht.
  cat >"$HOME/.shortcuts/TabDesk aktualisieren" <<EOF
#!$PREFIX/bin/bash
# Von TabDesk angelegt. Lädt die neueste Version und startet TabDesk neu.
export PATH="$PREFIX/bin:\$PATH"
"$command" update || read -r -p "Zum Schließen Enter drücken. "
EOF
  chmod 700 "$HOME/.shortcuts/TabDesk aktualisieren"
  for name in "TabDesk" "TabDesk aktualisieren"; do
    cp "$DIR/web/icons/icon-192.png" "$icons/$name.png" && chmod 600 "$icons/$name.png"
  done
  ok "Der Startknopf erscheint in Termux:Widget."
}

main() {
  check_termux
  if [ "${1:-}" = "--nur-python" ]; then
    setup_python
    exit 0
  fi
  echo "TabDesk wird eingerichtet. Bitte Termux geöffnet lassen."
  if python_works; then tabdesk stop >/dev/null 2>&1; fi
  setup_storage
  setup_packages
  setup_python
  setup_folders
  setup_debian
  setup_launcher
  cat <<'EOF'

Fertig! TabDesk ist eingerichtet.

Bitte noch einmalig in den Android-Einstellungen prüfen (Erklärung im README):
  1. Entwickleroptionen: „Beschränkungen für untergeordnete Prozesse deaktivieren“ einschalten
  2. Apps → Termux → Akku: „Nicht eingeschränkt“
  3. Apps → Termux: „Über anderen Apps einblenden“ erlauben (für den Startknopf)

Sicherheit: Programme laufen in Debian über proot. Das ist KEINE Sandbox.
Installiere nur Programme, denen du vertraust.

Künftig startest du TabDesk mit dem Startknopf oder mit: tabdesk
EOF
  if [ "${1:-}" != "--ohne-start" ]; then
    echo
    tabdesk start
  fi
}
main "$@"
exit $?
