import GObject from "gi://GObject";
import Gtk from "gi://Gtk?version=4.0";
import Adw from "gi://Adw";
import Gdk from "gi://Gdk?version=4.0";

let provider: Gtk.CssProvider | null = null;

// Live instances, held weakly so the process-wide style-manager handlers
// never keep a selector (or its popover) alive after it is gone.
const selectors = new Set<WeakRef<ThemeSelector>>();
let handlers_registered = false;

export class ThemeSelector extends Gtk.Widget {
  declare _follow: Gtk.CheckButton;

  style_manager: Adw.StyleManager;

  constructor(params = {}) {
    super(params);

    this.style_manager = Adw.StyleManager.get_default();
    this._sync_from_style_manager();

    selectors.add(new WeakRef<ThemeSelector>(this));
    if (!handlers_registered) {
      handlers_registered = true;
      const sync_all = () => {
        for (const ref of selectors) {
          const selector = ref.deref();
          if (!selector) {
            selectors.delete(ref);
            continue;
          }
          selector._sync_from_style_manager();
        }
      };
      this.style_manager.connect(
        "notify::system-supports-color-schemes",
        sync_all,
      );
      this.style_manager.connect("notify::dark", sync_all);
    }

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

  private _sync_from_style_manager() {
    this._follow.set_visible(
      this.style_manager.get_system_supports_color_schemes(),
    );
    if (this.style_manager.get_dark()) this.add_css_class("dark");
    else this.remove_css_class("dark");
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
