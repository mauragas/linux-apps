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

// --- Snap / alignment guides -------------------------------------------------
//
// Pure candidate engine behind the extension's drag snapping (see the
// "tiling stickiness" feature): given the dragged note's current frame rect,
// the other notes' rects, and the monitor work area, decide the snapped rect
// plus the guide lines / equal-spacing bands to draw. Axes are resolved
// independently; only the best candidate per axis wins (Figma/Dockview
// smart-guide behaviour).
//
// Engage/release hysteresis: a candidate engages within SNAP_ENGAGE_PX of
// the raw (undragged-corrected) rect, but once engaged it is kept until the
// raw rect moves more than SNAP_RELEASE_PX away — the asymmetric thresholds
// stop the guide flickering at the snap boundary. Callers thread the returned
// `active` back into the next call for the same drag.
//
// Candidate kinds, in tie-break priority order:
//   adjacent      dragged edge flush against a neighbour's opposite edge,
//                 offset by the configurable gap (tiling stickiness)
//   align         dragged edge/centre == neighbour edge/centre
//   spacing       dragged rect centred between two neighbours (equal gaps),
//                 drawn as two bands with px labels
//   workarea      dragged edge/centre == work-area edge/centre
export const SNAP_ENGAGE_PX = 8;
export const SNAP_RELEASE_PX = 12;

const SNAP_KIND_PRIORITY = {adjacent: 0, align: 1, spacing: 2, workarea: 3};

// Upper bound for the snap gap. Keep in sync with the `snap-gap` range in
// app/data/io.github.mauragas.sticky-notes.gschema.xml.in and SNAP_GAP_MAX
// in app/src/preferences.ts (the schema range is the user-visible source;
// this clamp is the extension-side guard for values written by any tool).
export const SNAP_GAP_MAX_PX = 64;

export function sanitizeSnapGap(gap) {
    if (!Number.isFinite(gap))
        return 0;
    return Math.min(Math.max(Math.round(gap), 0), SNAP_GAP_MAX_PX);
}

const axisStart = (r, axis) => (axis === 'x' ? r.x : r.y);
const axisSize = (r, axis) => (axis === 'x' ? r.width : r.height);
const axisCenter = (r, axis) => axisStart(r, axis) + axisSize(r, axis) / 2;
const otherAxis = axis => (axis === 'x' ? 'y' : 'x');

function overlaps(aStart, aSize, bStart, bSize) {
    return aStart < bStart + bSize && bStart < aStart + aSize;
}

// Guide perpendicular span: union of the (snapped) dragged rect and the
// target rect; work-area guides span only the dragged rect.
function guideSpan(axis, snapped, target) {
    const o = otherAxis(axis);
    if (!target)
        return {from: axisStart(snapped, o), to: axisStart(snapped, o) + axisSize(snapped, o)};
    return {
        from: Math.min(axisStart(snapped, o), axisStart(target, o)),
        to: Math.max(axisStart(snapped, o) + axisSize(snapped, o),
            axisStart(target, o) + axisSize(target, o)),
    };
}

function makeCandidate(axis, kind, key, newStart, rect, snappedRect, target, bands = [], guideAt = null) {
    const span = guideSpan(axis, snappedRect, target);
    return {
        axis, kind, key,
        delta: newStart - axisStart(rect, axis),
        badStart: newStart,
        // Spacing wins draw bands, not a line; other kinds draw a line on the
        // aligned edge (guideAt), which for end/centre probes is not newStart.
        guide: bands.length ? null : {
            orientation: axis === 'x' ? 'v' : 'h',
            at: guideAt ?? newStart,
            from: span.from,
            to: span.to,
            kind,
        },
        bands,
    };
}

// Move-mode candidates for one axis: the dragged rect's start/centre/end
// probes against every neighbour line and flush-adjacency offset.
function moveCandidates(axis, rect, targets, workArea, gap, snappedRect) {
    const out = [];
    const size = axisSize(rect, axis);
    const tKey = t => `${axisStart(t, axis)},${axisStart(t, otherAxis(axis))},${axisSize(t, axis)}`;

    const add = (kind, key, newStart, target, guideAt = null) => {
        if (!Number.isFinite(newStart))
            return;
        out.push(makeCandidate(axis, kind, key, Math.round(newStart), rect,
            snappedRect, target, [], guideAt === null ? null : Math.round(guideAt)));
    };

    for (const t of targets) {
        const tStart = axisStart(t, axis);
        const tSize = axisSize(t, axis);
        const tEnd = tStart + tSize;
        // Flush adjacency (tiling): my start at their end + gap, my end at
        // their start - gap.
        add('adjacent', `adj-start:${tKey(t)}`, tEnd + gap, t, tEnd + gap);
        add('adjacent', `adj-end:${tKey(t)}`, tStart - gap - size, t, tStart - gap);
        // Alignment: starts, ends and centres coincide.
        add('align', `align-start:${tKey(t)}`, tStart, t, tStart);
        add('align', `align-end:${tKey(t)}`, tEnd - size, t, tEnd);
        add('align', `align-center:${tKey(t)}`, axisCenter(t, axis) - size / 2, t, axisCenter(t, axis));
    }

    if (workArea) {
        const wStart = axisStart(workArea, axis);
        const wSize = axisSize(workArea, axis);
        add('workarea', 'wa-start', wStart, null, wStart);
        add('workarea', 'wa-end', wStart + wSize - size, null, wStart + wSize);
        add('workarea', 'wa-center', wStart + wSize / 2 - size / 2, null, wStart + wSize / 2);
    }

    // Equal spacing: centred between a left pair-member and a right
    // pair-member (other notes, or a work-area edge as a virtual member),
    // requiring perpendicular overlap with both so it reads as one row/column.
    const members = targets.map(t => ({
        start: axisStart(t, axis), end: axisStart(t, axis) + axisSize(t, axis), rect: t,
    }));
    if (workArea) {
        const wStart = axisStart(workArea, axis);
        const wEnd = wStart + axisSize(workArea, axis);
        const o = otherAxis(axis);
        members.push(
            {start: wStart - axisSize(workArea, axis), end: wStart,
                rect: {x: axis === 'x' ? wStart - axisSize(workArea, axis) : axisStart(workArea, o),
                       y: axis === 'y' ? wStart - axisSize(workArea, axis) : axisStart(workArea, o),
                       width: axis === 'x' ? axisSize(workArea, axis) : axisSize(workArea, o),
                       height: axis === 'y' ? axisSize(workArea, axis) : axisSize(workArea, o)}},
            {start: wEnd, end: wEnd + axisSize(workArea, axis),
                rect: {x: axis === 'x' ? wEnd : axisStart(workArea, o),
                       y: axis === 'y' ? wEnd : axisStart(workArea, o),
                       width: axis === 'x' ? axisSize(workArea, axis) : axisSize(workArea, o),
                       height: axis === 'y' ? axisSize(workArea, axis) : axisSize(workArea, o)}});
    }
    const o = otherAxis(axis);
    for (const L of members) {
        for (const R of members) {
            if (!(L.end < R.start))
                continue;
            if (!overlaps(axisStart(rect, o), axisSize(rect, o), axisStart(L.rect, o), axisSize(L.rect, o))
                || !overlaps(axisStart(rect, o), axisSize(rect, o), axisStart(R.rect, o), axisSize(R.rect, o)))
                continue;
            const newStart = Math.round((L.end + R.start - size) / 2);
            if (R.start - (newStart + size) < 0 || newStart - L.end < 0)
                continue;
            const gapA = newStart - L.end;
            const gapB = R.start - (newStart + size);
            const bands = [
                {orientation: axis === 'x' ? 'v' : 'h', from: L.end, to: newStart,
                    label: `${Math.round(gapA)}px`},
                {orientation: axis === 'x' ? 'v' : 'h', from: newStart + size, to: R.start,
                    label: `${Math.round(gapB)}px`},
            ];
            out.push(makeCandidate(axis, 'spacing',
                `spacing:${L.end}:${R.start}:${axisStart(L.rect, o)}:${axisStart(R.rect, o)}`,
                newStart, rect, snappedRect, null, bands));
        }
    }

    return out;
}

// Resize-mode candidates for one axis: only the dragged edge is a probe; its
// candidate positions are every neighbour edge/centre, both flush offsets,
// and the work-area edges/centre.
function resizeCandidates(axis, edge, rect, targets, workArea, gap, snappedRect) {
    const start = axisStart(rect, axis);
    const size = axisSize(rect, axis);
    const end = start + size;
    const edgePos = edge === 'end' ? end : start;
    const out = [];

    const add = (kind, key, newEdgePos, target) => {
        if (!Number.isFinite(newEdgePos))
            return;
        const newStart = edge === 'end' ? start : Math.round(newEdgePos);
        const newSize = edge === 'end' ? Math.round(newEdgePos) - start : end - Math.round(newEdgePos);
        if (newSize < 1)
            return;
        const cand = makeCandidate(axis, kind, key, newStart, rect, snappedRect ?? rect, target);
        cand.delta = Math.round(newEdgePos) - edgePos;
        cand.badStart = newStart;
        cand.newSize = newSize;
        // Guide sits on the snapped edge itself.
        cand.guide.at = Math.round(newEdgePos);
        out.push(cand);
    };

    for (const t of targets) {
        const tStart = axisStart(t, axis);
        const tSize = axisSize(t, axis);
        const tEnd = tStart + tSize;
        const tk = `${tStart},${axisStart(t, otherAxis(axis))},${tSize}`;
        add('adjacent', `adj-before:${tk}`, tStart - gap, t);
        add('adjacent', `adj-after:${tk}`, tEnd + gap, t);
        add('align', `align-start:${tk}`, tStart, t);
        add('align', `align-center:${tk}`, axisCenter(t, axis), t);
        add('align', `align-end:${tk}`, tEnd, t);
    }
    if (workArea) {
        const wStart = axisStart(workArea, axis);
        const wSize = axisSize(workArea, axis);
        add('workarea', 'wa-start', wStart, null);
        add('workarea', 'wa-center', wStart + wSize / 2, null);
        add('workarea', 'wa-end', wStart + wSize, null);
    }
    return out;
}

function pickWinner(candidates, activeKey) {
    if (activeKey) {
        const held = candidates.find(c => c.key === activeKey
            && Math.abs(c.delta) <= SNAP_RELEASE_PX);
        if (held)
            return held;
    }
    let best = null;
    for (const c of candidates) {
        if (Math.abs(c.delta) > SNAP_ENGAGE_PX)
            continue;
        if (!best
            || Math.abs(c.delta) < Math.abs(best.delta)
            || (Math.abs(c.delta) === Math.abs(best.delta)
                && SNAP_KIND_PRIORITY[c.kind] < SNAP_KIND_PRIORITY[best.kind]))
            best = c;
    }
    return best;
}

// Compute the snapped rect for a dragged/resized note.
//
// rect: current frame rect {x,y,width,height}.
// options: {rects, workArea, gap, mode ('move'|'resize'),
//           resizeEdges {x:'start'|'end'|null, y:'start'|'end'|null},
//           active {x,y} from the previous call of the same drag}
// Returns {rect, guides, bands, active, snapped:{x,y}}; on invalid input the
// rect is returned untouched with no guides (never NaN-propagating).
export function computeSnap(rect, options = {}) {
    const none = {
        rect, guides: [], bands: [], active: {x: null, y: null},
        snapped: {x: false, y: false},
    };
    if (!isFiniteRect(rect))
        return none;

    const targets = (Array.isArray(options.rects) ? options.rects : []).filter(isFiniteRect);
    const workArea = isFiniteRect(options.workArea)
        && options.workArea.width > 0 && options.workArea.height > 0
        ? options.workArea : null;
    const gap = sanitizeSnapGap(options.gap);
    const mode = options.mode === 'resize' ? 'resize' : 'move';
    const edges = options.resizeEdges ?? {};
    const active = options.active ?? {};

    const snappedRect = {...rect};
    const guides = [];
    const bands = [];
    const newActive = {x: null, y: null};
    const snapped = {x: false, y: false};

    for (const axis of ['x', 'y']) {
        let candidates;
        if (mode === 'resize') {
            const edge = edges[axis];
            if (edge !== 'start' && edge !== 'end')
                continue;
            candidates = resizeCandidates(axis, edge, rect, targets, workArea, gap, snappedRect);
            // Resize candidates are expressed as edge deltas; normalise into
            // start/size deltas for the shared picker/hysteresis logic by
            // keeping delta as the edge movement (already set above).
        } else {
            candidates = moveCandidates(axis, rect, targets, workArea, gap, snappedRect);
        }
        const winner = pickWinner(candidates, active[axis]);
        if (!winner)
            continue;
        newActive[axis] = winner.key;
        snapped[axis] = true;
        if (winner.guide)
            guides.push(winner.guide);
        bands.push(...winner.bands);
        if (mode === 'resize') {
            const edge = edges[axis];
            if (edge === 'end') {
                snappedRect[axis === 'x' ? 'width' : 'height'] = winner.newSize;
            } else {
                snappedRect[axis === 'x' ? 'x' : 'y'] = winner.badStart;
                snappedRect[axis === 'x' ? 'width' : 'height'] = winner.newSize;
            }
        } else {
            snappedRect[axis === 'x' ? 'x' : 'y'] = winner.badStart;
        }
    }

    // A spacing band is only drawn while its axis actually snapped; winners
    // already guarantee that, but drop degenerate (zero/negative) bands.
    return {
        rect: snappedRect,
        guides,
        bands: bands.filter(b => b.to > b.from),
        active: newActive,
        snapped,
    };
}

// --- Arrange all notes --------------------------------------------------------
//
// Pure layout engine behind "Arrange All Notes": given each open note's
// natural (fit-text) size, the primary monitor's work area, and the snap
// gap, pack the notes together as tightly as possible centred in the
// work area. This is a small rectangle-packing search: skyline
// bottom-left placement (notes drop into the lowest available notch
// beside/under taller neighbours, like Tetris gravity) is tried over
// several orderings (input order, largest-area/height/width first),
// two gravity modes, and every candidate block width (subset sums of
// note widths for small n), and the fitting packing whose bounding
// box occupies the least area wins — but among packings that use BOTH
// axes (wider than the widest note and taller than the tallest), so
// notes fit together in both directions instead of collapsing into a
// single row or column. Only when no both-axes packing fits
// (including the two-note case, where every packing is a strip) does
// a strip win, chosen by aspect closest to the work area. Notes keep
// their natural size whenever some packing fits; otherwise every
// note is scaled down uniformly (never below ARRANGE_MIN_PX) until it
// fits — on-screen always wins over no-scroll. If even minimum-size
// notes cannot all fit, the packing is clamped into the work area
// (overlap tolerated) rather than spilling off-screen. Returns [] on
// invalid input; never returns NaN geometry.
export const ARRANGE_MIN_PX = 120;

// Keep in sync with the default-note-width/height range minimum in
// app/data/io.github.mauragas.sticky-notes.gschema.xml.in, the size
// SpinRow lower bounds in app/src/preferences.ts, and MIN_PX in
// Window.natural_content_size (app/src/window.ts).
function clampArrangeSize(value, workAreaSize) {
    const min = Math.min(ARRANGE_MIN_PX, workAreaSize);
    const v = Number.isFinite(value) ? Math.round(value) : ARRANGE_MIN_PX;
    return Math.min(workAreaSize, Math.max(min, v));
}

export function computeArrangeLayout(sizes, workArea, gap = 0) {
    if (!Array.isArray(sizes) || sizes.length === 0
        || !isFiniteRect(workArea)
        || workArea.width <= 0 || workArea.height <= 0)
        return [];

    const g = sanitizeSnapGap(gap);
    const naturals = sizes.map(s => ({
        width: clampArrangeSize(s?.width, workArea.width),
        height: clampArrangeSize(s?.height, workArea.height),
    }));

    const scaledAt = scale => naturals.map(s => ({
        width: clampArrangeSize(s.width * scale, workArea.width),
        height: clampArrangeSize(s.height * scale, workArea.height),
    }));

    // Skyline pack for one ordering at one maximum block width: each
    // note, in order, drops to the lowest feasible position (fewest
    // gaps under taller neighbours) at a candidate x derived from
    // placed notes' edges; mode 'left' instead prefers the leftmost
    // feasible position. Placements are returned indexed by input
    // position. Null when a note fits nowhere within maxW.
    function skylinePack(list, order, maxW, mode) {
        const placements = new Array(list.length);
        const placed = [];
        for (const idx of order) {
            const s = list[idx];
            const candidates = new Set([0]);
            for (const p of placed) {
                candidates.add(p.x);
                candidates.add(p.x + p.width + g);
                candidates.add(p.x + p.width + g - s.width);
                candidates.add(p.x - s.width - g);
            }
            let best = null;
            for (const x of candidates) {
                if (x < 0 || x + s.width > maxW)
                    continue;
                let y = 0;
                for (const p of placed) {
                    if (x < p.x + p.width + g && p.x < x + s.width + g)
                        y = Math.max(y, p.y + p.height + g);
                }
                const better = !best
                    || (mode === 'left'
                        ? (x < best.x || (x === best.x && y < best.y))
                        : (y < best.y || (y === best.y && x < best.x)));
                if (better)
                    best = {x, y, width: s.width, height: s.height};
            }
            if (!best)
                return null;
            placed.push(best);
            placements[idx] = best;
        }
        return {
            placements,
            totalW: Math.max(...placed.map(p => p.x + p.width), 0),
            totalH: Math.max(...placed.map(p => p.y + p.height), 0),
        };
    }

    // Candidate block widths: every subset sum of note widths (+gaps)
    // for small n (optimal right edges are such sums); for larger n,
    // prefix sums of widest/narrowest-first widths plus the work
    // area width, which covers the practical shapes.
    function candidateWidths(list) {
        const widths = new Set([workArea.width]);
        const add = w => {
            if (w > 0 && w <= workArea.width)
                widths.add(w);
        };
        list.forEach(s => add(s.width));
        if (list.length <= 9) {
            for (let mask = 1; mask < (1 << list.length); mask++) {
                let w = 0;
                let c = 0;
                list.forEach((s, i) => {
                    if (mask & (1 << i)) {
                        w += s.width;
                        c++;
                    }
                });
                add(w + g * (c - 1));
            }
        } else {
            for (const sorted of [
                [...list].sort((a, b) => b.width - a.width),
                [...list].sort((a, b) => a.width - b.width),
            ]) {
                let w = 0;
                sorted.forEach((s, i) => {
                    w += s.width + (i > 0 ? g : 0);
                    add(w);
                });
            }
        }
        return [...widths].sort((a, b) => a - b);
    }

    // Best packing for a size list: skyline packs over several
    // orderings, both gravity modes, and all candidate widths.
    // Preferred pool: packings using both axes (wider than the widest
    // note and taller than the tallest) — least bounding-box area
    // wins, ties toward the block aspect closest to the work area.
    // If no both-axes packing fits, fall back to all fitting packings
    // (strips included) ranked by aspect closeness, then area — for
    // two notes that picks a row on a wide screen and a column on a
    // portrait one. Null when nothing fits the work area.
    function packOrderings(list) {
        const identity = list.map((_, i) => i);
        const by = key => [...identity].sort((a, b) => key(b) - key(a) || a - b);
        const orderings = [];
        const seenOrders = new Set();
        for (const order of [
            identity,
            by(i => list[i].width * list[i].height),
            by(i => list[i].height),
            by(i => list[i].width),
        ]) {
            const key = order.join(',');
            if (!seenOrders.has(key)) {
                seenOrders.add(key);
                orderings.push(order);
            }
        }
        return orderings;
    }

    // Cheap feasibility probe for the shrink binary search: does any
    // ordering/mode pack the list within the work area at full width?
    // (Full packSearch per iteration would be wasteful; the widest
    // block essentially minimises height, and the final chosen scale
    // is re-packed with packSearch anyway.)
    function anyPackFits(list) {
        for (const order of packOrderings(list)) {
            for (const mode of ['bottom', 'left']) {
                const pack = skylinePack(list, order, workArea.width, mode);
                if (pack && pack.totalH <= workArea.height)
                    return true;
            }
        }
        return false;
    }

    function packSearch(list) {
        const orderings = packOrderings(list);
        const maxNoteW = Math.max(...list.map(s => s.width));
        const maxNoteH = Math.max(...list.map(s => s.height));
        const workAreaAspect = workArea.width / workArea.height;
        const fits = [];
        for (const maxW of candidateWidths(list)) {
            for (const order of orderings) {
                for (const mode of ['bottom', 'left']) {
                    const pack = skylinePack(list, order, maxW, mode);
                    if (!pack)
                        continue;
                    if (pack.totalW > workArea.width || pack.totalH > workArea.height)
                        continue;
                    fits.push({
                        ...pack,
                        area: pack.totalW * pack.totalH,
                        aspectDistance: Math.abs(
                            Math.log((pack.totalW / pack.totalH) / workAreaAspect)),
                        bothAxes: pack.totalW > maxNoteW && pack.totalH > maxNoteH,
                    });
                }
            }
        }
        if (fits.length === 0)
            return null;
        const bothAxes = fits.filter(f => f.bothAxes);
        const byArea = (a, b) => a.area - b.area
            || a.aspectDistance - b.aspectDistance
            || a.totalH - b.totalH
            || a.totalW - b.totalW;
        const byAspect = (a, b) => a.aspectDistance - b.aspectDistance
            || a.area - b.area
            || a.totalH - b.totalH
            || a.totalW - b.totalW;
        return (bothAxes.length > 0 ? bothAxes.sort(byArea) : fits.sort(byAspect))[0];
    }

    let list = naturals;
    let chosen = packSearch(list);

    if (!chosen) {
        // Uniform shrink: binary-search the largest scale whose packing fits.
        let lo = 0;
        let hi = 1;
        let bestList = null;
        for (let iter = 0; iter < 16; iter++) {
            const mid = (lo + hi) / 2;
            const scaled = scaledAt(mid);
            if (anyPackFits(scaled)) {
                bestList = scaled;
                lo = mid;
            } else {
                hi = mid;
            }
        }
        if (bestList) {
            list = bestList;
            chosen = packSearch(list) ?? skylinePack(list, list.map((_, i) => i), workArea.width, 'bottom');
        } else {
            // Terminal fallback: minimum sizes packed at full work-area
            // width; placement clamps every rect inside (overlap
            // allowed, off-screen never).
            list = naturals.map(() => ({
                width: clampArrangeSize(ARRANGE_MIN_PX, workArea.width),
                height: clampArrangeSize(ARRANGE_MIN_PX, workArea.height),
            }));
            chosen = skylinePack(list, list.map((_, i) => i), workArea.width, 'bottom');
        }
    }

    const originX = workArea.x + Math.max(0, Math.round((workArea.width - chosen.totalW) / 2));
    const originY = workArea.y + Math.max(0, Math.round((workArea.height - chosen.totalH) / 2));

    // Clamp fully inside the work area (no-op when the packing fits;
    // only the terminal fallback actually needs it).
    return chosen.placements.map(p => ({
        x: Math.min(Math.max(originX + p.x, workArea.x), workArea.x + workArea.width - p.width),
        y: Math.min(Math.max(originY + p.y, workArea.y), workArea.y + workArea.height - p.height),
        width: p.width,
        height: p.height,
    }));
}
