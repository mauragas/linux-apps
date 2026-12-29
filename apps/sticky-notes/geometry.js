const isFiniteRect = r =>
    r && Number.isFinite(r.x) && Number.isFinite(r.y)
    && Number.isFinite(r.width) && Number.isFinite(r.height);

export function computeRelative(rect, workArea) {
    if (!isFiniteRect(rect) || !isFiniteRect(workArea)
        || workArea.width <= 0 || workArea.height <= 0)
        return null;

    return {
        x: (rect.x - workArea.x) / workArea.width,
        y: (rect.y - workArea.y) / workArea.height,
        width: rect.width / workArea.width,
        height: rect.height / workArea.height,
    };
}

export function rectFromRelative(relative, workArea) {
    if (!isFiniteRect(relative) || !isFiniteRect(workArea)
        || workArea.width <= 0 || workArea.height <= 0)
        return null;

    const w = Math.max(Math.min(Math.round(relative.width * workArea.width), workArea.width), 1);
    const h = Math.max(Math.min(Math.round(relative.height * workArea.height), workArea.height), 1);
    const x = Math.min(
        Math.max(Math.round(workArea.x + relative.x * workArea.width), workArea.x),
        workArea.x + workArea.width - w);
    const y = Math.min(
        Math.max(Math.round(workArea.y + relative.y * workArea.height), workArea.y),
        workArea.y + workArea.height - h);

    return {x, y, width: w, height: h};
}

export function rectsMatch(a, b, tolerance = 1) {
    if (!a || !b)
        return false;

    return Math.abs(a.x - b.x) <= tolerance
        && Math.abs(a.y - b.y) <= tolerance
        && Math.abs(a.width - b.width) <= tolerance
        && Math.abs(a.height - b.height) <= tolerance;
}

// Titles of windows that are deliberately left at the compositor's
// default placement and whose positions are never saved/restored:
//
// - "Sticky Notes": the all-notes (list) window (the AdwWindowTitle in
//   notes.ui, same msgid in every locale). GTK also titles the app's
//   hidden client-leader window and every popover/menu toplevel after
//   the application name, which is the same msgid — so this one title
//   covers all three, and none of them may claim the title's saved
//   position or overwrite it.
//
// - "Sticky Note" (singular): the fallback title of an empty note
//   window (see window.ts). Every new/empty note shares it, so
//   restoring it would move a brand-new note to wherever some
//   previous empty note was last saved — the visible "new note
//   jumps" bug — and the extension's verify-retries would keep
//   snapping it back while the user drags it into place. Empty notes
//   are transient (the app deletes them on close), so leaving them
//   at the default placement loses nothing; as soon as a note has
//   content its title becomes content-derived and it participates
//   in save/restore normally.
export const ALL_NOTES_WINDOW_TITLE = 'Sticky Notes';
export const EMPTY_NOTE_WINDOW_TITLE = 'Sticky Note';

export function isDefaultPlacementWindowTitle(title) {
    return title === ALL_NOTES_WINDOW_TITLE
        || title === EMPTY_NOTE_WINDOW_TITLE;
}

// Whether a freshly created note window should be kept hidden until
// its saved position has been reapplied, so it never paints at the
// compositor's default placement only to jump to the saved rect a
// moment later:
//
// - No title yet: hold. The title identifies the saved entry, and it
//   can arrive after window creation; decide again when it does.
// - Default-placement titles (all-notes, empty notes): never hold.
//   They keep the default placement by design, so showing them at
//   once is correct.
// - A saved position exists for the title: hold, restore hidden,
//   then reveal in place.
// - Otherwise (first run, brand-new note): show at once at the
//   default placement; there is no saved rect to jump to.
export function shouldHoldWindowUntilRestored(title, hasSavedPosition) {
    if (!title)
        return true;
    if (isDefaultPlacementWindowTitle(title))
        return false;
    return !!hasSavedPosition;
}

export function resolveMonitorIndex(savedMonitor, monitors, primaryIndex) {
    if (!savedMonitor || !monitors?.length)
        return primaryIndex;

    // Priority: connector > model > geometry origin > work-area origin.
    for (const key of ['connector', 'model']) {
        if (!savedMonitor[key])
            continue;
        const hit = monitors.find(m => m[key] === savedMonitor[key]);
        if (hit)
            return hit.index;
    }
    for (const key of ['geometry', 'workArea']) {
        const origin = savedMonitor[key];
        if (!origin)
            continue;
        const hit = monitors.find(
            m => m[key] && m[key].x === origin.x && m[key].y === origin.y);
        if (hit)
            return hit.index;
    }

    return primaryIndex;
}
