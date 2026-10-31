#!/usr/bin/python3
"""Workspace overview overlay for Hyprland.

Shows a numbered grid of thumbnails (taken by ws-snap.py) for every
workspace that has windows. Press the workspace's digit (0 = 10) or click a
tile to switch; Esc closes. Running the script while an overlay is already
open closes it, so a single keybind toggles.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from pathlib import Path

os.environ.setdefault("GDK_BACKEND", "wayland")

# gtk4-layer-shell must be loaded before GTK's Wayland client library or it
# silently does nothing and the overlay opens as an ordinary tiled window.
# Python can't control link order, so re-exec ourselves with it preloaded.
_LAYER_LIB = "/usr/lib/libgtk4-layer-shell.so"
if os.path.exists(_LAYER_LIB) and _LAYER_LIB not in os.environ.get("LD_PRELOAD", ""):
    os.environ["LD_PRELOAD"] = ":".join(filter(None, [_LAYER_LIB, os.environ.get("LD_PRELOAD")]))
    os.execv(sys.executable, [sys.executable, *sys.argv])

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gtk4LayerShell", "1.0")
from gi.repository import Gdk, GLib, Gtk, Gtk4LayerShell as LayerShell  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ws_common as wc  # noqa: E402

LOCK = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "hypr-overview.lock"
MARGIN, GAP = 48, 24

CSS = b"""
window { background-color: rgba(0, 0, 0, 0.55); }
.tile {
  background-color: rgba(0, 0, 0, 0.40);
  border: 2px solid rgba(255, 255, 255, 0.10);
  border-radius: 8px;
  padding: 6px;
}
.tile:hover { background-color: rgba(255, 255, 255, 0.10); border-color: rgba(255, 255, 255, 0.35); }
.tile.current { border-color: rgba(255, 255, 255, 0.85); }
.thumb { border-radius: 4px; }
.placeholder { background-color: rgba(255, 255, 255, 0.06); border-radius: 4px; color: rgba(200, 200, 200, 0.6); font-size: 14px; }
.badge {
  background-color: rgba(0, 0, 0, 0.75);
  color: #ffffff;
  font-size: 28px;
  font-weight: bold;
  min-width: 44px;
  min-height: 44px;
  border-radius: 22px;
  margin: 10px;
}
.caption { color: rgba(240, 240, 240, 0.9); font-size: 13px; margin-top: 4px; }
.hint { color: rgba(200, 200, 200, 0.7); font-size: 13px; }
.empty { color: rgba(240, 240, 240, 0.9); font-size: 20px; }
"""


def hyprctl(*args: str) -> dict | list:
    return json.loads(subprocess.run(["hyprctl", "-j", *args], capture_output=True, text=True, check=True).stdout)


def take_lock() -> bool:
    """Return True if we own the lock. If another overlay is alive, close it and return False."""
    if LOCK.exists():
        try:
            pid = int(LOCK.read_text().strip())
            os.kill(pid, signal.SIGTERM)
            return False  # toggled the existing one off
        except (ValueError, ProcessLookupError, PermissionError):
            pass  # stale lock; take over
    LOCK.write_text(str(os.getpid()))
    return True


def release_lock() -> None:
    try:
        if LOCK.exists() and LOCK.read_text().strip() == str(os.getpid()):
            LOCK.unlink()
    except OSError:
        pass


class Overview(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="dev.local.hypr-overview")
        self.win: Gtk.Window | None = None

    # -- data ---------------------------------------------------------------
    def load(self):
        self.workspaces = wc.filter_workspaces(hyprctl("workspaces"))
        self.current_id = int(hyprctl("activeworkspace")["id"])
        mon = next((m for m in hyprctl("monitors") if m.get("focused")), None) or hyprctl("monitors")[0]
        scale = mon.get("scale") or 1.0
        w, h = mon["width"] / scale, mon["height"] / scale
        if mon.get("transform", 0) % 2 == 1:
            w, h = h, w
        self.screen = (int(w), int(h))

    def tile_size(self) -> tuple[int, int]:
        n = len(self.workspaces)
        cols = wc.grid_columns(n)
        rows = max(1, -(-n // cols))
        sw, sh = self.screen
        aspect = sh / sw
        tw = (sw - 2 * MARGIN - (cols - 1) * GAP) / cols
        th_limit = (sh - 2 * MARGIN - 80 - (rows - 1) * GAP) / rows - 40  # caption + padding
        tw = min(tw, th_limit / aspect)
        return int(tw), int(tw * aspect)

    # -- actions ------------------------------------------------------------
    def switch(self, ws_id: int) -> None:
        subprocess.Popen(["hyprctl", "dispatch", f"hl.dsp.focus({{ workspace = {ws_id} }})"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.quit()

    def on_key(self, _ctrl, keyval, _keycode, _state) -> bool:
        name = Gdk.keyval_name(keyval) or ""
        if name == "Escape":
            self.quit()
            return True
        ws_id = wc.key_to_workspace(name)
        if ws_id is not None:
            self.switch(ws_id)
            return True
        return False

    # -- ui -----------------------------------------------------------------
    def build_tile(self, ws: dict, size: tuple[int, int]) -> Gtk.Widget:
        tw, th = size
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.add_css_class("tile")
        if ws["id"] == self.current_id:
            box.add_css_class("current")

        overlay = Gtk.Overlay()
        path = wc.thumb_path(ws["id"])
        if path.exists():
            pic = Gtk.Picture.new_for_filename(str(path))
            pic.set_content_fit(Gtk.ContentFit.COVER)
            pic.set_can_shrink(True)
            pic.add_css_class("thumb")
            child: Gtk.Widget = pic
        else:
            child = Gtk.Label(label="no preview yet")
            child.add_css_class("placeholder")
        child.set_size_request(tw, th)
        overlay.set_child(child)

        badge = Gtk.Label(label=str(ws["id"]))
        badge.add_css_class("badge")
        badge.set_halign(Gtk.Align.START)
        badge.set_valign(Gtk.Align.START)
        overlay.add_overlay(badge)
        box.append(overlay)

        n = ws.get("windows", 0)
        caption = Gtk.Label(label=f"{ws.get('name', ws['id'])}  ·  {n} window{'s' if n != 1 else ''}")
        caption.add_css_class("caption")
        box.append(caption)

        click = Gtk.GestureClick()
        click.connect("released", lambda *_: self.switch(ws["id"]))
        box.add_controller(click)
        return box

    def do_activate(self):
        css = Gtk.CssProvider()
        css.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        self.load()
        win = Gtk.ApplicationWindow(application=self, title="hypr-overview")
        self.win = win
        if LayerShell.is_supported():
            LayerShell.init_for_window(win)
            LayerShell.set_namespace(win, "hypr-overview")
            LayerShell.set_layer(win, LayerShell.Layer.OVERLAY)
            LayerShell.set_keyboard_mode(win, LayerShell.KeyboardMode.EXCLUSIVE)
            for edge in (LayerShell.Edge.TOP, LayerShell.Edge.BOTTOM, LayerShell.Edge.LEFT, LayerShell.Edge.RIGHT):
                LayerShell.set_anchor(win, edge, True)
        else:
            # Fallback: ordinary toplevel; hyprland.conf windowrules float/pin/center it.
            print("[ws-overview] layer-shell unavailable, using floating window fallback", file=sys.stderr)
            win.set_decorated(False)
            win.set_default_size(*self.screen)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        root.set_halign(Gtk.Align.CENTER)
        root.set_valign(Gtk.Align.CENTER)

        if not self.workspaces:
            msg = Gtk.Label(label="No workspaces with windows")
            msg.add_css_class("empty")
            root.append(msg)
        else:
            grid = Gtk.Grid(row_spacing=GAP, column_spacing=GAP)
            cols = wc.grid_columns(len(self.workspaces))
            size = self.tile_size()
            for i, ws in enumerate(self.workspaces):
                grid.attach(self.build_tile(ws, size), i % cols, i // cols, 1, 1)
            root.append(grid)

        hint = Gtk.Label(label="1–9 / 0 → workspace   ·   click a tile   ·   Esc to close")
        hint.add_css_class("hint")
        root.append(hint)
        win.set_child(root)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self.on_key)
        win.add_controller(keys)

        # Clicking the dark backdrop (outside any tile) closes the overlay.
        backdrop = Gtk.GestureClick()
        backdrop.connect("released", lambda g, *_: self.quit() if g.get_widget() is win else None)
        win.add_controller(backdrop)

        GLib.unix_signal_add(GLib.PRIORITY_HIGH, signal.SIGTERM, self.quit)
        win.present()


def main() -> int:
    if not take_lock():
        return 0
    try:
        app = Overview()
        return app.run([])
    finally:
        release_lock()


if __name__ == "__main__":
    sys.exit(main())
