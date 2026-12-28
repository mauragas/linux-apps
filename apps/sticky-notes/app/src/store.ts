import Gio from "gi://Gio";
import GLib from "gi://GLib";

import { INote, Note, Style } from "./util.js";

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

interface LegacyData {
  v: 1;
  notes: INote[];
}

const isFiniteNumber = (value: unknown): value is number =>
  typeof value === "number" && Number.isFinite(value);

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

export function load_notes(): Note[] {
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

export function save_notes(notes: Note[]) {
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

export function save_note(note: Note) {
  if (!UUID_RE.test(note.uuid)) {
    console.error(`Refusing to save note with invalid UUID: ${note.uuid}`);
    return false;
  }
  return save_file(notesDir.get_child(`${note.uuid}.json`), note);
}

export function delete_note(uuid: string) {
  if (!UUID_RE.test(uuid)) return false;

  try {
    return notesDir.get_child(`${uuid}.json`).delete(null);
  } catch {
    return false;
  }
}
