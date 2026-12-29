import {test} from 'node:test';
import assert from 'node:assert/strict';

import {
    ARRANGE_MIN_PX,
    computeArrangeLayout,
    computeRelative,
    computeSnap,
    isDefaultPlacementWindowTitle,
    isPreferencesWindowTitle,
    rectFromRelative,
    rectsMatch,
    resolveMonitorIndex,
    sanitizeSnapGap,
    shouldHoldWindowUntilRestored,
} from '../geometry.js';

const MONITORS = [
    {
        index: 0, connector: 'DP-1', model: 'ModelA', isPrimary: false,
        geometry: {x: 5120, y: 0, width: 1440, height: 2560},
        workArea: {x: 5120, y: 0, width: 1440, height: 2560},
    },
    {
        index: 1, connector: 'DP-2', model: 'ModelB', isPrimary: true,
        geometry: {x: 2560, y: 701, width: 2560, height: 1440},
        workArea: {x: 2560, y: 701, width: 2560, height: 1384},
    },
    {
        index: 2, connector: 'DP-3', model: 'ModelC', isPrimary: false,
        geometry: {x: 0, y: 701, width: 2560, height: 1440},
        workArea: {x: 0, y: 701, width: 2560, height: 1440},
    },
];
const PRIMARY = 1;

const rect = (x, y, width, height) => ({x, y, width, height});

test('relative round-trip on the portrait monitor', () => {
    const wa = MONITORS[0].workArea;
    const frame = rect(5325, 325, 400, 250);
    const rel = computeRelative(frame, wa);
    assert.deepEqual(rectFromRelative(rel, wa), frame);
});

test('relative round-trip on the primary monitor', () => {
    const wa = MONITORS[1].workArea;
    const frame = rect(3636, 1249, 379, 200);
    const rel = computeRelative(frame, wa);
    assert.deepEqual(rectFromRelative(rel, wa), frame);
});

test('computeRelative returns null for a degenerate work area', () => {
    assert.equal(computeRelative(rect(0, 0, 10, 10), rect(0, 0, 0, 100)), null);
    assert.equal(computeRelative(rect(0, 0, 10, 10), rect(0, 0, 100, 0)), null);
    assert.equal(computeRelative(rect(0, 0, 10, 10), null), null);
});

test('rectFromRelative clamps the window fully inside the work area', () => {
    const wa = MONITORS[1].workArea;
    const r = rectFromRelative({x: 0.99, y: 0.99, width: 0.5, height: 0.5}, wa);
    assert.equal(r.x + r.width, wa.x + wa.width);
    assert.equal(r.y + r.height, wa.y + wa.height);
    assert.ok(r.width <= wa.width && r.height <= wa.height);
});

test('rectFromRelative returns null for invalid input', () => {
    const wa = MONITORS[0].workArea;
    assert.equal(rectFromRelative(null, wa), null);
    assert.equal(rectFromRelative({x: 0, y: 0, width: 0.5, height: 0.5}, null), null);
    assert.equal(rectFromRelative({x: 0, y: 0, width: 0.5, height: 0.5}, rect(0, 0, 0, 100)), null);
});

test('non-finite rects are rejected instead of propagating NaN', () => {
    const wa = MONITORS[0].workArea;
    assert.equal(computeRelative(rect(NaN, 0, 10, 10), wa), null);
    assert.equal(computeRelative(rect(0, 0, 10, 10), rect(0, 0, Infinity, 100)), null);
    assert.equal(rectFromRelative({x: NaN, y: 0, width: 0.5, height: 0.5}, wa), null);
    assert.equal(rectFromRelative({x: 0, y: 0, width: undefined, height: 0.5}, wa), null);
});

test('rectsMatch is false when only the position differs (Xorg app clobber)', () => {
    const target = rect(5325, 325, 400, 250);
    const clobbered = rect(3660, 1243, 400, 250);
    assert.equal(rectsMatch(target, clobbered), false);
});

test('rectsMatch is false when only the size differs', () => {
    assert.equal(rectsMatch(rect(0, 0, 400, 250), rect(0, 0, 410, 350)), false);
});

test('rectsMatch is true for identical rects and within 1px tolerance', () => {
    assert.equal(rectsMatch(rect(10, 20, 300, 200), rect(10, 20, 300, 200)), true);
    assert.equal(rectsMatch(rect(10, 20, 300, 200), rect(11, 21, 300, 200)), true);
    assert.equal(rectsMatch(rect(10, 20, 300, 200), rect(12, 20, 300, 200)), false);
});

test('resolves by exact connector', () => {
    const saved = {connector: 'DP-1', model: 'ModelA', isPrimary: false};
    assert.equal(resolveMonitorIndex(saved, MONITORS, PRIMARY), 0);
});

test('falls back to model when the connector name changed', () => {
    const saved = {connector: 'HDMI-1', model: 'ModelB', isPrimary: true};
    assert.equal(resolveMonitorIndex(saved, MONITORS, PRIMARY), 1);
});

test('falls back to saved monitor geometry origin when connector/model are null', () => {
    const saved = {
        connector: null, model: null, isPrimary: false,
        geometry: {x: 5120, y: 0, width: 1440, height: 2560},
        workArea: {x: 5120, y: 0, width: 1440, height: 2560},
    };
    assert.equal(resolveMonitorIndex(saved, MONITORS, PRIMARY), 0);
});

test('falls back to saved work-area origin for legacy entries without geometry', () => {
    const saved = {
        connector: null, model: null, isPrimary: false,
        workArea: {x: 0, y: 701, width: 2560, height: 1440},
    };
    assert.equal(resolveMonitorIndex(saved, MONITORS, PRIMARY), 2);
});

test('geometry origin beats work-area origin when they disagree', () => {
    const saved = {
        connector: null, model: null, isPrimary: false,
        geometry: {x: 5120, y: 0, width: 1440, height: 2560},
        workArea: {x: 5120, y: 56, width: 1440, height: 2504},
    };
    assert.equal(resolveMonitorIndex(saved, MONITORS, PRIMARY), 0);
});

test('disconnected saved monitor falls back to the primary monitor', () => {
    const saved = {
        connector: 'DisplayPort-99', model: 'NoSuchModel', isPrimary: false,
        geometry: {x: 9999, y: 9999, width: 800, height: 600},
        workArea: {x: 9999, y: 9999, width: 800, height: 600},
    };
    assert.equal(resolveMonitorIndex(saved, MONITORS, PRIMARY), PRIMARY);
});

test('the all-notes and empty-note window titles are recognised exactly', () => {
    assert.equal(isDefaultPlacementWindowTitle('Sticky Notes'), true);
    // Singular: the fallback title every new/empty note window gets.
    // Restoring a brand-new note to a previous empty note's saved
    // rect is what made new notes jump.
    assert.equal(isDefaultPlacementWindowTitle('Sticky Note'), true);
});

test('the Preferences window title is a default-placement title', () => {
    // Preferences is not a note: as an independent NORMAL window it
    // was tracked like one and blinked (held hidden, moved to its
    // saved rect, faded in) on every open. Default placement means
    // it is never held, restored, or saved.
    assert.equal(isDefaultPlacementWindowTitle('Preferences'), true);
    assert.equal(shouldHoldWindowUntilRestored('Preferences', true), false);
    assert.equal(shouldHoldWindowUntilRestored('Preferences', false), false);
});

test('only the exact Preferences title identifies the Preferences window', () => {
    assert.equal(isPreferencesWindowTitle('Preferences'), true);
    assert.equal(isPreferencesWindowTitle('Sticky Notes'), false);
    assert.equal(isPreferencesWindowTitle('Sticky Note'), false);
    assert.equal(isPreferencesWindowTitle('Shopping list'), false);
    assert.equal(isPreferencesWindowTitle(null), false);
    assert.equal(isPreferencesWindowTitle(undefined), false);
    assert.equal(isPreferencesWindowTitle(''), false);
    assert.equal(isPreferencesWindowTitle('preferences'), false);
    assert.equal(isPreferencesWindowTitle('Preferences '), false);
    assert.equal(isPreferencesWindowTitle('Preferences…'), false);
});

test('note titles are not mistaken for default-placement windows', () => {
    // Note titles are derived from the first line of content,
    // ellipsis included.
    assert.equal(isDefaultPlacementWindowTitle('For unfamiliar featu…'), false);
    assert.equal(isDefaultPlacementWindowTitle('Sticky Notes are great'), false);
    assert.equal(isDefaultPlacementWindowTitle('Sticky Note: todo'), false);
});

test('missing or differently-cased titles are not default-placement windows', () => {
    assert.equal(isDefaultPlacementWindowTitle(null), false);
    assert.equal(isDefaultPlacementWindowTitle(undefined), false);
    assert.equal(isDefaultPlacementWindowTitle(''), false);
    assert.equal(isDefaultPlacementWindowTitle('sticky notes'), false);
    assert.equal(isDefaultPlacementWindowTitle('Sticky Notes '), false);
});

test('a note with a saved position is held until restored', () => {
    assert.equal(shouldHoldWindowUntilRestored('Shopping list', true), true);
});

test('a note without a saved position shows at once', () => {
    assert.equal(shouldHoldWindowUntilRestored('Shopping list', false), false);
    assert.equal(shouldHoldWindowUntilRestored('Shopping list', undefined), false);
});

test('default-placement windows are never held, even with a saved entry', () => {
    assert.equal(shouldHoldWindowUntilRestored('Sticky Notes', true), false);
    assert.equal(shouldHoldWindowUntilRestored('Sticky Note', true), false);
    assert.equal(shouldHoldWindowUntilRestored('Sticky Note', false), false);
});

test('a window without a title yet is held until the title arrives', () => {
    assert.equal(shouldHoldWindowUntilRestored(null, false), true);
    assert.equal(shouldHoldWindowUntilRestored('', true), true);
    assert.equal(shouldHoldWindowUntilRestored(undefined, false), true);
});

test('missing saved monitor metadata resolves to the primary monitor', () => {
    assert.equal(resolveMonitorIndex(null, MONITORS, PRIMARY), PRIMARY);
    assert.equal(resolveMonitorIndex(undefined, MONITORS, PRIMARY), PRIMARY);
});

// --- computeSnap -------------------------------------------------------------
// Work area used by the snap tests: a 1920x1080-ish logical desktop.
const WA = rect(0, 0, 1920, 1040);

test('snap: no targets means no snap and no guides', () => {
    const r = rect(100, 100, 300, 200);
    const res = computeSnap(r, {rects: [], workArea: null});
    assert.deepEqual(res.rect, r);
    assert.deepEqual(res.guides, []);
    assert.equal(res.snapped.x, false);
});

test('snap: invalid rect is returned untouched (no NaN propagation)', () => {
    const res = computeSnap(rect(NaN, 0, 300, 200), {rects: [rect(0, 0, 300, 200)], workArea: WA});
    assert.ok(Number.isNaN(res.rect.x));
    assert.deepEqual(res.guides, []);
});

test('snap: flush adjacency to the right side of a neighbour (gap 0)', () => {
    const other = rect(400, 100, 300, 200);
    // 4px left of flush: dragged.x should snap to other.x + other.width.
    const r = rect(696, 300, 300, 200);
    const res = computeSnap(r, {rects: [other], workArea: null});
    assert.equal(res.rect.x, 700);
    assert.equal(res.snapped.x, true);
    const g = res.guides.find(g => g.orientation === 'v');
    assert.equal(g.at, 700);
    assert.equal(g.kind, 'adjacent');
});

test('snap: flush adjacency honours the configured gap', () => {
    const other = rect(400, 100, 300, 200);
    const r = rect(712, 300, 300, 200);
    const res = computeSnap(r, {rects: [other], workArea: null, gap: 8});
    assert.equal(res.rect.x, 708);
});

test('snap: flush adjacency on all four sides', () => {
    const other = rect(400, 400, 300, 200);
    // left of other: my right == other.left
    assert.equal(computeSnap(rect(96, 500, 300, 200), {rects: [other]}).rect.x, 100);
    // above other: my bottom == other.top
    assert.equal(computeSnap(rect(500, 196, 300, 200), {rects: [other]}).rect.y, 200);
    // below other: my top == other.bottom
    assert.equal(computeSnap(rect(500, 604, 300, 200), {rects: [other]}).rect.y, 600);
});

test('snap: alignment of lefts, bottoms and centres', () => {
    const other = rect(400, 400, 300, 200);
    assert.equal(computeSnap(rect(404, 900, 250, 180), {rects: [other]}).rect.x, 400);
    assert.equal(computeSnap(rect(900, 404, 250, 180), {rects: [other]}).rect.y, 400);
    // centres coinciding -> x = (400+150) - 125 = 425
    assert.equal(computeSnap(rect(420, 900, 250, 180), {rects: [other]}).rect.x, 425);
});

test('snap: beyond engage distance nothing snaps', () => {
    const other = rect(400, 100, 300, 200);
    const res = computeSnap(rect(720, 300, 300, 200), {rects: [other]});
    assert.equal(res.rect.x, 720);
    assert.equal(res.snapped.x, false);
});

test('snap: hysteresis holds an engaged candidate to 12px, then releases', () => {
    const other = rect(400, 100, 300, 200);
    const first = computeSnap(rect(696, 300, 300, 200), {rects: [other]});
    assert.equal(first.rect.x, 700);
    // 10px away raw: beyond engage (8) but inside release (12) -> stays snapped.
    const held = computeSnap(rect(690, 300, 300, 200), {rects: [other], active: first.active});
    assert.equal(held.rect.x, 700);
    // 20px away: released.
    const rel = computeSnap(rect(680, 300, 300, 200), {rects: [other], active: held.active});
    assert.equal(rel.rect.x, 680);
});

test('snap: axes are independent (X to one neighbour, Y to another)', () => {
    const a = rect(400, 100, 300, 200);
    const b = rect(1200, 500, 300, 200);
    const res = computeSnap(rect(703, 503, 300, 200), {rects: [a, b]});
    assert.equal(res.rect.x, 700); // flush with a (right side)
    assert.equal(res.rect.y, 500); // aligned top with b
});

test('snap: nearest candidate wins, adjacency wins ties', () => {
    const other = rect(400, 100, 300, 200);
    // Equidistant: dragged left is 4px from aligning with other.left and from
    // flush... construct: at x=404 align-start delta=-4; adjacency from a
    // second note at right=396+8gap... simpler: two targets engineered so
    // deltas tie; adjacency must win by kind priority.
    const leftNote = rect(96, 100, 300, 200); // right edge 396; flush+gap8 = 404... no gap default 0 -> flush at 396
    const res0 = computeSnap(rect(400, 300, 300, 200), {rects: [leftNote, other], gap: 0});
    // flush to leftNote: 396 (delta -4); align to other.left: 400 (delta 0) -> nearest wins regardless.
    assert.equal(res0.rect.x, 400);
    const res = computeSnap(rect(398, 300, 300, 200), {rects: [leftNote, other]});
    // align delta +2 vs adjacency delta -2: tie -> adjacency wins.
    assert.equal(res.rect.x, 396);
});

test('snap: work-area edges and centre attract', () => {
    assert.equal(computeSnap(rect(5, 300, 300, 200), {workArea: WA}).rect.x, 0);
    assert.equal(computeSnap(rect(1615, 300, 300, 200), {workArea: WA}).rect.x, 1620);
    assert.equal(computeSnap(rect(814, 300, 300, 200), {workArea: WA}).rect.x, 810);
    assert.equal(computeSnap(rect(300, 835, 300, 200), {workArea: WA}).rect.y, 840);
});

test('snap: equal spacing between two notes snaps centred with bands', () => {
    const left = rect(100, 100, 300, 200);
    const right = rect(1000, 100, 300, 200);
    // Centred x = (400 + 1000 - 300) / 2 = 550; drag to 554 (4px off).
    const res = computeSnap(rect(554, 120, 300, 200), {rects: [left, right]});
    assert.equal(res.rect.x, 550);
    assert.equal(res.bands.length, 2);
    assert.deepEqual(res.bands.map(b => b.label), ['150px', '150px']);
    assert.equal(res.bands[0].from, 400);
    assert.equal(res.bands[1].to, 1000);
});

test('snap: equal spacing against the work-area edge', () => {
    const right = rect(1000, 100, 300, 200);
    // Centred between wa.x=0 and right.left=1000: x = (0 + 1000 - 300)/2 = 350.
    const res = computeSnap(rect(354, 120, 300, 200), {rects: [right], workArea: WA});
    assert.equal(res.rect.x, 350);
    assert.equal(res.bands.length, 2);
});

test('snap: a closer alignment beats a farther spacing candidate', () => {
    const left = rect(100, 100, 300, 200);
    const right = rect(1004, 100, 300, 200);
    // Spacing centre = (400+1004-300)/2 = 552. Align top... use x=556:
    // spacing delta -4; align-right-to... construct nearer align: left2 note
    // whose left edge is 558.
    const aligner = rect(558, 600, 300, 200);
    const res = computeSnap(rect(556, 120, 300, 200), {rects: [left, right, aligner]});
    // aligner.left delta +2 beats spacing delta -4.
    assert.equal(res.rect.x, 558);
    assert.equal(res.bands.length, 0);
});

test('snap resize: right edge snaps to a neighbour edge, anchor kept', () => {
    const other = rect(700, 100, 300, 200);
    const r = rect(100, 300, 596, 200); // right edge 696, 4px from 700
    const res = computeSnap(r, {rects: [other], mode: 'resize', resizeEdges: {x: 'end', y: null}});
    assert.equal(res.rect.x, 100);
    assert.equal(res.rect.width, 600);
    const g = res.guides.find(g => g.orientation === 'v');
    assert.equal(g.at, 700);
});

test('snap resize: left edge snaps and moves x, right edge anchored', () => {
    const other = rect(400, 100, 300, 200);
    const r = rect(404, 300, 300, 200); // left edge 4px from other.left
    const res = computeSnap(r, {rects: [other], mode: 'resize', resizeEdges: {x: 'start', y: null}});
    assert.equal(res.rect.x, 400);
    assert.equal(res.rect.x + res.rect.width, 704);
});

test('snap resize: corner snaps both axes independently', () => {
    const other = rect(700, 500, 300, 200);
    const r = rect(100, 100, 597, 397);
    const res = computeSnap(r, {rects: [other], mode: 'resize', resizeEdges: {x: 'end', y: 'end'}});
    assert.equal(res.rect.width, 600);
    assert.equal(res.rect.height, 400);
});

test('snap resize: snap that would invert the size is rejected', () => {
    const other = rect(150, 100, 300, 200);
    const r = rect(100, 300, 300, 200);
    // Left edge dragged to other.right (450) would invert width -> rejected;
    // nearer valid candidates may still engage, but width stays positive.
    const res = computeSnap(r, {rects: [other], mode: 'resize', resizeEdges: {x: 'start', y: null}});
    assert.ok(res.rect.width > 0);
});

test('snap resize: no dragged edge on an axis means no snap on it', () => {
    const other = rect(400, 100, 300, 200);
    const res = computeSnap(rect(404, 300, 300, 200),
        {rects: [other], mode: 'resize', resizeEdges: {x: null, y: null}});
    assert.deepEqual(res.rect, rect(404, 300, 300, 200));
});

test('sanitizeSnapGap clamps and rejects non-finite values', () => {
    assert.equal(sanitizeSnapGap(0), 0);
    assert.equal(sanitizeSnapGap(8.4), 8);
    assert.equal(sanitizeSnapGap(-5), 0);
    assert.equal(sanitizeSnapGap(500), 64);
    assert.equal(sanitizeSnapGap(NaN), 0);
    assert.equal(sanitizeSnapGap(undefined), 0);
});

test('snap: degenerate work area is ignored, notes still snap', () => {
    const other = rect(400, 100, 300, 200);
    const res = computeSnap(rect(696, 300, 300, 200),
        {rects: [other], workArea: rect(0, 0, 0, 0)});
    assert.equal(res.rect.x, 700);
});

test('snap resize: corner guide spans reach the snapped corner', () => {
    // X snaps flush to the work-area right edge (700), Y snaps to the other
    // note's top (500). The horizontal guide must span the *snapped* width
    // (to=700), not the pre-snap right edge (696).
    const other = rect(400, 500, 100, 10);
    const wa = rect(0, 0, 700, 1040);
    const res = computeSnap(rect(100, 100, 596, 396), {
        rects: [other], workArea: wa, mode: 'resize',
        resizeEdges: {x: 'end', y: 'end'},
    });
    assert.equal(res.rect.width, 600);
    assert.equal(res.rect.height, 400);
    const h = res.guides.find(g => g.orientation === 'h');
    assert.equal(h.at, 500);
    assert.equal(h.to, 700);
});

// --- computeArrangeLayout -------------------------------------------------------

const size = (width, height) => ({width, height});
const inside = (r, wa) => r.x >= wa.x && r.y >= wa.y
    && r.x + r.width <= wa.x + wa.width && r.y + r.height <= wa.y + wa.height;

test('arrange: ARRANGE_MIN_PX matches the 120px schema/preferences floor', () => {
    assert.equal(ARRANGE_MIN_PX, 120);
});

test('arrange: empty or invalid input yields no rects', () => {
    assert.deepEqual(computeArrangeLayout([], WA, 0), []);
    assert.deepEqual(computeArrangeLayout(null, WA, 0), []);
    assert.deepEqual(computeArrangeLayout([size(200, 200)], null, 0), []);
    assert.deepEqual(computeArrangeLayout([size(200, 200)], rect(0, 0, 0, 100), 0), []);
});

test('arrange: a single note is centred in the work area at natural size', () => {
    const res = computeArrangeLayout([size(300, 200)], WA, 0);
    assert.deepEqual(res, [rect(810, 420, 300, 200)]);
});

test('arrange: equal-area grids break ties toward the balanced block', () => {
    const res = computeArrangeLayout(
        [size(300, 300), size(300, 300), size(300, 300), size(300, 300)], WA, 0);
    // 4x1, 2x2 and 1x4 all occupy 360000px² (1x4 exceeds the work-area
    // height); the 2x2 block's aspect is closest to the work area's,
    // so it wins over the single row.
    assert.deepEqual(res, [
        rect(660, 220, 300, 300), rect(960, 220, 300, 300),
        rect(660, 520, 300, 300), rect(960, 520, 300, 300),
    ]);
});

test('arrange: rows stretch notes to the row height (live 5-note case)', () => {
    // Sizes from the live session at gap 1. The winning grid is 3+2:
    // the first row's short notes stretch from 137px to the row height
    // (290px, the tallest note in the row) so their bottoms align with
    // the tall note's and the second row sits exactly 1px below them —
    // no notch of desktop under the short notes, and no space between
    // any neighbouring notes beyond the gap.
    const wa = rect(2560, 701, 2560, 1384);
    const res = computeArrangeLayout(
        [size(206, 137), size(206, 137), size(206, 290), size(264, 358), size(264, 358)],
        wa, 1);
    assert.deepEqual(res, [
        rect(3530, 1069, 206, 290),
        rect(3530 + 207, 1069, 206, 290),
        rect(3530 + 414, 1069, 206, 290),
        rect(3530, 1360, 264, 358),
        rect(3530 + 265, 1360, 264, 358),
    ]);
    // Widths are never stretched (wrapping stays as measured) and the
    // row gap is exactly the configured gap everywhere.
    assert.equal(res[1].x - (res[0].x + res[0].width), 1);
    assert.equal(res[2].x - (res[1].x + res[1].width), 1);
    assert.equal(res[4].x - (res[3].x + res[3].width), 1);
    assert.equal(res[3].y - (res[0].y + res[0].height), 1);
    assert.equal(res[4].y - (res[2].y + res[2].height), 1);
});

test('arrange: regression — short note leaves no space above the note below (screenshot case)', () => {
    // Live payload from the bug report: a 206x290 note beside a
    // 264x358 note, with a second 264x358 note below. The old
    // free-form packing put the lower note 73px (358-290+gap 5) below
    // the short note — the tall neighbour forced it down, leaving a
    // visible strip of desktop between them — because the lower note
    // is wider than the short one and overlaps the tall neighbour.
    // Stretching the short note to its row height (358) closes that
    // strip: every pair of neighbours is now separated by exactly
    // the 5px snap gap, and widths stay at their natural sizes.
    const wa = rect(2560, 701, 2560, 1384);
    const res = computeArrangeLayout(
        [size(206, 290), size(264, 358), size(264, 358)], wa, 5);
    assert.deepEqual(res, [
        rect(3603, 1033, 206, 358),
        rect(3814, 1033, 264, 358),
        rect(3603, 1396, 264, 358),
    ]);
    assert.equal(res[1].x - (res[0].x + res[0].width), 5);
    assert.equal(res[2].y - (res[0].y + res[0].height), 5);
    assert.equal(res[2].y - (res[1].y + res[1].height), 5);
});

test('arrange: no space between notes beyond the gap in any fitting scenario', () => {
    // Group the result into rows by shared top edge: within a row,
    // neighbours are separated by exactly `gap` and share a bottom
    // edge (height stretch); consecutive rows are separated by
    // exactly `gap`. Notes are never narrower/shorter than natural
    // (only stretched taller) unless the whole grid had to shrink to
    // fit, which the shrink scenarios cover separately below.
    const scenarios = [
        {sizes: [size(206, 290), size(264, 358), size(264, 358)], wa: rect(2560, 701, 2560, 1384), gap: 5},
        {sizes: [size(206, 137), size(206, 137), size(206, 290), size(264, 358), size(264, 358)], wa: rect(2560, 701, 2560, 1384), gap: 1},
        {sizes: [size(320, 240), size(180, 420), size(500, 200), size(210, 210), size(260, 300)], wa: WA, gap: 8},
        {sizes: Array.from({length: 9}, () => size(300, 300)), wa: WA, gap: 12},
        {sizes: [size(200, 120), size(300, 150), size(180, 400), size(420, 160)], wa: WA, gap: 0},
        {sizes: [size(150, 500), size(150, 500), size(700, 180)], wa: WA, gap: 6},
    ];
    for (const {sizes, wa, gap} of scenarios) {
        const res = computeArrangeLayout(sizes, wa, gap);
        assert.equal(res.length, sizes.length);
        res.forEach((r, i) => {
            assert.ok(inside(r, wa), `inside work area: ${JSON.stringify(r)}`);
            assert.equal(r.width, sizes[i].width, 'widths stay natural');
            assert.ok(r.height >= sizes[i].height, 'never shorter than natural');
        });
        const rows = new Map();
        for (const r of res) {
            if (!rows.has(r.y))
                rows.set(r.y, []);
            rows.get(r.y).push(r);
        }
        const rowTops = [...rows.keys()].sort((a, b) => a - b);
        rowTops.forEach((top, rowIdx) => {
            const row = rows.get(top).sort((a, b) => a.x - b.x);
            const bottom = top + row[0].height;
            for (const r of row)
                assert.equal(r.y + r.height, bottom, 'row bottoms align (stretched)');
            for (let i = 1; i < row.length; i++)
                assert.equal(row[i].x - (row[i - 1].x + row[i - 1].width), gap,
                    'same-row neighbours separated by exactly the gap');
            if (rowIdx > 0) {
                const prev = rows.get(rowTops[rowIdx - 1]);
                assert.equal(top - (rowTops[rowIdx - 1] + prev[0].height), gap,
                    'rows separated by exactly the gap');
            }
        });
    }
});

test('arrange: two notes fall back to the strip matching the screen shape', () => {
    // Every 2-note grid is a strip; on a portrait work area the
    // column's aspect is closest to the screen's, so it wins.
    const wa = rect(0, 0, 800, 1600);
    const res = computeArrangeLayout([size(206, 137), size(206, 137)], wa, 1);
    assert.deepEqual(res, [
        rect(297, 663, 206, 137),
        rect(297, 801, 206, 137),
    ]);
});

test('arrange: chosen packing beats strips, or uses both axes', () => {
    // The packing search includes the single-row and single-column
    // arrangements as candidates, but strips are excluded whenever a
    // both-axes packing fits — so the chosen block is either at
    // least as compact as a fitting strip, or it uses both axes.
    const blockFor = (sizes, cols, gap) => {
        const colW = new Array(cols).fill(0);
        const colH = new Array(cols).fill(0);
        for (const s of sizes) {
            let c = 0;
            for (let j = 1; j < cols; j++) {
                if (colH[j] < colH[c]) c = j;
            }
            colH[c] += (colH[c] > 0 ? gap : 0) + s.height;
            colW[c] = Math.max(colW[c], s.width);
        }
        const totalW = colW.reduce((a, w) => a + w, 0) + gap * (cols - 1);
        const totalH = Math.max(...colH);
        return {totalW, totalH, fits: totalW <= WA.width && totalH <= WA.height};
    };
    const scenarios = [
        [size(206, 137), size(520, 640), size(180, 200), size(320, 320)],
        [size(600, 200), size(200, 600), size(200, 200), size(450, 300), size(300, 380)],
        [size(150, 500), size(150, 500), size(700, 180)],
    ];
    for (const sizes of scenarios) {
        const res = computeArrangeLayout(sizes, WA, 6);
        const minX = Math.min(...res.map(r => r.x));
        const maxX = Math.max(...res.map(r => r.x + r.width));
        const minY = Math.min(...res.map(r => r.y));
        const maxY = Math.max(...res.map(r => r.height + r.y));
        const chosenArea = (maxX - minX) * (maxY - minY);
        for (const cols of [1, sizes.length]) {
            const strip = blockFor(sizes, cols, 6);
            if (!strip.fits || chosenArea <= strip.totalW * strip.totalH)
                continue;
            // A strip may only be beaten in area by a both-axes
            // packing (wider than the widest note, taller than the
            // tallest) — strips are excluded when one fits.
            assert.ok(maxX - minX > Math.max(...sizes.map(s => s.width))
                && maxY - minY > Math.max(...sizes.map(s => s.height)),
                `block area ${chosenArea} exceeds ${cols === 1 ? 'column' : 'row'} area ${strip.totalW * strip.totalH} without using both axes`);
        }
    }
});

test('arrange: the snap gap separates tiled notes', () => {
    const res = computeArrangeLayout([size(200, 120), size(200, 120)], WA, 10);
    assert.deepEqual(res, [rect(755, 460, 200, 120), rect(965, 460, 200, 120)]);
});

test('arrange: heterogeneous sizes keep input order and per-note sizes', () => {
    // Two notes: every grid is a strip, so the fallback picks the
    // strip whose aspect is closest to the work area's — here the
    // column (300x270, near-square) over the row (500x150).
    const res = computeArrangeLayout([size(200, 120), size(300, 150)], WA, 0);
    assert.deepEqual(res, [rect(810, 385, 200, 120), rect(810, 505, 300, 150)]);
});

test('arrange: non-finite sizes fall back to the minimum size', () => {
    const res = computeArrangeLayout([{width: NaN, height: Infinity}], WA, 0);
    assert.deepEqual(res, [rect(900, 460, ARRANGE_MIN_PX, ARRANGE_MIN_PX)]);
});

test('arrange: oversized naturals are clamped to the work area', () => {
    const res = computeArrangeLayout([size(5000, 5000)], WA, 0);
    assert.deepEqual(res, [rect(0, 0, WA.width, WA.height)]);
});

test('arrange: when naturals do not fit, notes shrink uniformly onto the screen', () => {
    const wa = rect(0, 0, 700, 500);
    const res = computeArrangeLayout(
        [size(400, 300), size(400, 300), size(400, 300), size(400, 300)], wa, 0);
    assert.equal(res.length, 4);
    for (const r of res) {
        assert.ok(inside(r, wa), `rect inside work area: ${JSON.stringify(r)}`);
        assert.ok(r.width < 400 && r.height < 300, 'shrunk below natural size');
        assert.equal(r.width, res[0].width, 'uniform scale');
        assert.equal(r.height, res[0].height, 'uniform scale');
    }
    // 2x2 grid at the fitted scale: two distinct rows.
    assert.equal(new Set(res.map(r => r.y)).size, 2);
});

test('arrange: minimum-size notes that still cannot fit are clamped on-screen', () => {
    const wa = rect(0, 0, 300, 300);
    const res = computeArrangeLayout(
        Array.from({length: 10}, () => size(200, 200)), wa, 0);
    assert.equal(res.length, 10);
    for (const r of res) {
        assert.ok(inside(r, wa), `rect inside work area: ${JSON.stringify(r)}`);
        assert.equal(r.width, ARRANGE_MIN_PX);
        assert.equal(r.height, ARRANGE_MIN_PX);
    }
});

test('arrange: regression — enforced minimum sizes must not overlap (144px asked, 206px actual)', () => {
    // Live bug: the app measured 144px-wide notes, Mutter enforced the
    // headerbar-driven 206px minimum width, and the second note was
    // placed 145px from the first — inside it. Layout at the enforced
    // sizes (what the extension's verification pass relearns) must
    // space notes by their actual size: no overlap, still centred.
    const wa = rect(2560, 701, 2560, 1384);
    const res = computeArrangeLayout([size(206, 137), size(206, 137)], wa, 1);
    assert.deepEqual(res, [
        rect(3634, 1325, 206, 137),
        rect(3841, 1325, 206, 137),
    ]);
    assert.ok(res[1].x >= res[0].x + res[0].width, 'notes do not overlap');
});

test('arrange: no rects overlap whenever a fitting grid exists', () => {
    const overlaps = (a, b) => a.x < b.x + b.width && b.x < a.x + a.width
        && a.y < b.y + b.height && b.y < a.y + a.height;
    const scenarios = [
        {sizes: [size(144, 137), size(144, 137)], wa: rect(2560, 701, 2560, 1384), gap: 1},
        {sizes: [size(206, 137), size(206, 137)], wa: rect(2560, 701, 2560, 1384), gap: 1},
        {sizes: [size(320, 240), size(180, 420), size(500, 200), size(210, 210), size(260, 300)], wa: WA, gap: 8},
        {sizes: Array.from({length: 9}, () => size(300, 300)), wa: WA, gap: 12},
        {sizes: [size(900, 900), size(900, 200), size(200, 900)], wa: WA, gap: 0},
    ];
    for (const {sizes, wa, gap} of scenarios) {
        const res = computeArrangeLayout(sizes, wa, gap);
        assert.equal(res.length, sizes.length);
        for (const r of res)
            assert.ok(inside(r, wa), `inside work area: ${JSON.stringify(r)}`);
        for (let i = 0; i < res.length; i++) {
            for (let j = i + 1; j < res.length; j++) {
                assert.ok(!overlaps(res[i], res[j]),
                    `no overlap between ${JSON.stringify(res[i])} and ${JSON.stringify(res[j])}`);
            }
        }
    }
});

test('arrange: work-area offset is honoured when centring', () => {
    const wa = rect(2560, 701, 1920, 1040);
    const res = computeArrangeLayout([size(300, 200)], wa, 0);
    assert.deepEqual(res, [rect(2560 + 810, 701 + 420, 300, 200)]);
});
