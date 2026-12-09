#!/bin/bash
# PHI Redactor installer for macOS. Double-click (or run: bash install.command).
# Needs internet ONCE to download the free Python add-ons. After that the tool runs fully offline.
set -u
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEST="$HOME/PHI-Redactor"
APPNAME="PHI Redactor"
say() { printf "\n\033[1;36m==> %s\033[0m\n" "$1"; }
fail() { printf "\n\033[1;31mProblem: %s\033[0m\n" "$1"; echo; read -r -p "Press Return to close this window." _; exit 1; }

echo "PHI Redactor installer"
echo "This sets up the tool in your home folder ($DEST) and puts a PHI Redactor icon on your Desktop."

# 1) Find Python 3.9 or newer (python.org, Homebrew, or Apple's developer tools)
say "Checking for Python 3"
PY=""
for p in /Library/Frameworks/Python.framework/Versions/Current/bin/python3 /opt/homebrew/bin/python3 /usr/local/bin/python3; do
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

# 2) Copy the tool to ~/PHI-Redactor (keeps an existing config.json)
say "Copying files to $DEST"
mkdir -p "$DEST"
if [ "$SRC" != "$DEST" ]; then
  EXTRA=""
  [ -f "$DEST/config.json" ] && EXTRA="--exclude=config.json"
  /usr/bin/rsync -a --exclude=.venv --exclude=logs --exclude='tests/fake_data' --exclude='tests/fake_tax' --exclude='*.app' $EXTRA "$SRC/" "$DEST/" \
    || fail "Couldn't copy the files."
fi
# Start with the example settings if there is no config.json yet
if [ ! -f "$DEST/config.json" ] && [ -f "$DEST/config.example.json" ]; then
  cp "$DEST/config.example.json" "$DEST/config.json"
fi
chmod +x "$DEST/run.sh" "$DEST/install.command" "$DEST/uninstall.command" 2>/dev/null
/usr/bin/xattr -dr com.apple.quarantine "$DEST" 2>/dev/null || true

# 3) Private Python environment with the add-ons (openpyxl, xlrd, python-docx, pymupdf)
say "Installing the Python add-ons (needs internet, about 1 minute)"
"$PY" -m venv "$DEST/.venv" || fail "Couldn't create the Python environment."
"$DEST/.venv/bin/python3" -m pip install --quiet --upgrade pip || fail "Couldn't update pip. Check your internet connection."
"$DEST/.venv/bin/python3" -m pip install --quiet -r "$DEST/requirements.txt" || fail "Couldn't download the add-ons. Check your internet connection and run the installer again."

# 4) Self-test on built-in FAKE data (no real files involved)
say "Running a quick self-test on fake data"
if "$DEST/.venv/bin/python3" "$DEST/tests/test_redaction.py" > "$DEST/selftest.txt" 2>&1; then
  echo "Self-test passed."
else
  echo "Self-test reported a problem. Details are in $DEST/selftest.txt. Please send that file to your assistant (it contains only fake data)."
fi
rm -rf "$DEST/tests/fake_data"

# 5) Build the Desktop app (a droplet: double-click it, or drag files onto it)
say "Creating the PHI Redactor app on your Desktop"
RUN="$DEST/run.sh"
SCRIPT="$(mktemp -t phiapp).applescript"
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
rm -rf "$APP"
/usr/bin/osacompile -o "$APP" "$SCRIPT" || fail "Couldn't build the app."
rm -f "$SCRIPT"
rm -rf "$HOME/Desktop/$APPNAME.app"
cp -R "$APP" "$HOME/Desktop/$APPNAME.app"
mkdir -p "$HOME/Applications"
rm -rf "$HOME/Applications/$APPNAME.app"
cp -R "$APP" "$HOME/Applications/$APPNAME.app"

echo "All set!"
echo "A \"$APPNAME\" icon is now on your Desktop."
echo " - Double-click it to choose a file, or"
echo " - drag a spreadsheet, CSV, Word file or PDF onto it."
echo "The redacted copy (name ending in _REDACTED) is saved next to the original."
echo
open "$HOME/Desktop/$APPNAME.app"
read -r -p "Press Return to close this window." _
