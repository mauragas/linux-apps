import GObject from "gi://GObject";
import Gtk from "gi://Gtk?version=4.0";
import GLib from "gi://GLib";

import { confirm_delete, Note, setStyleClass, Style } from "./util.js";
import { ReadonlyStickyNote } from "./view.js";

interface StickyNoteCardSignals extends Gtk.Box.SignalSignatures {
  "deleted": () => void;
}

export class StickyNoteCard extends Gtk.Box {
  declare connect: GObject.SignalMethods<this, StickyNoteCardSignals>["connect"];
  declare emit: GObject.SignalMethods<this, StickyNoteCardSignals>["emit"];
  declare _scrolled: Gtk.ScrolledWindow;
  declare _modified_label: Gtk.Label;
  declare _view_image: Gtk.Image;
  declare _delete_button: Gtk.Button;

  private _note?: Note;
  view: ReadonlyStickyNote;

  set show_visible_image(visible: boolean) {
    this._view_image.visible = visible;
  }

  constructor(public window: Gtk.Window, note?: Note) {
    super();

    this.view = new ReadonlyStickyNote(note);
    this.view.add_css_class("card-text-view");
    this.view.wrap_mode = Gtk.WrapMode.WORD_CHAR;

    this._scrolled.set_child(this.view);
    this._delete_button.connect("clicked", this.delete.bind(this));

    if (note) this.note = note;
  }

  get note(): Note | undefined {
    return this._note;
  }

  set note(note: Note) {
    if (note.style !== this._note?.style) this.set_style(note.style);

    this._note = note;
    this.view.note = note;

    this.update_modified_label();
  }

  update_modified_label() {
    const modified = this._note?.modified?.to_local();

    if (!modified) return;

    const format =
      GLib.DateTime.new_now_local().format("%F") === modified.format("%F")
        ? "%R"
        : "%F";

    this._modified_label.label = modified.format(format)!;
  }

  set_style(style: Style) {
    setStyleClass(this, style);
  }

  delete() {
    if (!this._note) return;
    confirm_delete(this.window, () => {
      this.emit("deleted");
    });
  }
}

GObject.registerClass({
  GTypeName: "StickyNoteCard",
  Template: "resource:///io/github/mauragas/sticky-notes/ui/card.ui",
  InternalChildren: [
    "modified_label",
    "view_image",
    "delete_button",
    "scrolled",
  ],
  Signals: {
    deleted: {},
  },
}, StickyNoteCard);
