import Clutter from 'gi://Clutter';
import GLib from 'gi://GLib';
import Gio from 'gi://Gio';
import Meta from 'gi://Meta';
import St from 'gi://St';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

import {
    ALL_NOTES_WINDOW_TITLE,
    computeArrangeLayout,
    computeRelative,
    computeSnap,
    isDefaultPlacementWindowTitle,
    isPreferencesWindowTitle,
    rectFromRelative,
    rectsMatch,
    resolveMonitorIndex,
    shouldHoldWindowUntilRestored,
} from './geometry.js';

import {
    extractPositions,
    mergePositions,
    parseDataFile,
    resolveDataPath,
    sanitizePositions,
    serializeDataFile,
} from './datafile.js';

const STICKY_WM_CLASSES = new Set([
    'io.github.mauragas.sticky-notes',
    'sticky notes',
]);
const RESTORE_DELAY_MS = 800;
const RESTORE_VERIFY_DELAYS_MS = [2500, 3500, 4000];
const RESTORE_GRACE_MS = 12000;
// A note window held hidden until restored is revealed with a short
// fade once its frame rect matches the restored target. The poll
// bounds how long a non-sticking move stays hidden (the verify
// retries get further attempts, still hidden); the timeout is the
// safety net that guarantees a held window is always shown.
const REVEAL_FADE_MS = 200;
const HOLD_POLL_MS = 100;
const HOLD_MAX_POLLS = 25;
const HOLD_TIMEOUT_MS = 6000;
// Held windows are revealed together once every pending window's
// rect matches its target (startup sync), or when this deadline
// from the first held window expires — whichever comes first.
const BARRIER_TIMEOUT_MS = 3000;
const SAVE_DEBOUNCE_MS = 1500;
// --- Snap-to-notes while dragging (tiling stickiness + alignment guides) ---
// Mutter owns the grabbed window and suppresses position-changed during a
// grab on Wayland, so guides are driven by polling get_frame_rect() between
// grab-op-begin/end (Forge does the same for live resize), and the snap
// correction is applied once, on drop. Poll only runs during a grab.
const SNAP_POLL_MS = 16;
// Arrange-all-notes verification passes: after applying a layout, read
// the windows' actual frame rects back (Mutter may have enforced a
// larger minimum size than the app measured, which would overlap
// neighbours) and re-layout with the learned sizes if any window grew.
const ARRANGE_VERIFY_MS = 300;
const ARRANGE_VERIFY_MAX = 3;
const SNAP_SETTINGS_ID = 'io.github.mauragas.sticky-notes';
const SNAP_UNCONSTRAINED_FLAG = 1024;
const GUIDE_LINE_STYLE = 'background-color: rgba(255, 56, 96, 0.95); border-radius: 1px;';
const GUIDE_BAND_STYLE = 'background-color: rgba(255, 56, 96, 0.18);';
const GUIDE_LABEL_STYLE = 'background-color: #ff3860; color: #ffffff;'
    + ' border-radius: 8px; padding: 2px 6px; font-size: 10px;';
const GUIDE_THICKNESS_PX = 2;
// Grab-op -> dragged resize edge per axis (null = axis not being resized).
const RESIZE_EDGE_BY_SUFFIX = {
    NW: {x: 'start', y: 'start'},
    N: {x: null, y: 'start'},
    NE: {x: 'end', y: 'start'},
    E: {x: 'end', y: null},
    SE: {x: 'end', y: 'end'},
    S: {x: null, y: 'end'},
    SW: {x: 'start', y: 'end'},
    W: {x: 'start', y: null},
};
const STATE_FILENAME = 'window-state.json';
const DEBUG_LOGS = GLib.getenv('STICKY_NOTES_DEBUG') === '1'
    || GLib.getenv('STICKY_NOTES_ARRANGER_DEBUG') === '1';

const DISPLAY_CONFIG_IFACE = 'org.gnome.Mutter.DisplayConfig';
const DISPLAY_CONFIG_PATH = '/org/gnome/Mutter/DisplayConfig';
const GET_STATE_REPLY_TYPE = new GLib.VariantType(
    '(ua((ssss)a(siiddada{sv})a{sv})a(iiduba(ssss)a{sv})a{sv})');

const rectOf = r => ({x: r.x, y: r.y, width: r.width, height: r.height});

export default class StickyNotesExtension extends Extension {
    _log(msg) {
        if (DEBUG_LOGS)
            console.log(`[sticky-notes] ${msg}`);
    }

    _warn(msg) {
        console.warn(`[sticky-notes] ${msg}`);
    }

    enable() {
        const stateDirPath = GLib.build_filenamev([
            GLib.get_user_state_dir(), 'gnome-shell', this.uuid]);
        const stateDir = Gio.File.new_for_path(stateDirPath);
        try {
            stateDir.make_directory_with_parents(null);
        } catch (e) {
            if (!e.matches(Gio.IOErrorEnum, Gio.IOErrorEnum.EXISTS))
                throw e;
        }
        this._legacyStateFile = Gio.File.new_for_path(
            GLib.build_filenamev([stateDirPath, STATE_FILENAME]));
        this._stateFile = this._legacyStateFile;
        this._sharedFile = null;
        this._restoredTitles = new Set();
        this._trackedWindows = new Map();
        this._wmClassWatchers = new Map();
        this._timers = new Set();
        this._saveDebounceId = 0;
        this._monitorTopology = new Map();
        this._topologyGeneration = (this._topologyGeneration ?? 0) + 1;
        this._restoreGraceUntil = new Map();
        this._heldHiddenWindows = new Set();
        this._heldRevealGeneration = new Map();
        this._barrierPending = new Set();
        this._barrierMatched = new Set();
        this._barrierGeneration = 0;
        this._snapDrag = null;
        this._snapOverlay = null;
        this._snapSettings = {enabled: true, gap: 0};
        this._snapGioSettings = null;
        this._snapSettingsIds = [];
        this._loadSnapSettings();

        // Resolve the state target only now that the settings object exists:
        // with `data-file-path` set, positions live in that file's
        // windowPositions section (app-owned sections preserved on write);
        // otherwise the legacy window-state.json above is used as before.
        this._sharedFile = this._sharedDataFile();
        this._stateFile = this._sharedFile ?? this._legacyStateFile;
        this._suppressPositionSaves = this._readSwitchPending();
        this._savedState = this._loadState();

        this._log(`enabled — loaded ${Object.keys(this._savedState).length} saved positions`);

        this._refreshMonitorTopologyAsync();
        this._monitorsChangedId = Gio.DBus.session.signal_subscribe(
            DISPLAY_CONFIG_IFACE, DISPLAY_CONFIG_IFACE,
            'MonitorsChanged', DISPLAY_CONFIG_PATH, null,
            Gio.DBusSignalFlags.NONE, () => this._refreshMonitorTopologyAsync());

        this._windowCreatedId = global.display.connect('window-created',
            (_display, window) => this._tryTrackWindow(window));

        // grab-op-begin has a trailing sprite arg on newer Mutter and not on
        // older; handlers only read (display, window, grabOp), which is safe
        // for both arities.
        this._grabBeginId = global.display.connect('grab-op-begin',
            (_display, window, grabOp) => this._onSnapGrabBegin(window, grabOp));
        this._grabEndId = global.display.connect('grab-op-end',
            (_display, window, grabOp) => this._onSnapGrabEnd(window, grabOp));

        for (const w of this._getStickyWindows())
            this._onStickyWindowCreated(w);
    }

    disable() {
        // Tear down any in-flight snap drag first: no poll timers or guide
        // actors may outlive the extension.
        this._teardownSnapDrag();
        this._destroySnapOverlay();
        if (this._grabBeginId) {
            global.display.disconnect(this._grabBeginId);
            this._grabBeginId = 0;
        }
        if (this._grabEndId) {
            global.display.disconnect(this._grabEndId);
            this._grabEndId = 0;
        }
        for (const id of this._snapSettingsIds ?? []) {
            try {
                this._snapGioSettings?.disconnect(id);
            } catch (e) {
                this._log(`snap settings disconnect ignored: ${e}`);
            }
        }
        this._snapSettingsIds = [];
        this._snapGioSettings = null;
        // Unhide any windows still held hidden for restore first, so
        // unloading never leaves a window invisible or its actor in
        // a half-hidden state for the shell to trip over.
        this._revealAllHeldWindows();
        // Invalidate any in-flight topology refresh so it cannot write
        // into a subsequent enable()'s state.
        this._topologyGeneration = (this._topologyGeneration ?? 0) + 1;
        if (this._windowCreatedId) {
            global.display.disconnect(this._windowCreatedId);
            this._windowCreatedId = 0;
        }
        if (this._saveDebounceId) {
            GLib.source_remove(this._saveDebounceId);
            this._saveDebounceId = 0;
        }
        for (const id of this._timers ?? [])
            GLib.source_remove(id);
        this._timers?.clear();

        for (const window of [...(this._wmClassWatchers?.keys() ?? [])])
            this._removeWmClassWatcher(window);
        for (const [window, signalIds] of this._trackedWindows ?? [])
            this._disconnectWindow(window, signalIds);
        this._trackedWindows?.clear();

        if (this._monitorsChangedId !== undefined) {
            Gio.DBus.session.signal_unsubscribe(this._monitorsChangedId);
            this._monitorsChangedId = undefined;
        }

        this._saveAllPositions();

        this._monitorTopology = null;
        this._sharedFile = null;
        this._suppressPositionSaves = null;
        this._stateFile = null;
        this._legacyStateFile = null;
        this._savedState = null;
        this._restoredTitles = null;
        this._restoreGraceUntil = null;
        this._heldHiddenWindows = null;
        this._heldRevealGeneration = null;
        this._barrierPending = null;
        this._barrierMatched = null;
        this._timers = null;
    }

    _later(ms, callback) {
        let id;
        id = GLib.timeout_add(GLib.PRIORITY_DEFAULT, ms, () => {
            this._timers?.delete(id);
            callback();
            return GLib.SOURCE_REMOVE;
        });
        this._timers?.add(id);
        return id;
    }

    _isStickyNote(window) {
        const wmClass = (window.get_wm_class() || '').toLowerCase();
        return STICKY_WM_CLASSES.has(wmClass);
    }

    _getStickyWindows() {
        return global.get_window_actors()
            .map(a => a.meta_window)
            .filter(w => w && this._isStickyNote(w)
                && !isPreferencesWindowTitle(w.get_title())
                && !w.minimized
                && w.get_window_type() === Meta.WindowType.NORMAL);
    }

    _disconnectWindow(window, signalIds) {
        for (const sid of signalIds) {
            try {
                window.disconnect(sid);
            } catch (e) {
                // Window may already be destroyed; disconnect is best-effort.
                this._log(`disconnect ignored: ${e}`);
            }
        }
    }

    _removeWmClassWatcher(window) {
        const sids = this._wmClassWatchers.get(window);
        if (!sids)
            return;
        this._wmClassWatchers.delete(window);
        for (const sid of sids) {
            try {
                window.disconnect(sid);
            } catch (e) {
                // Window may already be destroyed; disconnect is best-effort.
                this._log(`disconnect ignored: ${e}`);
            }
        }
    }

    async _refreshMonitorTopologyAsync() {
        const generation = this._topologyGeneration;
        try {
            const result = await Gio.DBus.session.call(
                DISPLAY_CONFIG_IFACE, DISPLAY_CONFIG_PATH, DISPLAY_CONFIG_IFACE,
                'GetCurrentState', null, GET_STATE_REPLY_TYPE,
                Gio.DBusCallFlags.NONE, 5000, null);

            const monitorsVariant = result.get_child_value(1);
            const logicalsVariant = result.get_child_value(2);

            const connLogical = new Map();
            for (let i = 0; i < logicalsVariant.n_children(); i++) {
                const lm = logicalsVariant.get_child_value(i);
                const info = {
                    x: lm.get_child_value(0).get_int32(),
                    y: lm.get_child_value(1).get_int32(),
                    isPrimary: lm.get_child_value(4).get_boolean(),
                };
                const assigned = lm.get_child_value(5);
                for (let j = 0; j < assigned.n_children(); j++) {
                    const conn = assigned.get_child_value(j)
                        .get_child_value(0).get_string()[0];
                    connLogical.set(conn, info);
                }
            }

            const topology = new Map();
            for (let i = 0; i < monitorsVariant.n_children(); i++) {
                const ident = monitorsVariant.get_child_value(i).get_child_value(0);
                const connector = ident.get_child_value(0).get_string()[0];
                const logInfo = connLogical.get(connector);
                if (!logInfo)
                    continue;
                topology.set(connector, {
                    connector,
                    model: ident.get_child_value(2).get_string()[0],
                    isPrimary: logInfo.isPrimary,
                    x: logInfo.x,
                    y: logInfo.y,
                });
            }

            if (generation !== this._topologyGeneration
                || this._monitorTopology === null)
                return;
            this._monitorTopology = topology;
            this._log(`monitor topology loaded: ${topology.size} monitors`);
        } catch (e) {
            this._warn(`Failed to refresh monitor topology: ${e}`);
        }
    }

    _getConnectorForMonitor(monitorIndex) {
        const geom = global.display.get_monitor_geometry(monitorIndex);
        if (!geom || !this._monitorTopology)
            return null;
        for (const [connector, info] of this._monitorTopology) {
            if (info.x === geom.x && info.y === geom.y)
                return connector;
        }
        return null;
    }

    _buildMonitorsList() {
        const primaryIndex = global.display.get_primary_monitor();
        const ws = global.workspace_manager.get_active_workspace();
        const monitors = [];

        for (let i = 0; i < global.display.get_n_monitors(); i++) {
            const geom = global.display.get_monitor_geometry(i);
            if (!geom)
                continue;
            const wa = ws ? ws.get_work_area_for_monitor(i) : null;
            const connector = this._getConnectorForMonitor(i);
            const info = connector ? this._monitorTopology?.get(connector) : null;
            monitors.push({
                index: i,
                connector: connector || null,
                model: info ? info.model : null,
                isPrimary: i === primaryIndex,
                geometry: rectOf(geom),
                workArea: wa ? rectOf(wa) : null,
            });
        }

        return monitors;
    }

    _tryTrackWindow(window) {
        if (this._isStickyNote(window)) {
            this._log(`window-created (immediate): "${window.get_title()}" wm="${window.get_wm_class()}"`);
            this._onStickyWindowCreated(window, true);
            return;
        }

        if (this._wmClassWatchers.has(window))
            return;
        const sid = window.connect('notify::wm-class', () => {
            if (this._isStickyNote(window)) {
                this._log(`notify::wm-class matched: "${window.get_title()}" wm="${window.get_wm_class()}"`);
                this._onStickyWindowCreated(window, true);
            }
            this._removeWmClassWatcher(window);
        });
        // Clean up the watcher if the window closes while still watched;
        // otherwise the map would hold the MetaWindow indefinitely.
        const unmanagingSid = window.connect('unmanaging', () => {
            this._removeWmClassWatcher(window);
        });
        this._wmClassWatchers.set(window, [sid, unmanagingSid]);
    }

    _beginRestoreGrace(window) {
        this._restoreGraceUntil.set(
            window, GLib.get_monotonic_time() / 1000 + RESTORE_GRACE_MS);
    }

    _isInRestoreGrace(window) {
        const until = this._restoreGraceUntil?.get(window) ?? 0;
        return GLib.get_monotonic_time() / 1000 < until;
    }

    _shouldHoldWindow(window) {
        const title = window.get_title();
        return shouldHoldWindowUntilRestored(
            title, !!title && !!this._savedState?.[title]);
    }

    _windowActor(window) {
        return window.get_compositor_private?.()
            ?? window.get_actor?.()
            ?? null;
    }

    // Keep a freshly created note window invisible until its saved
    // position has been reapplied, so it never paints at the
    // compositor's default placement and then jumps. Both hiding
    // and opacity are set: the shell may re-show the actor when the
    // window maps, but the zero opacity still keeps it unseen.
    _ensureWindowHidden(window) {
        const actor = this._windowActor(window);
        if (actor) {
            actor.visible = false;
            actor.opacity = 0;
        }
    }

    _hideWindow(window, enrollBarrier = false) {
        if (!this._heldHiddenWindows)
            return;
        const alreadyHeld = this._heldHiddenWindows.has(window);
        this._heldHiddenWindows.add(window);
        this._ensureWindowHidden(window);
        if (enrollBarrier)
            this._enrollBarrier(window);
        if (alreadyHeld)
            return;
        this._log(`holding hidden until restored: "${window.get_title() || '(no title yet)'}"`);
        // Safety net: a held window must always be shown eventually,
        // even if its title/restore never settles.
        this._later(HOLD_TIMEOUT_MS, () => this._revealWindow(window));
    }

    // Startup barrier: held windows are not revealed one by one as
    // each lands, but together once every pending window's rect
    // matches its saved target (or the barrier deadline passes).
    // That is the "nothing shows until everything is in place, then
    // all notes appear at once" sync point.
    _enrollBarrier(window) {
        if (!this._barrierPending)
            return;
        if (this._barrierPending.size === 0) {
            const generation = ++this._barrierGeneration;
            this._later(BARRIER_TIMEOUT_MS, () => {
                if (this._barrierGeneration === generation)
                    this._revealBarrier();
            });
        }
        this._barrierPending.add(window);
    }

    _markHeldMatched(window) {
        if (!this._barrierPending?.has(window)) {
            this._revealWindow(window);
            return;
        }
        this._barrierMatched?.add(window);
        if ([...this._barrierPending].every((w) => this._barrierMatched.has(w)))
            this._revealBarrier();
    }

    _revealBarrier() {
        if (!this._barrierPending?.size)
            return;
        const windows = [...this._barrierPending];
        this._barrierPending.clear();
        this._barrierMatched?.clear();
        this._log(`revealing ${windows.length} held window(s) together`);
        for (const window of windows)
            this._revealWindow(window);
    }

    _revealWindow(window, fade = true) {
        if (!this._heldHiddenWindows?.delete(window))
            return;
        this._heldRevealGeneration?.delete(window);
        this._barrierPending?.delete(window);
        this._barrierMatched?.delete(window);
        const actor = this._windowActor(window);
        if (!actor)
            return;
        this._log(`revealing window: "${window.get_title() || '(no title yet)'}"`);
        actor.visible = true;
        if (!fade || typeof actor.save_easing_state !== 'function') {
            actor.opacity = 255;
            return;
        }
        actor.opacity = 0;
        actor.save_easing_state();
        actor.set_easing_duration(REVEAL_FADE_MS);
        actor.set_opacity(255);
        actor.restore_easing_state();
    }

    // Stop tracking a window entirely (reveal it first if it is
    // still held hidden): used when a window tracked while its
    // title was still unknown turns out not to be a note (see the
    // Preferences branch in _onHeldTitleChanged).
    _untrackWindow(window) {
        if (this._heldHiddenWindows?.has(window))
            this._revealWindow(window, false);
        const signals = this._trackedWindows?.get(window);
        if (signals)
            this._disconnectWindow(window, signals);
        this._trackedWindows?.delete(window);
        this._restoreGraceUntil?.delete(window);
        const title = window.get_title();
        if (title)
            this._restoredTitles?.delete(title);
        if (this._snapDrag?.window === window)
            this._teardownSnapDrag();
    }

    // The title (and with it, the saved entry) may only arrive after
    // creation. Once it is known that no restore is needed, show the
    // window at its default placement right away; if a restore is
    // needed, stay hidden, join the reveal barrier, and move now.
    _onHeldTitleChanged(window) {
        // The window was tracked while titleless; now that its title
        // is known to be the Preferences window (not a note), stop
        // tracking it instead of holding/restoring it — holding it
        // hid the window after its first paint and faded it back
        // in, i.e. the open blinked. Reveal without a fade.
        if (isPreferencesWindowTitle(window.get_title())) {
            this._untrackWindow(window);
            return;
        }
        if (!this._heldHiddenWindows?.has(window))
            return;
        if (!this._shouldHoldWindow(window)) {
            this._revealWindow(window, false);
            return;
        }
        this._ensureWindowHidden(window);
        this._enrollBarrier(window);
        try {
            this._attemptRestore(window);
        } catch (e) {
            this._log(`restore on title arrival failed: ${e}`);
        }
    }

    // Once a hidden restore move has been issued, wait until the
    // frame rect actually matches the target, then hand the window
    // to the reveal barrier (all held windows appear together). If
    // the move does not stick, stop polling and stay hidden: the
    // verify retries re-attempt the move (still hidden) and
    // reschedule this check, and the barrier/hold timeouts reveal
    // anyway.
    _scheduleHeldReveal(window, target) {
        const generation = (this._heldRevealGeneration?.get(window) ?? 0) + 1;
        this._heldRevealGeneration?.set(window, generation);
        let attempts = 0;
        const check = () => {
            if (this._heldRevealGeneration?.get(window) !== generation)
                return;
            if (!this._trackedWindows?.has(window)
                || !this._heldHiddenWindows?.has(window))
                return;
            // The actor may only have appeared (or been re-shown by
            // the shell on map) since the window was first hidden.
            this._ensureWindowHidden(window);
            attempts++;
            let rect = null;
            try {
                rect = window.get_frame_rect();
            } catch (e) {
                this._log(`frame rect unavailable: ${e}`);
            }
            if (rect && rectsMatch(rect, target)) {
                this._markHeldMatched(window);
                return;
            }
            if (attempts < HOLD_MAX_POLLS)
                this._later(HOLD_POLL_MS, check);
        };
        this._later(HOLD_POLL_MS, check);
    }

    // Run a restore attempt; if it moved a held-hidden window,
    // arrange for it to be faded in once the move has taken effect.
    // Verify retries never move an already-revealed window: visible
    // re-moves seconds after startup are exactly the "notes keep
    // moving around" symptom. Placement is confirmed by the reveal
    // poll before anything is shown; after that, the position is
    // left alone (the user, the client, or the next save wins).
    _attemptRestore(window, isRetry = false) {
        if (isRetry && !this._heldHiddenWindows?.has(window))
            return null;
        let target = this._restoreWindow(window, isRetry);
        if (!target && !isRetry && this._heldHiddenWindows?.has(window)) {
            // The immediate attempt at creation can be overridden by
            // the initial client/compositor placement (which lands
            // after window creation). While still hidden, reapply
            // via the retry path (a no-op if the rect already matches).
            target = this._restoreWindow(window, true);
        }
        if (target && this._heldHiddenWindows?.has(window))
            this._scheduleHeldReveal(window, target);
        return target;
    }

    _onStickyWindowCreated(window, allowHold = false) {
        if (this._trackedWindows.has(window))
            return;
        // Only real note windows are tracked. GTK popovers/menus and
        // other auxiliary windows share the app's wm-class and its
        // "Sticky Notes" title, so tracking them would move them to
        // (and save them under) the all-notes window's saved entry.
        if (window.get_window_type() !== Meta.WindowType.NORMAL)
            return;
        this._removeWmClassWatcher(window);

        // The Preferences window is an app window, not a note.
        // Tracking it held it hidden until "restored" to its saved
        // rect and then faded it in, so opening Preferences visibly
        // blinked (flash, hide, fade-in). Leave it at the
        // compositor's default placement. (A Preferences window
        // whose title had not arrived yet is untracked when the
        // title lands — see _onHeldTitleChanged.)
        if (isPreferencesWindowTitle(window.get_title())) {
            this._log('ignoring preferences window (not a note)');
            return;
        }

        this._log(`tracking window: "${window.get_title() || '(no title yet)'}"`);
        this._beginRestoreGrace(window);
        // Windows that already exist when the extension is enabled
        // are on screen already; hiding them now would just make
        // them vanish and fade back. Only windows created from now
        // on are held hidden until restored.
        if (allowHold && this._shouldHoldWindow(window)) {
            this._hideWindow(window, true);
            // Move now, while still unseen, instead of waiting out
            // the settle delay: on X11 the actor may be re-shown by
            // the shell on map, and a window already at its saved
            // rect then never visibly jumps. The scheduled restore
            // remains as the settle/retry path.
            try {
                this._attemptRestore(window);
            } catch (e) {
                this._log(`immediate restore failed (scheduled retry follows): ${e}`);
            }
        }
        this._scheduleRestore(window);

        const signals = [
            window.connect('position-changed', () => this._queueSave()),
            window.connect('size-changed', () => this._queueSave()),
            window.connect('notify::title', () => this._onHeldTitleChanged(window)),
            window.connect('unmanaging', () => {
                const closingTitle = window.get_title();
                this._log(`unmanaging: "${closingTitle}"`);
                this._saveWindowPosition(window);
                this._writeState(this._savedState);
                if (closingTitle)
                    this._restoredTitles.delete(closingTitle);
                this._disconnectWindow(window, signals);
                if (this._snapDrag?.window === window)
                    this._teardownSnapDrag();
                this._trackedWindows.delete(window);
                this._restoreGraceUntil.delete(window);
                this._heldHiddenWindows?.delete(window);
                this._heldRevealGeneration?.delete(window);
                this._barrierPending?.delete(window);
                this._barrierMatched?.delete(window);
            }),
        ];
        this._trackedWindows.set(window, signals);
    }

    _queueSave() {
        if (this._saveDebounceId)
            GLib.source_remove(this._saveDebounceId);
        this._saveDebounceId = GLib.timeout_add(
            GLib.PRIORITY_DEFAULT, SAVE_DEBOUNCE_MS, () => {
                this._saveAllPositions();
                this._saveDebounceId = 0;
                return GLib.SOURCE_REMOVE;
            });
    }

    _scheduleRestore(window) {
        this._later(RESTORE_DELAY_MS, () => {
            try {
                this._attemptRestore(window);
            } catch (e) {
                this._log(`restore failed (will keep learned position): ${e}`);
            }
        });
    }

    _scheduleVerifyRestore(window, attempt) {
        const delay = RESTORE_VERIFY_DELAYS_MS[attempt];
        if (delay === undefined)
            return;
        this._later(delay, () => {
            try {
                this._attemptRestore(window, true);
            } catch (e) {
                this._log(`verify-restore failed: ${e}`);
            }
            if (this._trackedWindows.has(window))
                this._scheduleVerifyRestore(window, attempt + 1);
        });
    }

    _restoreWindow(window, isRetry = false) {
        const title = window.get_title();
        this._log(`restoreWindow(retry=${isRetry}): title="${title || '(null)'}"`);
        if (!title) {
            if (!isRetry && this._isInRestoreGrace(window))
                this._scheduleRestore(window);
            return;
        }
        // All-notes and empty-note windows keep the compositor's
        // default placement instead of a restored position (see
        // isDefaultPlacementWindowTitle). This also stops the hidden
        // client-leader window (same title as the all-notes window)
        // from claiming that title's restore slot ahead of the real
        // window, which left it stranded at the default spot.
        if (isDefaultPlacementWindowTitle(title)) {
            this._log('  default-placement window: keeping default placement, not restoring');
            return;
        }
        if (!isRetry && this._restoredTitles.has(title))
            return;

        const saved = this._savedState[title];
        if (!saved) {
            this._log(`  no saved state for "${title}"`);
            return;
        }

        const target = this._computeTargetRect(saved);

        if (isRetry) {
            if (!this._retryNeedsReapply(window, target))
                return;
        } else {
            this._log(`  restoring to x=${target.x} y=${target.y} w=${target.width} h=${target.height}`);
        }

        if (window.get_maximized())
            window.unmaximize(Meta.MaximizeFlags.BOTH);
        window.move_resize_frame(
            false, target.x, target.y, target.width, target.height);

        if (!isRetry) {
            this._restoredTitles.add(title);
            this._scheduleVerifyRestore(window, 0);
        }
        return target;
    }

    _retryNeedsReapply(window, target) {
        if (typeof window.is_grabbed === 'function' && window.is_grabbed()) {
            this._log('  window grabbed by user, skipping retry');
            return false;
        }
        const rect = window.get_frame_rect();
        if (rectsMatch(rect, target))
            return false;
        this._log(`  rect mismatch (current ${rect.x},${rect.y} ${rect.width}x${rect.height} ≠ target ${target.x},${target.y} ${target.width}x${target.height}), reapplying`);
        return true;
    }

    _computeTargetRect(saved) {
        const raw = rectOf(saved);
        if (!saved.monitor || !saved.relative)
            return raw;

        const targetIdx = resolveMonitorIndex(
            saved.monitor, this._buildMonitorsList(),
            global.display.get_primary_monitor());
        const ws = global.workspace_manager.get_active_workspace();
        const wa = ws ? ws.get_work_area_for_monitor(targetIdx) : null;
        if (!wa || wa.width <= 0 || wa.height <= 0)
            return raw;

        this._log(`  monitor ${targetIdx} workArea=(${wa.x},${wa.y} ${wa.width}x${wa.height})`);
        return rectFromRelative(saved.relative, wa) ?? raw;
    }

    _saveWindowPosition(window) {
        if (this._suppressPositionSaves) {
            this._log('save suppressed: data file switch pending restart');
            return;
        }
        const title = window.get_title();
        if (!title)
            return;
        // Never persist a position for default-placement windows
        // (all-notes, empty notes, Preferences, and the same-titled
        // client-leader/popover windows): nothing restores them,
        // and a transient window closing after its restore grace
        // would otherwise overwrite the shared title's entry with
        // its own rect — dropping the all-notes window onto a note,
        // or making the next new empty note jump to this one's spot.
        if (isDefaultPlacementWindowTitle(title))
            return;
        if (this._isInRestoreGrace(window)) {
            this._log(`save suppressed during restore grace: "${title}"`);
            return;
        }

        const rect = window.get_frame_rect();
        const entry = rectOf(rect);
        const extra = this._monitorEntryForWindow(window, rect);
        if (extra)
            Object.assign(entry, extra);

        this._savedState[title] = entry;
    }

    _monitorEntryForWindow(window, rect) {
        const monitorIndex = window.get_monitor();
        if (monitorIndex < 0)
            return null;

        const ws = global.workspace_manager.get_active_workspace();
        const wa = ws ? ws.get_work_area_for_monitor(monitorIndex) : null;
        if (!wa || wa.width <= 0 || wa.height <= 0)
            return null;

        const connector = this._getConnectorForMonitor(monitorIndex);
        const info = connector ? this._monitorTopology?.get(connector) : null;
        const geom = global.display.get_monitor_geometry(monitorIndex);
        return {
            monitor: {
                connector: connector || null,
                model: info ? info.model : null,
                isPrimary: info
                    ? info.isPrimary
                    : monitorIndex === global.display.get_primary_monitor(),
                geometry: geom ? rectOf(geom) : null,
                workArea: rectOf(wa),
            },
            relative: computeRelative(rect, wa),
        };
    }

    _revealAllHeldWindows() {
        if (!this._heldHiddenWindows)
            return;
        for (const window of this._heldHiddenWindows) {
            try {
                const actor = this._windowActor(window);
                if (actor) {
                    actor.visible = true;
                    actor.opacity = 255;
                }
            } catch (e) {
                this._log(`failed to reveal held window on disable: ${e}`);
            }
        }
        this._heldHiddenWindows.clear();
        this._heldRevealGeneration?.clear();
        this._barrierPending?.clear();
        this._barrierMatched?.clear();
    }

    _saveAllPositions() {
        if (!this._savedState)
            return;
        const windows = this._getStickyWindows();
        this._log(`saveAllPositions: ${windows.length} windows`);
        for (const w of windows) {
            try {
                this._saveWindowPosition(w);
            } catch (e) {
                this._log(`save position failed on disable: ${e}`);
            }
        }
        this._writeState(this._savedState);
    }

    // --- Snap-to-notes (tiling stickiness + alignment guides) ----------------

    _refreshSnapSettings() {
        if (!this._snapGioSettings)
            return;
        try {
            this._snapSettings.enabled = this._snapGioSettings.get_boolean('snap-to-notes');
        } catch (e) {
            this._log(`snap-to-notes unreadable, keeping default: ${e}`);
        }
        try {
            this._snapSettings.gap = this._snapGioSettings.get_int('snap-gap');
        } catch (e) {
            this._log(`snap-gap unreadable, keeping default: ${e}`);
        }
    }

    _loadSnapSettings() {
        try {
            this._snapGioSettings = Gio.Settings.new(SNAP_SETTINGS_ID);
        } catch (e) {
            // App schema not installed (extension-only install): keep the
            // built-in defaults (enabled, gap 0) for the session.
            this._log(`snap settings schema unavailable, using defaults: ${e}`);
            this._snapGioSettings = null;
            return;
        }
        this._refreshSnapSettings();
        this._snapSettingsIds = [
            this._snapGioSettings.connect('changed::snap-to-notes',
                () => this._refreshSnapSettings()),
            this._snapGioSettings.connect('changed::snap-gap',
                () => this._refreshSnapSettings()),
            this._snapGioSettings.connect('changed::arrange-request',
                () => this._onArrangeRequested()),
            this._snapGioSettings.connect('changed::data-file-path',
                () => this._onDataFilePathChanged()),
            this._snapGioSettings.connect('changed::data-file-switch-pending',
                () => this._onSwitchPendingChanged()),
        ];
    }

    // --- Shared single-file data store ---------------------------------------
    //
    // With the app's `data-file-path` setting non-empty, window positions
    // live in that file's windowPositions section instead of the legacy
    // window-state.json. The path is the bootstrap pointer kept in dconf
    // (see app/src/store.ts); a leading ~/ is expanded like the app does,
    // and a folder path resolves to sticky-notes.json inside it.

    _sharedDataFile() {
        if (!this._snapGioSettings)
            return null;
        try {
            const raw = (this._snapGioSettings.get_string('data-file-path') || '').trim();
            if (!raw)
                return null;
            const expanded = raw === '~'
                ? GLib.get_home_dir()
                : raw.startsWith('~/')
                    ? GLib.build_filenamev([GLib.get_home_dir(), raw.slice(2)])
                    : raw;
            const file = Gio.File.new_for_path(expanded);
            let isDirectory = raw.endsWith('/');
            if (!isDirectory) {
                try {
                    isDirectory = file.query_file_type(
                        Gio.FileQueryInfoFlags.NONE, null) === Gio.FileType.DIRECTORY;
                } catch (e) {
                    this._log(`data-file-path type check failed: ${e}`);
                }
            }
            return Gio.File.new_for_path(resolveDataPath(expanded, isDirectory));
        } catch (e) {
            this._log(`data-file-path unreadable, using legacy state file: ${e}`);
            return null;
        }
    }

    _readSwitchPending() {
        try {
            return !!this._snapGioSettings?.get_boolean('data-file-switch-pending');
        } catch (e) {
            this._log(`data-file-switch-pending unreadable: ${e}`);
            return false;
        }
    }

    // Handshake from Preferences (see _onDataFilePathChanged): while a
    // switch to an *existing* data file awaits the app restart, saving the
    // current (pre-restart) window rects would overwrite the restore
    // source's saved positions on shutdown. The app clears the flag at
    // startup, which lifts the suppression here.
    _onSwitchPendingChanged() {
        const pending = this._readSwitchPending();
        if (pending === this._suppressPositionSaves)
            return;
        this._suppressPositionSaves = pending;
        this._log(`position saves ${pending ? 'suppressed' : 'resumed'} (data file switch pending)`);
    }

    // The app changed the configured data file (Preferences → Data). Reload
    // positions from the new target immediately: _loadState otherwise runs
    // only at enable(), and a stale in-memory state would overwrite the new
    // file's positions on the next debounced save. Already-visible windows
    // are not moved; the new positions apply from the next app launch.
    _onDataFilePathChanged() {
        if (!this._trackedWindows || !this._savedState)
            return;
        const shared = this._sharedDataFile();
        const prevPath = this._sharedFile?.get_path() ?? null;
        const nextPath = shared?.get_path() ?? null;
        if (prevPath === nextPath)
            return;
        this._sharedFile = shared;
        this._stateFile = shared ?? this._legacyStateFile;
        this._suppressPositionSaves = this._readSwitchPending();
        this._revealAllHeldWindows();
        this._restoredTitles?.clear();
        this._savedState = this._loadState();
        this._log(`data file changed -> ${nextPath ?? '(legacy window-state.json)'}`
            + `; loaded ${Object.keys(this._savedState).length} saved positions`);
    }

    // --- Arrange all notes ----------------------------------------------------
    //
    // The app (which can measure note text but, on Wayland, cannot move
    // windows) writes each open note's natural fit-text size to the
    // `arrange-data` setting and bumps `arrange-request`; this handler
    // lays the notes out centred on the primary monitor and moves them,
    // then echoes the request id in `arrange-handled` so the app can
    // tell "extension present" apart from "no extension installed".
    _onArrangeRequested() {
        const settings = this._snapGioSettings;
        if (!settings || !this._trackedWindows)
            return;
        let requestId;
        try {
            requestId = settings.get_int('arrange-request');
        } catch (e) {
            this._log(`arrange-request unreadable: ${e}`);
            return;
        }
        try {
            this._applyArrange(settings, requestId);
        } catch (e) {
            this._log(`arrange failed: ${e}`);
        }
        // Echo even when nothing matched or the payload was unusable:
        // the echo only certifies the extension is alive.
        try {
            settings.set_int('arrange-handled', requestId);
        } catch (e) {
            this._log(`arrange-handled echo failed: ${e}`);
        }
    }

    _applyArrange(settings, requestId) {
        let entries;
        try {
            entries = JSON.parse(settings.get_string('arrange-data') || '[]');
        } catch (e) {
            this._log(`arrange payload unreadable: ${e}`);
            return;
        }
        if (!Array.isArray(entries))
            return;
        // Keep only well-formed entries: sizes must not propagate
        // NaN/undefined geometry into move_resize_frame (see _loadState).
        const sizes = entries
            .filter(e => e && typeof e.title === 'string'
                && Number.isFinite(e.width) && Number.isFinite(e.height)
                && e.width > 0 && e.height > 0)
            .map(e => ({title: e.title, width: e.width, height: e.height}));
        if (sizes.length === 0)
            return;

        const ws = global.workspace_manager.get_active_workspace();
        const primary = global.display.get_primary_monitor();
        const wa = ws ? ws.get_work_area_for_monitor(primary) : null;
        if (!wa || wa.width <= 0 || wa.height <= 0)
            return;

        const candidates = this._getStickyWindows().filter(w =>
            w.get_title() !== ALL_NOTES_WINDOW_TITLE
            && (!ws || w.get_workspace() === ws)
            && !this._heldHiddenWindows?.has(w)
            && !(typeof w.is_grabbed === 'function' && w.is_grabbed()));

        // Match payload entries (store order) to windows by title —
        // the only identity the extension has (see README limitations).
        // Duplicate titles consume queued windows in payload order.
        const used = new Set();
        const matched = [];
        for (const entry of sizes) {
            const win = candidates.find(w =>
                !used.has(w) && w.get_title() === entry.title);
            if (!win)
                continue;
            used.add(win);
            matched.push({window: win, size: entry});
        }
        if (matched.length === 0)
            return;

        const effective = matched.map(m => ({width: m.size.width, height: m.size.height}));
        this._arrangePass(matched, effective, rectOf(wa), requestId, 0);
    }

    // One arrange pass: lay out at the effective sizes and move every
    // window, then (unless this was the last verification attempt)
    // schedule a read-back of the actual frame rects. Mutter enforces
    // each window's minimum size, which can exceed the size the app
    // measured (its headerbar buttons alone forced 206px where 144px
    // was requested) — laying out at the requested size then overlaps
    // neighbours. If any window actually grew past the laid-out rect,
    // re-layout with the learned sizes so the final placement never
    // overlaps. Growth is judged against the laid-out rect, not the
    // natural size: the layout stretches short notes to their row
    // height, and that deliberate stretch must not be relearned as a
    // new natural height (it would feed back into the next layout).
    _arrangePass(matched, effective, workArea, requestId, attempt) {
        const rects = computeArrangeLayout(
            effective, workArea, this._snapSettings.gap);
        if (rects.length !== matched.length)
            return;

        matched.forEach(({window}, i) => {
            const rect = rects[i];
            try {
                if (window.get_maximized?.())
                    window.unmaximize(Meta.MaximizeFlags.BOTH);
                this._log(`arrange(pass ${attempt}): "${window.get_title() || ''}"`
                    + ` -> x=${rect.x} y=${rect.y} w=${rect.width} h=${rect.height}`);
                window.move_resize_frame(false, rect.x, rect.y,
                    rect.width, rect.height);
            } catch (e) {
                this._log(`arrange move failed: ${e}`);
            }
        });
        // position-changed/size-changed handlers persist the new layout.
        this._queueSave();

        if (attempt >= ARRANGE_VERIFY_MAX)
            return;
        this._later(ARRANGE_VERIFY_MS, () => {
            if (!this._trackedWindows || !this._snapGioSettings)
                return;
            // A newer request supersedes this verification chain.
            try {
                if (this._snapGioSettings.get_int('arrange-request') !== requestId)
                    return;
            } catch (e) {
                this._log(`arrange verify request check failed: ${e}`);
                return;
            }
            const still = [];
            const learned = [];
            let grew = false;
            matched.forEach((m, i) => {
                if (!this._trackedWindows.has(m.window))
                    return;
                const eff = {...effective[i]};
                try {
                    const actual = m.window.get_frame_rect();
                    // rects[i] is what this pass asked Mutter for (row
                    // stretch included); only growth past it is enforced
                    // minimum size to relearn, at the natural size.
                    if (actual.width > rects[i].width) {
                        eff.width = actual.width;
                        grew = true;
                    }
                    if (actual.height > rects[i].height) {
                        eff.height = actual.height;
                        grew = true;
                    }
                } catch (e) {
                    this._log(`arrange verify frame rect unavailable: ${e}`);
                }
                still.push(m);
                learned.push(eff);
            });
            if (!grew || still.length === 0)
                return;
            this._log(`arrange: window(s) grew past requested size, re-laying out (pass ${attempt + 1})`);
            this._arrangePass(still, learned, workArea, requestId, attempt + 1);
        });
    }

    _decodeSnapGrabOp(grabOp) {
        const op = (grabOp ?? 0) & ~SNAP_UNCONSTRAINED_FLAG;
        const ops = Meta.GrabOp;
        if (op === ops.MOVING || op === ops.KEYBOARD_MOVING)
            return {mode: 'move', edges: {x: null, y: null}};
        // Keyboard resize (Alt+F8) always *begins* as KEYBOARD_RESIZING_UNKNOWN;
        // Mutter picks the direction internally on the first arrow key and
        // emits no new grab-op-begin, so the dragged edges are inferred per
        // tick from frame changes instead (see _snapTick). The directional
        // KEYBOARD_RESIZING_* ops are kept for completeness.
        if (op === ops.KEYBOARD_RESIZING_UNKNOWN)
            return {mode: 'resize', edges: {x: null, y: null}, keyboardResize: true};
        for (const [suffix, edges] of Object.entries(RESIZE_EDGE_BY_SUFFIX)) {
            if (op === ops[`RESIZING_${suffix}`] || op === ops[`KEYBOARD_RESIZING_${suffix}`])
                return {mode: 'resize', edges};
        }
        return null;
    }

    // Which resize edges moved between two frame rects (keyboard resize).
    _inferResizedEdges(prev, curr) {
        if (!prev || !curr)
            return {x: null, y: null};
        return {
            x: curr.x !== prev.x ? 'start'
                : (curr.x + curr.width !== prev.x + prev.width ? 'end' : null),
            y: curr.y !== prev.y ? 'start'
                : (curr.y + curr.height !== prev.y + prev.height ? 'end' : null),
        };
    }

    _isSnapEligibleWindow(window) {
        if (!window || !this._trackedWindows?.has(window)
            || window.get_window_type() !== Meta.WindowType.NORMAL)
            return false;
        // The all-notes list window is not a note: never snap it or to it.
        if (window.get_title() === ALL_NOTES_WINDOW_TITLE)
            return false;
        // Nor is the Preferences window (untracked, but be explicit).
        if (isPreferencesWindowTitle(window.get_title()))
            return false;
        if (window.get_maximized?.())
            return false;
        if (this._isInRestoreGrace(window) || this._heldHiddenWindows?.has(window))
            return false;
        return true;
    }

    _onSnapGrabBegin(window, grabOp) {
        if (this._snapDrag || !this._snapSettings?.enabled)
            return;
        const decoded = this._decodeSnapGrabOp(grabOp);
        if (!decoded || !this._isSnapEligibleWindow(window))
            return;
        let startRect = null;
        try {
            const r = rectOf(window.get_frame_rect());
            if (r.width > 0 && r.height > 0
                && [r.x, r.y, r.width, r.height].every(Number.isFinite))
                startRect = r;
        } catch (e) {
            this._log(`snap grab-start rect unavailable: ${e}`);
        }
        const drag = {
            window,
            mode: decoded.mode,
            edges: decoded.edges,
            keyboardResize: !!decoded.keyboardResize,
            // Grab-start frame: drop snap is skipped when the window ends
            // where it started (click without moving, or Esc-cancel, both of
            // which report the start rect at grab-op-end).
            startRect,
            lastFrame: startRect,
            active: {x: null, y: null},
            result: null,
            pollId: 0,
        };
        this._snapDrag = drag;
        this._log(`snap drag begin: "${window.get_title() || '(no title)'}" mode=${drag.mode}`);
        drag.pollId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, SNAP_POLL_MS, () => {
            if (this._snapDrag !== drag)
                return GLib.SOURCE_REMOVE;
            if (!this._snapTick())
                return GLib.SOURCE_REMOVE;
            return GLib.SOURCE_CONTINUE;
        });
        this._snapTick();
    }

    _onSnapGrabEnd(window, _grabOp) {
        const drag = this._snapDrag;
        if (!drag)
            return;
        const applies = window === drag.window
            && this._snapSettings?.enabled
            && !this._snapCtrlHeld()
            && this._trackedWindows?.has(window);
        this._teardownSnapDrag();
        if (!applies)
            return;
        try {
            const frame = rectOf(window.get_frame_rect());
            if (!Number.isFinite(frame.x) || frame.width <= 0 || frame.height <= 0)
                return;
            // Click without moving, or Esc-cancelled grab (Mutter restores
            // the grab-start rect): never shift a note the user did not move.
            if (drag.startRect && rectsMatch(frame, drag.startRect, 0))
                return;
            const {rects, workArea} = this._snapTargetsFor(window);
            const result = computeSnap(frame, {
                rects, workArea, gap: this._snapSettings.gap,
                mode: drag.mode, resizeEdges: drag.edges, active: drag.active,
            });
            if ((result.snapped.x || result.snapped.y)
                && !rectsMatch(frame, result.rect, 0)) {
                this._log(`snap on drop: "${window.get_title() || ''}"`
                    + ` -> x=${result.rect.x} y=${result.rect.y}`
                    + ` w=${result.rect.width} h=${result.rect.height}`);
                window.move_resize_frame(false, result.rect.x, result.rect.y,
                    result.rect.width, result.rect.height);
            }
        } catch (e) {
            this._log(`snap on drop failed: ${e}`);
        }
    }

    _teardownSnapDrag() {
        if (this._snapDrag?.pollId)
            GLib.source_remove(this._snapDrag.pollId);
        this._snapDrag = null;
        this._hideSnapOverlay();
    }

    _snapCtrlHeld() {
        try {
            const [, , state] = global.get_pointer();
            return !!(state & Clutter.ModifierType.CONTROL_MASK);
        } catch (e) {
            return false;
        }
    }

    _snapTargetsFor(window) {
        const rects = [];
        const monitor = window.get_monitor();
        const ws = global.workspace_manager.get_active_workspace();
        for (const w of this._trackedWindows?.keys() ?? []) {
            // Same eligibility as the dragged window (tracked NORMAL note,
            // not all-notes/maximized/held/restoring), plus same-monitor /
            // same-workspace placement for the target set.
            if (w === window || w.minimized
                || !this._isSnapEligibleWindow(w)
                || w.get_monitor() !== monitor
                || (ws && w.get_workspace() !== ws))
                continue;
            try {
                const r = rectOf(w.get_frame_rect());
                if (r.width > 0 && r.height > 0
                    && [r.x, r.y, r.width, r.height].every(Number.isFinite))
                    rects.push(r);
            } catch (e) {
                this._log(`snap target rect unavailable: ${e}`);
            }
        }
        let workArea = null;
        try {
            const wa = ws?.get_work_area_for_monitor(monitor);
            if (wa && wa.width > 0 && wa.height > 0)
                workArea = rectOf(wa);
        } catch (e) {
            this._log(`snap work area unavailable: ${e}`);
        }
        return {rects, workArea};
    }

    // One poll tick. Returns false when the drag is over (window gone), which
    // stops the poll source; grab-op-end remains the normal teardown path.
    _snapTick() {
        const drag = this._snapDrag;
        if (!drag)
            return false;
        const {window} = drag;
        if (!this._trackedWindows?.has(window)) {
            this._teardownSnapDrag();
            return false;
        }
        if (this._snapCtrlHeld()) {
            drag.result = null;
            drag.active = {x: null, y: null};
            this._hideSnapOverlay();
            return true;
        }
        let frame = null;
        try {
            frame = rectOf(window.get_frame_rect());
        } catch (e) {
            this._log(`snap frame rect unavailable: ${e}`);
            return true;
        }
        if (!frame || frame.width <= 0 || frame.height <= 0
            || ![frame.x, frame.y, frame.width, frame.height].every(Number.isFinite))
            return true;
        if (drag.keyboardResize) {
            // Direction is chosen internally by Mutter after grab-begin;
            // accumulate whichever edges have moved since the last tick.
            const inferred = this._inferResizedEdges(drag.lastFrame, frame);
            if (inferred.x)
                drag.edges.x = inferred.x;
            if (inferred.y)
                drag.edges.y = inferred.y;
        }
        drag.lastFrame = frame;
        const {rects, workArea} = this._snapTargetsFor(window);
        const result = computeSnap(frame, {
            rects, workArea, gap: this._snapSettings.gap,
            mode: drag.mode, resizeEdges: drag.edges, active: drag.active,
        });
        drag.result = result;
        drag.active = result.active;
        this._showSnapOverlay(result);
        return true;
    }

    _ensureSnapOverlay() {
        if (this._snapOverlay)
            return this._snapOverlay;
        const makeBin = style => {
            const actor = new St.Bin({reactive: false, style});
            actor.visible = false;
            global.stage.add_child(actor);
            return actor;
        };
        const overlay = {
            // One guide per axis at most (computeSnap guarantees this).
            lines: [makeBin(GUIDE_LINE_STYLE), makeBin(GUIDE_LINE_STYLE)],
            // Two spacing bands per axis at most.
            bands: [makeBin(GUIDE_BAND_STYLE), makeBin(GUIDE_BAND_STYLE),
                makeBin(GUIDE_BAND_STYLE), makeBin(GUIDE_BAND_STYLE)],
            labels: [],
        };
        for (let i = 0; i < 4; i++) {
            const label = new St.Label({reactive: false, style: GUIDE_LABEL_STYLE});
            label.visible = false;
            global.stage.add_child(label);
            overlay.labels.push(label);
        }
        this._snapOverlay = overlay;
        return overlay;
    }

    _placeSnapActor(actor, x, y, width, height) {
        if (width <= 0 || height <= 0) {
            actor.visible = false;
            return;
        }
        actor.set_position(Math.round(x), Math.round(y));
        actor.set_size(Math.round(width), Math.round(height));
        actor.visible = true;
        // raise_top() was removed with the Clutter.Container API (GNOME 46);
        // set_child_above_sibling with a null sibling puts the actor last
        // (topmost) among the stage's children, above all window actors.
        global.stage.set_child_above_sibling(actor, null);
    }

    _showSnapOverlay(result) {
        const overlay = this._ensureSnapOverlay();
        for (const actor of [...overlay.lines, ...overlay.bands, ...overlay.labels])
            actor.visible = false;

        result.guides.forEach((g, i) => {
            const actor = overlay.lines[i];
            if (!actor)
                return;
            if (g.orientation === 'v')
                this._placeSnapActor(actor, g.at - GUIDE_THICKNESS_PX / 2, g.from,
                    GUIDE_THICKNESS_PX, g.to - g.from);
            else
                this._placeSnapActor(actor, g.from, g.at - GUIDE_THICKNESS_PX / 2,
                    g.to - g.from, GUIDE_THICKNESS_PX);
        });

        const snapped = result.rect;
        result.bands.forEach((b, i) => {
            const actor = overlay.bands[i];
            const label = overlay.labels[i];
            if (!actor || !label)
                return;
            let x, y, w, h;
            if (b.orientation === 'v') {
                x = b.from; y = snapped.y; w = b.to - b.from; h = snapped.height;
            } else {
                x = snapped.x; y = b.from; w = snapped.width; h = b.to - b.from;
            }
            this._placeSnapActor(actor, x, y, w, h);
            label.text = b.label;
            let labelW = (b.label.length * 7) + 16;
            try {
                const [, natural] = label.get_preferred_width(-1);
                if (natural > 0)
                    labelW = natural;
            } catch (e) {
                // Fall back to the width estimate above.
            }
            const labelH = 18;
            this._placeSnapActor(label,
                x + (w - labelW) / 2, y + (h - labelH) / 2, labelW, labelH);
        });
    }

    _hideSnapOverlay() {
        if (!this._snapOverlay)
            return;
        for (const actor of [...this._snapOverlay.lines, ...this._snapOverlay.bands,
            ...this._snapOverlay.labels])
            actor.visible = false;
    }

    _destroySnapOverlay() {
        if (!this._snapOverlay)
            return;
        for (const actor of [...this._snapOverlay.lines, ...this._snapOverlay.bands,
            ...this._snapOverlay.labels]) {
            try {
                actor.destroy();
            } catch (e) {
                this._log(`snap overlay destroy ignored: ${e}`);
            }
        }
        this._snapOverlay = null;
    }

    _loadState() {
        if (this._sharedFile) {
            try {
                const [ok, contents] = this._sharedFile.load_contents(null);
                if (!ok)
                    return {};
                const parsed = parseDataFile(
                    new TextDecoder('utf-8').decode(contents));
                if (!parsed.ok) {
                    this._log(`ignoring unreadable data file: ${parsed.error}`);
                    return {};
                }
                return extractPositions(parsed.data);
            } catch (e) {
                this._log(`ignoring unreadable data file: ${e}`);
            }
            return {};
        }

        try {
            const [ok, contents] = this._stateFile.load_contents(null);
            if (!ok)
                return {};
            const parsed = JSON.parse(new TextDecoder('utf-8').decode(contents));
            if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed))
                return {};
            // Keep only well-formed rects: a corrupt/tampered entry must
            // not propagate NaN/undefined geometry into move_resize_frame.
            // Default-placement windows' entries (all-notes, empty
            // notes) are dropped too: they are never restored or
            // re-saved (see _restoreWindow), so keeping them would
            // only leave stale rects behind in the state file.
            return sanitizePositions(parsed);
        } catch (e) {
            this._log(`ignoring unreadable state file: ${e}`);
        }
        return {};
    }

    _writeState(state) {
        if (this._suppressPositionSaves) {
            this._log('write suppressed: data file switch pending restart');
            return;
        }
        if (this._sharedFile) {
            // Section co-writer: re-read the shared file, preserve the
            // app-owned settings/notes sections verbatim, and replace only
            // windowPositions. Union with the on-disk positions first so a
            // reload that raced the app's seeding write cannot drop entries
            // for currently-closed notes (stale titles accumulate exactly
            // like they always have in the legacy state file).
            try {
                let base = {v: 1, settings: {}, notes: [], windowPositions: {}};
                if (this._sharedFile.query_exists(null)) {
                    const [ok, contents] = this._sharedFile.load_contents(null);
                    if (ok) {
                        const parsed = parseDataFile(
                            new TextDecoder('utf-8').decode(contents));
                        if (!parsed.ok) {
                            // Never overwrite a file we cannot parse: it is
                            // the user's backup and stays for recovery.
                            console.error('[sticky-notes] Refusing to overwrite'
                                + ` unreadable data file: ${parsed.error}`);
                            return;
                        }
                        base = parsed.data;
                    }
                }
                const parent = this._sharedFile.get_parent();
                if (parent) {
                    try {
                        parent.make_directory_with_parents(null);
                    } catch (e) {
                        if (!e.matches(Gio.IOErrorEnum, Gio.IOErrorEnum.EXISTS))
                            throw e;
                    }
                }
                const positions = {
                    ...extractPositions(base),
                    ...sanitizePositions(state),
                };
                this._sharedFile.replace_contents(
                    new TextEncoder().encode(
                        serializeDataFile(mergePositions(base, positions))),
                    null, false,
                    Gio.FileCreateFlags.NONE, null);
            } catch (e) {
                console.error(`[sticky-notes] Failed to save data file: ${e}`);
            }
            return;
        }

        try {
            this._stateFile.replace_contents(
                new TextEncoder().encode(JSON.stringify(state, null, 2)),
                null, false,
                Gio.FileCreateFlags.REPLACE_DESTINATION, null);
        } catch (e) {
            console.error(`[sticky-notes] Failed to save state: ${e}`);
        }
    }
}
