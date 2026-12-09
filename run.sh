#!/bin/bash
# Starts PHI Redactor (if it isn't already running) and opens its page.
# Any files passed in (e.g. dropped on the Desktop icon) are loaded into the page.
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PORT=8765
PY="$DIR/.venv/bin/python3"
URL="http://127.0.0.1:$PORT/"

ping() { /usr/bin/curl -s -m 1 -H 'X-PHI: 1' "${URL}api/ping"; }

if [ ! -x "$PY" ]; then
  /usr/bin/osascript -e 'display alert "PHI Redactor isn'"'"'t installed yet" message "Double-click install.command (in the phi-redactor folder) first."'
  exit 1
fi

STATUS="$(ping)"
if ! echo "$STATUS" | grep -q phi-redactor; then
  mkdir -p "$DIR/logs"
  nohup "$PY" "$DIR/app.py" --port "$PORT" >> "$DIR/logs/server.log" 2>&1 &
  for _ in $(seq 1 60); do
    STATUS="$(ping)"; echo "$STATUS" | grep -q phi-redactor && break; sleep 0.25
  done
  if ! echo "$STATUS" | grep -q phi-redactor; then
    /usr/bin/osascript -e 'display alert "PHI Redactor couldn'"'"'t start" message "Restart your Mac and try again. If it keeps happening, re-run install.command."'
    exit 1
  fi
fi

for f in "$@"; do
  "$PY" -c 'import json,sys; print(json.dumps({"path": sys.argv[1]}))' "$f" | \
    /usr/bin/curl -s -m 3 -H 'X-PHI: 1' -H 'Content-Type: application/json' --data-binary @- "${URL}api/queue" > /dev/null
done

if ! echo "$STATUS" | grep -q '"page_open": true'; then
  /usr/bin/open "$URL"
fi
