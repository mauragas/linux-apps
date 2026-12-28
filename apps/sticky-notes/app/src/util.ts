import Adw from "gi://Adw";
import Gio from "gi://Gio";
import GLib from "gi://GLib";
import GObject from "gi://GObject";
import Gtk from "gi://Gtk?version=4.0";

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

export const StyleNames = new Map([
  [Style.yellow, _("Yellow")],
  [Style.pink, _("Pink")],
  [Style.green, _("Green")],
  [Style.purple, _("Purple")],
  [Style.blue, _("Blue")],
  [Style.gray, _("Gray")],
  [Style.charcoal, _("Charcoal")],
  [Style.window, _("Window")],
]);

export const styles = Object.values(Style).filter(
  (style) => typeof style === "number",
) as Style[];

export const settings = new Gio.Settings({
  schema_id: "io.github.mauragas.sticky-notes",
});

const get_settings = () => ({
  DEFAULT_STYLE: settings.get_enum("default-style") as Style,
  DEFAULT_WIDTH: settings.get_int("default-width"),
  DEFAULT_HEIGHT: settings.get_int("default-height"),
  CONFIRM_DELETE: settings.get_boolean("confirm-delete"),
});

export let SETTINGS = get_settings();

settings.connect("changed", () => {
  SETTINGS = get_settings();
});

export class Note extends GObject.Object {
  static readonly $gtype: GObject.GType<Note>;

  v: 1;
  uuid: string;
  content: string;
  title: string;
  style: Style;
  private _tags: ITag[] = [];
  modified: GLib.DateTime;
  width: number;
  height: number;
  open: boolean;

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
      width: 300,
      height: 300,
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
  for (const cls of widget.get_css_classes()) {
    if (cls.startsWith("style-")) widget.remove_css_class(cls);
  }
  widget.add_css_class(`style-${Style[style]}`);
};

export const confirm_delete = (window: Gtk.Window, cb: () => void) => {
  if (SETTINGS.CONFIRM_DELETE) {
    const dialog = Adw.MessageDialog.new(
      window,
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
    dialog.present();
  } else {
    cb();
  }
};
