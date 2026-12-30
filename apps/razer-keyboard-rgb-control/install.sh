#!/usr/bin/env bash
# razer-keyboard-rgb-control installer (user-local, like mouse-control).
#
#   ./install.sh                 install daemon + GUI + user service
#   ./install.sh --prefix=DIR    alternate prefix (default ~/.local)
#   ./install.sh --uninstall     remove files (config is kept)
#   ./install.sh --help          show usage
#
# Seeds ~/.config/razer-keyboard-rgb-control/config.json with shipped
# defaults on first install and enables the daemon service. Anything
# needing sudo is printed, not executed.

set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
PREFIX="$HOME/.local"
ACTION=install

usage() {
    cat <<'EOF'
Usage:
  ./install.sh              Install daemon, GUI and user service to ~/.local
  ./install.sh --prefix=DIR Alternate install prefix (absolute path)
  ./install.sh --uninstall  Remove installed files (config is kept)
  ./install.sh --help       Show this help
EOF
}

for arg in "$@"; do
    case "$arg" in
        --uninstall) ACTION=uninstall ;;
        --prefix=*) PREFIX="${arg#--prefix=}" ;;
        -h|--help) usage; exit 0 ;;
        *) echo "unknown option: $arg" >&2; exit 2 ;;
    esac
done

# PREFIX ends up in generated wrapper scripts, a sed replacement and
# rm -rf targets on uninstall, so validate it strictly: an absolute
# path below at least one directory, without characters that would
# break out of quoting in any of those contexts.
if [[ -z "$PREFIX" || "$PREFIX" == "/" || "$PREFIX" != /* ]]; then
    echo "error: --prefix must be an absolute path other than / (got: '$PREFIX')" >&2
    exit 2
fi
if [[ "$PREFIX" == *'"'* || "$PREFIX" == *'$'* || "$PREFIX" == *'`'* \
   || "$PREFIX" == *\\* || "$PREFIX" == *$'\n'* ]]; then
    echo "error: --prefix contains characters unsafe for generated scripts: $PREFIX" >&2
    exit 2
fi

LIB="$PREFIX/lib/razer-keyboard-rgb-control"
BIN="$PREFIX/bin"
APPS="$PREFIX/share/applications"
ICONS="$PREFIX/share/icons/hicolor/scalable/apps"
DOC="$PREFIX/share/doc/razer-keyboard-rgb-control"
UNIT_DIR="$HOME/.config/systemd/user"
APP_ID="io.github.mauragas.razer-keyboard-rgb-control"
SERVICE_NAME="razer-keyboard-rgb-controld.service"

warn() {
    echo "Warning: $*" >&2
}

if [[ "$ACTION" == uninstall ]]; then
    systemctl --user disable --now "$SERVICE_NAME" 2>/dev/null || true
    rm -f "$BIN/razer-keyboard-rgb-control" "$BIN/razer-keyboard-rgb-controld"
    rm -f "$APPS/$APP_ID.desktop"
    rm -f "$ICONS/$APP_ID.svg"
    rm -f "$UNIT_DIR/$SERVICE_NAME"
    rm -f "$DOC/README.md"
    # LIB is derived from the validated PREFIX above; double-check the
    # shape before rm -rf anyway (defense in depth for uninstall).
    if [[ "$LIB" == */lib/razer-keyboard-rgb-control && "$LIB" != "/lib/razer-keyboard-rgb-control" ]]; then
        rm -rf "$LIB"
    else
        echo "refusing to rm -rf unexpected path: $LIB" >&2
        exit 1
    fi
    gtk-update-icon-cache -f "$PREFIX/share/icons/hicolor" >/dev/null 2>&1 || true
    rmdir "$DOC" 2>/dev/null || true
    systemctl --user daemon-reload 2>/dev/null || true
    echo "razer-keyboard-rgb-control removed."
    echo "Kept: ~/.config/razer-keyboard-rgb-control/config.json and"
    echo "      ~/.local/state/razer-keyboard-rgb-control/status.json"
    exit 0
fi

# --- install ---------------------------------------------------------------
mkdir -p "$LIB" "$BIN" "$APPS" "$ICONS" "$DOC" "$UNIT_DIR"

cp "$HERE"/src/*.py "$LIB"/
cp "$HERE/packaging/$APP_ID.desktop" "$APPS/"
cp "$HERE/packaging/icon.svg" "$ICONS/$APP_ID.svg"

# Refresh the user icon cache, or the new icon stays invisible until
# some later cache rebuild (stale caches miss newly installed icons).
ICON_THEME_DIR="$PREFIX/share/icons/hicolor"
if [[ ! -f "$ICON_THEME_DIR/index.theme" && -f /usr/share/icons/hicolor/index.theme ]]; then
    cp /usr/share/icons/hicolor/index.theme "$ICON_THEME_DIR/index.theme"
fi
gtk-update-icon-cache -f "$ICON_THEME_DIR" >/dev/null 2>&1 || true
cp "$HERE/README.md" "$DOC/README.md" 2>/dev/null || true

cat > "$BIN/razer-keyboard-rgb-controld" <<EOF
#!/bin/sh
exec python3 "$LIB/razer_keyboard_rgb_controld.py" "\$@"
EOF
cat > "$BIN/razer-keyboard-rgb-control" <<EOF
#!/bin/sh
exec python3 "$LIB/razer_keyboard_rgb_control.py" "\$@"
EOF
chmod +x "$BIN/razer-keyboard-rgb-controld" "$BIN/razer-keyboard-rgb-control"

# systemd --user unit with the real prefix baked in
# (escape &, | and \ so a prefix containing them cannot corrupt the
# sed replacement)
PREFIX_SED=$(printf '%s' "$PREFIX" | sed 's/[&|\]/\\&/g')
sed "s|__PREFIX__|$PREFIX_SED|g" "$HERE/packaging/$SERVICE_NAME" \
    > "$UNIT_DIR/$SERVICE_NAME"

# Seed the config with shipped defaults on first install.
# (LIB passed via environment, not interpolated into the code string.)
if command -v python3 >/dev/null 2>&1; then
    LIB="$LIB" python3 -c '
import os, sys
sys.path.insert(0, os.environ["LIB"])
import config
cfg, _ = config.ensure_config()
print("config:", config.CONFIG_PATH)
'
    if ! python3 -c "
import gi
gi.require_version('Gio', '2.0')
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Gio, Gtk, Adw  # noqa: F401
" >/dev/null 2>&1; then
        warn "PyGObject bindings (Gio/GTK 4/libadwaita) not found; daemon and GUI need them."
        warn "  Install with (Debian/Ubuntu): sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1"
    fi
else
    warn "python3 is not installed; the daemon and GUI need it at runtime."
fi

systemctl --user daemon-reload
# Enable and restart (not just enable --now): a plain enable is a no-op
# for an already-running service, which would keep the old daemon code
# loaded after a reinstall.
systemctl --user enable "$SERVICE_NAME" >/dev/null 2>&1 || true
systemctl --user restart "$SERVICE_NAME" || \
    echo "warning: could not start the user service (see journalctl --user -u razer-keyboard-rgb-controld)"

echo ""
echo "Installed to $PREFIX."
echo ""
echo "Prerequisites (see README for details): OpenRazer installed with"
echo "openrazer-daemon running, and your user in the 'plugdev' group:"
echo "  sudo gpasswd -a \"\$USER\" plugdev   # then log out and back in"
echo ""
echo "Optional: restore lighting before graphical login (needs sudo):"
echo "  sudo loginctl enable-linger \"\$USER\""
echo "Without lingering the daemon still restores the saved preset at login."
echo ""
echo "Then launch 'Razer Keyboard RGB Control' from the app grid, or run: $BIN/razer-keyboard-rgb-control"
echo "Daemon log: journalctl --user -u razer-keyboard-rgb-controld -f"
echo "Probe:      $BIN/razer-keyboard-rgb-controld --probe"
