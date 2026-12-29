import GObject from "gi://GObject";
import Gtk from "gi://Gtk?version=4.0";
import Adw from "gi://Adw";
import Gio from "gi://Gio";
import GLib from "gi://GLib";
import Pango from "gi://Pango";

import { find } from "linkifyjs";

import { Application } from "./application.js";
import { StyleSelector } from "./styleselector.js";
import { confirm_delete, Note, settings, setStyleClass, Style } from "./util.js";
import { WriteableStickyNote } from "./view.js";

interface WindowSignals extends Adw.ApplicationWindow.SignalSignatures {
  "deleted": (uuid: string) => void;
}

export class Window extends Adw.ApplicationWindow {
  declare connect: GObject.SignalMethods<this, WindowSignals>["connect"];
  declare emit: GObject.SignalMethods<this, WindowSignals>["emit"];
  declare _container: Gtk.Box;
  declare _text: Gtk.TextView;
  declare _menu_button: Gtk.MenuButton;

  declare _bold_button: Gtk.ToggleButton;
  declare _underline_button: Gtk.ToggleButton;
  declare _italic_button: Gtk.ToggleButton;
  declare _strikethrough_button: Gtk.ToggleButton;
  declare _action_button: Gtk.ToggleButton;
  declare _action_revealer: Gtk.Revealer;

  view: WriteableStickyNote;

  selector: StyleSelector;

  note: Note;
  deleted = false;

  constructor(
    { note, ...params }: Partial<Adw.ApplicationWindow.ConstructorProps> & {
      note: Note;
    },
  ) {
    super(params);

    this.note = note;

    this.default_width = note.width;
    this.default_height = note.height;

    this.note.bind_property_full(
      "title",
      this,
      "title",
      GObject.BindingFlags.SYNC_CREATE,
      (__, title) => {
        if (!title) {
          return [true, _("Sticky Note")];
        }
        return [true, title];
      },
      null,
    );

    this.connect("close-request", () => {
      if (this.deleted) return;

      if (this.view.note && this.view.note.content.trim().length === 0) {
        (this.application as Application).delete_note(this.note.uuid);
        return;
      }

      const width = this.get_allocated_width();
      const height = this.get_allocated_height();

      if (width !== note.width) {
        this.note.width = width;
      }
      if (height !== note.height) {
        this.note.height = height;
      }
    });

    this.set_style(note.style, true);

    this.view = new WriteableStickyNote(note);
    this.view.connect("selection-changed", this.check_tags.bind(this));
    this.view.connect(
      "tag-toggle",
      (_view: WriteableStickyNote, tag: string, active: boolean) => {
        const button =
          this[`_${tag}_button` as keyof typeof this] as Gtk.ToggleButton;
        if (!button) return;
        button.active = active;
      },
    );
    this.view.connect("link-selected", (_: WriteableStickyNote, text: string) => {
      this.update_link(true, text);
    });
    this.view.connect("link-unselected", () => {
      this.update_link(false, "");
    });

    this._text.buffer = this.view.buffer;

    this.add_actions();

    this.selector = new StyleSelector({ style: note.style });
    this.selector.connect("style-changed", (_selector: StyleSelector, style: Style) => {
      this.set_style(style);
      this.note.style = style;
    });

    const popover = this._menu_button.get_popover() as Gtk.PopoverMenu;
    popover.add_child(this.selector, "notestyleswitcher");
  }

  /**
   * Smallest window size that shows the whole note text without
   * scrolling at the current font (used by "Arrange All Notes"):
   * the text width is the widest unwrapped line clamped to
   * [120, default-note-width] (short notes shrink to their longest
   * line; long lines wrap at the preferred width instead of making
   * a huge thin note), and the height is the Pango layout height at
   * that width plus the text margins and this window's non-text
   * chrome (header/footer bars), measured from current allocations.
   * The 120 floor must stay in sync with the schema range minimum,
   * preferences.ts, and ARRANGE_MIN_PX in geometry.js.
   */
  natural_content_size() {
    const MIN_PX = 120;
    let preferred_width = MIN_PX;
    try {
      preferred_width = settings.get_int("default-note-width");
    } catch {
      // Schema unavailable: keep the floor as both bounds.
    }
    preferred_width = Math.max(MIN_PX, preferred_width);

    const layout = this._text.create_pango_layout(this._text.buffer.text);
    const [natural_width] = layout.get_size();
    const target_text_width = Math.min(
      preferred_width,
      Math.max(MIN_PX, Math.round(natural_width / Pango.SCALE)),
    );

    layout.set_width(target_text_width * Pango.SCALE);
    const [, logical] = layout.get_extents();
    const text_height = Math.ceil(
      (logical ? logical.height : layout.get_size()[1]) / Pango.SCALE,
    );

    // Chrome = everything in this window that is not the text view
    // (header bar, formatting toolbar, window frame allocations).
    // Allocations are 0 before first realization; clamp at 0 then.
    const chrome_width = Math.max(
      0,
      this.get_allocated_width() - this._text.get_allocated_width(),
    );
    const chrome_height = Math.max(
      0,
      this.get_allocated_height() - this._text.get_allocated_height(),
    );

    // The compositor enforces this window's minimum size (largely the
    // headerbar buttons), which the chrome deltas above cannot see:
    // the header/footer bars overlay the full-window text view, so
    // they contribute ~0 to the allocation delta yet still force a
    // minimum (measured live: a 144px request came back as a 206px
    // window, overlapping its neighbour). Never report a size below
    // the window's own minimum.
    const [minimum] = this.get_preferred_size();
    return {
      width: Math.max(
        MIN_PX,
        minimum?.width ?? 0,
        target_text_width +
          this._text.left_margin +
          this._text.right_margin +
          chrome_width,
      ),
      height: Math.max(
        MIN_PX,
        minimum?.height ?? 0,
        text_height +
          this._text.top_margin +
          this._text.bottom_margin +
          chrome_height,
      ),
    };
  }

  last_revealer = false;

  update_link(selected: boolean, text: string) {
    if (selected) {
      // find() may return no match for the selected text; indexing [0]
      // unguarded would throw inside the signal handler.
      const href = find(text)[0]?.href;
      if (href) {
        this._action_button.action_target = GLib.Variant.new_string(href);
      }
    }

    if (this.last_revealer === selected) return;

    this.last_revealer = selected;
    this._action_revealer.reveal_child = selected;

    GLib.timeout_add(
      GLib.PRIORITY_DEFAULT,
      this._action_revealer.transition_duration,
      () => {
        const target = Adw.PropertyAnimationTarget.new(
          this._text,
          "bottom_margin",
        );

        const animation = Adw.TimedAnimation.new(
          this._text,
          this._text.bottom_margin,
          60 +
            (selected ? this._action_revealer.get_allocated_height() : 0),
          this._action_revealer.transition_duration,
          target,
        );

        animation.play();

        return GLib.SOURCE_REMOVE;
      },
    );
  }

  check_tags() {
    for (const [name, tag] of this.view.actions) {
      const button =
        this[`_${name}_button` as keyof typeof this] as Gtk.ToggleButton;
      const active = this.view.has_tag(tag) !== false;
      if (active === button.active) {
        continue;
      }
      button.active = active;
    }
  }

  add_actions() {
    const delete_action = Gio.SimpleAction.new("delete", null);
    delete_action.connect("activate", () => this.delete());
    this.add_action(delete_action);

    for (const [name, tag] of this.view.actions) {
      const action = Gio.SimpleAction.new(name, null);
      action.connect("activate", () => this.view.apply_tag(tag));
      this.add_action(action);
    }
  }

  set_style(style: Style, is_init = false) {
    setStyleClass(this._container, style);
    if (!is_init) this.note.modified_date = new Date();
  }

  delete() {
    confirm_delete(this, () => {
      this.deleted = true;
      this.emit("deleted", this.note.uuid);
    });
  }
}

GObject.registerClass(
  {
    Template: "resource:///io/github/mauragas/sticky-notes/ui/window.ui",
    GTypeName: "StickyNoteWindow",
    InternalChildren: [
      "container",
      "text",
      "bold_button",
      "underline_button",
      "italic_button",
      "strikethrough_button",
      "menu_button",
      "action_revealer",
      "action_button",
    ],
    Signals: {
      deleted: {
        param_types: [GObject.TYPE_STRING],
      },
    },
  },
  Window,
);
