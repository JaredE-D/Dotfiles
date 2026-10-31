#!/usr/bin/python3
"""Save and restore the Hyprland session: Alacritty terminals, Obsidian and Chrome.

`session.py daemon` (run from exec-once) restores the last snapshot, then
re-snapshots every SAVE_INTERVAL_S and once more right before shutdown or
reboot. `session.py save [--print]` takes a single snapshot by hand.

For each Alacritty window we store its workspace and the shell's working
directory. If a Claude Code process runs inside it, we also store its session
id (from ~/.claude/sessions/<pid>.json) so restore can `claude --resume` it.
Obsidian and Chrome reopen their own windows and tabs, so for those we only
store where each window was and move it back there once it reappears.
"""
from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

SAVE_INTERVAL_S = 120
STATE_FILE = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "hypr-session.json"
# The snapshot restored at this login, kept so a failed restore can still be diagnosed.
PREVIOUS_STATE_FILE = STATE_FILE.with_name("hypr-session.prev.json")
CLAUDE_SESSIONS_DIR = Path.home() / ".claude" / "sessions"
PLACE_WAIT_S = 30

# Apps that reopen their own windows when launched: we start each once, then
# move its windows back to their workspaces. Window class -> launch command.
SELF_RESTORING_APPS = {
    "md.obsidian.Obsidian": "obsidian",
    "google-chrome": "google-chrome-stable",
    "superproductivity": "super-productivity",
}


def log(msg: str) -> None:
    print(f"[session] {msg}", file=sys.stderr, flush=True)


def hyprctl(*args: str) -> dict | list:
    out = subprocess.run(["hyprctl", "-j", *args], capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def lua_string(text: str) -> str:
    """Quote text as a Lua string literal; since Hyprland 0.57 `hyprctl dispatch` evaluates Lua."""
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def dispatch(lua_dispatcher: str) -> None:
    subprocess.run(["hyprctl", "dispatch", lua_dispatcher], capture_output=True)


# ---- reading live state -----------------------------------------------------

def process_children() -> dict[int, list[int]]:
    """Map pid -> child pids, from /proc/<pid>/stat."""
    children: dict[int, list[int]] = {}
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text()
        except OSError:  # process exited while we were scanning
            continue
        # The command name is in parentheses and may contain spaces, so split after the last ')'.
        ppid = int(stat.rsplit(")", 1)[1].split()[1])
        children.setdefault(ppid, []).append(int(entry.name))
    for kids in children.values():
        kids.sort()
    return children


def claude_sessions() -> dict[int, dict]:
    """Map pid -> Claude Code session info for every session file present."""
    sessions = {}
    for path in CLAUDE_SESSIONS_DIR.glob("*.json"):
        try:
            data = json.loads(path.read_text())
            sessions[int(data["pid"])] = data
        except (OSError, ValueError, KeyError):
            continue
    return sessions


def proc_cwd(pid: int) -> str | None:
    try:
        return os.readlink(f"/proc/{pid}/cwd")
    except OSError:
        return None


# ---- pure logic (unit tested) -------------------------------------------------

def descendants(pid: int, children: dict[int, list[int]]) -> list[int]:
    """All descendants of pid, breadth first."""
    found = []
    queue = list(children.get(pid, []))
    while queue:
        child = queue.pop(0)
        found.append(child)
        queue.extend(children.get(child, []))
    return found


def window_key(window_class: str, title: str) -> str:
    """What identifies a window across restarts: Obsidian's vault name, otherwise its title."""
    if window_class == "md.obsidian.Obsidian":
        parts = title.rsplit(" - ", 2)  # "<note> - <vault> - Obsidian <version>"
        if len(parts) == 3:
            return parts[1]
    return title


def build_snapshot(clients: list[dict], children: dict[int, list[int]],
                   sessions: dict[int, dict], cwd_of) -> list[dict]:
    """Turn `hyprctl clients` output plus process info into the windows to restore.

    Windows are ordered by workspace and position so that relaunching them in
    order roughly recreates each workspace's tiling.
    """
    ordered = sorted(clients, key=lambda c: (c["workspace"]["id"], c["at"][0], c["at"][1]))
    windows = []
    for client in ordered:
        workspace = client["workspace"]["name"]
        if client["class"] == "Alacritty":
            kids = children.get(client["pid"], [])
            shell_cwd = cwd_of(kids[0]) if kids else None
            window = {"app": "terminal", "workspace": workspace, "cwd": shell_cwd}
            for pid in descendants(client["pid"], children):
                if pid in sessions:
                    window["cwd"] = sessions[pid]["cwd"]
                    window["claude_session"] = sessions[pid]["sessionId"]
                    break
            windows.append(window)
        elif client["class"] in SELF_RESTORING_APPS:
            windows.append({"app": client["class"], "workspace": workspace,
                            "key": window_key(client["class"], client["title"])})
    return windows


def assign_workspaces(saved: list[dict], windows: list[dict]) -> list[tuple[str, str]]:
    """Pair reopened windows with saved ones, returning (address, workspace) moves.

    Windows whose key matches a saved window go to its workspace; the rest
    (e.g. a Chrome tab whose title changed) fill the remaining saved
    workspaces in order.
    """
    pending = list(saved)
    unmatched = []
    moves = []
    for window in windows:
        match = next((s for s in pending if s["key"] == window["key"]), None)
        if match:
            pending.remove(match)
            moves.append((window["address"], match["workspace"]))
        else:
            unmatched.append(window)
    for window, s in zip(unmatched, pending):
        moves.append((window["address"], s["workspace"]))
    return moves


def terminal_command(window: dict, is_dir=os.path.isdir) -> str:
    cwd = window.get("cwd")
    if not cwd or not is_dir(cwd):
        cwd = str(Path.home())
    command = f"alacritty --working-directory {shlex.quote(cwd)}"
    if window.get("claude_session"):
        # fish -C runs claude, then leaves an interactive shell once claude exits.
        resume = f"claude --resume {shlex.quote(window['claude_session'])}"
        command += f" -e fish -C {shlex.quote(resume)}"
    return command


# ---- save / restore ---------------------------------------------------------

def save(print_only: bool = False) -> None:
    try:
        windows = build_snapshot(hyprctl("clients"), process_children(), claude_sessions(), proc_cwd)
    except Exception as e:  # keep the daemon alive and the old snapshot intact
        log(f"save failed: {e!r}")
        return
    snapshot = {"saved_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "windows": windows}
    if print_only:
        print(json.dumps(snapshot, indent=2))
        return
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(snapshot, indent=2))
    os.replace(tmp, STATE_FILE)  # atomic, so a power cut never leaves a half-written file


def open_windows_of(window_class: str) -> list[dict]:
    return [c for c in hyprctl("clients") if c["class"] == window_class]


def place_windows(window_class: str, saved: list[dict]) -> None:
    """Wait for a self-restoring app's windows to reopen, then move each to its saved workspace."""
    deadline = time.monotonic() + PLACE_WAIT_S
    while len(open_windows_of(window_class)) < len(saved) and time.monotonic() < deadline:
        time.sleep(0.5)
    time.sleep(2)  # titles (which hold Obsidian's vault name) fill in after the window maps
    windows = [{"address": c["address"], "key": window_key(window_class, c["title"])}
               for c in open_windows_of(window_class)]
    if not windows:
        log(f"no {window_class} windows appeared")
    for address, workspace in assign_workspaces(saved, windows):
        dispatch(f"hl.dsp.window.move({{ window = {lua_string('address:' + address)}, "
                 f"workspace = {lua_string(str(workspace))}, follow = false }})")


def restore() -> None:
    try:
        windows = json.loads(STATE_FILE.read_text())["windows"]
    except FileNotFoundError:
        log(f"no snapshot at {STATE_FILE}; nothing to restore")
        return
    except (OSError, ValueError, KeyError) as e:
        log(f"unreadable snapshot: {e!r}")
        return
    for window in windows:
        if window["app"] == "terminal":
            dispatch(f"hl.dsp.exec_cmd({lua_string(terminal_command(window))}, "
                     f"{{ workspace = {lua_string(str(window['workspace']) + ' silent')} }})")
            time.sleep(0.2)  # launch in order so tiling comes out the same each time
    for window_class, command in SELF_RESTORING_APPS.items():
        saved = [w for w in windows if w["app"] == window_class]
        if saved:
            dispatch(f"hl.dsp.exec_cmd({lua_string(command)})")
            threading.Thread(target=place_windows, args=(window_class, saved)).start()


def save_before_shutdown() -> None:
    """Hold a logind delay lock; when shutdown/reboot starts, save, then release it.

    logind waits for delay locks (up to InhibitDelayMaxSec, 5 s by default)
    before stopping anything, so all windows are still open when we save.
    """
    inhibitor = subprocess.Popen(["systemd-inhibit", "--what=shutdown", "--mode=delay",
                                  "--who=hypr-session", "--why=Saving window session",
                                  "sleep", "infinity"])
    monitor = subprocess.Popen(["gdbus", "monitor", "--system", "--dest", "org.freedesktop.login1",
                                "--object-path", "/org/freedesktop/login1"],
                               stdout=subprocess.PIPE, text=True)
    for line in monitor.stdout:
        if "PrepareForShutdown (true,)" in line:
            log("shutdown starting; saving session")
            save()
            inhibitor.terminate()
            return


def daemon() -> None:
    if STATE_FILE.exists():
        shutil.copy2(STATE_FILE, PREVIOUS_STATE_FILE)
    restore()
    threading.Thread(target=save_before_shutdown, daemon=True).start()
    while True:
        time.sleep(SAVE_INTERVAL_S)
        save()


def main() -> None:
    args = sys.argv[1:]
    if args == ["daemon"]:
        daemon()
    elif args == ["save"]:
        save()
    elif args == ["save", "--print"]:
        save(print_only=True)
    elif args == ["restore"]:
        restore()
    else:
        sys.exit("usage: session.py daemon | save [--print] | restore")


if __name__ == "__main__":
    main()
