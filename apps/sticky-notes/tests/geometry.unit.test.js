import {test} from 'node:test';
import assert from 'node:assert/strict';

import {
    computeRelative,
    isDefaultPlacementWindowTitle,
    rectFromRelative,
    rectsMatch,
    resolveMonitorIndex,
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
