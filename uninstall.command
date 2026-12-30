#!/bin/bash
# Removes PHI Redactor. Your files and any _REDACTED copies are NOT touched.
/usr/bin/curl -s -m 1 -X POST -H 'X-PHI: 1' -H 'Content-Type: application/json' -d '{}' http://127.0.0.1:8765/api/quit >/dev/null 2>&1
rm -rf "$HOME/Desktop/PHI Redactor.app" "$HOME/Applications/PHI Redactor.app" "$HOME/PHI-Redactor"
echo "PHI Redactor was removed. Your own files were not touched."
read -r -p "Press Return to close this window." _
