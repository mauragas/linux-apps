#!/usr/bin/env bash
# mouse-control installer (user-local, like sticky-notes).
#
#   ./install.sh                 install daemon + UI + user service
#   ./install.sh --prefix=DIR    alternate prefix (default ~/.local)
#   ./install.sh --uninstall     remove files (config is kept)
#
# Two steps need sudo and are printed, not hidden: installing the udev
# rule and adding your user to the 'input' group.

set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
PREFIX="$HOME/.local"
ACTION=install

for arg in "$@"; do
    case "$arg" in
        --uninstall) ACTION=uninstall ;;
        --prefix=*) PREFIX="${arg#--prefix=}" ;;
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

LIB="$PREFIX/lib/mouse-control"
BIN="$PREFIX/bin"
APPS="$PREFIX/share/applications"
ICONS="$PREFIX/share/icons/hicolor/scalable/apps"
DOC="$PREFIX/share/doc/mouse-control"
UNIT_DIR="$HOME/.config/systemd/user"
APP_ID="io.github.mauragas.mouse-control"

if [[ "$ACTION" == uninstall ]]; then
    systemctl --user disable --now mouse-controld.service 2>/dev/null || true
    rm -f "$BIN/mouse-control" "$BIN/mouse-controld"
    rm -f "$APPS/$APP_ID.desktop"
    rm -f "$ICONS/$APP_ID.svg"
    rm -f "$UNIT_DIR/mouse-controld.service"
    rm -f "$DOC/README.md"
    # LIB is derived from the validated PREFIX above; double-check the
    # shape before rm -rf anyway (defense in depth for uninstall).
    if [[ "$LIB" == */lib/mouse-control && "$LIB" != "/lib/mouse-control" ]]; then
        rm -rf "$LIB"
    else
        echo "refusing to rm -rf unexpected path: $LIB" >&2
        exit 1
    fi
    gtk-update-icon-cache -f "$PREFIX/share/icons/hicolor" >/dev/null 2>&1 || true
    rmdir "$DOC" 2>/dev/null || true
    systemctl --user daemon-reload 2>/dev/null || true
    echo "mouse-control removed."
    echo "Kept: ~/.config/mouse-control/config.json (incl. any config_path"
    echo "pointer to a custom config file, which is also kept)"
    echo "To also remove the udev rule (needs sudo):"
    echo "  sudo rm /etc/udev/rules.d/99-mouse-control.rules"
    echo "  sudo udevadm control --reload-rules"
    exit 0
fi

# --- install ---------------------------------------------------------------
mkdir -p "$LIB" "$BIN" "$APPS" "$ICONS" "$DOC" "$UNIT_DIR"

cp "$HERE"/src/*.py "$LIB"/
mkdir -p "$LIB/data"
cp "$HERE/data/mx-master-3s.svg" "$LIB/data/"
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

cat > "$BIN/mouse-controld" <<EOF
#!/bin/sh
exec python3 "$LIB/mouse_controld.py" "\$@"
EOF
cat > "$BIN/mouse-control" <<EOF
#!/bin/sh
exec python3 "$LIB/mouse_control.py" "\$@"
EOF
chmod +x "$BIN/mouse-controld" "$BIN/mouse-control"

# systemd --user unit with the real prefix baked in
# (escape &, | and \ so a prefix containing them cannot corrupt the
# sed replacement)
PREFIX_SED=$(printf '%s' "$PREFIX" | sed 's/[&|\]/\\&/g')
sed "s|__PREFIX__|$PREFIX_SED|g" "$HERE/packaging/mouse-controld.service" \
    > "$UNIT_DIR/mouse-controld.service"

# seed the config with shipped defaults (only if absent)
# (LIB passed via environment, not interpolated into the code string)
LIB="$LIB" python3 -c '
import os, sys
sys.path.insert(0, os.environ["LIB"])
import config
cfg, _ = config.ensure_config()
print("config:", config.CONFIG_PATH)
'

systemctl --user daemon-reload
systemctl --user enable --now mouse-controld.service || \
    echo "warning: could not enable the user service (see journalctl --user -u mouse-controld)"

echo ""
echo "Installed to $PREFIX."
echo ""
echo "One-time permission setup (needs sudo, then LOG OUT and back in):"
echo "  Note: the 'input' group can read all input devices (including"
echo "  keyboards) and create virtual devices via /dev/uinput. Only add"
echo "  your user if you accept that (this is what mouse-controld, and"
echo "  similar tools, require to work)."
echo "  sudo cp $HERE/packaging/99-mouse-control.rules /etc/udev/rules.d/"
echo "  sudo udevadm control --reload-rules"
echo "  sudo usermod -aG input \$USER"
echo ""
echo "Then launch 'Mouse Control' from the app grid, or run: $BIN/mouse-control"
echo "Daemon log: journalctl --user -u mouse-controld -f"
