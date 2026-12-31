import Adw from "gi://Adw";
import Gio from "gi://Gio";
import GLib from "gi://GLib";
import GObject from "gi://GObject";
import Gdk from "gi://Gdk?version=4.0";
import Gtk from "gi://Gtk?version=4.0";
import Pango from "gi://Pango";

export interface ITag {
  name: string;
  start: number;
  end: number;
}

export interface INote {
  v: 1;
  uuid: string;
  content: string;
  title: string;
  style: Style;
  tags: ITag[];
  modified: Date;
  width: number;
  height: number;
  open: boolean;
}

export enum Style {
  yellow = 1,
  pink,
  green,
  purple,
  blue,
  gray,
  charcoal,
  window,
}

// Styles are presented to users by number ("Style 1", "Style 2", …),
// not by color name: their colors are customizable in Preferences >
// Colors, so a name like "Yellow" would stop describing the style.

export const styles = Object.values(Style).filter(
  (style) => typeof style === "number",
) as Style[];

export const settings = new Gio.Settings({
  schema_id: "io.github.mauragas.sticky-notes",
});

const get_settings = () => ({
  DEFAULT_STYLE: settings.get_enum("default-style") as Style,
  // Size remembered for the All Notes window itself (notes.ts
  // rewrites these when that window closes) — not the new-note size.
  DEFAULT_WIDTH: settings.get_int("default-width"),
  DEFAULT_HEIGHT: settings.get_int("default-height"),
  // Size of newly created notes, set in Preferences.
  DEFAULT_NOTE_WIDTH: settings.get_int("default-note-width"),
  DEFAULT_NOTE_HEIGHT: settings.get_int("default-note-height"),
  CONFIRM_DELETE: settings.get_boolean("confirm-delete"),
});

export const SETTINGS = get_settings();

settings.connect("changed", () => {
  // Mutate in place: importers hold this binding for the process
  // lifetime and read its fields at call time.
  Object.assign(SETTINGS, get_settings());
});

export class Note extends GObject.Object {
  static readonly $gtype: GObject.GType<Note>;

  // `declare` is load-bearing here: these are GObject properties
  // (see registerClass below). Without it, esbuild emits them as JS
  // class fields, which define own data properties on instances
  // that shadow the GObject accessors — assignments like
  // `note.content = …` then bypass notify entirely, so the
  // content→title binding never runs after construction (new notes
  // kept title "" forever, their windows fell back to "Sticky Note",
  // and the extension rightly refused to save/restore them) and the
  // notify::modified/::open saves in Application.track_note never
  // fired (persistence relied solely on the shutdown save).
  declare v: 1;
  declare uuid: string;
  declare content: string;
  declare title: string;
  declare style: Style;
  private _tags: ITag[] = [];
  declare modified: GLib.DateTime;
  declare width: number;
  declare height: number;
  declare open: boolean;

  // Plain data, not a GObject property: nothing binds to it in the UI, and
  // views refresh from notify::modified (which every tag change goes
  // through via WriteableStickyNote.change) instead of a tag-list store.
  get tags() {
    return this._tags;
  }

  set tags(tags: INote["tags"]) {
    this._tags = tags.map((tag) => ({
      name: tag.name,
      start: tag.start,
      end: tag.end,
    }));
  }

  get modified_date() {
    return new Date(this.modified.to_unix() * 1000);
  }

  set modified_date(date: Date) {
    this.modified = GLib.DateTime.new_from_iso8601(
      date.toISOString(),
      null,
    );
  }

  constructor(note: INote) {
    super();
    this.v = note.v;
    this.uuid = note.uuid;
    this.content = note.content;
    this.title = note.title;
    this.style = note.style;
    this.tags = note.tags;
    const modified = new Date(note.modified);
    this.modified = GLib.DateTime.new_from_iso8601(
      (Number.isNaN(modified.getTime()) ? new Date() : modified)
        .toISOString(),
      null,
    ) ?? GLib.DateTime.new_now_utc();
    this.width = note.width;
    this.height = note.height;
    this.open = note.open ?? false;

    this.bind_property_full(
      "content",
      this,
      "title",
      GObject.BindingFlags.SYNC_CREATE,
      (_, content) => {
        if (!content) return [true, ""];
        const first_line = content.split("\n")[0];
        let title = first_line.slice(0, 20);
        if (first_line.length > 20) title += "…";
        return [true, title];
      },
      null
    );
  }

  static generate() {
    return new this({
      v: 1,
      uuid: GLib.uuid_string_random(),
      content: "",
      title: "",
      style: SETTINGS.DEFAULT_STYLE,
      tags: [],
      modified: new Date(),
      width: SETTINGS.DEFAULT_NOTE_WIDTH,
      height: SETTINGS.DEFAULT_NOTE_HEIGHT,
      open: false,
    });
  }

  toJSON(): INote {
    return {
      v: this.v,
      uuid: this.uuid,
      content: this.content,
      title: this.title,
      style: this.style,
      tags: this.tags,
      modified: this.modified_date,
      width: this.width,
      height: this.height,
      open: this.open,
    };
  }

}

GObject.registerClass({
  GTypeName: "NoteObject",
  Properties: {
    v: GObject.ParamSpec.int(
      "v", "Version", "Version of the note",
      GObject.ParamFlags.READWRITE, 0, 100, 0,
    ),
    uuid: GObject.ParamSpec.string(
      "uuid", "UUID", "UUID of the note",
      GObject.ParamFlags.READWRITE, "",
    ),
    content: GObject.ParamSpec.string(
      "content", "Content", "Content of the note",
      GObject.ParamFlags.READWRITE, "",
    ),
    title: GObject.ParamSpec.string(
      "title", "Title", "Title of the note",
      GObject.ParamFlags.READWRITE, "",
    ),
    style: GObject.ParamSpec.int(
      "style", "Style", "Style of the note",
      GObject.ParamFlags.READWRITE, 0, 100, 0,
    ),
    modified: GObject.ParamSpec.boxed(
      "modified", "Modified", "Date the note was modified",
      GObject.ParamFlags.READWRITE, GLib.DateTime,
    ),
    width: GObject.ParamSpec.int(
      "width", "Width", "Width of the note",
      GObject.ParamFlags.READWRITE, 0, 16384, 0,
    ),
    height: GObject.ParamSpec.int(
      "height", "Height", "Height of the note",
      GObject.ParamFlags.READWRITE, 0, 16384, 0,
    ),
    open: GObject.ParamSpec.boolean(
      "open", "Open", "Whether the note was open when the application was closed",
      GObject.ParamFlags.READWRITE, false,
    ),
  },
}, Note);

/** Swap the `style-<name>` CSS class on a widget for the given note style. */
export const setStyleClass = (widget: Gtk.Widget, style: Style) => {
  ensure_style_colors_provider();
  for (const cls of widget.get_css_classes()) {
    if (cls.startsWith("style-")) widget.remove_css_class(cls);
  }
  widget.add_css_class(`style-${Style[style]}`);
};

// ---------------------------------------------------------------------------
// Note style colors (Preferences > Colors)
//
// Each fixed style (all but "window", which follows the system theme
// by design) has editable colors mirroring colors.styl: light
// bg/header/fg, shared ink/link (`ink` = card selection tint,
// `link` = @link_color_<style>), and dark bg/header/fg. Custom
// values are stored per style in the `style-color-<name>` setting
// as the eight fields joined by ";" ("" per field = built-in
// default, so untouched styles always follow the shipped palette).
// The Preferences UI edits only the currently active mode's fields
// (see preferences.ts): showing both palettes at once invited
// editing the inactive mode's invisible fields, while collapsing
// to one palette broke dark-mode harmony (pale light background in
// dark mode). STYLE_COLOR_DEFAULTS must stay in sync with
// app/data/stylus/colors.styl.

export interface StyleColors {
  bg: string;
  header: string;
  fg: string;
  ink: string;
  link: string;
  bg_dark: string;
  header_dark: string;
  fg_dark: string;
}

export const STYLE_COLOR_FIELDS = [
  "bg",
  "header",
  "fg",
  "ink",
  "link",
  "bg_dark",
  "header_dark",
  "fg_dark",
] as const;

export const customizable_styles = styles.filter(
  (style) => style !== Style.window,
);

export const STYLE_COLOR_DEFAULTS: Map<Style, StyleColors> = new Map([
  [Style.yellow, {
    bg: "#fff6cb", header: "#ffee92", fg: "#000000", ink: "#000000",
    link: "#3f00ff", bg_dark: "#7c7348", header_dark: "#7c6b0f", fg_dark: "#ffffff",
  }],
  [Style.pink, {
    bg: "#ffe3f1", header: "#ffc5e1", fg: "#000000", ink: "#007041",
    link: "#3f00ff", bg_dark: "#7c606e", header_dark: "#7c425e", fg_dark: "#ffffff",
  }],
  [Style.green, {
    bg: "#e7f6e4", header: "#d1ebcb", fg: "#000000", ink: "#8907c8",
    link: "#3f00ff", bg_dark: "#647361", header_dark: "#4e6848", fg_dark: "#ffffff",
  }],
  [Style.purple, {
    bg: "#f2e5ff", header: "#e2d0f5", fg: "#000000", ink: "#016681",
    link: "#3f00ff", bg_dark: "#6f627c", header_dark: "#5f4d72", fg_dark: "#ffffff",
  }],
  [Style.blue, {
    bg: "#e7f3ff", header: "#cce7ff", fg: "#000000", ink: "#f14e00",
    link: "#3f00ff", bg_dark: "#64707c", header_dark: "#49647c", fg_dark: "#ffffff",
  }],
  [Style.gray, {
    bg: "#edebe9", header: "#dddad8", fg: "#000000", ink: "#302821",
    link: "#3f00ff", bg_dark: "#6a6866", header_dark: "#5a5755", fg_dark: "#ffffff",
  }],
  [Style.charcoal, {
    bg: "#5e5e5e", header: "#3f3d3c", fg: "#ffffff", ink: "#ffffff",
    link: "#b4faff", bg_dark: "#5e5e5e", header_dark: "#3f3d3c", fg_dark: "#ffffff",
  }],
]);

export const style_color_key = (style: Style) =>
  `style-color-${Style[style]}`;

/**
 * Effective colors for one style: stored custom values over defaults.
 * Eight-field values are distinct light/dark palettes. A legacy
 * five-field value (from the brief single-palette UI) was written
 * intending both modes, so its light fields mirror into the dark
 * ones. Empty stored value keeps the built-in defaults.
 */
export function parse_style_colors(value: string, style: Style): StyleColors {
  const defaults = STYLE_COLOR_DEFAULTS.get(style)!;
  const parts = value.split(";");
  const result = { ...defaults };
  STYLE_COLOR_FIELDS.forEach((field, i) => {
    const custom = parts[i]?.trim();
    if (custom) result[field] = custom;
  });
  if (value.trim() && parts.length === 5) {
    result.bg_dark = result.bg;
    result.header_dark = result.header;
    result.fg_dark = result.fg;
  }
  return result;
}

// ---------------------------------------------------------------------------
// Note toolbar layout (Preferences > Note Toolbar)
//
// The buttons at the bottom of a note window, named by their window
// action ids (bold/italic/underline/strikethrough from view.ts,
// checkbox-list/ordered-list from window.ts). `toolbar-buttons`
// stores them comma-separated in bar order, a "!" prefix marking a
// hidden button. DEFAULT_TOOLBAR_LAYOUT must stay in sync with the
// schema default.

export const TOOLBAR_BUTTON_IDS = [
  "bold",
  "italic",
  "underline",
  "strikethrough",
  "checkbox-list",
  "ordered-list",
] as const;
export type ToolbarButtonId = (typeof TOOLBAR_BUTTON_IDS)[number];

export const DEFAULT_TOOLBAR_LAYOUT =
  "checkbox-list,ordered-list,bold,italic,underline,strikethrough";

export interface ToolbarButtonLayoutEntry {
  id: ToolbarButtonId;
  visible: boolean;
}

export const TOOLBAR_BUTTON_ICONS: Record<ToolbarButtonId, string> = {
  "bold": "format-text-bold-symbolic",
  "italic": "format-text-italic-symbolic",
  "underline": "format-text-underline-symbolic",
  "strikethrough": "format-text-strikethrough-symbolic",
  "checkbox-list": "format-text-checkbox-list-symbolic",
  "ordered-list": "format-text-ordered-list-symbolic",
};

export function toolbar_button_label(id: ToolbarButtonId): string {
  switch (id) {
    case "bold":
      return _("Bold");
    case "italic":
      return _("Italic");
    case "underline":
      return _("Underline");
    case "strikethrough":
      return _("Strikethrough");
    case "checkbox-list":
      return _("Checkbox List");
    case "ordered-list":
      return _("Ordered List");
  }
}

/**
 * Parse a `toolbar-buttons` value into a layout holding every button
 * id exactly once. The value can come from a hand-edited data file or
 * `gsettings set`, so unknown ids and later duplicates are dropped
 * (first occurrence wins, including its visibility) and missing ids
 * are appended visible, in canonical TOOLBAR_BUTTON_IDS order.
 */
export function parse_toolbar_layout(
  value: string,
): ToolbarButtonLayoutEntry[] {
  const entries: ToolbarButtonLayoutEntry[] = [];
  const seen = new Set<ToolbarButtonId>();
  for (const raw of value.split(",")) {
    const token = raw.trim();
    if (!token) continue;
    const visible = !token.startsWith("!");
    const id = (visible ? token : token.slice(1).trim()) as ToolbarButtonId;
    if (!(TOOLBAR_BUTTON_IDS as readonly string[]).includes(id)) continue;
    if (seen.has(id)) continue;
    seen.add(id);
    entries.push({ id, visible });
  }
  for (const id of TOOLBAR_BUTTON_IDS) {
    if (!seen.has(id)) entries.push({ id, visible: true });
  }
  return entries;
}

export const DEFAULT_TOOLBAR_LAYOUT_ENTRIES = parse_toolbar_layout(
  DEFAULT_TOOLBAR_LAYOUT,
);

/** Serialize a layout for the `toolbar-buttons` setting (`!` = hidden). */
export function serialize_toolbar_layout(
  entries: ToolbarButtonLayoutEntry[],
): string {
  return entries.map((entry) => entry.visible ? entry.id : `!${entry.id}`)
    .join(",");
}

/** Current configured toolbar layout (schema default when unreadable). */
export function get_toolbar_layout(): ToolbarButtonLayoutEntry[] {
  try {
    return parse_toolbar_layout(settings.get_string("toolbar-buttons"));
  } catch {
    return parse_toolbar_layout(DEFAULT_TOOLBAR_LAYOUT);
  }
}

export function set_toolbar_layout(entries: ToolbarButtonLayoutEntry[]) {
  try {
    settings.set_string(
      "toolbar-buttons",
      serialize_toolbar_layout(entries),
    );
  } catch (error) {
    console.error(error);
  }
}

// ---------------------------------------------------------------------------
// Settings snapshot for the single-file data store (see store.ts)
//
// The portable user configuration persisted inside the shared JSON file.
// Deliberately EXCLUDED: `data-file-path` (the bootstrap pointer to the file
// itself; it must live in dconf so it can be set once after a reinstall) and
// the arrange RPC keys (`arrange-request`/`arrange-data`/`arrange-handled`,
// transient app<->extension handshake state that must never be persisted to
// a possibly-synced file). `start-on-boot` is included as a snapshot value
// only: the XDG autostart file remains authoritative at runtime, and the
// snapshot is re-applied to it once at startup in file mode
// (see application.ts).

export type SettingsSnapshotValue = string | number | boolean;
export type SettingsSnapshot = Record<string, SettingsSnapshotValue>;

const SNAPSHOT_BOOL_KEYS = [
  "confirm-delete",
  "show-note-title",
  "snap-to-notes",
  "show-all-notes",
  "start-on-boot",
] as const;
const SNAPSHOT_INT_KEYS = [
  "color-scheme",
  "default-height",
  "default-note-height",
  "default-note-width",
  "default-width",
  "snap-gap",
] as const;
const SNAPSHOT_STRING_KEYS = [
  "font",
  "toolbar-buttons",
  ...customizable_styles.map((style) => style_color_key(style)),
] as const;

export const SETTINGS_SNAPSHOT_KEYS: string[] = [
  ...SNAPSHOT_BOOL_KEYS,
  ...SNAPSHOT_INT_KEYS,
  ...SNAPSHOT_STRING_KEYS,
  "default-style",
];

/** Current portable configuration, as stored in the shared data file. */
export function collect_settings_snapshot(): SettingsSnapshot {
  const snapshot: SettingsSnapshot = {};
  for (const key of SNAPSHOT_BOOL_KEYS) {
    try {
      snapshot[key] = settings.get_boolean(key);
    } catch (error) {
      console.error(`collect_settings_snapshot: ${key}: ${error}`);
    }
  }
  for (const key of SNAPSHOT_INT_KEYS) {
    try {
      snapshot[key] = settings.get_int(key);
    } catch (error) {
      console.error(`collect_settings_snapshot: ${key}: ${error}`);
    }
  }
  for (const key of SNAPSHOT_STRING_KEYS) {
    try {
      snapshot[key] = settings.get_string(key);
    } catch (error) {
      console.error(`collect_settings_snapshot: ${key}: ${error}`);
    }
  }
  try {
    snapshot["default-style"] = Style[
      settings.get_enum("default-style") as Style
    ];
  } catch (error) {
    console.error(`collect_settings_snapshot: default-style: ${error}`);
  }
  return snapshot;
}

/**
 * Push a snapshot read from the shared data file into GSettings. Only known
 * keys with correctly-typed values are applied (unknown/future keys are
 * ignored for forward compatibility); everything else keeps its current
 * dconf value. Existing `changed::` listeners (SETTINGS cache, color
 * scheme, style colors, font) pick the values up automatically.
 */
export function apply_settings_snapshot(
  snapshot: Record<string, unknown>,
): void {
  // One typed pass per snapshot key group: keys whose snapshot
  // value fails the guard keep their current dconf value.
  const apply_typed = <T>(
    keys: readonly string[],
    guard: (value: unknown) => value is T,
    setter: (key: string, value: T) => void,
  ) => {
    for (const key of keys) {
      const value = snapshot[key];
      if (!guard(value)) continue;
      try {
        setter(key, value);
      } catch (error) {
        console.error(`apply_settings_snapshot: ${key}: ${error}`);
      }
    }
  };
  apply_typed(
    SNAPSHOT_BOOL_KEYS,
    (value): value is boolean => typeof value === "boolean",
    (key, value) => settings.set_boolean(key, value),
  );
  apply_typed(
    SNAPSHOT_INT_KEYS,
    (value): value is number =>
      typeof value === "number" && Number.isFinite(value),
    (key, value) => settings.set_int(key, Math.round(value)),
  );
  apply_typed(
    SNAPSHOT_STRING_KEYS,
    (value): value is string => typeof value === "string",
    (key, value) => settings.set_string(key, value),
  );
  apply_default_style_snapshot(snapshot);
}

function apply_default_style_snapshot(
  snapshot: Record<string, unknown>,
): void {
  const defaultStyle = snapshot["default-style"];
  if (typeof defaultStyle !== "string") return;
  const style = (Style as unknown as Record<string, unknown>)[defaultStyle];
  if (typeof style !== "number" || !styles.includes(style as Style)) {
    return;
  }
  try {
    settings.set_enum("default-style", style as Style);
  } catch (error) {
    console.error(`apply_settings_snapshot: default-style: ${error}`);
  }
}

/** Effective colors for every customizable style, keyed by style name. */
export function resolve_style_colors(): Map<string, StyleColors> {
  const palette = new Map<string, StyleColors>();
  for (const style of customizable_styles) {
    let stored = "";
    try {
      stored = settings.get_string(style_color_key(style));
    } catch {
      stored = "";
    }
    palette.set(Style[style], parse_style_colors(stored, style));
  }
  return palette;
}

/**
 * Override CSS for customized style colors, mirroring the selectors
 * generated from colors.styl (window paint, card paint, style
 * selector buttons, link @define-colors). `dark` selects the dark
 * palette fields; the style-selector buttons always use the light
 * header/fg, matching style-selector.styl.
 */
export function style_colors_css(
  palette: Map<string, StyleColors>,
  dark: boolean,
): string {
  const rules: string[] = [];
  for (const [name, colors] of palette) {
    const bg = dark ? colors.bg_dark : colors.bg;
    const fg = dark ? colors.fg_dark : colors.fg;
    const header = dark ? colors.header_dark : colors.header;
    rules.push(
      `toolbarview.note-window.style-${name} { background-color: ${bg}; }`,
      `toolbarview.note-window.style-${name} .text-view, toolbarview.note-window.style-${name} .bottom-bar, toolbarview.note-window.style-${name} popover > arrow, toolbarview.note-window.style-${name} popover > contents { color: ${fg}; background-color: ${bg}; }`,
      `toolbarview.note-window.style-${name} .top-bar { color: ${fg}; background-color: ${header}; }`,
      `toolbarview.note-window.style-${name}:backdrop { background-color: ${bg}; }`,
      `toolbarview.note-window.style-${name}:backdrop .text-view, toolbarview.note-window.style-${name}:backdrop .text-view > text, toolbarview.note-window.style-${name}:backdrop .bottom-bar, toolbarview.note-window.style-${name}:backdrop popover > arrow, toolbarview.note-window.style-${name}:backdrop popover > contents { color: ${fg}; background-color: ${bg}; }`,
      `toolbarview.note-window.style-${name}:backdrop .top-bar { color: ${fg}; background-color: ${header}; }`,
      `.note-card.style-${name} { background-color: ${bg}; color: ${fg}; }`,
      `.note-card.style-${name}:backdrop { background-color: ${bg}; color: ${fg}; }`,
      `.note-card.style-${name}:backdrop .card-text-view > text { background-color: transparent; }`,
      `.note-card.style-${name} selection:focus-within { background-color: alpha(${colors.ink}, 0.3); }`,
      `styleselector checkbutton.style-${name} { background-color: ${colors.header}; color: ${colors.fg}; }`,
      `@define-color link_color_${name} ${colors.link};`,
    );
  }
  return rules.join("\n");
}

let style_colors_provider: Gtk.CssProvider | null = null;

/**
 * Register the process-wide override provider for customized style
 * colors (above the built-in style.css/style-dark.css that
 * Adw.Application auto-loads) and keep it in sync with the settings
 * and the light/dark mode. Idempotent; deferred until a display
 * exists.
 */
export function ensure_style_colors_provider() {
  if (style_colors_provider) return;
  const display = Gdk.Display.get_default();
  if (!display) return;

  style_colors_provider = new Gtk.CssProvider();
  Gtk.StyleContext.add_provider_for_display(
    display,
    style_colors_provider,
    Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1,
  );
  const apply = () => {
    try {
      style_colors_provider!.load_from_string(
        style_colors_css(
          resolve_style_colors(),
          Adw.StyleManager.get_default().dark,
        ),
      );
    } catch (error) {
      console.error(error);
    }
  };
  for (const style of customizable_styles) {
    settings.connect(`changed::${style_color_key(style)}`, apply);
  }
  Adw.StyleManager.get_default().connect("notify::dark", apply);
  apply();
}

export const confirm_delete = (window: Gtk.Window, cb: () => void) => {
  if (SETTINGS.CONFIRM_DELETE) {
    const dialog = Adw.AlertDialog.new(
      _("Delete Note?"),
      _("This action cannot be undone. If you want to hide the note, you can close it instead."),
    );
    dialog.add_response("cancel", _("Cancel"));
    dialog.add_response("delete", _("Delete"));
    dialog.set_response_appearance(
      "delete",
      Adw.ResponseAppearance.DESTRUCTIVE,
    );
    dialog.set_default_response("cancel");
    dialog.set_close_response("cancel");
    dialog.connect("response", (_dialog, response) => {
      if (response === "delete") {
        cb();
      }
    });
    dialog.present(window);
  } else {
    cb();
  }
};

/**
 * CSS applying the `font` setting (a Pango font description, empty
 * for the system default) to note text views. The description is
 * decomposed into family/size/weight/style CSS properties; a Pango
 * description is not valid CSS `font` shorthand ("Sans Bold 12"
 * would misparse), so it must not be interpolated verbatim.
 */
export const font_css = (font: string) => {
  if (!font.trim()) return "";

  const desc = Pango.FontDescription.from_string(font);
  const rules: string[] = [];

  const family = desc.get_family();
  if (family) {
    const escaped_family = family.replaceAll("'", String.raw`\'`);
    rules.push(`font-family: '${escaped_family}';`);
  }
  const size = desc.get_size();
  if (size > 0) {
    rules.push(
      `font-size: ${size / Pango.SCALE}${desc.get_size_is_absolute() ? "px" : "pt"};`,
    );
  }
  const weight = desc.get_weight();
  if (weight !== Pango.Weight.NORMAL) {
    rules.push(`font-weight: ${weight};`);
  }
  if (desc.get_style() === Pango.Style.ITALIC) {
    rules.push("font-style: italic;");
  } else if (desc.get_style() === Pango.Style.OBLIQUE) {
    rules.push("font-style: oblique;");
  }

  if (!rules.length) return "";
  return `.text-view, .card-text-view { ${rules.join(" ")} }`;
};
