import GObject from "gi://GObject";
import Gio from "gi://Gio";
import Adw from "gi://Adw";
import GLib from "gi://GLib";
import Gtk from "gi://Gtk?version=4.0";
import Gdk from "gi://Gdk?version=4.0";

import { StickyNotes } from "./notes.js";
import { ensure_style_colors_provider, Note, settings } from "./util.js";
import {
  delete_note as delete_note_from_store,
  init_settings_persistence,
  load_data_file_settings,
  load_notes,
  save_note,
  save_notes,
} from "./store.js";
import { Window } from "./window.js";
import {
  is_start_on_boot_enabled,
  set_start_on_boot_enabled,
  show_preferences_window,
} from "./preferences.js";

export class Application extends Adw.Application {
  private window: StickyNotes | null = null;
  private note_windows: Window[] = [];

  // Deferred closed-note bookkeeping (see _schedule_note_closed):
  // notes closed moments ago whose open=false decision is pending,
  // whether the all-notes window is likewise pending its
  // show-all-notes=false, the running batch timer, and the
  // app-quit latch.
  private _quitting = false;
  private _arrange_poll_timer = 0;
  private readonly _pending_closed_notes = new Map<string, Note>();
  private _all_notes_pending_close = false;
  private _close_batch_timer = 0;
  private _close_batch_count = 0;

  readonly notes_list = Gio.ListStore.new(Note.$gtype) as Gio.ListStore<Note>;

  open_new_note = false;
  show_all_notes = false;

  sort_notes() {
    this.notes_list.sort((note1, note2) =>
      (note1 as unknown as Note).modified.compare(
        (note2 as unknown as Note).modified,
      )
    );
  }

  constructor() {
    super({
      application_id: "io.github.mauragas.sticky-notes",
      flags: Gio.ApplicationFlags.DEFAULT_FLAGS,
    });

    GLib.set_application_name(_("Sticky Notes"));

    this.init_actions();

    try {
      // Single-file mode: push the data file's settings snapshot into
      // GSettings before anything reads it (notes included), then persist
      // later changes back debounced. A missing file is seeded by
      // load_notes from the split stores.
      const snapshot_applied = load_data_file_settings();

      for (const note of load_notes()) {
        this.track_note(note);
        this.notes_list.append(note);
      }

      this.sort_notes();

      init_settings_persistence();

      // Restore autostart from the snapshot: the autostart file is
      // authoritative at runtime, the snapshot only records the preference
      // to re-apply (e.g. after a reinstall wiped ~/.config/autostart).
      if (
        snapshot_applied && settings.get_boolean("start-on-boot")
        && !is_start_on_boot_enabled()
      ) {
        set_start_on_boot_enabled(true);
      }
    } catch (error) {
      console.error(error);
    }

    const main_options: [string, string, string][] = [
      ["all-notes", "a", _("Show all notes")],
      ["version", "v", _("Print version information and exit")],
      ["new-note", "n", _("Open a new note")],
      [
        "if-open-note",
        "i",
        _("Only show the app if there is at least one open note"),
      ],
    ];
    for (const [name, short, description] of main_options) {
      this.add_main_option(
        name,
        short.codePointAt(0)!,
        GLib.OptionFlags.NONE,
        GLib.OptionArg.NONE,
        description,
        null,
      );
    }

    this.connect("handle-local-options", (_app, options: GLib.VariantDict) => {
      if (options.contains("version")) {
        print(pkg.version);
        return 0;
      }
      // Independent flags: combining e.g. `-a -n` must honour both.
      if (options.contains("all-notes")) this.show_all_notes = true;
      if (options.contains("new-note")) this.open_new_note = true;
      if (options.contains("if-open-note")) {
        let has_open = false;
        this.foreach_note((note) => {
          if (note.open) has_open = true;
        });

        if (!has_open) {
          print(
            "Sticky Notes not opening because the `-i` flag was passed and there are no open notes",
          );
          // Returning a non-negative status exits before startup (like
          // --version above); quit() here is a no-op because the
          // application is not running yet, and activate() would then
          // open the all-notes window anyway.
          return 0;
        }
      }
      return -1;
    });
  }

  /** Persist a note whenever its content or open state changes. */
  private track_note(note: Note) {
    const save = () => save_note(note);
    note.connect("notify::modified", save);
    note.connect("notify::open", save);
  }

  save() {
    const array: Note[] = [];

    this.foreach_note((note) => {
      array.push(note);
    });

    return save_notes(array);
  }

  // Window closes are not immediately recorded as open=false. A
  // dash "Quit" (or app quit) closes every window in quick
  // succession; marking each note closed as its window closes
  // would lose the whole session, and the next launch would
  // reopen nothing. Instead, closes are batched for a short
  // window: if several windows close together, the app is quitting
  // (app quit action / no windows left), or the batch otherwise
  // represents a quit, the notes stay marked open and reopen —
  // restored by the extension — on the next launch. A single
  // deliberate close while the app keeps running is recorded
  // open=false once the batch expires. Reopening a note within
  // the batch window cancels its pending close.
  private _arm_close_batch_timer() {
    if (this._close_batch_timer) GLib.source_remove(this._close_batch_timer);
    this._close_batch_timer = GLib.timeout_add(
      GLib.PRIORITY_DEFAULT,
      600,
      () => {
        this._close_batch_timer = 0;
        this._resolve_pending_closed_notes();
        return GLib.SOURCE_REMOVE;
      },
    );
  }

  private _schedule_note_closed(note: Note) {
    if (!this._pending_closed_notes.has(note.uuid)) {
      this._pending_closed_notes.set(note.uuid, note);
      this._close_batch_count++;
    }
    this._arm_close_batch_timer();
  }

  private _schedule_all_notes_closed() {
    if (!this._all_notes_pending_close) {
      this._all_notes_pending_close = true;
      this._close_batch_count++;
    }
    this._arm_close_batch_timer();
  }

  private _cancel_pending_closed(uuid: string) {
    this._pending_closed_notes.delete(uuid);
    if (this._pending_closed_notes.size === 0 && !this._all_notes_pending_close) {
      if (this._close_batch_timer) {
        GLib.source_remove(this._close_batch_timer);
        this._close_batch_timer = 0;
      }
      this._close_batch_count = 0;
    }
  }

  private _resolve_pending_closed_notes() {
    const pending = [...this._pending_closed_notes.values()];
    const batch = this._close_batch_count;
    const all_notes_pending = this._all_notes_pending_close;
    this._pending_closed_notes.clear();
    this._all_notes_pending_close = false;
    this._close_batch_count = 0;

    const no_windows_left = this.note_windows.length === 0 && !this.window;
    // Quit-like batch: leave open flags (and show-all-notes) as they
    // are, so the next launch reopens everything that was open.
    if (this._quitting || no_windows_left || batch >= 2) return;

    for (const note of pending) note.open = false;
    if (all_notes_pending) settings.set_boolean("show-all-notes", false);
  }

  public vfunc_shutdown() {
    // Pending closes are intentionally not resolved here: reaching
    // shutdown means the app is quitting, so notes that were open
    // stay marked open for the next launch (save() below persists
    // their current in-memory flags).
    if (this._close_batch_timer) {
      GLib.source_remove(this._close_batch_timer);
      this._close_batch_timer = 0;
    }
    if (this._arrange_poll_timer) {
      GLib.source_remove(this._arrange_poll_timer);
      this._arrange_poll_timer = 0;
    }
    this.save();

    super.vfunc_shutdown();
  }

  public vfunc_activate() {
    let has_one_open = false;

    if (this.show_all_notes) {
      this.all_notes();
    } else if (this.open_new_note) {
      this.new_note();
    } else {
      if (settings.get_boolean("show-all-notes")) this.all_notes();

      this.foreach_note((note) => {
        if (note.open) {
          has_one_open = true;
          this.show_note(note.uuid);
        }
      });

      if (!has_one_open) {
        settings.set_boolean("show-all-notes", true);
        this.all_notes();
      }
    }
  }

  is_note_open(uuid: string) {
    return this.note_windows.some((w: Window) => w.note.uuid === uuid);
  }

  new_controller() {
    const controller = new Gtk.ShortcutController();

    const add_shortcut = (fn: () => void, accels: string[]) => {
      const shortcut = new Gtk.Shortcut({
        trigger: Gtk.ShortcutTrigger.parse_string(accels.join("|")),
        action: Gtk.CallbackAction.new(() => {
          fn();
          return true;
        }) as Gtk.ShortcutAction,
      });
      controller.add_shortcut(shortcut);
    };

    add_shortcut(this.cycle_linear.bind(this), [
      "<Primary>Page_Down",
      "<Primary>Tab",
      "<Primary>ISO_Left_Tab",
      "<Primary>KP_Tab",
    ]);
    add_shortcut(this.cycle_reverse.bind(this), [
      "<Primary>Page_Up",
      "<Primary><Shift>Tab",
      "<Primary><Shift>ISO_Left_Tab",
      "<Primary><Shift>KP_Tab",
    ]);

    return controller;
  }

  init_actions() {
    const add_action = (name: string, callback: () => void) => {
      const action = new Gio.SimpleAction({ name });
      action.connect("activate", callback);
      this.add_action(action);
      return action;
    };

    add_action("quit", () => {
      this._quitting = true;
      this.quit();
    });
    add_action("about", () => this.show_about());
    add_action("preferences", () => this.show_preferences());
    add_action("arrange-notes", () => this.arrange_all_notes());
    add_action("new-note", () => this.new_note());
    add_action("cycle", () => this.cycle_linear());
    add_action("cycle-reverse", () => this.cycle_reverse());
    add_action("save", () => this.save());
    add_action("all-notes", () => {
      GLib.idle_add(GLib.PRIORITY_DEFAULT, () => {
        this.all_notes();
        return GLib.SOURCE_REMOVE;
      });
    });

    const open_link = new Gio.SimpleAction({
      name: "open-link",
      parameter_type: GLib.VariantType.new("s"),
    });
    open_link.connect("activate", (_, parameter) => {
      if (!parameter) return;
      const [uri] = parameter.get_string();
      if (!uri || uri === "null") return;

      // The target is text selected from a note: only ever hand web and
      // mail links to the desktop, never e.g. `file:` or custom schemes
      // that a crafted note could use to invoke other applications.
      let parsed: GLib.Uri | null = null;
      try {
        parsed = GLib.Uri.parse(uri, GLib.UriFlags.NONE);
      } catch {
        return;
      }
      const scheme = parsed.get_scheme();
      if (scheme !== "http" && scheme !== "https" && scheme !== "mailto") {
        return;
      }

      // Gtk.show_uri is deprecated since GTK 4.10; Gtk.UriLauncher
      // (also since 4.10, so present on every supported runtime) is
      // the documented replacement.
      const launcher = new Gtk.UriLauncher({ uri: parsed.to_string() });
      launcher.launch(
        this.get_active_window(),
        null,
        (_launcher, result) => {
          try {
            launcher.launch_finish(result!);
          } catch (error) {
            console.error(error);
          }
        },
      );
    });
    this.add_action(open_link);

    this.add_action(settings.create_action("color-scheme"));

    for (const [action_name, accel] of [
      ["app.quit", "<Primary>q"],
      ["app.preferences", "<Primary>comma"],
      ["app.new-note", "<Primary>n"],
      ["app.all-notes", "<Primary>h"],
      ["app.save", "<Primary>s"],
      ["win.delete", "<Primary>d"],
      ["win.open-primary-menu", "F10"],
      ["win.show-help-overlay", "<Primary>question"],
      ["window.close", "<Primary>w"],
      ["win.bold", "<Primary>b"],
      ["win.italic", "<Primary>i"],
      ["win.underline", "<Primary>u"],
      ["win.strikethrough", "<Primary>t"],
    ] as [string, string][]) {
      this.set_accels_for_action(action_name, [accel]);
    }
  }

  get_note_window(uuid: string) {
    return this.note_windows.find((w) => w.note.uuid === uuid);
  }

  cycle(reverse = false) {
    this.sort_notes();

    if (this.notes_list.n_items <= 0) return;

    const filter = Gtk.CustomFilter.new((item) => {
      const note = item as Note;
      return this.is_note_open(note.uuid);
    });

    const notes = Gtk.FilterListModel.new(
      this.notes_list,
      filter,
    ) as Gtk.FilterListModel<Note>;

    if (notes.n_items === 0) return;

    const presented = this.active_window;

    if (presented instanceof StickyNotes) {
      this.get_note_window(
        notes.get_item(reverse ? notes.n_items - 1 : 0)!.uuid,
      )
        ?.present();
      return;
    }

    if (!(presented instanceof Window)) return;

    const current_id = this.index_of_note(notes, presented.note.uuid);
    let target_id: number;
    if (current_id === -1) {
      // No cycling context: reverse goes to the last open note, forward
      // falls through to the all-notes view below.
      target_id = reverse ? notes.n_items - 1 : notes.n_items;
    } else {
      target_id = current_id + (reverse ? -1 : 1);
    }

    if (target_id < 0 || target_id >= notes.n_items) {
      this.all_notes();
    } else {
      this.get_note_window(notes.get_item(target_id)!.uuid)?.present();
    }
  }

  private index_of_note(notes: Gtk.FilterListModel<Note>, uuid: string) {
    for (let id = 0; id < notes.n_items; id++) {
      if (notes.get_item(id)!.uuid === uuid) return id;
    }
    return -1;
  }

  cycle_linear() {
    return this.cycle(false);
  }

  cycle_reverse() {
    return this.cycle(true);
  }

  show_preferences() {
    show_preferences_window(this);
  }

  /**
   * Ask the GNOME Shell extension to arrange all currently open
   * notes into a centered grid on the primary monitor, each at its
   * fit-text natural size. A Wayland client cannot move/resize
   * windows to absolute rects itself, so this only measures natural
   * sizes (`Window.natural_content_size`), hands them to the
   * extension over GSettings (`arrange-data`, then the
   * `arrange-request` counter it reacts to), and waits briefly for
   * the extension to echo the id in `arrange-handled`. No echo
   * means the extension is absent/disabled (app-only installs):
   * tell the user instead of failing silently.
   */
  arrange_all_notes() {
    if (this.note_windows.length === 0) return;

    const entries: { title: string; width: number; height: number }[] = [];
    // Store (modified) order, so the grid order is deterministic
    // regardless of the order windows were opened in.
    this.foreach_note((note) => {
      const win = this.get_note_window(note.uuid);
      if (!win) return;
      const size = win.natural_content_size();
      // Persist the target size now: close-request would rewrite it
      // from the allocated size, but a quit-from-dash shutdown save
      // must already carry the arranged size.
      note.width = size.width;
      note.height = size.height;
      // Mirror the window-title binding in window.ts.
      entries.push({
        title: note.title ? note.title : _("Sticky Note"),
        width: size.width,
        height: size.height,
      });
    });
    if (entries.length === 0) return;

    let request_id: number;
    try {
      // Data first: the extension reacts to the request counter.
      settings.set_string("arrange-data", JSON.stringify(entries));
      request_id = settings.get_int("arrange-request") + 1;
      settings.set_int("arrange-request", request_id);
    } catch (error) {
      console.error(error);
      this.show_arrange_requires_extension_dialog();
      return;
    }

    if (this._arrange_poll_timer) {
      GLib.source_remove(this._arrange_poll_timer);
      this._arrange_poll_timer = 0;
    }
    let attempts = 0;
    this._arrange_poll_timer = GLib.timeout_add(
      GLib.PRIORITY_DEFAULT,
      100,
      () => {
        let handled = -1;
        try {
          handled = settings.get_int("arrange-handled");
        } catch {
          handled = -1;
        }
        if (handled === request_id) {
          this._arrange_poll_timer = 0;
          return GLib.SOURCE_REMOVE;
        }
        if (++attempts >= 15) {
          this._arrange_poll_timer = 0;
          this.show_arrange_requires_extension_dialog();
          return GLib.SOURCE_REMOVE;
        }
        return GLib.SOURCE_CONTINUE;
      },
    );
  }

  private show_arrange_requires_extension_dialog() {
    const parent =
      this.get_active_window() ??
      this.window ??
      this.note_windows[0] ??
      undefined;
    const dialog = Adw.AlertDialog.new(
      _("Arrange Requires the Extension"),
      _(
        "Arranging notes needs the GNOME Shell extension, which moves and resizes windows on your behalf. Install Sticky Notes with ./install.sh to get both the app and the extension.",
      ),
    );
    dialog.add_response("ok", _("OK"));
    dialog.set_default_response("ok");
    dialog.set_close_response("ok");
    dialog.present((parent as Gtk.Window) ?? null);
  }

  show_about() {
    const aboutParams: Partial<Adw.AboutDialog.ConstructorProps> = {
      application_name: _("Sticky Notes"),
      application_icon: pkg.name,
      developer_name: "Karolis Mauragas",
      version: pkg.version,
      developers: [
        "Karolis Mauragas",
      ],
      designers: [
        "David Lapshin",
      ],
      translator_credits: _("translator-credits"),
      license_type: Gtk.License.MIT_X11,
      website: "https://github.com/mauragas/linux-apps/tree/main/apps/sticky-notes",
      issue_url: "https://github.com/mauragas/linux-apps/issues",
    };

    const aboutDialog = new Adw.AboutDialog(aboutParams);
    aboutDialog.present(this.active_window ?? null);
  }

  foreach_note(cb: (note: Note, id?: number) => void) {
    for (let id = 0; id < this.notes_list.n_items; id++) {
      cb(this.notes_list.get_item(id)!, id);
    }
  }

  find_note(uuid: string) {
    let found: Note | undefined;
    this.foreach_note((note) => {
      if (note.uuid === uuid) found = note;
    });
    return found;
  }

  delete_note(uuid: string) {
    let found_id = -1;
    this.foreach_note((note, id) => {
      if (note.uuid === uuid) found_id = id!;
    });

    // findIndex-style sentinel is -1, not undefined: splice(-1, 1) would
    // silently delete the last note when the UUID is not found.
    if (found_id >= 0) this.notes_list.splice(found_id, 1, []);
    this.get_note_window(uuid)?.close();

    delete_note_from_store(uuid);
  }

  all_notes() {
    this._all_notes_pending_close = false;
    if (!this.window) {
      this.window = new StickyNotes({
        application: this,
      });

      // Custom signals are typed via SignalMethods declare fields below.
      this.window.connect("note-activated", (_: StickyNotes, uuid: string) => {
        this.show_note(uuid);
      });

      this.window.connect("deleted", (_: StickyNotes, uuid: string) => {
        this.delete_note(uuid);
      });

      this.window.connect("close-request", () => {
        this.window = null;
        this._schedule_all_notes_closed();
      });

      this.window.add_controller(this.new_controller());
    }

    settings.set_boolean("show-all-notes", true);

    this.window.present();
  }

  new_note() {
    const note = Note.generate();
    this.track_note(note);
    this.notes_list.append(note);
    this.show_note(note.uuid);
    // Persist immediately (after show_note, so open=true is stored): a
    // brand-new note has no file yet, and relying on the notify::open
    // save (or the shutdown save) would lose it on a crash before then.
    save_note(note);
  }

  show_note(uuid: string) {
    const note = this.find_note(uuid);

    if (!note) return;

    this._cancel_pending_closed(uuid);

    const note_window = this.note_windows.find((window) =>
      window.note.uuid === uuid
    );

    if (note_window) {
      note_window.present();
      return;
    }

    const window = new Window({
      application: this,
      note,
    });

    this.note_windows.push(window);

    window.add_controller(this.new_controller());

    window.connect("close-request", () => {
      this._schedule_note_closed(note);

      this.note_windows = this.note_windows.filter((win) => win !== window);
      this.window?.set_note_visible(note.uuid, false);
      return false;
    });

    window.connect("deleted", (_: Window, uuid: string) => {
      this.delete_note(uuid);
    });

    if (!note.open) note.open = true;

    window.present();
  }

  vfunc_startup() {
    super.vfunc_startup();

    // Resolve the bundled symbolic icons (format-text-*-symbolic) from
    // the data gresource: the icon theme only searches its resource
    // paths for them, and Adwaita happens to ship the bold/italic/…
    // names but not the checkbox ones.
    const display = Gdk.Display.get_default();
    if (display) {
      Gtk.IconTheme.get_for_display(display).add_resource_path(
        "/io/github/mauragas/sticky-notes/icons",
      );
    }

    const style_manager = Adw.StyleManager.get_default();
    function setColorScheme() {
      const color_scheme = settings.get_int("color-scheme");
      style_manager.set_color_scheme(color_scheme);
    }
    setColorScheme();
    settings.connect("changed::color-scheme", setColorScheme);
    ensure_style_colors_provider();
  }
}

GObject.registerClass(Application);
