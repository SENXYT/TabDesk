#!/usr/bin/env bash
# Alle Tests. Aufruf: tests/all.sh [Python] [Ordner für Bildschirmfotos]
cd "$(dirname "$0")/.." || exit 1
python=${1:-python3}
pids=()
"$python" -m pytest -q -n 3 & pids+=($!)
for i in 1 2 3; do node tests/e2e/run.cjs "$python" "${2:-}" "$i/3" & pids+=($!); done
status=0
for pid in "${pids[@]}"; do wait "$pid" || status=1; done
exit $status
