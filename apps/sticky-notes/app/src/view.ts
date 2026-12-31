import Gdk from "gi://Gdk?version=4.0";
import GObject from "gi://GObject";
import Gtk from "gi://Gtk?version=4.0";
import Pango from "gi://Pango";
import Adw from "gi://Adw?version=1";

import { find } from "linkifyjs";

import { font_css, ITag, Note, settings, Style } from "./util.js";

// Process-wide provider applying the `font` setting to note text
// views (see font_css in util.ts); registered lazily by the first
// view and kept live via the setting's changed signal (empty font
// loads empty CSS, i.e. the system default).
let font_provider: Gtk.CssProvider | null = null;
function ensure_note_font_provider() {
  if (font_provider) return;
  const display = Gdk.Display.get_default();
  if (!display) return;

  font_provider = new Gtk.CssProvider();
  Gtk.StyleContext.add_provider_for_display(
    display,
    font_provider,
    Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1,
  );
  const apply = () => {
    try {
      font_provider!.load_from_string(font_css(settings.get_string("font")));
    } catch (error) {
      console.error(error);
    }
  };
  settings.connect("changed::font", apply);
  apply();
}

// Live views registered for process-wide updates (link colours and
// the note-title setting; see register_tags).
const live_views = new Set<WeakRef<AbstractStickyNote>>();
let link_handler_registered = false;
let title_handler_registered = false;

// Checkbox-list lines are plain Markdown task-list text in the note
// content (`- [ ] milk` / `- [x] milk`), recognised by these patterns:
// a checkbox item is `[indent]- [state]` followed by a space + text, or
// bare at end of line. Bullet/numbered markers are replaced (not nested)
// when a line is converted to a checkbox item.
const CHECKBOX_LINE_RE = /^(\s*)- \[([ xX])\](?:\s(.*))?$/;
const LIST_MARKER_RE = /^(\s*)(?:[-*+] |\d+\. )(.*)$/;

// Width reserved at the start of a checkbox line in the writable
// window: the overlay toggle icon (20px) plus a small gap before the
// item text. Applied as a paragraph indent tag (see register_tags);
// the window subtracts it again when positioning the icon.
export const CHECKBOX_INDENT_PX = 26;

// Relative size of the first line ("title", see title_tag below).
// A scale factor, not an absolute size, so the title stays
// proportional to the user's custom `font` setting. Exported for
// Window.natural_content_size(), which replays the same scale on a
// plain Pango layout when estimating arranged window sizes.
export const TITLE_SCALE = 1.2;

interface CheckboxLine {
  indent: string;
  checked: boolean;
  text: string;
  // Chars from line start through `- [ ] ` (or through `]` when bare),
  // i.e. indent + marker + the one separating space when present.
  prefixLength: number;
  hasTrailingSpace: boolean;
}

const parse_checkbox_line = (line: string): CheckboxLine | null => {
  const match = CHECKBOX_LINE_RE.exec(line);
  if (!match) return null;
  return {
    indent: match[1],
    checked: match[2].toLowerCase() === "x",
    text: match[3] ?? "",
    prefixLength: match[1].length + 5 + (match[3] === undefined ? 0 : 1),
    hasTrailingSpace: match[3] !== undefined,
  };
};

interface ListMarkerLine {
  indent: string;
  text: string;
  // Marker width after the indent, including its trailing space.
  markerLength: number;
}

const parse_list_marker_line = (line: string): ListMarkerLine | null => {
  const match = LIST_MARKER_RE.exec(line);
  if (!match) return null;
  return {
    indent: match[1],
    text: match[2],
    markerLength: match[0].length - match[1].length - match[2].length,
  };
};

// One marker-only edit in the pre-edit buffer (see apply_line_edits):
// replace the buffer range [start, end) with `replacement`.
interface LineEdit {
  start: number;
  end: number;
  replacement: string;
}

// The edit toggle_checkbox_list makes on one non-blank line, or null
// when the line needs none (already a checkbox item when converting,
// or — unreachable when stripping, since strip implies every line is
// one — a non-checkbox line when stripping).
const checkbox_list_edit = (
  line: { offset: number; text: string },
  strip: boolean,
): LineEdit | null => {
  const checkbox = parse_checkbox_line(line.text);
  if (strip) {
    if (!checkbox) return null;
    return {
      start: line.offset + checkbox.indent.length,
      end: line.offset + checkbox.prefixLength,
      replacement: "",
    };
  }
  if (checkbox) return null; // keep its checked state

  const marker = parse_list_marker_line(line.text);
  const indent = marker?.indent ?? /^\s*/.exec(line.text)![0];
  const from = line.offset + indent.length;
  return {
    start: from,
    end: marker ? from + marker.markerLength : from,
    replacement: "- [ ] ",
  };
};

// The edit toggle_ordered_list makes on one non-blank line (`next_number`
// is the 1-based number this line gets when converting), or null when
// stripping a line with no marker (unreachable: stripping implies
// every non-blank line is ordered).
const ordered_list_edit = (
  line: { offset: number; text: string },
  strip: boolean,
  next_number: number,
): LineEdit | null => {
  const indent = /^\s*/.exec(line.text)![0];
  const from = line.offset + indent.length;
  if (strip) {
    const marker = parse_list_marker_line(line.text);
    if (!marker) return null;
    return { start: from, end: from + marker.markerLength, replacement: "" };
  }

  const checkbox = parse_checkbox_line(line.text);
  const marker = parse_list_marker_line(line.text);
  let end = from;
  if (checkbox) {
    end = line.offset + checkbox.prefixLength;
  } else if (marker) {
    end = from + marker.markerLength;
  }
  return { start: from, end, replacement: `${next_number}. ` };
};

// End-of-line iter for `iter`'s line. GtkTextIter.forward_to_line_end()
// cannot be used: called on the `\n` char itself it jumps to the *next*
// line's end, which silently expands conversions/selections one line
// too far (and skips a line after a blank one when scanning).
const line_end_iter = (iter: Gtk.TextIter) => {
  const end = iter.copy();
  while (!end.is_end() && end.get_char() !== "\n") end.forward_char();
  return end;
};

interface AbstractStickyNoteSignals extends Gtk.TextView.SignalSignatures {
  "tag-toggle": (tag: string, active: boolean) => void;
  "selection-changed": () => void;
  "link-selected": (text: string) => void;
  "link-unselected": () => void;
}

class AbstractStickyNote extends Gtk.TextView {
  declare connect: GObject.SignalMethods<this, AbstractStickyNoteSignals>["connect"];
  declare emit: GObject.SignalMethods<this, AbstractStickyNoteSignals>["emit"];
  bold_tag = Gtk.TextTag.new("bold");
  underline_tag = Gtk.TextTag.new("underline");
  italic_tag = Gtk.TextTag.new("italic");
  strikethrough_tag = Gtk.TextTag.new("strikethrough");
  link_tag = Gtk.TextTag.new("link");
  // Derived, like link_tag: applied to the text of `- [x] …` items and
  // recomputed from the buffer text; never persisted (see get_tags).
  checkbox_checked_tag = Gtk.TextTag.new("checkbox-checked");
  // Shrinks the `- [ ]` glyphs to (near) zero width in the writable
  // window, where a real toggle-button widget is overlaid in their
  // place (see Window). Zero font size — NOT the invisible tag:
  // GtkTextBuffer.text excludes invisible-tagged text, which would drop
  // the prefixes from the saved note content; and NOT transparent
  // foreground (GtkTextView ignores its alpha). The one separating
  // space after `]` deliberately keeps normal size (see
  // update_checkbox_prefix_tags): it has no glyph to hide, adds only
  // its width, and gives the cursor after an (empty) item full height
  // — the cursor derives its height from the preceding char, and a
  // zero-size char collapses it to a dash. Readonly previews never
  // apply it and show the literal prefix.
  checkbox_prefix_tag = Gtk.TextTag.new("checkbox-prefix");
  // Paragraph indent giving the line room for the overlay toggle icon
  // (see CHECKBOX_INDENT_PX); derived like the other checkbox tags.
  checkbox_indent_tag = Gtk.TextTag.new("checkbox-indent");
  // Derived like the checkbox tags: larger bold applied to the first
  // line when the `show-note-title` setting is on (see
  // update_title_tag); never persisted (see get_tags). Unrelated to
  // Note.title, the 20-char window-title derivation in util.ts.
  title_tag = Gtk.TextTag.new("title");

  actions = [
    ["bold", this.bold_tag],
    ["underline", this.underline_tag],
    ["italic", this.italic_tag],
    ["strikethrough", this.strikethrough_tag],
  ] as [string, Gtk.TextTag][];

  _note?: Note;

  get note() {
    return this._note;
  }

  set note(note: Note | undefined) {
    if (!note) return;

    // Detach from the previous note before switching, while `this.note`
    // still refers to it (handler ids are only valid on their own object).
    this.remove_listeners();
    this._note = note;
    this.clear_tags();
    this.buffer.text = note.content;
    this.init_tags(note.tags);
    this.update_checkbox_checked_tags();
    this.update_title_tag();

    this.update_link_tag_color();
    this.init_listeners();
  }

  listeners: [GObject.Object, number][] = [];

  init_listeners() {
    if (!this.note) return;

    this.listeners.push([this.note, this.note.connect("notify::style", () => {
      this.update_link_tag_color();
    })]);
  }

  remove_listeners() {
    for (const [object, id] of this.listeners) {
      object.disconnect(id);
    }
    this.listeners.length = 0;
  }

  style_manager: Adw.StyleManager;

  constructor(
    note?: Note,
  ) {
    super();

    ensure_note_font_provider();
    this.style_manager = Adw.StyleManager.get_default();

    this.register_tags();
    if (note) this.note = note;

    this.buffer.connect("mark-set", (_buffer, _loc, mark) => {
      if (!this.note) return;

      if (
        mark.name === "insert" || mark.name === "selection_bound" ||
        this.buffer.get_iter_at_mark(mark).equal(
          this.buffer.get_iter_at_mark(this.buffer.get_insert()),
        )
      ) {
        this.emit("selection-changed");
      }

      this.check_link_selected();
    });
  }

  last_link: number | false = false;
  last_link_end: number = 0;

  check_link_selected() {
    const has_link = this.has_tag(this.link_tag);

    if (has_link) {
      const start = this.buffer.get_iter_at_offset(has_link);

      if (!start.starts_tag(this.link_tag)) {
        start.backward_to_tag_toggle(this.link_tag);
      }

      const end = start.copy();
      end.forward_to_tag_toggle(this.link_tag);

      if (
        start.get_offset() !== this.last_link ||
        end.get_offset() !== this.last_link_end
      ) {
        const text = this.buffer.get_text(start, end, false)
          .replaceAll("\u200B", "");

        this.emit("link-selected", text);

        this.last_link = start.get_offset();
        this.last_link_end = end.get_offset();
      }
    } else if (has_link !== this.last_link) {
      this.emit("link-unselected");
      this.last_link = false;
    }
  }

  update_link_tag_color() {
    if (!this.note) return;

    const color_name = this.style_manager.dark
      ? "accent_fg_color"
      : `link_color_${Style[this.note.style]}`;
    // GtkStyleContext.lookup_color is deprecated since GTK 4.10 with
    // no replacement for resolving CSS named colors (it is only
    // slated for removal in GTK 5), so keep using it on GTK 4.
    const [found, color] = this.get_style_context().lookup_color(color_name); // NOSONAR(S1874) intentional, see rationale above
    this.link_tag.foreground = found ? color.to_string() : "#0000ff";
  }

  private register_tags() {
    this.bold_tag.weight = Pango.Weight.BOLD;
    this.underline_tag.underline = Pango.Underline.SINGLE;
    this.italic_tag.style = Pango.Style.ITALIC;
    this.strikethrough_tag.strikethrough = true;
    this.checkbox_checked_tag.strikethrough = true;
    this.checkbox_prefix_tag.size = 1; // 1/1024 pt: effectively zero width
    // GtkTextTag.indent is in pixels (not Pango units).
    this.checkbox_indent_tag.indent = CHECKBOX_INDENT_PX;
    this.title_tag.weight = Pango.Weight.BOLD;
    this.title_tag.scale = TITLE_SCALE;

    this.link_tag.underline = Pango.Underline.SINGLE;

    // Track this view without leaking it: a single process-wide handler
    // (registered lazily, once) walks WeakRefs to live views and prunes
    // dead ones, instead of the style-manager singleton holding a strong
    // closure reference to every view ever created.
    live_views.add(new WeakRef<AbstractStickyNote>(this));
    if (
      !link_handler_registered
      && this.style_manager.system_supports_color_schemes
    ) {
      link_handler_registered = true;
      this.style_manager.connect("notify::dark", () => {
        for (const ref of live_views) {
          const view = ref.deref();
          if (!view) {
            live_views.delete(ref);
            continue;
          }
          view.update_link_tag_color();
        }
      });
    }
    if (!title_handler_registered) {
      title_handler_registered = true;
      settings.connect("changed::show-note-title", () => {
        for (const ref of live_views) {
          const view = ref.deref();
          if (!view) {
            live_views.delete(ref);
            continue;
          }
          view.update_title_tag();
        }
      });
    }

    this.buffer.tag_table.add(this.bold_tag);
    this.buffer.tag_table.add(this.underline_tag);
    this.buffer.tag_table.add(this.italic_tag);
    this.buffer.tag_table.add(this.strikethrough_tag);
    this.buffer.tag_table.add(this.link_tag);
    this.buffer.tag_table.add(this.checkbox_checked_tag);
    // Before checkbox_prefix_tag, so its zero size wins over the
    // title scale on a first-line checkbox prefix (the item text
    // after it still gets the title styling).
    this.buffer.tag_table.add(this.title_tag);
    this.buffer.tag_table.add(this.checkbox_prefix_tag);
    this.buffer.tag_table.add(this.checkbox_indent_tag);
  }

  // Re-derive the checked-item strikethrough from `- [x] …` lines.
  // The tag covers only the item text after the prefix, so the `[x]`
  // itself is not struck. Safe to call after any text change.
  update_checkbox_checked_tags() {
    const buffer = this.buffer;
    const all_start = buffer.get_start_iter();
    const all_end = buffer.get_end_iter();
    buffer.remove_tag(this.checkbox_checked_tag, all_start, all_end);

    let iter = buffer.get_start_iter();
    while (!iter.is_end()) {
      const line_start = iter.copy();
      const line_end = line_end_iter(line_start);

      const parsed = parse_checkbox_line(
        buffer.get_text(line_start, line_end, false),
      );
      if (parsed?.checked && parsed.text.length > 0) {
        const text_start = buffer.get_iter_at_offset(
          line_start.get_offset() + parsed.prefixLength,
        );
        buffer.apply_tag(this.checkbox_checked_tag, text_start, line_end);
      }

      iter = line_end;
      if (!iter.is_end()) iter.forward_char();
    }
  }

  // Re-derive the title styling from the first line: the whole first
  // logical line (including wrapped rows) when the setting is on and
  // the line has any non-whitespace, otherwise nothing. An untagged
  // empty/blank first line contributes no extra height, so "no title"
  // needs no special spacing. Safe to call after any text change:
  // applying/removing a tag does not emit buffer `changed`.
  update_title_tag() {
    const buffer = this.buffer;
    buffer.remove_tag(
      this.title_tag,
      buffer.get_start_iter(),
      buffer.get_end_iter(),
    );
    if (!this.first_line_is_title()) return;

    const line_start = buffer.get_start_iter();
    const line_end = line_end_iter(line_start);
    buffer.apply_tag(this.title_tag, line_start, line_end);
  }

  // Whether the buffer's first line is currently a title: the
  // `show-note-title` setting is on and the line has any
  // non-whitespace (see update_title_tag).
  first_line_is_title() {
    if (!settings.get_boolean("show-note-title")) return false;
    const buffer = this.buffer;
    const line_start = buffer.get_start_iter();
    const line_end = line_end_iter(line_start);
    if (line_start.equal(line_end)) return false;
    return /\S/.test(buffer.get_text(line_start, line_end, false));
  }

  init_tags(tags: Note["tags"]) {
    for (const tag of tags) {
      const start = this.buffer.get_iter_at_offset(tag.start);
      const end = this.buffer.get_iter_at_offset(tag.end);
      this.buffer.apply_tag_by_name(tag.name, start, end);
    }
  }

  has_tag(tag: Gtk.TextTag) {
    let [selection, start, end] = this.buffer.get_selection_bounds();
    if (!selection) {
      start = this.buffer.get_iter_at_mark(
        this.buffer.get_insert(),
      );
      end = start.copy();
      end.forward_cursor_position();
    }

    do {
      if (start.has_tag(tag)) {
        return start.get_offset();
      }
      start.forward_char();
    } while (start.compare(end) < 0);

    return false;
  }

  apply_tag(tag: Gtk.TextTag) {
    let [selection, start, end] = this.buffer.get_selection_bounds();
    if (!selection) {
      const get_cursor_position = () => this.buffer.cursor_position;

      this.buffer.insert_at_cursor("\u200B\u200B\u200B", 9);
      start = this.buffer.get_iter_at_offset(get_cursor_position() - 3);
      end = this.buffer.get_iter_at_offset(get_cursor_position() - 1);
      const selec = this.buffer.get_iter_at_offset(get_cursor_position());
      selec.backward_chars(2);
      this.buffer.place_cursor(selec);
    }

    const existing_offset = this.has_tag(tag);

    if (existing_offset !== false) {
      this.buffer.remove_tag(tag, start, end);
    } else {
      this.buffer.apply_tag(tag, start, end);
    }

    this.emit("tag-toggle", tag.name, existing_offset === false);
  }

  clear_tags() {
    const start = this.buffer.get_start_iter();
    const end = this.buffer.get_end_iter();

    for (const [name, tag] of this.actions) {
      this.buffer.remove_tag(tag, start, end);
      this.emit("tag-toggle", name, false);
    }
  }

  get_tags() {
    const tags: Note["tags"] = [];
    // Formatting tags only: the link, checkbox-checked,
    // checkbox-prefix, checkbox-indent and title tags are derived
    // from the text (update_links / update_checkbox_checked_tags /
    // update_checkbox_prefix_tags / update_title_tag) and must not
    // be persisted.
    const formatting = new Set(this.actions.map(([name]) => name));

    this.buffer.get_tag_table().foreach((tag) => {
      if (!formatting.has(tag.name)) return;
      const start = this.buffer.get_start_iter();

      do {
        if (!start.starts_tag(tag)) continue;

        const begin = start.copy();
        start.forward_to_tag_toggle(tag);

        tags.push({
          name: tag.name,
          start: begin.get_offset(),
          end: start.get_offset(),
        });
      } while (start.forward_to_tag_toggle(tag));
    });

    return tags;
  }
}

GObject.registerClass(
  {
    GTypeName: "AbstractStickyNote",
    Signals: {
      "tag-toggle": {
        param_types: [GObject.TYPE_STRING, GObject.TYPE_BOOLEAN],
      },
      "selection-changed": {},
      "link-selected": {
        param_types: [GObject.TYPE_STRING],
      },
      "link-unselected": {},
    },
  },
  AbstractStickyNote,
);

export class ReadonlyStickyNote extends AbstractStickyNote {
  constructor(note?: Note) {
    super(note);

    this.editable = false;
    this.cursor_visible = false;
    this.show_content();
  }

  clip_content(content: string) {
    const MAX_LINES = 5;
    const MAX_CHARS = 240;

    content = content.trimEnd();

    let cut = content.split("\n").slice(0, MAX_LINES).join("\n");

    if (cut.length > MAX_CHARS) {
      cut = cut.slice(0, MAX_CHARS);
    }

    return cut.length < content.length ? `${cut}…` : cut;
  }

  show_content() {
    const note = this.note;
    if (!note) return;

    if (!note.content.replace(/\s/g, "")) {
      // Plain text + italic tag, not markup: a translation containing
      // `<`/`&` must not be parsed as Pango markup.
      this.buffer.text = `(${_("Empty Note")})`;
      this.buffer.apply_tag(
        this.italic_tag,
        this.buffer.get_start_iter(),
        this.buffer.get_end_iter(),
      );
    } else {
      this.buffer.text = this.clip_content(note.content);
      this.clear_tags();
      this.init_tags(note.tags);
      this.update_checkbox_checked_tags();
      this.update_title_tag();
    }
  }

  // The "(Empty Note)" placeholder is synthetic text, not the note's
  // first line: never title-style it (the live-toggle handler calls
  // update_title_tag on every live view). The base setter runs this
  // before show_content() swaps in the placeholder, so this guard
  // must key off the note content, not buffer state.
  override update_title_tag() {
    if (this.note && !this.note.content.replace(/\s/g, "")) {
      this.buffer.remove_tag(
        this.title_tag,
        this.buffer.get_start_iter(),
        this.buffer.get_end_iter(),
      );
      return;
    }
    super.update_title_tag();
  }

  init_listeners() {
    super.init_listeners();

    const note = this.note;
    if (!note) return;

    // Tag-only edits go through change(), which bumps `modified` (the
    // second handler), so both notifications refresh the preview.
    this.listeners.push(
      [note, note.connect("notify::content", () => {
        this.show_content();
      })],
      [note, note.connect("notify::modified", () => {
        this.show_content();
      })],
    );

    // The base setter loads the full content; cards show a clipped preview.
    this.show_content();
  }
}

GObject.registerClass(
  {
    GTypeName: "ReadonlyStickyNote",
  },
  ReadonlyStickyNote,
);

export class WriteableStickyNote extends AbstractStickyNote {
  updating = false;

  get note() {
    return super.note;
  }

  set note(note: Note | undefined) {
    this.updating = true;
    super.note = note;
    // The buffer "changed" handler normally consumes the flag; if the new
    // text equals the old, no signal fires and the next real edit would be
    // silently swallowed. Always clear it once loading has finished.
    this.updating = false;
    // Loading suppresses the "changed" handler, so derive the hidden
    // prefixes (and their anchor widgets' scan) explicitly here.
    this.update_checkbox_prefix_tags();
    this.update_title_tag();
  }

  change<T extends keyof Note>(key: T, value: Note[T]) {
    if (!this.note) return;
    this.note[key] = value;
    this.note.modified_date = new Date();
  }

  constructor(note?: Note) {
    super(note);

    this.buffer.connect_after("insert-text", (buffer, loc, text, length) => {
      this.on_text_inserted(buffer, loc, text, length);
    });

    this.buffer.connect("changed", () => {
      if (this.updating) {
        this.updating = false;
        return;
      }
      this.update_links();
      this.update_checkbox_checked_tags();
      this.update_checkbox_prefix_tags();
      this.update_title_tag();
      const note = this.note;
      if (!note) return;
      if (this.buffer.text === note.content) return;
      this.change("content", this.buffer.text);
    });

    this.buffer.connect("mark-set", () => {
      if (!this.note) return;

      const tags = this.get_tags();
      if (compare_tags(tags, this.note.tags)) return;
      // Route through change() so `modified` advances and the note is saved;
      // assigning `tags` directly would neither persist nor refresh views.
      this.change("tags", tags);
    });
  }

  clear_links() {
    this.buffer.remove_tag(
      this.link_tag,
      this.buffer.get_start_iter(),
      this.buffer.get_end_iter(),
    );
    this.emit("tag-toggle", "link", false);
  }

  update_links() {
    const text = this.buffer.text;

    this.clear_links();

    find(text)
      .forEach((match) => {
        const start = this.buffer.get_iter_at_offset(match.start);
        const end = this.buffer.get_iter_at_offset(match.end);

        this.buffer.apply_tag(this.link_tag, start, end);
      });

    this.emit("tag-toggle", "link", true);
  }

  apply_tag(tag: Gtk.TextTag) {
    if (!this.note) return;
    super.apply_tag(tag);
    const tags = this.get_tags();
    if (compare_tags(tags, this.note.tags)) return;
    this.change("tags", tags);
  }

  // Every checkbox item in the buffer, with the offsets the window
  // needs to anchor its toggle-icon widget (`anchorOffset`, just after
  // the indent), flip its state char (`stateOffset`), shrink the
  // prefix glyphs up to `zeroSizeEndOffset` (the separating space
  // stays normal size; see checkbox_prefix_tag), and where the item
  // text starts (`textOffset`).
  checkbox_lines() {
    const buffer = this.buffer;
    const lines: {
      lineStartOffset: number;
      lineEndOffset: number;
      anchorOffset: number;
      stateOffset: number;
      textOffset: number;
      zeroSizeEndOffset: number;
      checked: boolean;
    }[] = [];

    let iter = buffer.get_start_iter();
    while (!iter.is_end()) {
      const line_start = iter.copy();
      const line_end = line_end_iter(line_start);
      const parsed = parse_checkbox_line(
        buffer.get_text(line_start, line_end, false),
      );
      if (parsed) {
        const anchor_offset = line_start.get_offset() +
          parsed.indent.length;
        const text_offset = line_start.get_offset() + parsed.prefixLength;
        lines.push({
          lineStartOffset: line_start.get_offset(),
          lineEndOffset: line_end.get_offset(),
          anchorOffset: anchor_offset,
          stateOffset: anchor_offset + 3, // `- [` then the state char
          textOffset: text_offset,
          zeroSizeEndOffset: text_offset -
            (parsed.hasTrailingSpace ? 1 : 0),
          checked: parsed.checked,
        });
      }
      iter = line_end;
      if (!iter.is_end()) iter.forward_char();
    }
    return lines;
  }

  // Shrink every `- [ ]` (but not its trailing space) to zero width
  // and indent the line by the icon width (the window overlays a
  // toggle-icon widget in that indent). Derived like the checked
  // strikethrough: recomputed from the text on every change, applied
  // in the writable window only.
  update_checkbox_prefix_tags() {
    const buffer = this.buffer;
    buffer.remove_tag(
      this.checkbox_prefix_tag,
      buffer.get_start_iter(),
      buffer.get_end_iter(),
    );
    buffer.remove_tag(
      this.checkbox_indent_tag,
      buffer.get_start_iter(),
      buffer.get_end_iter(),
    );
    for (const line of this.checkbox_lines()) {
      buffer.apply_tag(
        this.checkbox_prefix_tag,
        buffer.get_iter_at_offset(line.anchorOffset),
        buffer.get_iter_at_offset(line.zeroSizeEndOffset),
      );
      buffer.apply_tag(
        this.checkbox_indent_tag,
        buffer.get_iter_at_offset(line.lineStartOffset),
        buffer.get_iter_at_offset(line.lineEndOffset),
      );
    }
  }

  // Flip the state char at `stateOffset` (` ` ↔ `x`). The buffer
  // `changed` handler persists the new content and re-derives the
  // checked-item strikethrough, so nothing else is needed here.
  toggle_checkbox_at(stateOffset: number, checked: boolean) {
    const buffer = this.buffer;
    buffer.begin_user_action();
    const start = buffer.get_iter_at_offset(stateOffset);
    const end = buffer.get_iter_at_offset(stateOffset + 1);
    buffer.delete(start, end);
    buffer.insert(start, checked ? " " : "x", -1);
    buffer.end_user_action();
  }

  // The lines a toolbar list action applies to: the selected lines
  // expanded to whole lines (a selection ending at column 0 does not
  // touch the following line), or the whole buffer when nothing is
  // selected — except that the no-selection path ignores the title
  // line (see first_line_is_title), so a whole-note conversion never
  // turns the title into a list item. An explicit selection still
  // applies to exactly the selected lines, title included.
  private target_lines() {
    const buffer = this.buffer;
    const [has_selection, sel_start, sel_end] =
      buffer.get_selection_bounds();
    let start = has_selection
      ? sel_start.copy()
      : buffer.get_start_iter();
    let end = has_selection ? sel_end.copy() : buffer.get_end_iter();
    start.set_line_offset(0);
    if (!has_selection && this.first_line_is_title()) {
      const next_line_start = line_end_iter(start);
      if (!next_line_start.is_end()) next_line_start.forward_char();
      // A single-line note's title is the whole buffer: starting at
      // its end leaves an empty target, so the toggles no-op.
      start = next_line_start;
    }
    if (
      has_selection && end.get_offset() > start.get_offset() &&
      end.get_line_offset() === 0
    ) {
      end.backward_char();
    }
    end = line_end_iter(end);

    const lines: { offset: number; text: string }[] = [];
    let iter = start.copy();
    while (true) {
      const line_start = iter.copy();
      const line_end = line_end_iter(line_start);
      lines.push({
        offset: line_start.get_offset(),
        text: buffer.get_text(line_start, line_end, false),
      });
      if (line_end.compare(end) >= 0) break;
      iter = line_end;
      iter.forward_char();
    }
    return { has_selection, start, end, lines };
  }

  // Apply marker-only edits (offsets in the pre-edit buffer) bottom-to
  // top so earlier offsets stay valid and formatting/link tags on the
  // untouched text survive, then restore cursor/selection at the same
  // logical place via marks that ride along through the edits.
  private apply_line_edits(
    start: Gtk.TextIter,
    end: Gtk.TextIter,
    has_selection: boolean,
    edits: { start: number; end: number; replacement: string }[],
  ) {
    const buffer = this.buffer;
    const insert_mark = buffer.create_mark(
      null,
      buffer.get_iter_at_mark(buffer.get_insert()),
      true,
    );
    const range_start_mark = buffer.create_mark(null, start, true);
    const range_end_mark = buffer.create_mark(null, end, false);

    buffer.begin_user_action();
    for (const edit of [...edits].reverse()) {
      const edit_start = buffer.get_iter_at_offset(edit.start);
      const edit_end = buffer.get_iter_at_offset(edit.end);
      if (edit.start !== edit.end) buffer.delete(edit_start, edit_end);
      if (edit.replacement) {
        buffer.insert(edit_start, edit.replacement, -1);
      }
    }
    buffer.end_user_action();

    const insert_offset = buffer
      .get_iter_at_mark(insert_mark)
      .get_offset();
    const range_start_offset = buffer
      .get_iter_at_mark(range_start_mark)
      .get_offset();
    const range_end_offset = buffer
      .get_iter_at_mark(range_end_mark)
      .get_offset();
    buffer.delete_mark(insert_mark);
    buffer.delete_mark(range_start_mark);
    buffer.delete_mark(range_end_mark);

    if (has_selection) {
      buffer.select_range(
        buffer.get_iter_at_offset(range_start_offset),
        buffer.get_iter_at_offset(range_end_offset),
      );
    } else {
      buffer.place_cursor(buffer.get_iter_at_offset(insert_offset));
    }
  }

  // Toolbar action: convert the selected lines (or the whole note
  // except the title line when nothing is selected) to `- [ ] …`
  // items, or strip the prefixes when every non-empty target line
  // already is a checkbox item. Edits touch only
  // each line's marker, applied bottom-to-top, so formatting/link tags
  // on the item text survive and their offsets shift automatically.
  toggle_checkbox_list() {
    if (!this.note) return;

    const { has_selection, start, end, lines } = this.target_lines();

    const non_blank = lines.filter((line) => !/^\s*$/.test(line.text));
    if (non_blank.length === 0) return;
    const strip = non_blank.every((line) =>
      parse_checkbox_line(line.text) !== null
    );

    const edits: LineEdit[] = [];
    for (const line of lines) {
      if (/^\s*$/.test(line.text)) continue;
      const edit = checkbox_list_edit(line, strip);
      if (edit) edits.push(edit);
    }
    if (edits.length === 0) return;

    this.apply_line_edits(start, end, has_selection, edits);

    this.update_checkbox_checked_tags();
    const tags = this.get_tags();
    if (!compare_tags(tags, this.note.tags)) this.change("tags", tags);
  }

  // Toolbar action: convert the selected lines (or the whole note
  // except the title line when nothing is selected) to a numbered
  // list `1. …`, `2. …`, …, or strip the numbers when every
  // non-empty target line already is an ordered
  // item. Existing bullet/numbered/checkbox markers are replaced (not
  // nested) and numbering then runs sequentially from 1 across the
  // target — blank lines are preserved and do not restart it, matching
  // how plain numbered text continues on Enter. Indentation is kept.
  // Marker-only edits like toggle_checkbox_list, so tags survive.
  toggle_ordered_list() {
    if (!this.note) return;

    const { has_selection, start, end, lines } = this.target_lines();

    const is_ordered = (text: string) => /^\s*\d+\. /.test(text);
    const non_blank = lines.filter((line) => !/^\s*$/.test(line.text));
    if (non_blank.length === 0) return;
    const strip = non_blank.every((line) => is_ordered(line.text));

    const edits: LineEdit[] = [];
    let next_number = 0;
    for (const line of lines) {
      if (/^\s*$/.test(line.text)) continue;
      if (!strip) next_number += 1;
      const edit = ordered_list_edit(line, strip, next_number);
      if (edit) edits.push(edit);
    }
    if (edits.length === 0) return;

    this.apply_line_edits(start, end, has_selection, edits);

    // Former checkbox lines lose their derived strikethrough/prefix
    // handling via the buffer "changed" handlers; refresh explicitly
    // like toggle_checkbox_list does, then persist shifted tags.
    this.update_checkbox_checked_tags();
    const tags = this.get_tags();
    if (!compare_tags(tags, this.note.tags)) this.change("tags", tags);
  }

  on_text_inserted(
    buffer: Gtk.TextBuffer,
    loc: Gtk.TextIter,
    text: string,
    _length: number,
  ) {
    if (text !== "\n") return;

    const start_iter = loc.copy();
    start_iter.backward_char();
    start_iter.set_line_offset(0);

    // Repeating an empty list item ends the list instead of continuing it.
    const continue_or_end = (prefix_length: number, insert: string) => {
      const line_end = loc.copy();
      line_end.backward_char();
      if (line_end.get_line_offset() === prefix_length) {
        buffer.delete(start_iter, loc);
      } else {
        buffer.insert(loc, insert, -1);
      }
    };

    // Checkbox items first: `- [ ] …` also starts with `- `, which the
    // plain-bullet test below would misparse. `loc` sits just after the
    // inserted newline, so the text before it is the line just ended.
    const line_before = buffer.get_text(start_iter, loc, false)
      .replace(/\n$/, "");
    const checkbox = parse_checkbox_line(line_before);
    if (checkbox) {
      if (line_before.length === checkbox.prefixLength) {
        // Empty item: repeating Enter ends the list (see continue_or_end).
        buffer.delete(start_iter, loc);
      } else {
        buffer.insert(loc, `${checkbox.indent}- [ ] `, -1);
      }
      return;
    }

    // Ordered items: continue with the next number, preserving any
    // indent (the previous first-space search only worked unindented).
    const ordered = /^(\s*)(\d+)\. /.exec(line_before);
    if (ordered) {
      if (line_before.length === ordered[0].length) {
        buffer.delete(start_iter, loc);
      } else {
        const next = Number.parseInt(ordered[2], 10) + 1;
        buffer.insert(loc, `${ordered[1]}${next}. `, -1);
      }
      return;
    }

    const end_iter = start_iter.copy();
    end_iter.forward_chars(2);
    const chars = buffer.get_text(start_iter, end_iter, false);

    if (/^[-+*] $/.test(chars)) {
      continue_or_end(2, `${chars[0]} `);
    }
  }
}

GObject.registerClass(
  {
    GTypeName: "WriteableStickyNote",
  },
  WriteableStickyNote,
);

const compare_tags = (a: ITag[], b: ITag[]) => {
  if (a.length !== b.length) return false;
  const keys = new Set(b.map((t) => `${t.name}:${t.start}:${t.end}`));
  return a.every((t) => keys.has(`${t.name}:${t.start}:${t.end}`));
};
