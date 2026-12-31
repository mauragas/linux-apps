import Gio from "gi://Gio";
import GLib from "gi://GLib";

import {
  apply_settings_snapshot,
  collect_settings_snapshot,
  INote,
  Note,
  settings,
  SETTINGS_SNAPSHOT_KEYS,
  Style,
} from "./util.js";

/** Distinguishes the load/save failures callers need to react to. */
enum StickyErrorType {
  FILE_NOT_FOUND,
  FILE_CORRUPTED,
  NO_PERMISSION,
  UNKNOWN,
}

class StickyError extends Error {
  readonly type: StickyErrorType;

  constructor(type: StickyErrorType, message: string) {
    super(message);
    this.name = "StickyError";
    this.type = type;
  }
}

const decoder = new TextDecoder();
const encoder = new TextEncoder();

// Note files are named `<uuid>.json`. Anything else in the notes directory
// is not ours to manage, and a UUID is never allowed to escape the directory
// via `../` segments in a corrupt or tampered note file.
const UUID_RE =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

const notesDir = Gio.file_new_for_path(
  GLib.build_filenamev([GLib.get_user_data_dir(), pkg.name, "notes"]),
);

// Legacy single-file store (`notes.json`), migrated to per-note files.
const legacyFile = Gio.file_new_for_path(
  GLib.build_filenamev([GLib.get_user_data_dir(), pkg.name, "notes.json"]),
);

// The extension's own state file, used only to seed `windowPositions` when a
// data file is first created. The path mirrors extension.js (`this.uuid` is
// "sticky-notes", see metadata.json); keep the two in sync.
const extensionStateFile = Gio.file_new_for_path(
  GLib.build_filenamev([
    GLib.get_user_state_dir(),
    "gnome-shell",
    "sticky-notes",
    "window-state.json",
  ]),
);

interface LegacyData {
  v: 1;
  notes: INote[];
}

/**
 * Parsed shared data file (see the "single-file" design): app-owned
 * `settings` + `notes`, extension-owned `windowPositions`. A legacy
 * `notes.json` (`{v:1, notes:[...]}`) is a valid subset.
 */
interface DataFileData {
  v: 1;
  settings: Record<string, unknown>;
  notes: INote[];
  windowPositions: Record<string, unknown>;
}

const isFiniteNumber = (value: unknown): value is number =>
  typeof value === "number" && Number.isFinite(value);

const isPlainObject = (value: unknown): value is Record<string, unknown> =>
  !!value && typeof value === "object" && !Array.isArray(value);

function isValidNote(data: unknown): data is INote {
  if (!data || typeof data !== "object") return false;
  const note = data as Record<string, unknown>;
  return note.v === 1
    && typeof note.uuid === "string" && UUID_RE.test(note.uuid)
    && typeof note.content === "string"
    && typeof note.title === "string"
    && isFiniteNumber(note.style) && Number.isInteger(note.style)
    && note.style >= Style.yellow && note.style <= Style.window
    && Array.isArray(note.tags) && note.tags.every((tag) =>
      tag && typeof tag === "object"
      && typeof tag.name === "string"
      && isFiniteNumber(tag.start) && tag.start >= 0
      && isFiniteNumber(tag.end) && tag.end >= tag.start
    )
    && (typeof note.modified === "string" || typeof note.modified === "number")
    && !Number.isNaN(new Date(note.modified as string).getTime())
    && isFiniteNumber(note.width) && note.width > 0
    && isFiniteNumber(note.height) && note.height > 0
    && (note.open === undefined || typeof note.open === "boolean");
}

const ensure_dir = (dir: Gio.File) => {
  try {
    dir.make_directory_with_parents(null);
  } catch (e: unknown) {
    if (e instanceof GLib.Error) {
      if (!e.matches(Gio.IOErrorEnum, Gio.IOErrorEnum.EXISTS)) {
        throw new StickyError(
          StickyErrorType.NO_PERMISSION,
          "Failed to create notes directory",
        );
      }
    } else {
      throw e;
    }
  }
};

const load_json = (file: Gio.File): unknown => {
  let contents: Uint8Array;
  try {
    [, contents] = file.load_contents(null);
  } catch (e) {
    if (e instanceof GLib.Error) {
      const type = e.matches(Gio.IOErrorEnum, Gio.IOErrorEnum.NOT_FOUND)
        ? StickyErrorType.FILE_NOT_FOUND
        : StickyErrorType.UNKNOWN;
      throw new StickyError(type, "Failed to load notes");
    }
    throw e;
  }

  try {
    return JSON.parse(decoder.decode(contents));
  } catch {
    throw new StickyError(
      StickyErrorType.FILE_CORRUPTED,
      "Failed to parse notes",
    );
  }
};

const save_file = (file: Gio.File, data: unknown) => {
  const string = JSON.stringify(data, null, 2);

  try {
    return file.replace_contents(
      encoder.encode(string),
      null,
      false,
      Gio.FileCreateFlags.NONE,
      null,
    );
  } catch (e) {
    if (e instanceof GLib.Error) {
      const type = e.matches(Gio.IOErrorEnum, Gio.IOErrorEnum.PERMISSION_DENIED)
        ? StickyErrorType.NO_PERMISSION
        : StickyErrorType.UNKNOWN;
      throw new StickyError(type, "Failed to save notes");
    }
    throw e;
  }
};

const list_files = (dir: Gio.File) => {
  const enumerator = dir.enumerate_children(
    "standard::name,standard::type",
    Gio.FileQueryInfoFlags.NONE,
    null,
  );

  const files: Gio.File[] = [];

  try {
    let info: Gio.FileInfo | null;
    while ((info = enumerator.next_file(null)) !== null) {
      files.push(enumerator.get_child(info));
    }
  } finally {
    enumerator.close(null);
  }

  return files;
};

/** Parse and validate the legacy store, or return null to use per-note files. */
const load_legacy_notes = (): Note[] | null => {
  let data: unknown;
  try {
    data = load_json(legacyFile);
  } catch (e) {
    if (
      e instanceof StickyError
      && (e.type === StickyErrorType.FILE_NOT_FOUND
        || e.type === StickyErrorType.FILE_CORRUPTED)
    ) {
      return null;
    }
    throw e;
  }

  const legacy = data as LegacyData;
  if (
    !legacy || typeof legacy !== "object" || legacy.v !== 1
    || !Array.isArray(legacy.notes) || !legacy.notes.every(isValidNote)
  ) {
    console.error("Ignoring invalid legacy notes file");
    return null;
  }

  return legacy.notes.map((note) => new Note(note));
};

// ---------------------------------------------------------------------------
// Single-file data store
//
// When the `data-file-path` setting is non-empty, all persistent state lives
// in that one JSON file: app-owned `settings` + `notes` sections here, and
// the extension-owned `windowPositions` section written by extension.js.
// The two writers share the file by section ownership: every write re-reads
// the file (only when it changed on disk), replaces only the writer's own
// section, and atomically replaces the whole file. GSettings remains the
// in-memory runtime source of truth; the file is persistence (snapshots are
// pushed into GSettings at startup, and GSettings changes are written back
// debounced). When the setting is empty, everything below falls back to the
// historical split storage (per-note files + dconf).

/** Expand a leading `~/` (and bare `~`) in a user-typed path. */
function expand_path(path: string): string {
  const trimmed = path.trim();
  if (!trimmed) return "";
  if (trimmed === "~") return GLib.get_home_dir();
  if (trimmed.startsWith("~/")) {
    return GLib.build_filenamev([GLib.get_home_dir(), trimmed.slice(2)]);
  }
  return trimmed;
}

/**
 * File name used when the configured path is a folder: selecting a
 * directory (in the chooser or by typing one) means
 * `<folder>/sticky-notes.json`, so users only pick where their backup
 * lives, not a file name. Keep in sync with DATA_FILENAME in
 * datafile.js (extension side).
 */
export const DEFAULT_DATA_FILENAME = "sticky-notes.json";

/**
 * Resolve an expanded path to the data *file* it denotes: a folder
 * (existing directory, or any path ending in `/` — a not-yet-created
 * folder typed by hand) resolves to the default file name inside it;
 * anything else is taken as the file path unchanged.
 */
function resolve_expanded_path(expanded: string): string {
  if (!expanded) return "";

  let isDirectory = expanded.endsWith("/");
  if (!isDirectory) {
    try {
      isDirectory = Gio.File.new_for_path(expanded).query_file_type(
        Gio.FileQueryInfoFlags.NONE,
        null,
      ) === Gio.FileType.DIRECTORY;
    } catch {
      isDirectory = false;
    }
  }

  return isDirectory
    ? GLib.build_filenamev([expanded, DEFAULT_DATA_FILENAME])
    : expanded;
}

/** Expand + folder-resolve a user-supplied data path ("" stays ""). */
export function resolve_data_file_path(path: string): string {
  return resolve_expanded_path(expand_path(path));
}

/** The configured shared data file (expanded/resolved), or "" for split storage. */
export function data_file_path(): string {
  let raw = "";
  try {
    raw = settings.get_string("data-file-path");
  } catch {
    return "";
  }
  return resolve_expanded_path(expand_path(raw));
}

export function data_file_mode(): boolean {
  return data_file_path() !== "";
}

// Set when the configured file exists but cannot be parsed/validated. While
// blocked, reads fall back to the per-note stores and writes go there too:
// a corrupt file is never overwritten, so it stays available for recovery.
let dataFileBlocked = false;

export function data_file_blocked(): boolean {
  return dataFileBlocked;
}

// Set by Preferences when switching to an existing data file: from that
// moment until the required restart, saves must not touch the new file (the
// still-running app holds the *old* notes/settings and its shutdown save
// would clobber the restore source). Saves fall back to the per-note stores
// for the remainder of the session.
let writesSuppressed = false;

export function begin_data_file_switch() {
  writesSuppressed = true;
}

function use_data_file(): boolean {
  return data_file_mode() && !dataFileBlocked && !writesSuppressed;
}

// Every note this process knows about, so single-note saves can rewrite the
// whole file. Populated by load_notes and kept current by save/delete.
const knownNotes = new Map<string, Note>();

function register_notes(notes: Note[]) {
  knownNotes.clear();
  for (const note of notes) {
    if (UUID_RE.test(note.uuid)) knownNotes.set(note.uuid, note);
  }
}

// Last-read extension-owned section + the stamp of the file it came from, so
// the per-edit writes below only re-read the file when the extension (or
// another writer) changed it.
let cachedPositions: Record<string, unknown> | undefined;
let cachedStamp: string | null = null;
let cachedStampPath = "";

function file_stamp(file: Gio.File): string | null {
  try {
    const info = file.query_info(
      "time::modified,standard::size",
      Gio.FileQueryInfoFlags.NONE,
      null,
    );
    // Microsecond stamp: whole seconds could miss an extension write that
    // lands within the same second as ours.
    const usec = info.get_attribute_uint64("time::modified-usec");
    const modified = info.get_modification_date_time();
    const when = usec || (modified ? modified.to_unix() * 1_000_000 : 0);
    return `${when}:${info.get_size()}`;
  } catch {
    return null;
  }
}

/** Valid notes from the data file's `notes` section; null when the
 *  section is present but not an array (not a data file shape). */
function collect_data_file_notes(value: unknown): INote[] | null {
  if (value === undefined) return [];
  if (!Array.isArray(value)) return null;

  const notes: INote[] = [];
  for (const entry of value) {
    if (isValidNote(entry)) {
      notes.push(entry);
    } else {
      console.error("Skipping invalid note entry in data file");
    }
  }
  return notes;
}

/** Validate the shared-file wrapper; null means "not a data file shape". */
function normalize_data_file(data: unknown): DataFileData | null {
  if (!isPlainObject(data) || data.v !== 1) return null;

  const notes = collect_data_file_notes(data.notes);
  if (!notes) return null;

  let fileSettings: Record<string, unknown> = {};
  if (data.settings !== undefined) {
    if (!isPlainObject(data.settings)) return null;
    fileSettings = data.settings;
  }

  let windowPositions: Record<string, unknown> = {};
  if (data.windowPositions !== undefined) {
    if (!isPlainObject(data.windowPositions)) return null;
    windowPositions = data.windowPositions;
  }

  return { v: 1, settings: fileSettings, notes, windowPositions };
}

function read_data_file_at(file: Gio.File): DataFileData {
  const data = normalize_data_file(load_json(file));
  if (!data) {
    throw new StickyError(
      StickyErrorType.FILE_CORRUPTED,
      "Invalid data file (expected {v:1, settings, notes, windowPositions})",
    );
  }
  return data;
}

/** Current positions from the extension's own state file, for seeding. */
function positions_from_extension_state():
  | Record<string, unknown>
  | undefined {
  try {
    const data = load_json(extensionStateFile);
    return isPlainObject(data) ? data : undefined;
  } catch {
    return undefined;
  }
}

export interface DataFileProbe {
  exists: boolean;
  valid: boolean;
  noteCount: number;
  error: string;
}

/** Inspect a candidate data file (folder paths resolve first) without modifying anything. */
export function probe_data_file(path: string): DataFileProbe {
  const file = Gio.File.new_for_path(resolve_data_file_path(path));
  if (!file.query_exists(null)) {
    return { exists: false, valid: false, noteCount: 0, error: "" };
  }
  try {
    const data = read_data_file_at(file);
    return {
      exists: true,
      valid: true,
      noteCount: data.notes.length,
      error: "",
    };
  } catch (e) {
    return { exists: true, valid: false, noteCount: 0, error: `${e}` };
  }
}

/**
 * Rewrite the shared data file with the given notes and a fresh settings
 * snapshot, preserving the extension-owned positions section (re-read from
 * disk if it changed). Returns false without touching the file when it is
 * corrupt/blocked or writes are suppressed for a pending switch.
 */
function write_data_file(notes: Note[]): boolean {
  const path = data_file_path();
  if (!path || dataFileBlocked || writesSuppressed) return false;

  const file = Gio.File.new_for_path(path);
  const parent = file.get_parent();
  if (parent) {
    try {
      ensure_dir(parent);
    } catch (e) {
      console.error(`Failed to create data file directory: ${e}`);
      return false;
    }
  }

  const stamp = file_stamp(file);
  if (
    cachedPositions === undefined
    || stamp !== cachedStamp
    || cachedStampPath !== path
  ) {
    if (file.query_exists(null)) {
      try {
        cachedPositions = read_data_file_at(file).windowPositions;
      } catch (e) {
        // Another writer (or the user) left an unparseable file: preserve
        // it untouched and divert saves to the per-note stores.
        dataFileBlocked = true;
        console.error(
          `Refusing to overwrite unreadable data file ${path}: ${e}`,
        );
        return false;
      }
    } else {
      // First creation: seed positions from the extension's state file so
      // switching to file mode does not lose window placement. Keep any
      // already-cached positions when switching between two data files
      // (the extension has been writing to the *previous* file, not the
      // legacy state file, so its cache is the fresher source).
      cachedPositions ??= positions_from_extension_state() ?? {};
    }
  }

  const data: DataFileData = {
    v: 1,
    settings: collect_settings_snapshot(),
    notes: notes
      .filter((note) => UUID_RE.test(note.uuid))
      .map((note) => note.toJSON()),
    windowPositions: cachedPositions ?? {},
  };

  try {
    const [ok] = save_file(file, data);
    if (ok) {
      cachedStamp = file_stamp(file);
      cachedStampPath = path;
    }
    return ok;
  } catch (e) {
    console.error(`Failed to save data file ${path}: ${e}`);
    return false;
  }
}

/**
 * Startup step (before load_notes): if a valid data file exists, push its
 * settings snapshot into GSettings. Returns whether a snapshot was applied.
 * A missing file is seeded later by load_notes; a corrupt one blocks file
 * mode for this session (see dataFileBlocked).
 */
export function load_data_file_settings(): boolean {
  // Clear a pending-switch handshake left by a previous session (see
  // Preferences): reaching startup means the restart happened, so the
  // extension may save positions again.
  try {
    if (settings.get_boolean("data-file-switch-pending")) {
      settings.set_boolean("data-file-switch-pending", false);
    }
  } catch {
    // Schema unavailable; nothing to clear.
  }

  const path = data_file_path();
  if (!path) return false;

  const file = Gio.File.new_for_path(path);
  if (!file.query_exists(null)) return false;

  try {
    const data = read_data_file_at(file);
    cachedPositions = data.windowPositions;
    cachedStamp = file_stamp(file);
    cachedStampPath = path;
    apply_settings_snapshot(data.settings);
    return true;
  } catch (e) {
    dataFileBlocked = true;
    console.error(
      `Data file ${path} is unreadable; falling back to per-note storage: ${e}`,
    );
    return false;
  }
}

let settingsTimer = 0;
let settingsPersistenceInit = false;

/**
 * Persist settings changes to the data file (debounced). Call once, after
 * load_data_file_settings(), so applying a snapshot at startup does not
 * trigger an immediate rewrite. No-ops outside file mode.
 */
export function init_settings_persistence() {
  if (settingsPersistenceInit) return;
  settingsPersistenceInit = true;

  const schedule = () => {
    if (!use_data_file()) return;
    if (settingsTimer) GLib.source_remove(settingsTimer);
    settingsTimer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 500, () => {
      settingsTimer = 0;
      if (use_data_file()) write_data_file([...knownNotes.values()]);
      return GLib.SOURCE_REMOVE;
    });
  };

  for (const key of SETTINGS_SNAPSHOT_KEYS) {
    settings.connect(`changed::${key}`, schedule);
  }
}

function load_notes_per_note(): Note[] {
  const legacy = load_legacy_notes();
  if (legacy) {
    // Only delete the legacy file once its notes are safely saved per-note;
    // a failed write must not silently discard the only copy.
    save_notes(legacy);
    try {
      legacyFile.delete(null);
    } catch {
      // Per-note copies are already saved; a leftover legacy file is
      // harmless (it is only read when no per-note save has happened).
    }
    return legacy;
  }

  ensure_dir(notesDir);

  const notes: Note[] = [];
  for (const file of list_files(notesDir)) {
    if (!file.get_basename()?.endsWith(".json")) continue;
    try {
      const data = load_json(file);
      if (!isValidNote(data)) {
        console.error(`Skipping invalid note file ${file.get_basename()}`);
        continue;
      }
      notes.push(new Note(data));
    } catch (e) {
      // One corrupt file must not prevent the remaining notes from loading.
      console.error(`Skipping unreadable note file ${file.get_basename()}: ${e}`);
    }
  }
  return notes;
}

export function load_notes(): Note[] {
  const path = data_file_path();
  if (path && !dataFileBlocked) {
    const file = Gio.File.new_for_path(path);
    if (file.query_exists(null)) {
      try {
        const data = read_data_file_at(file);
        cachedPositions = data.windowPositions;
        cachedStamp = file_stamp(file);
        cachedStampPath = path;
        const notes = data.notes.map((note) => new Note(note));
        register_notes(notes);
        return notes;
      } catch (e) {
        dataFileBlocked = true;
        console.error(
          `Data file ${path} is unreadable; falling back to per-note storage: ${e}`,
        );
      }
    } else {
      // First run in file mode (or the file was moved/deleted): seed it
      // from the split stores so no existing notes/settings are lost.
      const notes = load_notes_per_note();
      register_notes(notes);
      if (!write_data_file(notes)) {
        console.error(`Failed to seed data file ${path}`);
      }
      return notes;
    }
  }

  const notes = load_notes_per_note();
  register_notes(notes);
  return notes;
}

/**
 * Delete a note file that is no longer in the list — but only if it parses
 * as a valid note (i.e. the user deleted it). Unparseable files are left
 * alone so they can be inspected/recovered instead of being silently
 * destroyed on shutdown.
 */
function delete_orphan_note_file(file: Gio.File) {
  let orphan = false;
  try {
    orphan = isValidNote(load_json(file));
  } catch {
    return; // unreadable/corrupt: preserve for manual recovery
  }
  if (!orphan) return;

  try {
    file.delete(null);
  } catch {
    // Best effort only; deletion is retried on the next save.
  }
}

function save_notes_per_note(notes: Note[]) {
  ensure_dir(notesDir);

  const byUuid = new Map(notes.map((note) => [note.uuid, note]));
  const writes: [Note, Gio.File][] = [];
  const written = new Set<string>();

  for (const file of list_files(notesDir)) {
    const basename = file.get_basename()!;
    if (!basename.endsWith(".json")) continue;

    const uuid = basename.slice(0, -5);
    if (!UUID_RE.test(uuid)) continue; // not a managed note file; leave it alone

    const note = byUuid.get(uuid);
    if (note) {
      writes.push([note, file]);
      written.add(uuid);
    } else {
      delete_orphan_note_file(file);
    }
  }

  for (const note of notes) {
    if (!written.has(note.uuid) && UUID_RE.test(note.uuid)) {
      writes.push([note, notesDir.get_child(`${note.uuid}.json`)]);
    }
  }

  return writes.map(([note, file]) => save_file(file, note));
}

export function save_notes(notes: Note[]) {
  register_notes(notes);
  if (use_data_file() && write_data_file(notes)) {
    return [true];
  }
  // Split storage (or the data file is blocked/unwritable): per-note files
  // keep the data safe instead of dropping the save.
  return save_notes_per_note(notes);
}

export function save_note(note: Note) {
  if (!UUID_RE.test(note.uuid)) {
    console.error(`Refusing to save note with invalid UUID: ${note.uuid}`);
    return false;
  }
  knownNotes.set(note.uuid, note);
  if (use_data_file() && write_data_file([...knownNotes.values()])) {
    return true;
  }
  return save_file(notesDir.get_child(`${note.uuid}.json`), note);
}

export function delete_note(uuid: string) {
  if (!UUID_RE.test(uuid)) return false;

  knownNotes.delete(uuid);
  if (use_data_file() && write_data_file([...knownNotes.values()])) {
    return true;
  }

  try {
    return notesDir.get_child(`${uuid}.json`).delete(null);
  } catch {
    return false;
  }
}
