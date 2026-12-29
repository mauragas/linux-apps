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
      font_provider!.load_from_data(font_css(settings.get_string("font")), -1);
    } catch (error) {
      console.error(error);
    }
  };
  settings.connect("changed::font", apply);
  apply();
}

// Live views registered for link-colour updates (see register_tags).
const link_views = new Set<WeakRef<AbstractStickyNote>>();
let link_handler_registered = false;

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
          .replace(/\u200B/g, "");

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
    const [found, color] = this.get_style_context().lookup_color(color_name);
    this.link_tag.foreground = found ? color.to_string() : "#0000ff";
  }

  private register_tags() {
    this.bold_tag.weight = Pango.Weight.BOLD;
    this.underline_tag.underline = Pango.Underline.SINGLE;
    this.italic_tag.style = Pango.Style.ITALIC;
    this.strikethrough_tag.strikethrough = true;

    this.link_tag.underline = Pango.Underline.SINGLE;

    // Track this view without leaking it: a single process-wide handler
    // (registered lazily, once) walks WeakRefs to live views and prunes
    // dead ones, instead of the style-manager singleton holding a strong
    // closure reference to every view ever created.
    link_views.add(new WeakRef<AbstractStickyNote>(this));
    if (
      !link_handler_registered
      && this.style_manager.system_supports_color_schemes
    ) {
      link_handler_registered = true;
      this.style_manager.connect("notify::dark", () => {
        for (const ref of link_views) {
          const view = ref.deref();
          if (!view) {
            link_views.delete(ref);
            continue;
          }
          view.update_link_tag_color();
        }
      });
    }

    this.buffer.tag_table.add(this.bold_tag);
    this.buffer.tag_table.add(this.underline_tag);
    this.buffer.tag_table.add(this.italic_tag);
    this.buffer.tag_table.add(this.strikethrough_tag);
    this.buffer.tag_table.add(this.link_tag);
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
    // Formatting tags only: the link tag is derived from the text on load
    // (update_links) and must not be persisted as a formatting tag.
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
    }
  }

  init_listeners() {
    super.init_listeners();

    const note = this.note;
    if (!note) return;

    this.listeners.push([note, note.connect("notify::content", () => {
      this.show_content();
    })]);

    // Tag-only edits go through change(), which bumps `modified`.
    this.listeners.push([note, note.connect("notify::modified", () => {
      this.show_content();
    })]);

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

    const end_iter = start_iter.copy();
    end_iter.forward_chars(2);
    const chars = buffer.get_text(start_iter, end_iter, false);

    if (/^[-+*] $/.test(chars)) {
      continue_or_end(2, `${chars[0]} `);
      return;
    }

    const search_limit = start_iter.copy();
    const search_end = start_iter.copy();
    search_limit.forward_chars(10);
    search_end.forward_find_char((ch) => ch === " ", search_limit);
    search_end.forward_char();
    const line_prefix = buffer.get_text(start_iter, search_end, false);

    if (/^\d+\. $/.test(line_prefix)) {
      const current_order = Number.parseInt(line_prefix.slice(0, -2), 10);
      continue_or_end(line_prefix.length, `${current_order + 1}. `);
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
