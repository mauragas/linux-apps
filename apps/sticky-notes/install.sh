#!/usr/bin/env bash
#
# Installs BOTH the Sticky Notes app (Meson build from app/) and the
# optional-but-recommended GNOME Shell extension (window-position restore).
#
#   ./install.sh                  app + extension (default)
#   ./install.sh --app-only       only the app
#   ./install.sh --extension-only only the extension
#   ./install.sh --link           extension as symlink (development)
#   ./install.sh --prefix=DIR     app install prefix (default: ~/.local)

set -euo pipefail

UUID="sticky-notes"
LEGACY_UUID="sticky-notes-arranger@mauragas.github.io"
SRC_DIR="$(cd -- "$(dirname -- "$0")" && pwd)"
APP_SRC_DIR="$SRC_DIR/app"
APP_BUILD_DIR="$APP_SRC_DIR/_build"
EXTENSIONS_ROOT="$HOME/.local/share/gnome-shell/extensions"
DEST_DIR="$EXTENSIONS_ROOT/$UUID"
LEGACY_DIR="$EXTENSIONS_ROOT/$LEGACY_UUID"
LEGACY_STATE="$HOME/.local/state/gnome-shell/$LEGACY_UUID/window-state.json"
NEW_STATE_DIR="$HOME/.local/state/gnome-shell/$UUID"
NEW_STATE="$NEW_STATE_DIR/window-state.json"

LINK_ONLY=false
INSTALL_APP=true
INSTALL_EXTENSION=true
APP_PREFIX="$HOME/.local"
EXTENSION_LIVE_RELOADED=false

usage() {
    cat <<EOF
Usage: $0 [--app-only | --extension-only] [--link] [--prefix=DIR]
  (default)        Install both the app (into --prefix) and the extension
  --app-only       Install only the app
  --extension-only Install only the GNOME Shell extension
  --link           Extension: symlink this directory instead of copying (development)
  --prefix=DIR     App install prefix (default: \$HOME/.local)
EOF
}

while (( $# > 0 )); do
    case "$1" in
        --link)
            LINK_ONLY=true
            ;;
        --app-only)
            INSTALL_EXTENSION=false
            ;;
        --extension-only)
            INSTALL_APP=false
            ;;
        --prefix=*)
            APP_PREFIX="${1#--prefix=}"
            if [[ -z "$APP_PREFIX" ]]; then
                echo "ERROR: --prefix needs a directory argument." >&2
                exit 1
            fi
            ;;
        --prefix)
            shift
            if (( $# == 0 )); then
                echo "ERROR: --prefix needs a directory argument." >&2
                exit 1
            fi
            APP_PREFIX="$1"
            ;;
        -h | --help)
            usage
            exit 0
            ;;
        *)
            echo "Unknown argument: $1" >&2
            exit 1
            ;;
    esac
    shift
done

if [[ "$INSTALL_APP" == false && "$INSTALL_EXTENSION" == false ]]; then
    echo "ERROR: --app-only and --extension-only cannot be combined." >&2
    exit 1
fi

if [[ "$LINK_ONLY" == true && "$INSTALL_EXTENSION" == false ]]; then
    echo "ERROR: --link only applies to the extension; drop --app-only or --link." >&2
    exit 1
fi

# --- App -----------------------------------------------------------------

check_app_deps() {
    local missing=()
    local cmd

    for cmd in meson ninja yarn node msgfmt pkg-config; do
        command -v "$cmd" >/dev/null 2>&1 || missing+=("$cmd")
    done

    if command -v pkg-config >/dev/null 2>&1 \
        && ! pkg-config --exists gjs-1.0 2>/dev/null; then
        missing+=("gjs-1.0 (pkg-config, from libgjs-dev)")
    fi

    if (( ${#missing[@]} > 0 )); then
        echo "ERROR: cannot build the app — missing: ${missing[*]}" >&2
        echo "" >&2
        echo "Install the build dependencies first (Debian/Ubuntu/Zorin):" >&2
        echo "  sudo apt install meson ninja-build gettext libgjs-dev \\" >&2
        echo "                     desktop-file-utils appstream nodejs npm" >&2
        echo "  sudo npm install -g yarn@1.22.22   # Yarn Classic (no apt package)" >&2
        echo "" >&2
        echo "Or install only the extension with: $0 --extension-only" >&2
        exit 1
    fi

    if [[ -d "$APP_PREFIX" && ! -w "$APP_PREFIX" ]]; then
        echo "ERROR: $APP_PREFIX is not writable." >&2
        echo "Use --prefix=\$HOME/.local, or run with sudo for a system prefix." >&2
        exit 1
    fi
}

install_app() {
    echo "==> Building and installing the app into $APP_PREFIX ..."
    if [[ -f "$APP_BUILD_DIR/build.ninja" ]]; then
        # Existing build dir: just update the prefix option (ninja
        # re-runs Meson automatically if build files changed).
        meson configure "$APP_BUILD_DIR" --prefix="$APP_PREFIX"
    else
        meson setup "$APP_BUILD_DIR" "$APP_SRC_DIR" --prefix="$APP_PREFIX"
    fi
    meson compile -C "$APP_BUILD_DIR"
    meson install -C "$APP_BUILD_DIR"
    echo "Installed app binary: $APP_PREFIX/bin/io.github.mauragas.sticky-notes"
}

# PIDs of running Sticky Notes processes (the gjs launcher), matching
# by cmdline so other tools that merely mention the app don't count.
find_app_pids() {
    local pid cmd
    for pid in $(pgrep -f 'io\.github\.mauragas\.sticky-notes' 2>/dev/null || true); do
        cmd="$(tr '\0' ' ' <"/proc/$pid/cmdline" 2>/dev/null || true)"
        case "$cmd" in
            *gjs*io.github.mauragas.sticky-notes*) echo "$pid" ;;
        esac
    done
}

APP_WAS_RUNNING=false
APP_RESTARTED=false

# Quit a running app instance and relaunch it, so the newly installed
# code takes effect (a running GApplication would otherwise keep the
# old code and merely be activated by new launches). Only relaunches
# if it was running; never launches as root.
restart_app() {
    local bin="$APP_PREFIX/bin/io.github.mauragas.sticky-notes"
    local pids
    pids="$(find_app_pids)"

    if (( EUID == 0 )); then
        echo "Skipping Sticky Notes restart (running as root; restart it as your user)."
        return 0
    fi
    if [[ -z "$pids" ]]; then
        echo "Sticky Notes is not running; not launching it."
        return 0
    fi
    APP_WAS_RUNNING=true

    echo "Restarting Sticky Notes app ..."
    # shellcheck disable=SC2086
    kill $pids 2>/dev/null || true
    local i pid alive
    for i in $(seq 1 25); do
        alive=false
        for pid in $pids; do
            kill -0 "$pid" 2>/dev/null && alive=true
        done
        [[ "$alive" == false ]] && break
        sleep 0.2
    done
    if [[ "$alive" == true ]]; then
        echo "Sticky Notes did not quit on SIGTERM; sending SIGKILL."
        # shellcheck disable=SC2086
        kill -9 $pids 2>/dev/null || true
    fi

    if [[ -n "${DISPLAY:-}" || -n "${WAYLAND_DISPLAY:-}" ]]; then
        setsid "$bin" >/dev/null 2>&1 </dev/null &
        APP_RESTARTED=true
        echo "Relaunched $bin"
    else
        echo "No display found; not relaunching. Start it with: $bin"
    fi
}

# --- Extension -------------------------------------------------------------

find_extension_dirs_by_prefix() {
    local prefix="$1"
    local candidate

    shopt -s nullglob
    for candidate in "$EXTENSIONS_ROOT"/"$prefix"*; do
        [[ "$candidate" == "$DEST_DIR" ]] && continue
        [[ -e "$candidate" || -L "$candidate" ]] || continue
        printf '%s\n' "$candidate"
    done
    shopt -u nullglob
}

# NOTE: never call `gnome-extensions disable` from this script.
# Unloading an extension in the running shell crashed mutter
# (meta_window_get_workspaces bail-out) on a live session. Previous
# extension variants are only listed at the end of install_extension
# for the user to disable/remove manually.

queue_extension_enable_on_next_login() {
    if ! command -v gsettings >/dev/null 2>&1; then
        return 1
    fi

    local current updated
    current="$(gsettings get org.gnome.shell enabled-extensions 2>/dev/null || true)"
    if [[ -z "$current" ]]; then
        return 1
    fi

    if [[ "$current" == *"'$UUID'"* ]]; then
        return 0
    fi

    if [[ "$current" == "@as []" || "$current" == "[]" ]]; then
        updated="['$UUID']"
    else
        current="${current#@as }"
        if [[ "$current" != \[*] ]]; then
            return 1
        fi

        updated="${current%]}"
        updated+=", '$UUID']"
    fi

    gsettings set org.gnome.shell enabled-extensions "$updated"
}

install_extension() {
    echo "==> Installing GNOME Shell extension $UUID ..."
    mkdir -p "$(dirname "$DEST_DIR")"

    if [[ -L "$LEGACY_DIR" ]]; then
        rm "$LEGACY_DIR"
        echo "Removed legacy extension symlink $LEGACY_DIR"
    fi

    if [[ -f "$LEGACY_STATE" && ! -f "$NEW_STATE" ]]; then
        mkdir -p "$NEW_STATE_DIR"
        cp "$LEGACY_STATE" "$NEW_STATE"
        echo "Migrated window state: $LEGACY_STATE → $NEW_STATE"
    fi

    if [[ "$LINK_ONLY" == true ]]; then
        if [[ -e "$DEST_DIR" && ! -L "$DEST_DIR" ]]; then
            echo "ERROR: $DEST_DIR exists and is not a symlink — remove it first."
            exit 1
        fi

        ln -sfn "$SRC_DIR" "$DEST_DIR"
        echo "Symlinked $DEST_DIR → $SRC_DIR"
    else
        if [[ -L "$DEST_DIR" ]]; then
            rm "$DEST_DIR"
            echo "Removed symlink $DEST_DIR (replaced by copy install)"
        fi

        mkdir -p "$DEST_DIR"
        cp "$SRC_DIR/extension.js" "$DEST_DIR/extension.js"
        cp "$SRC_DIR/metadata.json" "$DEST_DIR/metadata.json"
        cp "$SRC_DIR/geometry.js" "$DEST_DIR/geometry.js"
        cp "$SRC_DIR/datafile.js" "$DEST_DIR/datafile.js"

        echo "Installed extension files into $DEST_DIR"
    fi

    # Do NOT disable+enable as a live "reload": unloading the
    # extension in the running shell crashed mutter
    # (meta_window_get_workspaces bail-out, session failed) on a
    # live X11 session. Plain enable is safe: it loads the
    # extension if the shell has discovered it and it is not loaded
    # yet, and is a no-op when already enabled — in that case the
    # updated code loads at the next GNOME Shell restart (see the
    # closing message), which the user performs manually.
    local live_enable_succeeded=false
    local was_active=false

    if command -v gnome-extensions >/dev/null 2>&1; then
        if gnome-extensions show "$UUID" 2>/dev/null | grep -Eq 'State:[[:space:]]*ACTIVE'; then
            was_active=true
            echo "GNOME Shell extension $UUID is already enabled; the updated code will load when GNOME Shell restarts."
        elif gnome-extensions enable "$UUID" >/dev/null 2>&1; then
            echo "Enabled GNOME Shell extension $UUID in the running shell"
            live_enable_succeeded=true
            EXTENSION_LIVE_RELOADED=true
        else
            echo "GNOME Shell has not discovered $UUID in the current session yet."
        fi
    fi

    if [[ "$live_enable_succeeded" != true && "$was_active" != true ]]; then
        if queue_extension_enable_on_next_login; then
            echo "Queued $UUID to start automatically after the next GNOME Shell restart or login."
        fi
    fi

    local previous_dirs
    mapfile -t previous_dirs < <(find_extension_dirs_by_prefix "$UUID")
    if (( ${#previous_dirs[@]} > 0 )); then
        echo ""
        for previous_dir in "${previous_dirs[@]}"; do
            echo "Found previous extension directory at $previous_dir"
        done
        echo "You can remove it after verifying the renamed extension UUID."
    fi
}

# --- Main ------------------------------------------------------------------

if [[ "$INSTALL_APP" == true ]]; then
    check_app_deps
    install_app
fi

if [[ "$INSTALL_EXTENSION" == true ]]; then
    install_extension
fi

# Restart the app last, so a relaunched instance already sees the
# reloaded extension.
if [[ "$INSTALL_APP" == true ]]; then
    restart_app
fi

echo ""
if [[ "$INSTALL_APP" == true && "$APP_RESTARTED" != true ]]; then
    echo "Launch Sticky Notes from your applications menu."
    echo "(Binary: $APP_PREFIX/bin/io.github.mauragas.sticky-notes — make sure $APP_PREFIX/bin is in your PATH.)"
fi

if [[ "$INSTALL_EXTENSION" == true && "$EXTENSION_LIVE_RELOADED" != true ]]; then
    echo ""
    echo "Restart GNOME Shell to load the extension:"
    echo "  Wayland : log out and log back in, or test in a nested session:"
    echo "            dbus-run-session gnome-shell --nested --wayland"
    echo "  X11     : press Alt+F2 → type 'r' → Enter"
    echo ""
    echo "Then enable the extension:"
    echo "  gnome-extensions enable $UUID"
fi
