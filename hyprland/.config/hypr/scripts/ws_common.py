"""Shared, side-effect-free helpers for the workspace overview scripts.

Kept free of GTK and subprocess calls so it can be unit tested anywhere.
"""
from __future__ import annotations

import math
import os
from pathlib import Path

CACHE_DIR = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "hypr-overview"

# Events (from Hyprland's .socket2.sock) after which the active workspace's
# appearance may have changed and is worth re-snapshotting.
SNAPSHOT_EVENTS = frozenset({
    "workspace", "workspacev2", "focusedmon", "activewindow",
    "openwindow", "closewindow", "movewindow", "movewindowv2",
    "changefloatingmode", "fullscreen", "windowtitle",
})

# Keyval names (as GTK reports them) -> workspace id.
_DIGIT_KEYS = {str(i): i for i in range(1, 10)}
_DIGIT_KEYS["0"] = 10
_KEYPAD_KEYS = {f"KP_{k}": v for k, v in _DIGIT_KEYS.items()}
KEY_TO_WORKSPACE = {**_DIGIT_KEYS, **_KEYPAD_KEYS}


def hypr_socket_dir(env: dict | None = None) -> Path:
    """Directory holding Hyprland's IPC sockets for the running instance."""
    env = os.environ if env is None else env
    sig = env.get("HYPRLAND_INSTANCE_SIGNATURE")
    if not sig:
        raise RuntimeError("HYPRLAND_INSTANCE_SIGNATURE is not set; not inside Hyprland?")
    runtime = env.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    return Path(runtime) / "hypr" / sig


def parse_event(line: str) -> tuple[str, str]:
    """Split a socket2 line 'name>>data' into (name, data)."""
    name, sep, data = line.rstrip("\n").partition(">>")
    return (name, data) if sep else (name, "")


def should_snapshot(event_name: str) -> bool:
    return event_name in SNAPSHOT_EVENTS


def filter_workspaces(workspaces: list[dict]) -> list[dict]:
    """Regular (id > 0) workspaces that hold at least one window, sorted by id."""
    return sorted(
        (ws for ws in workspaces if ws.get("id", 0) > 0 and ws.get("windows", 0) > 0),
        key=lambda ws: ws["id"],
    )


def grid_columns(n: int) -> int:
    """Number of columns for an n-tile grid (roughly square)."""
    return max(1, math.ceil(math.sqrt(n)))


def key_to_workspace(keyname: str) -> int | None:
    return KEY_TO_WORKSPACE.get(keyname)


def thumb_path(ws_id: int, cache_dir: Path = CACHE_DIR) -> Path:
    return cache_dir / f"ws-{ws_id}.png"


def stale_thumbs(existing_ids: set[int], cache_dir: Path = CACHE_DIR) -> list[Path]:
    """Thumbnail files whose workspace no longer exists."""
    stale = []
    for p in cache_dir.glob("ws-*.png"):
        try:
            ws_id = int(p.stem.split("-", 1)[1])
        except ValueError:
            continue
        if ws_id not in existing_ids:
            stale.append(p)
    return sorted(stale)
