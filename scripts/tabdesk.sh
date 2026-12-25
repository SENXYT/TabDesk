#!/usr/bin/env bash
# Startet TabDesk. install.sh legt einen kleinen Befehl „tabdesk“ an, der hierher zeigt.
main() {
  local dir venv
  dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd) || exit 1
  venv="${TABDESK_STATE:-$HOME/.tabdesk}/venv"
  cd "$dir" || exit 1

  if [ "${1:-}" = update ]; then
    echo "TabDesk wird aktualisiert …"
    if ! git pull --ff-only; then
      echo "Fehler: Die neue Version konnte nicht geladen werden." >&2
      echo "Lösung: Prüfe die Internetverbindung und versuche es noch einmal." >&2
      exit 1
    fi
    exec bash "$dir/install.sh"
  fi

  # Nach großen Termux-Updates passt die Python-Umgebung manchmal nicht mehr.
  if ! "$venv/bin/python" -c 'import flask, packaging, psutil' 2>/dev/null; then
    echo "TabDesk repariert seine Python-Umgebung …"
    bash "$dir/install.sh" --nur-python || exit 1
  fi
  exec "$venv/bin/python" -m tabdesk "$@"
}
main "$@"
