#!/usr/bin/env bash
# Install / uninstall the Nautilus "Open in VS Code" extension.
#
# Installs a symlink named `open-vscode.py` into
# ~/.local/share/nautilus-python/extensions/ (or
# $NAUTILUS_PYTHON_EXTENSIONS_DIR) so Nautilus loads it as a Python
# extension and edits in this repository take effect immediately.
#
# USAGE:
#   ./install.sh              -- install the extension
#   ./install.sh --uninstall  -- remove the extension
#   ./install.sh --help       -- show usage

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$SCRIPT_DIR/open-vscode.py"
EXTENSIONS_DIR="${NAUTILUS_PYTHON_EXTENSIONS_DIR:-$HOME/.local/share/nautilus-python/extensions}"
DEST="$EXTENSIONS_DIR/open-vscode.py"

usage() {
    cat <<EOF
Install the Nautilus "Open in VS Code" extension.

Usage:
  ./install.sh              Install to $EXTENSIONS_DIR
  ./install.sh --uninstall  Remove the installed extension
  ./install.sh --help       Show this help

Environment:
  NAUTILUS_PYTHON_EXTENSIONS_DIR  Override the Nautilus Python extensions
                                  directory (default: ~/.local/share/nautilus-python/extensions)

After installing or removing, restart Nautilus to pick up the change:
  nautilus -q   # then reopen Files
EOF
}

warn() {
    echo "NOTE: $*" >&2
}

check_requirements() {
    if ! command -v code >/dev/null 2>&1 && [[ ! -x /usr/share/code/code ]]; then
        warn "VS Code ('code') was not found - install it so the menu entry can launch it."
    fi

    if ! command -v nautilus >/dev/null 2>&1; then
        warn "nautilus was not found - install GNOME Files (Nautilus)."
    fi

    if command -v python3 >/dev/null 2>&1; then
        if ! python3 -c "import gi; gi.require_version('Nautilus', '4.0'); from gi.repository import Nautilus" >/dev/null 2>&1; then
            warn "python3-nautilus (Nautilus 4.0 typelib) was not found."
            warn "  Install it with (Debian/Ubuntu): sudo apt install python3-nautilus"
        fi
    else
        warn "python3 was not found - the extension needs it at runtime."
    fi
}

install_extension() {
    if [[ ! -f "$SRC" ]]; then
        echo "ERROR: extension not found at $SRC" >&2
        exit 1
    fi

    if [[ -e "$DEST" && ! -L "$DEST" ]]; then
        echo "ERROR: $DEST exists and is not a symlink - remove it first." >&2
        exit 1
    fi

    check_requirements

    mkdir -p "$EXTENSIONS_DIR"
    ln -sfn "$SRC" "$DEST"
    echo "Installed $DEST -> $SRC"

    echo ""
    echo "Restart Nautilus to load the extension:"
    echo "  nautilus -q   # then reopen Files"
}

uninstall_extension() {
    if [[ -L "$DEST" ]]; then
        rm -f "$DEST"
        echo "Removed $DEST"
        echo ""
        echo "Restart Nautilus to unload the extension:"
        echo "  nautilus -q   # then reopen Files"
    elif [[ -e "$DEST" ]]; then
        echo "NOTE: $DEST exists and is not a symlink - not removing it." >&2
        echo "Remove it manually if you want to uninstall a copied file." >&2
    else
        echo "Nothing to remove at $DEST"
    fi
}

if [[ $# -gt 1 ]]; then
    echo "ERROR: too many arguments: $*" >&2
    usage >&2
    exit 1
fi

case "${1:-}" in
    "")
        install_extension
        ;;
    --uninstall)
        uninstall_extension
        ;;
    -h|--help)
        usage
        ;;
    *)
        echo "ERROR: unknown option: $1" >&2
        usage >&2
        exit 1
        ;;
esac
