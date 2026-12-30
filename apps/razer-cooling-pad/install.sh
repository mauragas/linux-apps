#!/usr/bin/env bash
# Razer Cooling Pad installer (user-local).
#
#   ./install.sh              install helper + GUI + user service
#   ./install.sh --uninstall  remove files (udev rules need manual sudo removal)
#   ./install.sh --help       show usage
#
# Installs to ~/.local/lib/razer-cooling-pad/, enables the user
# systemd service, and installs the GTK4 GUI launcher, .desktop
# entry and icon.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEST_DIR="$HOME/.local/lib/razer-cooling-pad"
BIN_DIR="$HOME/.local/bin"
APPS_DIR="$HOME/.local/share/applications"
ICONS_DIR="$HOME/.local/share/icons/hicolor/scalable/apps"
USER_SYSTEMD_DIR="$HOME/.config/systemd/user"
APP_ID="io.github.mauragas.razer-cooling-pad"
START_SERVICE_NAME="razer-cooling-pad.service"
LEGACY_SHUTDOWN_SERVICE_NAME="razer-cooling-pad-shutdown.service"
WRAPPER_SRC="$SCRIPT_DIR/src/razer_cooling_pad.py"
HELPER_SRC="$SCRIPT_DIR/src/cooling-pad-hid.py"
GUI_SRC="$SCRIPT_DIR/src/razer_cooling_pad_gui.py"
HIDRAW_RULE_SRC="$SCRIPT_DIR/packaging/70-razer-laptop-cooling-pad-hidraw.rules"
USB_RULE_SRC="$SCRIPT_DIR/packaging/71-razer-laptop-cooling-pad-usb.rules"
DESKTOP_SRC="$SCRIPT_DIR/packaging/$APP_ID.desktop"
ICON_SRC="$SCRIPT_DIR/packaging/icon.svg"

warn() {
    echo "Warning: $*" >&2
}

usage() {
    cat <<EOF
Usage:
  ./install.sh              Install helper, GUI and user service to ~/.local
  ./install.sh --uninstall  Remove installed files (udev rules are manual)
  ./install.sh --help       Show this help
EOF
}

require_file() {
    local path="$1"

    if [[ ! -f "$path" ]]; then
        echo "Missing required file: $path" >&2
        exit 1
    fi
}

install_user_service() {
    local service_name="$1"

    install -m644 "$SCRIPT_DIR/packaging/$service_name" "$USER_SYSTEMD_DIR/$service_name"
}

uninstall_all() {
    if command -v systemctl >/dev/null 2>&1; then
        systemctl --user disable --now "$START_SERVICE_NAME" >/dev/null 2>&1 || true
    fi

    rm -f "$BIN_DIR/razer-cooling-pad" "$APPS_DIR/$APP_ID.desktop" \
        "$ICONS_DIR/$APP_ID.svg" "$USER_SYSTEMD_DIR/$START_SERVICE_NAME"

    # DEST_DIR is a fixed path above; double-check its shape before rm -rf.
    if [[ "$DEST_DIR" == "$HOME/.local/lib/razer-cooling-pad" && "$DEST_DIR" != "/lib/razer-cooling-pad" ]]; then
        rm -rf "$DEST_DIR"
    else
        echo "refusing to rm -rf unexpected path: $DEST_DIR" >&2
        exit 1
    fi

    gtk-update-icon-cache -f "$HOME/.local/share/icons/hicolor" >/dev/null 2>&1 || true

    if command -v systemctl >/dev/null 2>&1; then
        systemctl --user daemon-reload >/dev/null 2>&1 || true
    fi

    echo "razer-cooling-pad removed."
    echo ""
    echo "To also remove the optional udev rules (needs sudo):"
    echo "  sudo rm /etc/udev/rules.d/70-razer-laptop-cooling-pad-hidraw.rules \\"
    echo "           /etc/udev/rules.d/71-razer-laptop-cooling-pad-usb.rules"
    echo "  sudo udevadm control --reload-rules"
    echo "  sudo udevadm trigger --subsystem-match=hidraw"
    echo "  sudo udevadm trigger --subsystem-match=usb --attr-match=idVendor=1532 --attr-match=idProduct=0f43"
}

if [[ $# -gt 1 ]]; then
    echo "ERROR: too many arguments: $*" >&2
    usage >&2
    exit 2
fi

case "${1:-}" in
    --uninstall)
        uninstall_all
        exit 0
        ;;
    -h|--help)
        usage
        exit 0
        ;;
    "")
        ;;
    *)
        echo "ERROR: unknown option: $1" >&2
        usage >&2
        exit 2
        ;;
esac

require_file "$WRAPPER_SRC"
require_file "$HELPER_SRC"
require_file "$GUI_SRC"
require_file "$SCRIPT_DIR/packaging/$START_SERVICE_NAME"
require_file "$DESKTOP_SRC"
require_file "$ICON_SRC"

install -d "$DEST_DIR" "$DEST_DIR/udev" "$USER_SYSTEMD_DIR" "$BIN_DIR" "$APPS_DIR" "$ICONS_DIR"
install -m755 "$WRAPPER_SRC" "$DEST_DIR/razer_cooling_pad.py"
install -m755 "$HELPER_SRC" "$DEST_DIR/cooling-pad-hid.py"
install -m755 "$GUI_SRC" "$DEST_DIR/razer_cooling_pad_gui.py"

if command -v python3 >/dev/null 2>&1; then
    if ! python3 -c "import gi" >/dev/null 2>&1; then
        warn "PyGObject (python3-gi) not found; the GUI needs it (GTK 4 + libadwaita)."
        warn "  Install it with (Debian/Ubuntu): sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1"
    fi
else
    warn "python3 is not installed; the helper and GUI need it at runtime."
fi

cat > "$BIN_DIR/razer-cooling-pad" <<EOF
#!/bin/sh
exec python3 "$DEST_DIR/razer_cooling_pad_gui.py" "\$@"
EOF
chmod +x "$BIN_DIR/razer-cooling-pad"

install -m644 "$DESKTOP_SRC" "$APPS_DIR/$APP_ID.desktop"
install -m644 "$ICON_SRC" "$ICONS_DIR/$APP_ID.svg"

ICON_THEME_DIR="$HOME/.local/share/icons/hicolor"
if [[ ! -f "$ICON_THEME_DIR/index.theme" && -f /usr/share/icons/hicolor/index.theme ]]; then
    cp /usr/share/icons/hicolor/index.theme "$ICON_THEME_DIR/index.theme"
fi
gtk-update-icon-cache -f "$ICON_THEME_DIR" >/dev/null 2>&1 || true

if [[ -f "$HIDRAW_RULE_SRC" ]]; then
    install -m644 "$HIDRAW_RULE_SRC" "$DEST_DIR/udev/$(basename "$HIDRAW_RULE_SRC")"
fi

if [[ -f "$USB_RULE_SRC" ]]; then
    install -m644 "$USB_RULE_SRC" "$DEST_DIR/udev/$(basename "$USB_RULE_SRC")"
fi

install_user_service "$START_SERVICE_NAME"

echo "Installed wrapper to $DEST_DIR/razer_cooling_pad.py"
echo "Installed helper to $DEST_DIR/cooling-pad-hid.py"
echo "Installed GUI to $DEST_DIR/razer_cooling_pad_gui.py ($BIN_DIR/razer-cooling-pad)"
echo "Installed user service to $USER_SYSTEMD_DIR/$START_SERVICE_NAME"

if command -v python3 >/dev/null 2>&1; then
    if python3 "$DEST_DIR/razer_cooling_pad.py" shutdown >/dev/null 2>&1; then
        echo "Stopped any previously running detached cooling-pad helper"
    else
        warn "Could not stop a previously running cooling-pad helper automatically."
    fi
fi

if command -v systemctl >/dev/null 2>&1; then
    if systemctl --user disable --now "$LEGACY_SHUTDOWN_SERVICE_NAME" >/dev/null 2>&1; then
        echo "Disabled legacy $LEGACY_SHUTDOWN_SERVICE_NAME"
    fi

    if [[ -f "$USER_SYSTEMD_DIR/$LEGACY_SHUTDOWN_SERVICE_NAME" ]]; then
        rm -f "$USER_SYSTEMD_DIR/$LEGACY_SHUTDOWN_SERVICE_NAME"
        echo "Removed legacy $LEGACY_SHUTDOWN_SERVICE_NAME"
    fi

    if systemctl --user daemon-reload >/dev/null 2>&1; then
        if systemctl --user enable "$START_SERVICE_NAME" >/dev/null 2>&1; then
            echo "Enabled $START_SERVICE_NAME"
        else
            warn "Could not enable $START_SERVICE_NAME automatically."
        fi

        if systemctl --user restart "$START_SERVICE_NAME" >/dev/null 2>&1; then
            echo "Started $START_SERVICE_NAME"
        else
            warn "Could not start $START_SERVICE_NAME automatically."
        fi
    else
        warn "Could not reload the user systemd manager automatically."
        warn "Run: systemctl --user daemon-reload"
        warn "Run: systemctl --user enable $START_SERVICE_NAME"
        warn "Run: systemctl --user restart $START_SERVICE_NAME"
    fi
else
    warn "systemctl is not installed; enable the user service manually."
fi

echo ""
echo "Optional: install direct USB permission rules if hardware access is denied"
if [[ -f "$DEST_DIR/udev/70-razer-laptop-cooling-pad-hidraw.rules" ]]; then
    echo "  sudo install -Dm644 $DEST_DIR/udev/70-razer-laptop-cooling-pad-hidraw.rules /etc/udev/rules.d/70-razer-laptop-cooling-pad-hidraw.rules"
    echo "  sudo udevadm control --reload-rules"
    echo "  sudo udevadm trigger --subsystem-match=hidraw"
fi
if [[ -f "$DEST_DIR/udev/71-razer-laptop-cooling-pad-usb.rules" ]]; then
    echo "  sudo apt install python3-hid"
    echo "  sudo install -Dm644 $DEST_DIR/udev/71-razer-laptop-cooling-pad-usb.rules /etc/udev/rules.d/71-razer-laptop-cooling-pad-usb.rules"
    echo "  sudo udevadm control --reload-rules"
    echo "  sudo udevadm trigger --subsystem-match=usb --attr-match=idVendor=1532 --attr-match=idProduct=0f43"
    echo "  Replug the cooling pad after the USB rule is installed."
fi

echo ""
echo "Quick verification:"
echo "  python3 $DEST_DIR/razer_cooling_pad.py probe"
echo "  python3 $DEST_DIR/cooling-pad-hid.py thermal-status"
echo "  razer-cooling-pad   # GUI (or launch 'Razer Cooling Pad' from the app grid)"
echo "  systemctl --user status $START_SERVICE_NAME"
echo "  journalctl --user -u $START_SERVICE_NAME -n 50 --no-pager"
