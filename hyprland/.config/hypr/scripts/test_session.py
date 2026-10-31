"""Unit tests for session.py's pure logic. Run: python3 -m unittest test_session (from this directory)."""
import shlex
import unittest
from pathlib import Path

import session


OBSIDIAN = "md.obsidian.Obsidian"


def client(cls, pid, ws_id, x=0, y=0, ws_name=None, title=""):
    return {"class": cls, "pid": pid, "at": [x, y], "address": f"0x{pid}", "title": title,
            "workspace": {"id": ws_id, "name": ws_name or str(ws_id)}}


class BuildSnapshotTest(unittest.TestCase):
    def test_terminal_records_shell_cwd(self):
        windows = session.build_snapshot(
            [client("Alacritty", 100, 2)], {100: [101]}, {}, {101: "/home/u/proj"}.get)
        self.assertEqual(windows, [{"app": "terminal", "workspace": "2", "cwd": "/home/u/proj"}])

    def test_terminal_with_claude_records_session(self):
        # alacritty 100 -> fish 101 -> claude 102
        windows = session.build_snapshot(
            [client("Alacritty", 100, 1)], {100: [101], 101: [102]},
            {102: {"sessionId": "abc", "cwd": "/home/u/claude-dir"}}, {101: "/home/u/fish-dir"}.get)
        self.assertEqual(windows, [{"app": "terminal", "workspace": "1",
                                    "cwd": "/home/u/claude-dir", "claude_session": "abc"}])

    def test_two_claude_sessions_in_same_dir_stay_distinct(self):
        windows = session.build_snapshot(
            [client("Alacritty", 100, 1), client("Alacritty", 200, 1, x=500)],
            {100: [101], 101: [102], 200: [201], 201: [202]},
            {102: {"sessionId": "first", "cwd": "/d"}, 202: {"sessionId": "second", "cwd": "/d"}},
            lambda pid: "/d")
        self.assertEqual([w["claude_session"] for w in windows], ["first", "second"])

    def test_claude_session_of_unrelated_process_is_ignored(self):
        windows = session.build_snapshot(
            [client("Alacritty", 100, 1)], {100: [101]},
            {999: {"sessionId": "other", "cwd": "/x"}}, lambda pid: "/d")
        self.assertNotIn("claude_session", windows[0])

    def test_terminal_without_shell_has_no_cwd(self):
        windows = session.build_snapshot([client("Alacritty", 100, 1)], {}, {}, lambda pid: "/d")
        self.assertIsNone(windows[0]["cwd"])

    def test_every_obsidian_and_chrome_window_recorded_other_apps_skipped(self):
        windows = session.build_snapshot(
            [client(OBSIDIAN, 300, 3, title="10-25 - Obsidian Vault - Obsidian 1.14.5"),
             client(OBSIDIAN, 301, 6, title="Lecture 13 - Columbia QST 2025 - Obsidian 1.14.5"),
             client("google-chrome", 400, 4, title="Docs - Google Chrome"),
             client("slack", 500, 5)],
            {}, {}, lambda pid: None)
        self.assertEqual(windows, [
            {"app": OBSIDIAN, "workspace": "3", "key": "Obsidian Vault"},
            {"app": "google-chrome", "workspace": "4", "key": "Docs - Google Chrome"},
            {"app": OBSIDIAN, "workspace": "6", "key": "Columbia QST 2025"},
        ])

    def test_ordered_by_workspace_then_position(self):
        windows = session.build_snapshot(
            [client("Alacritty", 3, 2), client("Alacritty", 2, 1, x=900), client("Alacritty", 1, 1, x=0)],
            {1: [11], 2: [12], 3: [13]}, {}, lambda pid: f"/dir{pid}")
        self.assertEqual([w["cwd"] for w in windows], ["/dir11", "/dir12", "/dir13"])

    def test_special_workspace_keeps_its_name(self):
        windows = session.build_snapshot(
            [client(OBSIDIAN, 300, -98, ws_name="special:magic")], {}, {}, lambda pid: None)
        self.assertEqual(windows[0]["workspace"], "special:magic")


class WindowKeyTest(unittest.TestCase):
    def test_obsidian_key_is_vault_even_if_note_has_dashes(self):
        self.assertEqual(session.window_key(OBSIDIAN, "a - b - My Vault - Obsidian 1.14.5"), "My Vault")

    def test_obsidian_title_without_vault_falls_back_to_title(self):
        self.assertEqual(session.window_key(OBSIDIAN, "Obsidian"), "Obsidian")

    def test_other_apps_use_title(self):
        self.assertEqual(session.window_key("google-chrome", "x - y - z"), "x - y - z")


class AssignWorkspacesTest(unittest.TestCase):
    SAVED = [{"workspace": "3", "key": "Vault A"}, {"workspace": "6", "key": "Vault B"}]

    def test_matches_by_key_regardless_of_open_order(self):
        moves = session.assign_workspaces(
            self.SAVED, [{"address": "b", "key": "Vault B"}, {"address": "a", "key": "Vault A"}])
        self.assertEqual(sorted(moves), [("a", "3"), ("b", "6")])

    def test_unmatched_windows_fill_remaining_workspaces(self):
        moves = session.assign_workspaces(
            self.SAVED, [{"address": "x", "key": "new title"}, {"address": "b", "key": "Vault B"}])
        self.assertEqual(sorted(moves), [("b", "6"), ("x", "3")])

    def test_extra_windows_are_left_alone(self):
        moves = session.assign_workspaces(
            self.SAVED[:1], [{"address": "x", "key": "?"}, {"address": "y", "key": "?"}])
        self.assertEqual(moves, [("x", "3")])


class TerminalCommandTest(unittest.TestCase):
    def test_plain_terminal(self):
        cmd = session.terminal_command({"cwd": "/home/u/my proj"}, is_dir=lambda p: True)
        self.assertEqual(shlex.split(cmd), ["alacritty", "--working-directory", "/home/u/my proj"])

    def test_claude_terminal_resumes_inside_fish(self):
        cmd = session.terminal_command({"cwd": "/d", "claude_session": "abc"}, is_dir=lambda p: True)
        self.assertEqual(shlex.split(cmd),
                         ["alacritty", "--working-directory", "/d", "-e", "fish", "-C", "claude --resume abc"])

    def test_missing_dir_falls_back_to_home(self):
        cmd = session.terminal_command({"cwd": "/gone"}, is_dir=lambda p: False)
        self.assertEqual(shlex.split(cmd)[2], str(Path.home()))

    def test_no_cwd_falls_back_to_home(self):
        cmd = session.terminal_command({"cwd": None})
        self.assertEqual(shlex.split(cmd)[2], str(Path.home()))


class LuaStringTest(unittest.TestCase):
    def test_escapes_quotes_and_backslashes(self):
        self.assertEqual(session.lua_string('a "b" c\\d'), '"a \\"b\\" c\\\\d"')

    def test_shell_single_quotes_pass_through(self):
        self.assertEqual(session.lua_string("cd 'my proj'"), "\"cd 'my proj'\"")


class DescendantsTest(unittest.TestCase):
    def test_walks_whole_tree(self):
        self.assertEqual(sorted(session.descendants(1, {1: [2, 3], 3: [4], 5: [6]})), [2, 3, 4])


if __name__ == "__main__":
    unittest.main()
