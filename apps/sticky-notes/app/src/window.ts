import GObject from "gi://GObject";
import Gtk from "gi://Gtk?version=4.0";
import Gdk from "gi://Gdk?version=4.0";
import Adw from "gi://Adw";
import Gio from "gi://Gio";
import GLib from "gi://GLib";
import Pango from "gi://Pango";

import { find } from "linkifyjs";

import { Application } from "./application.js";
import { StyleSelector } from "./styleselector.js";
import {
  confirm_delete,
  get_toolbar_layout,
  Note,
  settings,
  setStyleClass,
  Style,
  type ToolbarButtonId,
} from "./util.js";
import {
  CHECKBOX_INDENT_PX,
  TITLE_SCALE,
  WriteableStickyNote,
} from "./view.js";

interface WindowSignals extends Adw.ApplicationWindow.SignalSignatures {
  "deleted": (uuid: string) => void;
}

// Process-wide provider stripping the toggle chrome from the overlay
// checkbox buttons (class sticky-checkbox-toggle). Display-level,
// like the font/style-color providers: a provider on _overlay/_text
// does not reliably cascade to overlay children, and the previous
// per-button style-context provider used a deprecated API. The
// class-scoped selector only ever matches these buttons.
let checkbox_css_provider: Gtk.CssProvider | null = null;
function ensure_checkbox_css_provider() {
  if (checkbox_css_provider) return;
  const display = Gdk.Display.get_default();
  if (!display) return;

  checkbox_css_provider = new Gtk.CssProvider();
  checkbox_css_provider.load_from_string(
    "button.sticky-checkbox-toggle, " +
    "button.sticky-checkbox-toggle:checked, " +
    "button.sticky-checkbox-toggle:hover, " +
    "button.sticky-checkbox-toggle:active { background: none; box-shadow: none; border: none; padding: 0; min-width: 0; min-height: 0; }",
  );
  Gtk.StyleContext.add_provider_for_display(
    display,
    checkbox_css_provider,
    Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
  );
}

export class Window extends Adw.ApplicationWindow {
  declare connect: GObject.SignalMethods<this, WindowSignals>["connect"];
  declare emit: GObject.SignalMethods<this, WindowSignals>["emit"];
  declare _container: Gtk.Box;
  declare _text: Gtk.TextView;
  declare _overlay: Gtk.Overlay;
  declare _scrolled: Gtk.ScrolledWindow;
  declare _menu_button: Gtk.MenuButton;

  declare _bold_button: Gtk.ToggleButton;
  declare _underline_button: Gtk.ToggleButton;
  declare _italic_button: Gtk.ToggleButton;
  declare _strikethrough_button: Gtk.ToggleButton;
  declare _checkbox_button: Gtk.Button;
  declare _ordered_button: Gtk.Button;
  declare _toolbar: Gtk.Box;
  declare _action_button: Gtk.ToggleButton;
  declare _action_revealer: Gtk.Revealer;

  view: WriteableStickyNote;

  // Toggle-icon widgets overlaid on the text, one per checkbox item
  // (see refresh_checkbox_widgets), with their anchor offsets kept in
  // parallel for (re)positioning. Overlay widgets — not text child
  // anchors — because anchors count as a character offset unit in the
  // buffer, which would corrupt the offset-based tag persistence.
  checkbox_widgets: Gtk.ToggleButton[] = [];
  checkbox_anchors: number[] = [];

  // Reentrancy guard: rebuilding buttons from a buffer "changed"
  // handler must not re-enter itself if a nested change arrives.
  refreshing_checkbox_widgets = false;

  // Pending idle reposition (see position_checkbox_widgets).
  checkbox_position_idle = 0;

  checkbox_frame_clock: Gdk.FrameClock | null = null;

  selector: StyleSelector;

  // Settings handler for live toolbar-layout updates; disconnected
  // on close-request (see constructor) so closed windows don't keep
  // applying layouts to dead widgets.
  toolbar_layout_handler = 0;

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
      if (this.toolbar_layout_handler) {
        settings.disconnect(this.toolbar_layout_handler);
        this.toolbar_layout_handler = 0;
      }
      if (this.checkbox_position_idle) {
        GLib.source_remove(this.checkbox_position_idle);
        this.checkbox_position_idle = 0;
      }
      if (this.deleted) return;

      if (this.view.note?.content.trim().length === 0) {
        (this.application as Application).delete_note(this.note.uuid);
        return;
      }

      const width = this.get_width();
      const height = this.get_height();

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

    // Checkbox items are stored as `- [ ] …` text (prefix glyphs
    // shrunk to zero width in this window, see
    // WriteableStickyNote.update_checkbox_prefix_tags) with a real
    // toggle-icon button overlaid where the prefix was. The buttons
    // live in the window's GtkOverlay over the displayed _text widget
    // (the view only lends it the buffer), rebuilt whenever the text
    // changes and repositioned on scroll/resize.
    // ensure_checkbox_css_provider (module scope): a provider on
    // _overlay (or _text) does not reliably cascade to overlay
    // children, and without the strip the buttons keep Adwaita's
    // default ~34px height/chrome — taller than a text line, with
    // the icon centred between lines.
    ensure_checkbox_css_provider();
    this.refresh_checkbox_widgets();
    this.view.buffer.connect("changed", () =>
      this.refresh_checkbox_widgets()
    );
    this._scrolled.get_vadjustment().connect("value-changed", () =>
      this.position_checkbox_widgets()
    );
    this._scrolled.get_hadjustment().connect("value-changed", () =>
      this.position_checkbox_widgets()
    );
    // GTK4 has no widget size-allocate signal; a viewport resize shows
    // up as an adjustment page-size change, a font change relayouts.
    this._scrolled.get_vadjustment().connect("notify::page-size", () =>
      this.position_checkbox_widgets()
    );
    this._scrolled.get_hadjustment().connect("notify::page-size", () =>
      this.position_checkbox_widgets()
    );
    settings.connect("changed::font", () =>
      this.position_checkbox_widgets()
    );
    // Scroll/resize/font triggers can all fire before the text view's
    // relayout lands (iter locations still describe the old frame), so
    // also reposition after every painted frame — with the settled
    // layout. Margin writes are change-guarded, so steady state costs
    // a few comparisons per frame and causes no further invalidation.
    this._text.connect("notify::frame-clock", () =>
      this.attach_checkbox_frame_clock()
    );
    this.attach_checkbox_frame_clock();

    this.add_actions();

    // Bottom-bar order/visibility (Preferences > Note Toolbar),
    // applied live while this window is open.
    this.apply_toolbar_layout();
    this.toolbar_layout_handler = settings.connect(
      "changed::toolbar-buttons",
      () => this.apply_toolbar_layout(),
    );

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
   * The layout replays the title tag's scale/weight on the first
   * line so titled notes are not under-sized.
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
    // The plain layout knows nothing of buffer tags, so replay the
    // one tag that changes metrics enough to matter: a title first
    // line is bold and TITLE_SCALE larger (see title_tag in view.ts).
    // Without this the estimate under-sizes titled notes and they
    // scroll after arranging. Other tags (bold/italic/underline,
    // zero-width checkbox prefixes) shift the estimate by a pixel
    // or two at most and stay unmodelled. Attribute indices are
    // UTF-8 byte offsets, hence TextEncoder rather than .length.
    if (this.view.first_line_is_title()) {
      const first_line = this._text.buffer.text.split("\n")[0];
      const byte_len = new TextEncoder().encode(first_line).length;
      const attrs = new Pango.AttrList();
      const scale_attr = Pango.attr_scale_new(TITLE_SCALE);
      scale_attr.start_index = 0;
      scale_attr.end_index = byte_len;
      const weight_attr = Pango.attr_weight_new(Pango.Weight.BOLD);
      weight_attr.start_index = 0;
      weight_attr.end_index = byte_len;
      attrs.insert(scale_attr);
      attrs.insert(weight_attr);
      layout.set_attributes(attrs);
    }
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
      this.get_width() - this._text.get_width(),
    );
    const chrome_height = Math.max(
      0,
      this.get_height() - this._text.get_height(),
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
            (selected ? this._action_revealer.get_height() : 0),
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

  // Rebuild the overlay checkbox toggle buttons from the current
  // `- [ ] …`/`- [x] …` lines, then position them over their lines.
  // Rebuilding on every buffer change keeps offsets/states exact at
  // the cost of recreating these small widgets (notes are short;
  // view.ts rescans likewise).
  refresh_checkbox_widgets() {
    if (this.refreshing_checkbox_widgets) return;
    this.refreshing_checkbox_widgets = true;
    try {
      this.rebuild_checkbox_widgets();
    } finally {
      this.refreshing_checkbox_widgets = false;
    }
  }

  private rebuild_checkbox_widgets() {
    for (const widget of this.checkbox_widgets) {
      this._overlay.remove_overlay(widget);
    }
    this.checkbox_widgets = [];
    this.checkbox_anchors = [];
    if (!this.view?.note) return;

    const buffer = this.view.buffer;
    for (const line of this.view.checkbox_lines()) {
      const button = new Gtk.ToggleButton();
      button.add_css_class("sticky-checkbox-toggle");
      button.halign = Gtk.Align.START;
      button.valign = Gtk.Align.START;
      button.focusable = false;
      button.focus_on_click = false;
      button.active = line.checked;
      const icon = Gtk.Image.new_from_icon_name(
        line.checked
          ? "format-text-checkbox-checked-symbolic"
          : "format-text-checkbox-unchecked-symbolic",
      );
      icon.set_pixel_size(20);
      button.set_child(icon);

      const state_offset = line.stateOffset;
      button.connect("toggled", () => {
        const state_char = buffer
          .get_iter_at_offset(state_offset)
          .get_char();
        const now_checked = state_char === "x" || state_char === "X";
        if (button.active === now_checked) return;
        // Writes the state char; the buffer "changed" handlers then
        // re-derive strikethrough/shrunk prefixes and rebuild these
        // buttons with the new icon (this one may already be gone).
        this.view.toggle_checkbox_at(state_offset, now_checked);
      });

      this._overlay.add_overlay(button);
      this.checkbox_widgets.push(button);
      this.checkbox_anchors.push(line.anchorOffset);
    }

    this.position_checkbox_widgets();
  }

  // Place each toggle button over its line's (zero-width) prefix: the
  // paragraph-indent tag shifted the line right by CHECKBOX_INDENT_PX,
  // so the button goes that much left of the anchor iter's location,
  // with the item text starting just after the button. Buttons for
  // lines scrolled out of view are hidden (the overlay does not clip
  // to the text view). buffer_to_window_coords(TEXT) on (iter x,
  // line-top y) is exactly the overlay position (overlay and scrolled
  // window share their origin) — verified against anchor-widget
  // ground truth in the real window.
  private attach_checkbox_frame_clock() {
    if (this.checkbox_frame_clock) return;
    const frame_clock = this._text.get_frame_clock();
    if (!frame_clock) return;
    this.checkbox_frame_clock = frame_clock;
    frame_clock.connect("after-paint", () =>
      this.position_checkbox_widgets_now()
    );
  }

  position_checkbox_widgets() {
    this.position_checkbox_widgets_now();

    // Iter locations can be stale at trigger time (buffer changed /
    // resize / first show all precede the text view's relayout), which
    // left buttons offset by a line with no later trigger to correct
    // them. Re-run once layout has settled, coalesced to one idle.
    if (this.checkbox_position_idle) {
      GLib.source_remove(this.checkbox_position_idle);
    }
    this.checkbox_position_idle = GLib.idle_add(
      GLib.PRIORITY_DEFAULT_IDLE,
      () => {
        this.checkbox_position_idle = 0;
        this.position_checkbox_widgets_now();
        return GLib.SOURCE_REMOVE;
      },
    );
  }

  private position_checkbox_widgets_now() {
    const buffer = this.view?.buffer;
    if (!buffer) return;

    const view_width = this._scrolled.get_width();
    const view_height = this._scrolled.get_height();

    this.checkbox_widgets.forEach((button, i) => {
      const iter = buffer.get_iter_at_offset(this.checkbox_anchors[i]);
      const rect = this._text.get_iter_location(iter);
      // rect.y is the text baseline, not the line top; get_line_yrange
      // gives the actual top (verified against anchor-widget truth).
      const [line_top] = this._text.get_line_yrange(iter);
      const [x, y] = this._text.buffer_to_window_coords(
        Gtk.TextWindowType.TEXT,
        rect.x,
        line_top,
      );
      const margin_start = Math.max(0, x - CHECKBOX_INDENT_PX);
      // margin-top rejects negatives, so a partially scrolled-off line
      // (y < 0) is hidden below until it scrolls fully into view; its
      // clamped margin is then already correct when it reappears.
      const margin_top = Math.max(0, y);
      if (button.margin_start !== margin_start) {
        button.margin_start = margin_start;
        button.queue_resize();
      }
      if (button.margin_top !== margin_top) {
        button.margin_top = margin_top;
        button.queue_resize();
      }
      button.visible =
        y >= 0 && y < view_height &&
        x - CHECKBOX_INDENT_PX < view_width;
    });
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

    // Checkbox list is a momentary conversion, not a formatting toggle:
    // a mixed checked/unchecked list has no single active state, so it
    // stays out of view.actions (and its toggle-button sync) on purpose.
    const checkbox_action = Gio.SimpleAction.new("checkbox-list", null);
    checkbox_action.connect("activate", () =>
      this.view.toggle_checkbox_list()
    );
    this.add_action(checkbox_action);

    const ordered_action = Gio.SimpleAction.new("ordered-list", null);
    ordered_action.connect("activate", () =>
      this.view.toggle_ordered_list()
    );
    this.add_action(ordered_action);
  }

  // Reorder/hide the bottom-bar buttons per the `toolbar-buttons`
  // setting. Hidden buttons keep their place in the box sequence, so
  // re-showing one lands where Preferences put it; when every button
  // is hidden the whole bar collapses.
  apply_toolbar_layout() {
    const buttons: Record<ToolbarButtonId, Gtk.Widget> = {
      "bold": this._bold_button,
      "italic": this._italic_button,
      "underline": this._underline_button,
      "strikethrough": this._strikethrough_button,
      "checkbox-list": this._checkbox_button,
      "ordered-list": this._ordered_button,
    };

    let previous: Gtk.Widget | null = null;
    let any_visible = false;
    for (const entry of get_toolbar_layout()) {
      const button = buttons[entry.id];
      button.visible = entry.visible;
      if (entry.visible) any_visible = true;
      this._toolbar.reorder_child_after(button, previous);
      previous = button;
    }
    this._toolbar.visible = any_visible;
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
      "overlay",
      "scrolled",
      "text",
      "bold_button",
      "underline_button",
      "italic_button",
      "strikethrough_button",
      "checkbox_button",
      "ordered_button",
      "toolbar",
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
