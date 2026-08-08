#!/usr/bin/env python3
"""
Vector Actions — floating desktop widget (desktop only).

Gradient pill. Visible only while Vector is online (engine stats on :8888),
same idea as Vector Status. Click opens a gradient dropdown with:
  Explore Start, Listen for Beat, Go to Sleep, Fetch Cube, Go Home,
  Trigger "Hey Vector"

True rounded corners (transparent outside the curve) via Cairo.
Uses wire-pod HTTP API only (does not hold Vector SDK control).
"""
from __future__ import annotations

import configparser
import fcntl
import json
import math
import os
import socket
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")

from gi.repository import Gtk, GLib, Gdk  # noqa: E402

try:
    gi.require_version("GtkLayerShell", "0.1")
    from gi.repository import GtkLayerShell  # noqa: E402

    HAS_LAYER = True
except (ValueError, ImportError):
    HAS_LAYER = False

CONFIG_DIR = Path.home() / ".config" / "vector-quick-actions"
CONFIG_FILE = CONFIG_DIR / "config.json"
POSITION_FILE = CONFIG_DIR / "position.txt"
LOCK_PATH = CONFIG_DIR / "widget.lock"
APP_ID = "vector-actions"
TITLE = "Vector Actions"
DEFAULT_HOST = "http://127.0.0.1:8080"
SDK_CONFIG = Path.home() / ".anki_vector" / "sdk_config.ini"
BOT_SDK_INFO = Path("/etc/wire-pod/wire-pod/jdocs/botSdkInfo.json")
IP_OVERRIDE_FILE = CONFIG_DIR / "ip.txt"  # optional override
DRAG_THRESHOLD = 5
DROPDOWN_GAP = 8  # space between pill and dropdown
POLL_ONLINE_MS = 4000
POLL_OFFLINE_MS = 5000
CONNECT_TIMEOUT = 1.2

ACTIONS = [
    ("Explore Start", "/api-sdk/cloud_intent?intent=explore_start"),
    ("Listen for Beat", "/api-sdk/cloud_intent?intent=intent_imperative_dance"),
    ("Go to Sleep", "/api-sdk/cloud_intent?intent=intent_system_sleep"),
    ("Fetch Cube", "/api-sdk/cloud_intent?intent=intent_imperative_fetchcube"),
    ("Go Home", "/api-sdk/cloud_intent?intent=intent_system_charger"),
    None,  # separator + note
    ('Trigger "Hey Vector"', "/api-sdk/trigger_wake_word"),
]

# Gradient palette (dark slate -> deep teal/green Vector vibe)
GRAD_TOP = (0.10, 0.12, 0.16, 0.96)       # #1a1f29
GRAD_MID = (0.12, 0.18, 0.22, 0.97)       # #1f2e38
GRAD_BOT = (0.08, 0.22, 0.18, 0.97)       # #14382e
ACCENT = (0.20, 0.93, 0.43, 1.0)          # #33ed6d
TEXT = (0.95, 0.96, 0.97, 1.0)
TEXT_DIM = (0.65, 0.70, 0.74, 1.0)
HOVER_OVERLAY = (1.0, 1.0, 1.0, 0.08)


def load_config() -> dict:
    try:
        if CONFIG_FILE.is_file():
            return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def save_config(data: dict) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def load_serial() -> str:
    """Resolve Vector robot serial number (never hardcode a real serial).

    Order: config.json ``serial`` → section name in ``~/.anki_vector/sdk_config.ini``.
    Returns empty string if unknown; set ``serial`` in config.json to override.
    """
    cfg = load_config()
    serial = str(cfg.get("serial") or "").strip()
    if serial:
        return serial
    try:
        p = configparser.ConfigParser()
        p.read(SDK_CONFIG)
        sections = [s for s in p.sections() if s and s[0].isdigit()]
        if sections:
            return sections[0]
    except Exception:
        pass
    return ""


def load_host() -> str:
    return str(load_config().get("host") or DEFAULT_HOST).rstrip("/")


def load_position() -> tuple[int, int] | None:
    try:
        parts = POSITION_FILE.read_text(encoding="utf-8").strip().split(",")
        if len(parts) == 2:
            x, y = int(parts[0]), int(parts[1])
            # 0,0 is almost always accidental / under the panel — ignore
            if x <= 4 and y <= 4:
                return None
            return x, y
    except (OSError, ValueError):
        pass
    return None


def save_position(x: int, y: int) -> None:
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        POSITION_FILE.write_text(f"{int(x)},{int(y)}\n", encoding="utf-8")
    except OSError:
        pass


def screen_size() -> tuple[int, int]:
    try:
        display = Gdk.Display.get_default()
        mon = display.get_primary_monitor() if display else None
        if mon is None and display is not None:
            mon = display.get_monitor(0)
        if mon is not None:
            geo = mon.get_geometry()
            return int(geo.width), int(geo.height)
    except Exception:
        pass
    return 1920, 1080


def default_position() -> tuple[int, int]:
    """Lower-right, clear of typical panels (not flush to edge)."""
    sw, sh = screen_size()
    return max(40, sw - 280), max(80, sh - 200)


def clamp_position(x: int, y: int, win_w: int = 140, win_h: int = 44) -> tuple[int, int]:
    """Keep widget on-screen. Defaults match the pill size (~135×39)."""
    sw, sh = screen_size()
    # Early autostart can report a tiny geometry — keep saved coords
    if sw < 640 or sh < 480:
        return int(x), int(y)
    win_w = max(40, int(win_w))
    win_h = max(40, int(win_h))
    x = max(8, min(int(x), max(8, sw - win_w - 8)))
    y = max(8, min(int(y), max(8, sh - win_h - 8)))
    return x, y


def acquire_lock():
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    fh = open(LOCK_PATH, "w", encoding="utf-8")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return None
    fh.write(str(os.getpid()))
    fh.flush()
    return fh


def discover_ip() -> str | None:
    """Same sources as Vector Status: override → wire-pod → SDK config."""
    try:
        if IP_OVERRIDE_FILE.is_file():
            ip = IP_OVERRIDE_FILE.read_text(encoding="utf-8").strip()
            if ip:
                return ip
    except OSError:
        pass
    try:
        if BOT_SDK_INFO.is_file():
            data = json.loads(BOT_SDK_INFO.read_text(encoding="utf-8"))
            robots = data.get("robots") or []
            if robots:
                ip = (robots[0].get("ip_address") or "").strip()
                if ip:
                    return ip
    except (OSError, json.JSONDecodeError, IndexError, TypeError, KeyError):
        pass
    try:
        p = configparser.ConfigParser()
        p.read(SDK_CONFIG)
        for section in p.sections():
            ip = p.get(section, "ip", fallback="").strip()
            if ip:
                return ip
    except Exception:
        pass
    return None


def tcp_open(ip: str, port: int, timeout: float = CONNECT_TIMEOUT) -> bool:
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


def probe_vector_online() -> tuple[bool, str]:
    """
    Online = engine stats port :8888 reachable (same gate as Vector Status).
    Returns (online, status_text).
    """
    ip = discover_ip()
    if not ip:
        return False, "No Vector IP (wire-pod / SDK config)"
    if tcp_open(ip, 8888):
        return True, f"{ip}: online"
    if tcp_open(ip, 443, timeout=0.5):
        return False, f"{ip}: SDK up, engine offline"
    return False, f"{ip}: offline"


def api_post(path: str, serial: str, host: str, timeout: float = 15.0) -> tuple[bool, str]:
    if "?" in path:
        url = f"{host}{path}&serial={serial}"
    else:
        url = f"{host}{path}?serial={serial}"
    req = urllib.request.Request(
        url,
        data=b"",
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", "replace")
            return True, body or "ok"
    except urllib.error.HTTPError as e:
        try:
            body = e.read().decode("utf-8", "replace")
        except Exception:
            body = str(e)
        return False, body or str(e)
    except Exception as e:  # noqa: BLE001
        return False, str(e)


def enable_rgba(window: Gtk.Window) -> None:
    """Make window surface transparent so rounded corners don't show a square."""
    window.set_app_paintable(True)
    screen = window.get_screen()
    visual = screen.get_rgba_visual()
    if visual is not None:
        window.set_visual(visual)


def rounded_rect(cr: cairo.Context, x: float, y: float, w: float, h: float, r: float) -> None:
    r = min(r, w / 2.0, h / 2.0)
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def paint_gradient_panel(
    cr: cairo.Context,
    w: float,
    h: float,
    radius: float,
    *,
    hover: bool = False,
) -> None:
    """Clear to fully transparent, then draw rounded gradient fill + soft border."""
    cr.set_operator(cairo.OPERATOR_SOURCE)
    cr.set_source_rgba(0, 0, 0, 0)
    cr.paint()
    cr.set_operator(cairo.OPERATOR_OVER)

    if w < 2 or h < 2:
        return

    # Soft outer shadow (inside padding)
    pad = 3.0
    x, y = pad, pad
    ww, hh = w - pad * 2, h - pad * 2
    if ww < 4 or hh < 4:
        return

    # Shadow
    rounded_rect(cr, x + 1, y + 2, ww, hh, radius)
    cr.set_source_rgba(0, 0, 0, 0.42)
    cr.fill()

    # Gradient body — fully opaque so it never disappears on Wayland
    rounded_rect(cr, x, y, ww, hh, radius)
    grad = cairo.LinearGradient(x, y, x + ww * 0.15, y + hh)
    grad.add_color_stop_rgba(0.0, 0.12, 0.14, 0.20, 1.0)
    grad.add_color_stop_rgba(0.5, 0.10, 0.22, 0.24, 1.0)
    grad.add_color_stop_rgba(1.0, 0.08, 0.28, 0.20, 1.0)
    cr.set_source(grad)
    cr.fill_preserve()

    if hover:
        cr.set_source_rgba(*HOVER_OVERLAY)
        cr.fill_preserve()

    # Bright accent edge so it's easy to spot on any wallpaper
    cr.set_source_rgba(0.20, 0.93, 0.43, 0.75)
    cr.set_line_width(1.6)
    cr.stroke_preserve()

    # Inner highlight
    cr.set_source_rgba(1, 1, 1, 0.12)
    cr.set_line_width(1.0)
    cr.stroke()


def install_css() -> None:
    # Text/button chrome only — backgrounds drawn by Cairo (transparent corners)
    css = b"""
    window, window.background {
        background-color: transparent;
    }
    .va-pill {
        background-color: transparent;
        color: #f2f5f7;
        border: none;
        border-radius: 15px;
        padding: 9px 14px;
        font-weight: bold;
        font-size: 11px;
        box-shadow: none;
        text-shadow: 0 1px 2px rgba(0,0,0,0.45);
    }
    .va-pill:hover { background-color: transparent; }
    .va-pill:disabled { opacity: 0.65; }
    .va-pill:active { background-color: transparent; }

    .va-item {
        background-color: transparent;
        color: #f0f3f5;
        border: none;
        border-radius: 6px;
        padding: 8px 11px;
        font-size: 11px;
        box-shadow: none;
        margin: 1px 5px;
    }
    .va-item:hover {
        background-color: rgba(255,255,255,0.10);
        color: #ffffff;
    }
    .va-item:disabled { opacity: 0.55; }

    .va-title {
        color: #9aa6b2;
        font-size: 9px;
        font-weight: bold;
        padding: 8px 11px 3px 11px;
        letter-spacing: 0.05em;
    }
    .va-note {
        color: #8a959e;
        font-size: 8px;
        padding: 2px 11px 6px 11px;
    }
    .va-status { color: #c8d0d6; font-size: 9px; padding: 3px 11px; }
    .va-status-ok { color: #33ed6d; }
    .va-status-err { color: #ff7b7b; }
    .va-status-info { color: #8ecbff; }
    .va-sep {
        background-color: rgba(255,255,255,0.12);
        min-height: 1px;
        margin: 5px 11px;
    }
    """
    provider = Gtk.CssProvider()
    provider.load_from_data(css)
    Gtk.StyleContext.add_provider_for_screen(
        Gdk.Screen.get_default(),
        provider,
        Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
    )


class GradientWindow(Gtk.Window):
    """Base: transparent surface + Cairo rounded gradient background."""

    RADIUS = 12.0

    def __init__(self, title: str) -> None:
        super().__init__(type=Gtk.WindowType.TOPLEVEL, title=title)
        enable_rgba(self)
        self.set_decorated(False)
        self.set_app_paintable(True)
        # labwc: normal XDG windows drop under desktop on focus loss;
        # keep_above + skip taskbar help the non-layer fallback path.
        self.set_keep_above(True)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        try:
            self.set_focus_on_map(False)
        except Exception:
            pass
        self.set_resizable(False)
        self.set_border_width(0)
        self._hover = False
        self.connect("draw", self._on_draw)
        self.connect("enter-notify-event", self._on_enter)
        self.connect("leave-notify-event", self._on_leave)
        self.add_events(
            Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK
        )

    def _on_enter(self, *_a):
        self._hover = True
        self.queue_draw()
        return False

    def _on_leave(self, *_a):
        self._hover = False
        self.queue_draw()
        return False

    def _on_draw(self, _widget, cr: cairo.Context) -> bool:
        alloc = self.get_allocation()
        paint_gradient_panel(
            cr, alloc.width, alloc.height, self.RADIUS, hover=self._hover
        )
        return False  # continue to children


class DropdownWindow(GradientWindow):
    RADIUS = 11.0

    def __init__(self, parent: "PillWindow") -> None:
        super().__init__("Vector Actions")
        self.parent_pill = parent
        self.set_accept_focus(True)
        self.set_type_hint(Gdk.WindowTypeHint.POPUP_MENU)
        self.set_transient_for(parent)
        self._use_layer = False

        if HAS_LAYER:
            try:
                GtkLayerShell.init_for_window(self)
                GtkLayerShell.set_layer(self, GtkLayerShell.Layer.OVERLAY)
                # Same anchor scheme as pill so we can follow its position
                GtkLayerShell.set_anchor(self, GtkLayerShell.Edge.TOP, True)
                GtkLayerShell.set_anchor(self, GtkLayerShell.Edge.LEFT, True)
                GtkLayerShell.set_anchor(self, GtkLayerShell.Edge.RIGHT, False)
                GtkLayerShell.set_anchor(self, GtkLayerShell.Edge.BOTTOM, False)
                GtkLayerShell.set_exclusive_zone(self, 0)
                GtkLayerShell.set_keyboard_mode(
                    self, GtkLayerShell.KeyboardMode.ON_DEMAND
                )
                GtkLayerShell.set_namespace(self, APP_ID + "-menu")
                self._use_layer = True
            except Exception as exc:
                print(f"dropdown layer fallback: {exc}", flush=True)

        # Padding so shadow/radius isn't clipped
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        outer.set_margin_top(5)
        outer.set_margin_bottom(6)
        outer.set_margin_start(5)
        outer.set_margin_end(5)
        self.add(outer)

        title = Gtk.Label(label="VECTOR ACTIONS", xalign=0)
        title.get_style_context().add_class("va-title")
        outer.pack_start(title, False, False, 0)

        self.status = Gtk.Label(label="", xalign=0)
        self.status.get_style_context().add_class("va-status")
        self.status.set_line_wrap(True)
        self.status.set_max_width_chars(24)
        self.status.set_no_show_all(True)
        self.status.hide()
        outer.pack_start(self.status, False, False, 0)

        self.buttons: list[Gtk.Button] = []
        for entry in ACTIONS:
            if entry is None:
                sep = Gtk.Box()
                sep.get_style_context().add_class("va-sep")
                sep.set_size_request(180, 1)
                outer.pack_start(sep, False, False, 0)
                note = Gtk.Label(
                    label="Hey Vector: Dev firmware / 2.0.1.6085ep+",
                    xalign=0,
                )
                note.get_style_context().add_class("va-note")
                note.set_line_wrap(True)
                note.set_max_width_chars(24)
                outer.pack_start(note, False, False, 0)
                continue
            label, path = entry
            btn = Gtk.Button(label=label)
            btn.set_halign(Gtk.Align.FILL)
            btn.set_size_request(180, -1)
            btn.get_style_context().add_class("va-item")
            btn.connect("clicked", self._on_click, label, path)
            outer.pack_start(btn, False, False, 0)
            self.buttons.append(btn)

        sep2 = Gtk.Box()
        sep2.get_style_context().add_class("va-sep")
        sep2.set_size_request(180, 1)
        outer.pack_start(sep2, False, False, 0)

        close_btn = Gtk.Button(label="Close")
        close_btn.get_style_context().add_class("va-item")
        close_btn.connect("clicked", lambda *_: self.hide())
        outer.pack_start(close_btn, False, False, 0)

        self.connect("focus-out-event", self._on_focus_out)
        self.connect("key-press-event", self._on_key)

    def _on_key(self, _w, event):
        if event.keyval == Gdk.KEY_Escape:
            self.hide()
            self.parent_pill._sync_label()
            return True
        return False

    def _on_focus_out(self, _w, _event):
        GLib.timeout_add(180, self._maybe_hide)
        return False

    def _maybe_hide(self) -> bool:
        if self.get_visible() and not self.is_active() and not self.parent_pill._busy:
            self.hide()
            self.parent_pill._sync_label()
        return False

    def _on_click(self, _btn, label: str, path: str) -> None:
        self.parent_pill.run_action(label, path, status_widget=self)

    def set_status(self, text: str, kind: str = "info") -> None:
        self.status.set_text(text)
        self.status.show()
        ctx = self.status.get_style_context()
        for c in ("va-status-ok", "va-status-err", "va-status-info"):
            ctx.remove_class(c)
        ctx.add_class(f"va-status-{kind}")
        self.queue_draw()

    def set_busy(self, busy: bool) -> None:
        for b in self.buttons:
            b.set_sensitive(not busy)

    def reposition(self, pill_x: int, pill_y: int, pill_w: int, pill_h: int) -> None:
        """Place dropdown above the pill when possible, else below."""
        self.show_all()
        if not self.status.get_text():
            self.status.hide()
        # Need size for placement
        self.resize(1, 1)
        dw, dh = self.get_size()
        if dw < 50:
            dw = 190
        if dh < 50:
            dh = 240

        x = pill_x
        # Prefer above
        y_above = pill_y - dh - DROPDOWN_GAP
        y_below = pill_y + pill_h + DROPDOWN_GAP
        y = y_above if y_above >= 8 else y_below
        x, y = clamp_position(x, y, dw, dh)

        if self._use_layer:
            GtkLayerShell.set_margin(self, GtkLayerShell.Edge.LEFT, x)
            GtkLayerShell.set_margin(self, GtkLayerShell.Edge.TOP, y)
        else:
            self.move(x, y)

    def popup(self) -> None:
        parent = self.parent_pill
        pw = max(parent.get_allocated_width(), 160)
        ph = max(parent.get_allocated_height(), 40)
        self.reposition(parent._pos_x, parent._pos_y, pw, ph)
        self.present()
        try:
            self.grab_focus()
        except Exception:
            pass
        self.queue_draw()


class PillWindow(GradientWindow):
    RADIUS = 16.0

    def __init__(self) -> None:
        super().__init__(TITLE)
        # Pill needs pointer events only; no keyboard focus (dropdown has that).
        # accept_focus=False helps labwc keep us out of the normal focus stack.
        self.set_accept_focus(False)
        self.serial = load_serial()
        self.host = load_host()
        self._busy = False
        self._open = False
        self._use_layer = False
        self._online = False
        self._status_text = "checking…"
        self._timer_id = 0

        # Drag state
        self._dragging = False
        self._drag_moved = False
        self._drag_origin_x = 0
        self._drag_origin_y = 0
        self._press_root_x = 0.0
        self._press_root_y = 0.0
        self._poll_id = 0
        self._grab_seat = None

        saved = load_position()
        if saved is None:
            self._pos_x, self._pos_y = default_position()
        else:
            self._pos_x, self._pos_y = clamp_position(*saved)

        self.dropdown = DropdownWindow(self)

        self.pill = Gtk.Button(label="Vector Actions  ▾")
        self.pill.get_style_context().add_class("va-pill")
        self.pill.set_size_request(126, 30)
        self._update_tooltip()
        # Handle press/release/motion ourselves so drag works (no Button "clicked")
        self.pill.connect("button-press-event", self._on_press)
        self.pill.connect("button-release-event", self._on_release)
        self.pill.connect("motion-notify-event", self._on_motion)
        self.pill.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.BUTTON1_MOTION_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
        )

        wrap = Gtk.Box()
        wrap.set_margin_top(3)
        wrap.set_margin_bottom(3)
        wrap.set_margin_start(3)
        wrap.set_margin_end(3)
        wrap.add(self.pill)
        self.add(wrap)
        self.set_size_request(135, 39)

        if HAS_LAYER:
            try:
                GtkLayerShell.init_for_window(self)
                GtkLayerShell.set_namespace(self, APP_ID)
                # OVERLAY pins above apps/desktop — not subject to focus stack
                GtkLayerShell.set_layer(self, GtkLayerShell.Layer.OVERLAY)
                # TOP+LEFT anchors so margins = absolute position (draggable)
                GtkLayerShell.set_anchor(self, GtkLayerShell.Edge.TOP, True)
                GtkLayerShell.set_anchor(self, GtkLayerShell.Edge.LEFT, True)
                GtkLayerShell.set_anchor(self, GtkLayerShell.Edge.RIGHT, False)
                GtkLayerShell.set_anchor(self, GtkLayerShell.Edge.BOTTOM, False)
                GtkLayerShell.set_exclusive_zone(self, 0)
                GtkLayerShell.set_keyboard_mode(
                    self, GtkLayerShell.KeyboardMode.NONE
                )
                GtkLayerShell.set_margin(self, GtkLayerShell.Edge.LEFT, self._pos_x)
                GtkLayerShell.set_margin(self, GtkLayerShell.Edge.TOP, self._pos_y)
                self._use_layer = True
            except Exception as exc:
                print(f"pill layer fallback: {exc}", flush=True)
                self._place_normal()
        else:
            self._place_normal()

        self.connect("button-press-event", self._on_press)
        self.connect("button-release-event", self._on_release)
        self.connect("motion-notify-event", self._on_motion)
        self.connect(
            "realize",
            lambda w: w.get_window()
            and w.get_window().set_cursor(
                Gdk.Cursor.new_from_name(w.get_display(), "grab")
            ),
        )
        self.connect("destroy", self._on_destroy)
        self.connect("map", self._on_map)

        # Build UI but stay hidden until Vector is online (like Vector Status)
        self.show_all()
        self.hide()
        self._tick()
        print(
            f"pill ready (hidden until online) x={self._pos_x} y={self._pos_y} "
            f"layer={self._use_layer} screen={screen_size()}",
            flush=True,
        )

    def _update_tooltip(self) -> None:
        state = "online" if self._online else "offline"
        self.pill.set_tooltip_text(
            f"Vector {state}: {self._status_text}\n"
            f"Serial {self.serial}\nHost {self.host}\n"
            f"Drag to move · click to open · right-click opens too"
        )

    def _on_map(self, *_args) -> None:
        # Re-apply position after map (some compositors ignore margins until mapped)
        self._set_position(self._pos_x, self._pos_y, persist=False)

    def _place_normal(self) -> None:
        self._use_layer = False
        self.set_type_hint(Gdk.WindowTypeHint.DOCK)
        self.set_keep_above(True)
        self.move(self._pos_x, self._pos_y)

    def _ensure_visible(self, *_args) -> bool:
        """Re-map + re-clamp saved coords (labwc early-map / login race)."""
        if not self._online:
            return False
        saved = load_position()
        if saved is not None:
            self._pos_x, self._pos_y = clamp_position(*saved)
        else:
            self._pos_x, self._pos_y = clamp_position(self._pos_x, self._pos_y)
        self._set_position(self._pos_x, self._pos_y, persist=False)
        try:
            self.show_all()
            if not self._use_layer:
                self.set_keep_above(True)
        except Exception as exc:
            print(f"ensure_visible: {exc}", flush=True)
        print(
            f"Vector Actions pill at x={self._pos_x} y={self._pos_y} "
            f"layer={self._use_layer} online={self._online}",
            flush=True,
        )
        return False

    def _set_visible(self, visible: bool) -> None:
        if visible:
            if not self.get_visible():
                self.show_all()
                if not self._use_layer:
                    self.set_keep_above(True)
                self._set_position(self._pos_x, self._pos_y, persist=False)
                for delay_ms in (200, 1000, 3000):
                    GLib.timeout_add(delay_ms, self._ensure_visible)
        else:
            if self.dropdown.get_visible():
                self.dropdown.hide()
                self._sync_label()
            if self.get_visible():
                self.hide()

    def _schedule_next(self) -> None:
        if self._timer_id:
            GLib.source_remove(self._timer_id)
            self._timer_id = 0
        ms = POLL_ONLINE_MS if self._online else POLL_OFFLINE_MS
        self._timer_id = GLib.timeout_add(ms, self._tick)

    def _tick(self, *_args) -> bool:
        online, status = probe_vector_online()
        was = self._online
        self._online = online
        self._status_text = status
        self._update_tooltip()
        self._set_visible(online)
        if online and not was:
            print(f"Vector online: {status}", flush=True)
        elif was and not online:
            print(f"Vector offline: {status}", flush=True)
        self._schedule_next()
        return False

    def _set_position(self, x: int, y: int, *, persist: bool = False) -> None:
        alloc = self.get_allocation()
        w = max(alloc.width, 160)
        h = max(alloc.height, 48)
        x, y = clamp_position(x, y, w, h)
        self._pos_x, self._pos_y = x, y
        if self._use_layer:
            GtkLayerShell.set_margin(self, GtkLayerShell.Edge.LEFT, x)
            GtkLayerShell.set_margin(self, GtkLayerShell.Edge.TOP, y)
        else:
            self.move(x, y)
        if persist:
            save_position(x, y)
        # Keep open dropdown attached
        if self.dropdown.get_visible():
            self.dropdown.reposition(x, y, w, h)

    def _master_pointer_pos(self):
        seat = self.get_display().get_default_seat()
        if seat is None:
            return None
        device = seat.get_pointer()
        if device is None:
            return None
        try:
            _screen, px, py = device.get_position()
            return int(px), int(py)
        except Exception:
            return None

    def _stop_poll(self) -> None:
        if self._poll_id:
            GLib.source_remove(self._poll_id)
            self._poll_id = 0

    def _ungrab_pointer(self) -> None:
        self._stop_poll()
        if self._grab_seat is not None:
            try:
                self._grab_seat.ungrab()
            except Exception:
                pass
            self._grab_seat = None

    def _apply_drag_from_root(self, root_x: float, root_y: float) -> None:
        dx = root_x - self._press_root_x
        dy = root_y - self._press_root_y
        if not self._drag_moved:
            if abs(dx) < DRAG_THRESHOLD and abs(dy) < DRAG_THRESHOLD:
                return
            self._drag_moved = True
        self._set_position(
            int(self._drag_origin_x + dx),
            int(self._drag_origin_y + dy),
            persist=False,
        )

    def _poll_drag(self):
        if not self._dragging:
            self._poll_id = 0
            return False
        pos = self._master_pointer_pos()
        if pos is not None:
            self._apply_drag_from_root(float(pos[0]), float(pos[1]))
        return True

    def _on_press(self, widget, event):
        if event.type != Gdk.EventType.BUTTON_PRESS:
            return False
        if event.button == 3:
            self._toggle()
            return True
        if event.button == 1:
            self._dragging = True
            self._drag_moved = False
            self._drag_origin_x = self._pos_x
            self._drag_origin_y = self._pos_y
            self._press_root_x = float(event.x_root)
            self._press_root_y = float(event.y_root)
            if self._press_root_x == 0 and self._press_root_y == 0:
                pos = self._master_pointer_pos()
                if pos is not None:
                    self._press_root_x = float(pos[0])
                    self._press_root_y = float(pos[1])

            gdk_win = widget.get_window() or self.get_window()
            display = widget.get_display()
            cursor = Gdk.Cursor.new_from_name(display, "grabbing")
            if gdk_win is not None:
                gdk_win.set_cursor(cursor)
            seat = display.get_default_seat()
            if seat is not None and gdk_win is not None:
                status = seat.grab(
                    gdk_win,
                    Gdk.SeatCapabilities.POINTER,
                    True,
                    cursor,
                    event,
                    None,
                    None,
                )
                if status == Gdk.GrabStatus.SUCCESS:
                    self._grab_seat = seat
            self._stop_poll()
            self._poll_id = GLib.timeout_add(16, self._poll_drag)
            return True
        return False

    def _on_motion(self, _widget, event):
        if not self._dragging:
            return False
        if not (event.state & Gdk.ModifierType.BUTTON1_MASK):
            return False
        rx, ry = float(event.x_root), float(event.y_root)
        if rx == 0 and ry == 0:
            pos = self._master_pointer_pos()
            if pos is None:
                return True
            rx, ry = float(pos[0]), float(pos[1])
        self._apply_drag_from_root(rx, ry)
        return True

    def _on_release(self, widget, event):
        if event.button != 1:
            return False
        self._ungrab_pointer()
        gdk_win = widget.get_window() or self.get_window()
        if gdk_win is not None:
            gdk_win.set_cursor(
                Gdk.Cursor.new_from_name(widget.get_display(), "grab")
            )
        was_dragging = self._dragging
        moved = self._drag_moved
        self._dragging = False
        self._drag_moved = False
        if was_dragging and moved:
            self._set_position(self._pos_x, self._pos_y, persist=True)
        elif was_dragging and not moved:
            # Pure click -> toggle menu
            self._toggle()
        return True

    def _sync_label(self) -> None:
        self._open = self.dropdown.get_visible()
        self.pill.set_label(
            "Vector Actions  ▴" if self._open else "Vector Actions  ▾"
        )

    def _toggle(self, *_args) -> None:
        if not self._online:
            return
        if self.dropdown.get_visible():
            self.dropdown.hide()
        else:
            self.dropdown.popup()
        self._sync_label()

    def run_action(self, label: str, path: str, status_widget: DropdownWindow) -> None:
        if self._busy or not self._online:
            return
        if not self.serial:
            status_widget.set_status(
                "No Vector robot serial number — set serial in "
                "~/.config/vector-quick-actions/config.json",
                "error",
            )
            return
        status_widget.set_status(f"Sending: {label}...", "info")
        self._busy = True
        self.pill.set_sensitive(False)
        status_widget.set_busy(True)

        def work():
            ok, body = api_post(path, self.serial, self.host)
            short = (body or "").strip().replace("\n", " ")
            if len(short) > 70:
                short = short[:67] + "..."
            GLib.idle_add(self._done, ok, label, short, status_widget)

        threading.Thread(target=work, daemon=True).start()

    def _done(
        self, ok: bool, label: str, body: str, status_widget: DropdownWindow
    ) -> bool:
        self._busy = False
        self.pill.set_sensitive(True)
        status_widget.set_busy(False)
        if ok:
            status_widget.set_status(f"{label} -- sent", "ok")
        else:
            status_widget.set_status(f"Failed: {body or label}", "err")
        return False

    def _on_destroy(self, *_args) -> None:
        if self._timer_id:
            GLib.source_remove(self._timer_id)
            self._timer_id = 0
        self._ungrab_pointer()
        try:
            self.dropdown.destroy()
        except Exception:
            pass
        Gtk.main_quit()


def main() -> int:
    # Stable Wayland app_id for labwc rules + layer-shell namespace
    GLib.set_prgname(APP_ID)
    Gdk.set_program_class(APP_ID)

    lock = acquire_lock()
    if lock is None:
        print("Already running", file=sys.stderr)
        return 1

    if not CONFIG_FILE.is_file():
        # Only seed host; serial comes from sdk_config or user config (never hardcoded).
        seed: dict = {"host": DEFAULT_HOST}
        serial = load_serial()
        if serial:
            seed["serial"] = serial
        save_config(seed)

    install_css()
    win = PillWindow()
    win._lock_fh = lock  # noqa: SLF001
    serial_note = win.serial or "(unset — set serial in config.json or sdk_config.ini)"
    print(
        f"Vector Actions ready serial={serial_note} host={win.host} "
        f"(shows only when Vector online)",
        flush=True,
    )
    Gtk.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
