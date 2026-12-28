import GObject from "gi://GObject";
import Gtk from "gi://Gtk?version=4.0";
import Adw from "gi://Adw";
import Gdk from "gi://Gdk?version=4.0";

let provider: Gtk.CssProvider | null = null;

interface ThemeSelectorSignals extends Gtk.Widget.SignalSignatures {
  "dispose": () => void;
}

export class ThemeSelector extends Gtk.Widget {
  declare connect: GObject.SignalMethods<this, ThemeSelectorSignals>["connect"];
  declare emit: GObject.SignalMethods<this, ThemeSelectorSignals>["emit"];
  declare _follow: Gtk.CheckButton;

  style_manager: Adw.StyleManager;
  private handler_ids: number[] = [];

  constructor(params = {}) {
    super(params);

    this.style_manager = Adw.StyleManager.get_default();

    const track = (id: number) => this.handler_ids.push(id);
    track(this.style_manager.connect(
      "notify::system-supports-color-schemes",
      () => this._follow.set_visible(
        this.style_manager.get_system_supports_color_schemes(),
      ),
    ));
    this._follow.set_visible(
      this.style_manager.get_system_supports_color_schemes(),
    );

    track(this.style_manager.connect("notify::dark", () => {
      if (this.style_manager.get_dark()) this.add_css_class("dark");
      else this.remove_css_class("dark");
    }));
    if (this.style_manager.get_dark()) this.add_css_class("dark");

    // The style manager is a process-wide singleton: disconnect on dispose
    // or every recreated popover would leak a handler (and this widget).
    this.connect("dispose", () => {
      for (const id of this.handler_ids) this.style_manager.disconnect(id);
      this.handler_ids.length = 0;
    });

    if (!provider) {
      provider = new Gtk.CssProvider();
      provider.load_from_resource(
        "/io/github/mauragas/sticky-notes/theme-selector.css",
      );
      Gtk.StyleContext.add_provider_for_display(
        Gdk.Display.get_default()!,
        provider,
        Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
      );
    }
  }
}

GObject.registerClass(
  {
    GTypeName: "ThemeSelector",
    Template: "resource:///io/github/mauragas/sticky-notes/ui/theme-selector.ui",
    CssName: "themeselector",
    InternalChildren: ["follow"],
  },
  ThemeSelector,
);

ThemeSelector.set_layout_manager_type(Gtk.BinLayout.$gtype);
