import {test} from 'node:test';
import assert from 'node:assert/strict';

import {
    DATA_FILENAME,
    extractPositions,
    mergePositions,
    parseDataFile,
    resolveDataPath,
    sanitizePositions,
    serializeDataFile,
} from '../datafile.js';

const rect = (x, y, width, height) => ({x, y, width, height});

test('resolveDataPath appends the default file name for folders only', () => {
    assert.equal(DATA_FILENAME, 'sticky-notes.json');
    assert.equal(resolveDataPath('/backups', true), '/backups/sticky-notes.json');
    assert.equal(resolveDataPath('/backups/', true), '/backups/sticky-notes.json');
    assert.equal(resolveDataPath('/', true), '/sticky-notes.json');
    assert.equal(resolveDataPath('/backups/my.json', false), '/backups/my.json');
    assert.equal(resolveDataPath('', true), '');
    assert.equal(resolveDataPath('', false), '');
});

test('parseDataFile accepts a full v1 file and defaults missing sections', () => {
    const full = parseDataFile(JSON.stringify({
        v: 1,
        settings: {font: 'Sans 12'},
        notes: [{uuid: 'x'}],
        windowPositions: {'My note': rect(1, 2, 300, 200)},
    }));
    assert.equal(full.ok, true);
    assert.deepEqual(full.data.settings, {font: 'Sans 12'});
    assert.equal(full.data.notes.length, 1);
    assert.deepEqual(full.data.windowPositions, {'My note': rect(1, 2, 300, 200)});

    // Legacy notes.json shape is a valid subset.
    const legacy = parseDataFile(JSON.stringify({v: 1, notes: []}));
    assert.equal(legacy.ok, true);
    assert.deepEqual(legacy.data.settings, {});
    assert.deepEqual(legacy.data.windowPositions, {});

    const bare = parseDataFile(JSON.stringify({v: 1}));
    assert.equal(bare.ok, true);
    assert.deepEqual(bare.data.notes, []);
});

test('parseDataFile rejects unparseable and wrong-shape input', () => {
    for (const bad of [
        'not json',
        '',
        'null',
        '[1,2]',
        '"text"',
        JSON.stringify({v: 2, notes: []}),
        JSON.stringify({v: 1, notes: {}}),
        JSON.stringify({v: 1, settings: []}),
        JSON.stringify({v: 1, windowPositions: 'nope'}),
    ]) {
        const result = parseDataFile(bad);
        assert.equal(result.ok, false, `should reject: ${bad}`);
        assert.equal(typeof result.error, 'string');
    }
});

test('sanitizePositions keeps only finite rects with non-default titles', () => {
    const entry = {
        ...rect(0, 0, 100, 100),
        monitor: {connector: 'DP-1'},
        relative: {x: 0, y: 0, width: 0.5, height: 0.5},
    };
    const result = sanitizePositions({
        'Good title': entry,
        'Sticky Notes': rect(0, 0, 100, 100),   // all-notes: default placement
        'Sticky Note': rect(0, 0, 100, 100),    // empty note: default placement
        'Preferences': rect(0, 0, 100, 100),    // preferences: not a note, never saved/restored
        'NaN width': {x: 0, y: 0, width: NaN, height: 10},
        'Missing fields': {x: 0},
        'Not an object': 'oops',
        'Null entry': null,
    });
    assert.deepEqual(result, {'Good title': entry});
});

test('sanitizePositions tolerates non-object input', () => {
    for (const bad of [undefined, null, 42, 'x', []])
        assert.deepEqual(sanitizePositions(bad), {});
});

test('extractPositions returns the sanitized windowPositions section', () => {
    const data = {
        v: 1,
        settings: {},
        notes: [],
        windowPositions: {
            'Kept': rect(10, 20, 300, 200),
            'Sticky Notes': rect(0, 0, 10, 10),
            'Dropped': {x: Infinity, y: 0, width: 1, height: 1},
        },
    };
    assert.deepEqual(extractPositions(data), {'Kept': rect(10, 20, 300, 200)});
    assert.deepEqual(extractPositions(undefined), {});
    assert.deepEqual(extractPositions({}), {});
});

test('mergePositions replaces only the positions section', () => {
    const base = {
        v: 1,
        settings: {font: 'Monospace 11'},
        notes: [{uuid: 'a', content: 'hello'}],
        windowPositions: {'Old title': rect(0, 0, 100, 100)},
    };
    const merged = mergePositions(base, {'New title': rect(5, 6, 300, 200)});
    assert.equal(merged.v, 1);
    assert.deepEqual(merged.settings, base.settings);
    assert.deepEqual(merged.notes, base.notes);
    assert.deepEqual(merged.windowPositions, {'New title': rect(5, 6, 300, 200)});
});

test('mergePositions defaults absent/invalid base sections', () => {
    for (const base of [undefined, null, {}, {settings: [], notes: 'x'}]) {
        const merged = mergePositions(base, {});
        assert.deepEqual(merged, {v: 1, settings: {}, notes: [], windowPositions: {}});
    }
});

test('serialize -> parse round-trips, preserving other sections', () => {
    const data = {
        v: 1,
        settings: {'confirm-delete': false, 'default-style': 'pink'},
        notes: [{v: 1, uuid: 'u', content: 'line1\nline2', tags: []}],
        windowPositions: {'line1': {...rect(1, 2, 3, 4), monitor: {connector: 'HDMI-1'}}},
    };
    const reparsed = parseDataFile(serializeDataFile(data));
    assert.equal(reparsed.ok, true);
    assert.deepEqual(reparsed.data, data);
});
