#!/bin/bash
# PHI Redactor installer for macOS. Double-click (or run: bash install.command).
# Needs internet ONCE to download the free Python add-ons. After that the tool runs fully offline.
set -u
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
DEST="$HOME/PHI-Redactor"
APPNAME="PHI Redactor"
say() { printf "\n\033[1;36m==> %s\033[0m\n" "$1"; }
pause() {
  if [ -t 0 ]; then read -r -p "Press Return to close this window." _; fi
  return 0
}

BACKUP=""
WORK=""
CHANGED=0
COMPLETED=0
APPS=()

restore_previous() {
  status=$?
  trap - EXIT HUP INT TERM
  set +e
  if [ "$COMPLETED" -ne 1 ] && [ "$CHANGED" -eq 1 ]; then
    echo
    echo "Installation didn't finish. Restoring the previous installation..."
    restored=1
    rm -rf "$DEST"
    if [ -n "$BACKUP" ]; then
      cp -pR "$BACKUP" "$DEST" || restored=0
    fi
    if [ -f "$WORK/apps-started" ]; then
      if [ "$APP_CREATED" = 1 ]; then
        rm -rf "$HOME/Desktop/$APPNAME.app"
      fi
      i=0
      while [ "$i" -lt "${#APPS[@]}" ]; do
        app="${APPS[$i]}"
        if [ -d "$WORK/app-$i" ]; then
          rm -rf "$app"
          cp -pR "$WORK/app-$i" "$app" || restored=0
        fi
        i=$((i + 1))
      done
    fi
    if [ -f "$WORK/selftest.txt" ]; then
      echo "Self-test details:"
      cat "$WORK/selftest.txt"
    fi
    if [ "$restored" -eq 1 ]; then
      if [ -n "$BACKUP" ]; then
        echo "Previous installation restored from $BACKUP."
      else
        echo "The incomplete new installation was removed."
      fi
    else
      echo "Automatic restore was incomplete. Your backup is at: $BACKUP"
      status=1
    fi
    [ "$status" -ne 0 ] || status=1
  fi
  [ -n "$WORK" ] && rm -rf "$WORK"
  if [ "$status" -ne 0 ]; then pause; fi
  exit "$status"
}
fail() {
  printf "\nProblem: %s\n" "$1"
  exit 1
}

echo "PHI Redactor installer"
echo "This sets up the tool in $DEST."

# 1) Find Python 3.9 or newer (python.org, Homebrew, or Apple's developer tools)
say "Checking for Python 3"
PY=""
for p in "$DEST/.venv/bin/python3" /Library/Frameworks/Python.framework/Versions/Current/bin/python3 /opt/homebrew/bin/python3 /usr/local/bin/python3; do
  if [ -x "$p" ] && "$p" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null; then PY="$p"; break; fi
done
if [ -z "$PY" ]; then
  if xcode-select -p >/dev/null 2>&1 && /usr/bin/python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null; then
    PY=/usr/bin/python3
  fi
fi
if [ -z "$PY" ]; then
  echo "Python 3 isn't installed yet. A window from Apple should pop up asking to install"
  echo "the free \"Command Line Developer Tools\". Click Install, wait for it to finish (5-15 min),"
  echo "then double-click install.command again."
  xcode-select --install >/dev/null 2>&1 || true
  echo
  echo "(If no window appears, install Python from https://www.python.org/downloads/macos/ instead,"
  echo " then run this installer again.)"
  read -r -p "Press Return to close this window." _
  exit 0
fi
echo "Using $("$PY" --version 2>&1) at $PY"


WORK="$(mktemp -d "${TMPDIR:-/tmp}/phi-redactor-install.XXXXXX")" || exit 1
APP_CREATED=0
trap restore_previous EXIT
trap 'exit 1' HUP INT TERM

# Stop only an existing PHI Redactor server, so the new version starts afterward.
STATUS="$(/usr/bin/curl -s -m 1 -H 'X-PHI: 1' http://127.0.0.1:8765/api/ping 2>/dev/null || true)"
case "$STATUS" in
  *phi-redactor*)
    /usr/bin/curl -s -m 2 -X POST -H 'X-PHI: 1' -H 'Content-Type: application/json' -d '{}' \
      http://127.0.0.1:8765/api/quit >/dev/null 2>&1 || true
    for _ in 1 2 3 4 5 6 7 8 9 10; do
      /usr/bin/curl -s -m 1 -H 'X-PHI: 1' http://127.0.0.1:8765/api/ping >/dev/null 2>&1 || break
      sleep 0.3
    done
    ;;
esac

# If this installer is running from the installed folder, keep a copy of its source.
if [ "$SRC" = "$(cd "$DEST" 2>/dev/null && pwd -P)" ]; then
  cp -pR "$DEST" "$WORK/source" || fail "Couldn't prepare the installer files."
  SRC="$WORK/source"
fi

# Find existing launchers before changing anything.
touch "$WORK/found"
for base in "$HOME/Desktop" "$HOME/Applications"; do
  if [ -d "$base" ]; then
    find "$base" \( -name "$APPNAME.app" \) -prune -print0 >> "$WORK/found" 2>/dev/null
  fi
done
while IFS= read -r -d '' app; do
  APPS[${#APPS[@]}]="${app}"
done < "$WORK/found"

i=0
while [ "$i" -lt "${#APPS[@]}" ]; do
  cp -pR "${APPS[$i]}" "$WORK/app-$i" || fail "Couldn't back up an existing launcher."
  i=$((i + 1))
done

# 2) Full timestamped backup, then copy the new version (keeping existing config.json).
if [ -e "$DEST" ]; then
  if [ -L "$DEST" ] || [ ! -d "$DEST" ]; then
    fail "$DEST isn't a regular installation folder. Nothing was changed."
  fi
  stamp="$(date +%Y%m%d-%H%M%S)"
  BACKUP="$HOME/PHI-Redactor-backup-$stamp"
  n=1
  while [ -e "$BACKUP" ]; do
    BACKUP="$HOME/PHI-Redactor-backup-$stamp-$n"
    n=$((n + 1))
  done
  say "Backing up the existing installation to $BACKUP"
  if ! cp -pR "$DEST" "$BACKUP"; then
    rm -rf "$BACKUP"
    BACKUP=""
    fail "Couldn't make a full backup. Nothing was changed."
  fi
fi

CHANGED=1
say "Copying files to $DEST"
mkdir -p "$DEST" || fail "Couldn't create the installation folder."
EXTRA=""
[ -f "$DEST/config.json" ] && EXTRA="--exclude=config.json"
/usr/bin/rsync -a --exclude=.venv --exclude=logs --exclude=previews --exclude=.git --exclude='tests/fake_data' --exclude='tests/fake_tax' --exclude='*.app' $EXTRA "$SRC/" "$DEST/" \
  || fail "Couldn't copy the files."

# Start with the example settings if there is no config.json yet
if [ ! -f "$DEST/config.json" ] && [ -f "$DEST/config.example.json" ]; then
  cp "$DEST/config.example.json" "$DEST/config.json" || fail "Couldn't create the settings file."
fi
chmod +x "$DEST/run.sh" "$DEST/install.command" "$DEST/uninstall.command" 2>/dev/null
/usr/bin/xattr -dr com.apple.quarantine "$DEST" 2>/dev/null || true

# 3) Private Python environment with the add-ons (includes Apple Vision on macOS)
say "Installing the Python add-ons (needs internet, about 1 minute)"
if [ ! -x "$DEST/.venv/bin/python3" ]; then
  "$PY" -m venv "$DEST/.venv" || fail "Couldn't create the Python environment."
fi
"$DEST/.venv/bin/python3" -m pip install --quiet --upgrade pip || fail "Couldn't update pip. Check your internet connection."
"$DEST/.venv/bin/python3" -m pip install --quiet -r "$DEST/requirements.txt" || fail "Couldn't download the add-ons. Check your internet connection and run the installer again."

# 3b) Local OCR for scanned PDFs and pictures
if [ "$(uname -s)" = "Darwin" ]; then
  say "Checking Apple's built-in text recognition"
  (cd "$DEST" && "$DEST/.venv/bin/python3" -c 'from phi_redactor import vision_ocr; vision_ocr.load()') \
    || fail "Apple Vision text recognition couldn't be loaded."
  OCR=1
  echo "OCR ready: Apple Vision (on this Mac)."
else
  OCR=0
  if (cd "$DEST" && "$DEST/.venv/bin/python3" -c 'from phi_redactor import financial; financial._require_ocr()'); then
    OCR=1
  else
    echo "Local OCR isn't installed. Text documents still work; pictures and scans need Tesseract on this system."
  fi
fi

# 4) Self-test on built-in FAKE data (no real files involved)
say "Running a quick self-test on fake data"
: > "$WORK/selftest.txt"
cd "$DEST" || fail "Couldn't open the installation folder."
tests="test_redaction.py"
if [ "$OCR" -eq 1 ]; then
  tests="test_redaction.py test_financial.py test_expanded.py"
fi
for t in $tests; do
  if ! "$DEST/.venv/bin/python3" "$DEST/tests/$t" >> "$WORK/selftest.txt" 2>&1; then
    echo "Self-test failed: $t"
    exit 1
  fi
done
rm -rf "$DEST/tests/fake_data" "$DEST/tests/fake_tax"
cp "$WORK/selftest.txt" "$DEST/selftest.txt" || fail "Couldn't save the self-test results."
echo "Self-test passed."

# 5) Update existing launcher apps in place; create one only for a fresh installation.
say "Updating the PHI Redactor app"
RUN="$DEST/run.sh"
SCRIPT="$WORK/phiapp.applescript"
cat > "$SCRIPT" <<OSA
on run
	do shell script "/bin/bash " & quoted form of "$RUN" & " > /dev/null 2>&1 &"
end run
on open theItems
	set args to ""
	repeat with f in theItems
		set args to args & " " & quoted form of (POSIX path of f)
	end repeat
	do shell script "/bin/bash " & quoted form of "$RUN" & args & " > /dev/null 2>&1 &"
end open
OSA
APP="$DEST/$APPNAME.app"
touch "$WORK/apps-started"
rm -rf "$APP"
/usr/bin/osacompile -o "$APP" "$SCRIPT" || fail "Couldn't build the app."

if [ "${#APPS[@]}" -eq 0 ]; then
  mkdir -p "$HOME/Desktop" || fail "Couldn't open the Desktop folder."
  APP_CREATED=1
  cp -R "$APP" "$HOME/Desktop/$APPNAME.app" || fail "Couldn't create the Desktop app."
  OPEN_APP="$HOME/Desktop/$APPNAME.app"
else
  OPEN_APP="${APPS[0]}"
  i=0
  while [ "$i" -lt "${#APPS[@]}" ]; do
    target="${APPS[$i]}"
    rm -rf "$target" || fail "Couldn't update $target"
    cp -R "$APP" "$target" || fail "Couldn't update $target"
    i=$((i + 1))
  done
fi

COMPLETED=1
echo
echo "All set!"
echo "PHI Redactor app: $OPEN_APP"
if [ -n "$BACKUP" ]; then
  echo "Previous installation backup: $BACKUP"
fi
echo " - Double-click it to choose a file, or"
echo " - drag a spreadsheet, CSV, Word file, PDF or picture onto it."
echo " - For personal bills, statements or insurance policies, pick Personal / Financial at the top of the page."
echo "The redacted copy (name ending in _REDACTED) is saved next to the original."
echo
open "$OPEN_APP"
pause
