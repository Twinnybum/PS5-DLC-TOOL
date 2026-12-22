#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
SELF="$SCRIPT_DIR/$(basename -- "${BASH_SOURCE[0]}")"
OS="$(uname -s)"

if [ ! -t 0 ] && [ -z "${PS5_DLC_TOOL_IN_TERM:-}" ]; then
    export PS5_DLC_TOOL_IN_TERM=1
    if [ "$OS" = "Darwin" ]; then
        if [ -d "/Applications/iTerm.app" ]; then
            open -a iTerm "$SELF"
            exit 0
        fi
        open -a Terminal "$SELF"
        exit 0
    fi

    if command -v x-terminal-emulator >/dev/null 2>&1; then
        exec x-terminal-emulator -e "$SELF" "$@"
    elif command -v gnome-terminal >/dev/null 2>&1; then
        exec gnome-terminal -- "$SELF" "$@"
    elif command -v konsole >/dev/null 2>&1; then
        exec konsole -e "$SELF" "$@"
    elif command -v xfce4-terminal >/dev/null 2>&1; then
        exec xfce4-terminal -e "$SELF" "$@"
    elif command -v kitty >/dev/null 2>&1; then
        exec kitty "$SELF" "$@"
    elif command -v alacritty >/dev/null 2>&1; then
        exec alacritty -e "$SELF" "$@"
    elif command -v xterm >/dev/null 2>&1; then
        exec xterm -e "$SELF" "$@"
    fi
fi

cd "$SCRIPT_DIR"

PY=""
if command -v python3 >/dev/null 2>&1; then
    PY="python3"
elif command -v python >/dev/null 2>&1; then
    PY="python"
fi

if [ -z "$PY" ]; then
    echo "Python 3.9 or newer isn't installed, or isn't in PATH."
    echo "On macOS: brew install python3 (or Xcode Command Line Tools). On Linux: use your package manager."
    read -r -p "Press Enter to close..."
    exit 1
fi

"$PY" -I dlc_tool.py "$@"
EXIT_CODE=$?

echo
read -r -p "Press Enter to close..."
exit "$EXIT_CODE"
