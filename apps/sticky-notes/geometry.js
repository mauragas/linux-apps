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

// Title of the all-notes (list) window: the AdwWindowTitle in notes.ui,
// whose msgid is "Sticky Notes" in every locale. GTK also titles the
// app's hidden client-leader window and every popover/menu toplevel
// after the application name, which is the same msgid — so this one
// title covers all three. None of them is a note: the all-notes window
// deliberately keeps the compositor's default placement instead of a
// restored position, and the transient windows must never claim the
// title's saved position or overwrite it. (An empty note is titled
// "Sticky Note", singular, and is a real note — not matched here.)
export const ALL_NOTES_WINDOW_TITLE = 'Sticky Notes';

export function isAllNotesWindowTitle(title) {
    return title === ALL_NOTES_WINDOW_TITLE;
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
