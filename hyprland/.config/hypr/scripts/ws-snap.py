#!/usr/bin/python3
"""Background daemon: keeps a thumbnail of each workspace in ~/.cache/hypr-overview.

Listens on Hyprland's event socket and, shortly after anything that could
change the look of the active workspace, screenshots the focused monitor
with grim (downscaled) into ws-<id>.png. Thumbnails of destroyed workspaces
are removed. Snapshots are skipped while the overview overlay is open so the
overlay itself is never captured.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ws_common as wc  # noqa: E402

DEBOUNCE_S = 0.3
SCALE = "0.25"  # grim -s factor; 1920px wide monitor -> 480px thumbnail
LOCK = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "hypr-overview.lock"


def log(msg: str) -> None:
    print(f"[ws-snap] {msg}", file=sys.stderr, flush=True)


def hyprctl(*args: str) -> dict | list:
    out = subprocess.run(["hyprctl", "-j", *args], capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def snapshot() -> None:
    if LOCK.exists():
        return
    try:
        ws = hyprctl("activeworkspace")
        ws_id = int(ws["id"])
        if ws_id <= 0:  # special workspace is active; skip
            return
        mon = ws["monitor"]
        wc.CACHE_DIR.mkdir(parents=True, exist_ok=True)
        final = wc.thumb_path(ws_id)
        tmp = final.with_suffix(".tmp.png")
        subprocess.run(["grim", "-o", mon, "-s", SCALE, "-l", "1", str(tmp)],
                       check=True, capture_output=True, text=True)
        os.replace(tmp, final)
    except subprocess.CalledProcessError as e:
        log(f"snapshot failed: {e.stderr.strip() or e}")
    except Exception as e:  # keep the daemon alive no matter what
        log(f"snapshot error: {e!r}")


def prune() -> None:
    try:
        ids = {int(ws["id"]) for ws in hyprctl("workspaces")}
        for p in wc.stale_thumbs(ids):
            p.unlink(missing_ok=True)
    except Exception as e:
        log(f"prune error: {e!r}")


class Debounce:
    """Run fn once, DEBOUNCE_S after the last poke()."""

    def __init__(self, fn):
        self.fn = fn
        self.timer: threading.Timer | None = None
        self.lock = threading.Lock()

    def poke(self) -> None:
        with self.lock:
            if self.timer:
                self.timer.cancel()
            self.timer = threading.Timer(DEBOUNCE_S, self.fn)
            self.timer.daemon = True
            self.timer.start()


def event_loop() -> None:
    sock_path = wc.hypr_socket_dir() / ".socket2.sock"
    snap = Debounce(snapshot)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.connect(str(sock_path))
        log(f"connected to {sock_path}")
        snap.poke()  # capture the workspace we start on
        buf = b""
        while True:
            chunk = s.recv(4096)
            if not chunk:
                raise ConnectionError("event socket closed")
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                name, _data = wc.parse_event(line.decode(errors="replace"))
                if wc.should_snapshot(name):
                    snap.poke()
                elif name == "destroyworkspace" or name == "destroyworkspacev2":
                    prune()


def main() -> None:
    # Retry a few times so an early exec-once start before the socket exists still works.
    for attempt in range(10):
        try:
            event_loop()
        except (FileNotFoundError, ConnectionError) as e:
            log(f"{e}; retrying in 2s ({attempt + 1}/10)")
            time.sleep(2)
    log("giving up")
    sys.exit(1)


if __name__ == "__main__":
    main()
