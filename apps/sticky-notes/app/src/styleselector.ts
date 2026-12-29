import GObject from "gi://GObject";
import Gtk from "gi://Gtk?version=4.0";
import Gdk from "gi://Gdk?version=4.0";

import { Style, styles } from "./util.js";

let provider: Gtk.CssProvider | null = null;

class StyleButton extends Gtk.CheckButton {
  style: Style;

  constructor(style: Style, group?: Gtk.CheckButton) {
    const style_name = Style[style];

    // No tooltip naming the style (e.g. "Switch to Yellow style"):
    // styles are customizable in Preferences > Colors, so a color
    // name would stop matching what the button actually looks like.
    super({
      width_request: 44,
      height_request: 44,
      hexpand: true,
      halign: Gtk.Align.CENTER,
    });

    if (group) {
      this.set_group(group);
    }

    this.style = style;

    this.set_css_classes([
      ...this.css_classes,
      `style-selector`,
      `style-${style_name}`,
    ]);
  }
}

GObject.registerClass({}, StyleButton);

const props = {
  orientation: Gtk.Orientation.HORIZONTAL,
  spacing: 12,
  hexpand: true,
};

interface StyleSelectorSignals extends Gtk.Box.SignalSignatures {
  "style-changed": (style: Style) => void;
}

export class StyleSelector extends Gtk.Box {
  declare connect: GObject.SignalMethods<this, StyleSelectorSignals>["connect"];
  declare emit: GObject.SignalMethods<this, StyleSelectorSignals>["emit"];
  box1 = new Gtk.Box(props);
  box2 = new Gtk.Box(props);
  box = new Gtk.Box({
    orientation: Gtk.Orientation.VERTICAL,
    spacing: 12,
  });

  private _style: Style;

  get style() {
    return this._style;
  }

  set style(style: Style) {
    if (this._style === style) {
      return;
    }

    this._style = style;
    this.notify("style");
    this.emit("style-changed", style);
  }

  constructor(params: { style?: Style } = {}) {
    super();

    this.box.append(this.box1);
    this.box.append(this.box2);

    this.append(this.box);

    this._style = params.style ?? Style.yellow;
    this.build_styles();
    this.hexpand = true;

    if (!provider) {
      provider = new Gtk.CssProvider();
      provider.load_from_resource(
        "/io/github/mauragas/sticky-notes/style-selector.css",
      );
      Gtk.StyleContext.add_provider_for_display(
        Gdk.Display.get_default()!,
        provider,
        Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
      );
    }
  }

  build_styles() {
    let group: Gtk.CheckButton | undefined;

    styles.forEach((style, i) => {
      const button = new StyleButton(style, group);
      button.active = style === this.style;
      button.connect("toggled", () => {
        if (button.active) {
          this.style = style;
        }
      });
      if (!group) {
        group = button;
      }

      (i < 4 ? this.box1 : this.box2).append(button);
    });
  }
}

GObject.registerClass({
  CssName: "styleselector",
  Properties: {
    // The property holds a Style enum value (1-8), not a string.
    style: GObject.ParamSpec.uint(
      "style",
      "Style",
      "The current style",
      GObject.ParamFlags.READWRITE,
      0,
      8,
      Style.window,
    ),
  },
  Signals: {
    "style-changed": {
      param_types: [GObject.TYPE_UINT],
    },
  },
}, StyleSelector);
