import GObject from "gi://GObject";
import Gtk from "gi://Gtk?version=4.0";
import Adw from "gi://Adw";

import type { Application } from "./application.js";
import { StickyNoteCard } from "./card.js";
import { Note, settings } from "./util.js";

import { ThemeSelector } from "./themeselector.js";

interface StickyNotesSignals extends Adw.ApplicationWindow.SignalSignatures {
  "note-activated": (uuid: string) => void;
  "deleted": (uuid: string) => void;
}

export class StickyNotes extends Adw.ApplicationWindow {
  declare connect: GObject.SignalMethods<this, StickyNotesSignals>["connect"];
  declare emit: GObject.SignalMethods<this, StickyNotesSignals>["emit"];
  declare _search: Gtk.Box;
  declare _search_entry: Gtk.SearchEntry;
  declare _notes_box: Gtk.ListView;
  declare _no_notes: Adw.StatusPage;
  declare _no_results: Adw.StatusPage;
  declare _scrolled: Gtk.ScrolledWindow;
  declare _menu_button: Gtk.MenuButton;
  declare _stack: Gtk.Stack;

  cards: StickyNoteCard[] = [];

  // Signal handlers connected per bind, keyed by card, so unbind can
  // disconnect them. ListViews recycle cards: without this every rebind
  // stacked another set of note handlers (and duplicate "deleted" emits).
  private readonly card_handlers = new Map<
    StickyNoteCard,
    [GObject.Object, number][]
  >();

  old_query = "";

  readonly last_model: Gtk.SelectionModel<Note>;
  readonly sorter: Gtk.Sorter;

  get query() {
    return this._search_entry.text.toLowerCase();
  }

  setup_cb(_factory: Gtk.ListItemFactory, object: GObject.Object) {
    const card = new StickyNoteCard(this);

    (object as Gtk.ListItem).set_child(card);
  }

  private disconnect_card(card: StickyNoteCard) {
    for (const [object, id] of this.card_handlers.get(card) ?? []) {
      object.disconnect(id);
    }
    this.card_handlers.delete(card);
  }

  bind_cb(_factory: Gtk.ListItemFactory, object: GObject.Object) {
    const list_item = object as Gtk.ListItem;
    const card = list_item.get_child() as StickyNoteCard | null;
    if (!card) return;
    const note = list_item.get_item() as Note;

    this.disconnect_card(card); // defensive: a card must never stack handlers

    card.show_visible_image = note.open;
    card.note = note;

    if (!this.cards.includes(card)) {
      this.cards.push(card);
    }

    this.card_handlers.set(card, [
      [card, card.connect("deleted", () => this.emit("deleted", note.uuid))],
      [note, note.connect("notify::modified", () => {
        card.update_modified_label();
        this.sorter.changed(Gtk.SorterChange.DIFFERENT);
      })],
      [note, note.connect("notify::open", () => {
        card.show_visible_image = note.open;
      })],
      [note, note.connect("notify::style", () => {
        card.set_style(note.style);
      })],
    ]);
  }

  unbind_cb(_factory: Gtk.ListItemFactory, object: GObject.Object) {
    const card = (object as Gtk.ListItem).get_child() as StickyNoteCard | null;
    if (!card) return;

    this.disconnect_card(card);
    card.view.remove_listeners();
    this.cards = this.cards.filter((c) => c !== card);
  }

  activate_cb(list: Gtk.ListView, position: number) {
    const item = list.get_model()?.get_item(position) as Note | undefined;
    if (!item) return;
    this.emit("note-activated", item.uuid);
  }

  constructor(
    params: Partial<Gtk.Window.ConstructorProps>,
  ) {
    super(params);

    this.default_height = settings.get_int("default-height");
    this.default_width = settings.get_int("default-width");

    this.connect("close-request", () => {
      settings.set_int("default-height", this.get_height());
      settings.set_int("default-width", this.get_width());
    });

    this._notes_box.remove_css_class("view");

    const factory = new Gtk.SignalListItemFactory();
    factory.connect("setup", this.setup_cb.bind(this));
    factory.connect("bind", this.bind_cb.bind(this));
    factory.connect("unbind", this.unbind_cb.bind(this));

    const filter = Gtk.CustomFilter.new((note) => {
      const query = this.query;
      const content = (note as unknown as Note).content.toLowerCase();
      if (!query.replace(/\s/g, "")) return true;
      return content.includes(query);
    });

    const filter_model = Gtk.FilterListModel.new(
      (this.application as Application).notes_list,
      filter,
    );

    this.sorter = Gtk.CustomSorter.new((note1, note2) => {
      const date1 = (note1 as unknown as Note).modified;
      const date2 = (note2 as unknown as Note).modified;
      return date2.compare(date1);
    });

    const sorter_model = Gtk.SortListModel.new(filter_model, this.sorter);

    this.last_model = Gtk.SingleSelection.new(
      sorter_model,
    ) as Gtk.SingleSelection<Note>;

    // "items-changed" is a Gio.ListModel signal absent from @girs'
    // SingleSelection SignalSignatures; use the untyped GObject helper.
    GObject.signal_connect(this.last_model, "items-changed", () => {
      this.set_status();
    });

    this._notes_box.connect("activate", this.activate_cb.bind(this));

    this._notes_box.set_factory(factory);
    this._notes_box.set_model(this.last_model);

    this._search_entry.connect("search-changed", () => {
      const query = this.query; // getter already lower-cases
      const old_query = this.old_query;

      if (query.includes(old_query)) {
        filter.emit("changed", Gtk.FilterChange.MORE_STRICT);
      } else if (old_query.includes(query)) {
        filter.emit("changed", Gtk.FilterChange.LESS_STRICT);
      } else {
        filter.emit("changed", Gtk.FilterChange.DIFFERENT);
      }

      this.old_query = query;
    });

    this.set_status();

    const popover = this._menu_button.get_popover() as Gtk.PopoverMenu;
    popover.add_child(new ThemeSelector(), "themeswitcher");
  }

  set_status() {
    if (this.last_model.get_n_items() > 0) {
      this.set_visible_child(this._notes_box);
    } else if (this.query) {
      this.set_visible_child(this._no_results);
    } else {
      this.set_visible_child(this._no_notes);
    }
  }

  set_note_visible(uuid: string, visible: boolean) {
    const card = this.cards.find((card) => card.note?.uuid === uuid);

    if (!card) return;

    card.show_visible_image = visible;
  }

  set_visible_child(child: Gtk.Widget) {
    this._search.visible = child === this._notes_box ||
      child === this._no_results;

    this._stack.set_visible_child(child);
  }
}

GObject.registerClass(
  {
    Template: "resource:///io/github/mauragas/sticky-notes/ui/notes.ui",
    GTypeName: "StickyNotes",
    InternalChildren: [
      "search",
      "notes_box",
      "no_notes",
      "no_results",
      "search_entry",
      "scrolled",
      "menu_button",
      "stack",
    ],
    Signals: {
      "note-activated": {
        param_types: [GObject.TYPE_STRING],
      },
      deleted: {
        param_types: [GObject.TYPE_STRING],
      },
    },
  },
  StickyNotes,
);
