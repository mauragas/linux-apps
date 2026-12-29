// Pure helpers for the shared single-file data store, extension side.
//
// The file format is {v:1, settings:{...}, notes:[...],
// windowPositions:{...}}: the app owns settings+notes, this extension owns
// windowPositions. Both writers preserve the other sections by re-reading
// the file and replacing only their own section (see app/src/store.ts for
// the app side — keep the wrapper shape and validation in sync).

import {isDefaultPlacementWindowTitle} from './geometry.js';

// File name for a folder selection (Preferences → Data): choosing a
// directory stores `<folder>/sticky-notes.json`. Keep in sync with
// DEFAULT_DATA_FILENAME in app/src/store.ts.
export const DATA_FILENAME = 'sticky-notes.json';

/**
 * Resolve a selected/configured path to the data file it denotes: a
 * directory path gains DATA_FILENAME, anything else is unchanged.
 * Whether the path is a directory is the caller's to determine (the
 * extension queries Gio; tests pass it directly).
 */
export function resolveDataPath(path, isDirectory) {
    if (!path)
        return '';
    if (!isDirectory)
        return path;
    return path.endsWith('/') ? `${path}${DATA_FILENAME}` : `${path}/${DATA_FILENAME}`;
}

const isPlainObject = v =>
    !!v && typeof v === 'object' && !Array.isArray(v);

/**
 * Keep only well-formed position entries (same rules the extension has
 * always applied to its state file): finite rects, and no entries for
 * default-placement windows (all-notes / empty notes / Preferences),
 * which are never restored or re-saved. Non-object input yields {}.
 */
export function sanitizePositions(value) {
    if (!isPlainObject(value))
        return {};
    return Object.fromEntries(
        Object.entries(value).filter(([title, v]) =>
            !isDefaultPlacementWindowTitle(title)
            && isPlainObject(v)
            && [v.x, v.y, v.width, v.height].every(Number.isFinite)));
}

/**
 * Parse + validate the shared file wrapper. Returns
 * {ok:true, data:{v:1, settings, notes, windowPositions}} with missing
 * sections defaulted, or {ok:false, error} for unparseable JSON / wrong
 * shape. Normalization mirrors normalize_data_file in app/src/store.ts
 * (the app additionally filters notes entries with isValidNote).
 */
export function parseDataFile(text) {
    let parsed;
    try {
        parsed = JSON.parse(text);
    } catch (e) {
        return {ok: false, error: `${e}`};
    }
    if (!isPlainObject(parsed) || parsed.v !== 1)
        return {ok: false, error: 'expected an object with v:1'};

    if (parsed.notes !== undefined && !Array.isArray(parsed.notes))
        return {ok: false, error: 'notes is not an array'};
    if (parsed.settings !== undefined && !isPlainObject(parsed.settings))
        return {ok: false, error: 'settings is not an object'};
    if (parsed.windowPositions !== undefined
        && !isPlainObject(parsed.windowPositions))
        return {ok: false, error: 'windowPositions is not an object'};

    return {
        ok: true,
        data: {
            v: 1,
            settings: parsed.settings ?? {},
            notes: parsed.notes ?? [],
            windowPositions: parsed.windowPositions ?? {},
        },
    };
}

/** The validated positions section of a parsed data file. */
export function extractPositions(data) {
    return sanitizePositions(data?.windowPositions);
}

/**
 * A data file like `data` but with the positions section replaced;
 * settings/notes are preserved verbatim (defaults when absent/invalid).
 */
export function mergePositions(data, positions) {
    return {
        v: 1,
        settings: isPlainObject(data?.settings) ? data.settings : {},
        notes: Array.isArray(data?.notes) ? data.notes : [],
        windowPositions: positions,
    };
}

export function serializeDataFile(data) {
    return JSON.stringify(data, null, 2);
}
