import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hyprland/.config/hypr/scripts"))
import ws_common as wc  # noqa: E402


class SocketDir(unittest.TestCase):
    def test_builds_path_from_env(self):
        env = {"HYPRLAND_INSTANCE_SIGNATURE": "abc", "XDG_RUNTIME_DIR": "/run/user/1000"}
        self.assertEqual(wc.hypr_socket_dir(env), Path("/run/user/1000/hypr/abc"))

    def test_missing_signature_raises(self):
        with self.assertRaises(RuntimeError):
            wc.hypr_socket_dir({})


class Events(unittest.TestCase):
    def test_parse_event(self):
        self.assertEqual(wc.parse_event("workspace>>3\n"), ("workspace", "3"))
        self.assertEqual(wc.parse_event("openwindow>>addr,3,cls,title"), ("openwindow", "addr,3,cls,title"))
        self.assertEqual(wc.parse_event("weird"), ("weird", ""))

    def test_should_snapshot(self):
        for ev in ("workspace", "openwindow", "closewindow", "activewindow", "movewindow"):
            self.assertTrue(wc.should_snapshot(ev), ev)
        for ev in ("monitoradded", "submap", "urgent", ""):
            self.assertFalse(wc.should_snapshot(ev), ev)


class Workspaces(unittest.TestCase):
    def test_filters_empty_and_special_and_sorts(self):
        data = [
            {"id": 3, "windows": 2},
            {"id": -99, "name": "special:magic", "windows": 1},
            {"id": 1, "windows": 0},
            {"id": 2, "windows": 1},
        ]
        self.assertEqual([w["id"] for w in wc.filter_workspaces(data)], [2, 3])

    def test_grid_columns(self):
        expected = {0: 1, 1: 1, 2: 2, 3: 2, 4: 2, 5: 3, 9: 3, 10: 4}
        for n, cols in expected.items():
            self.assertEqual(wc.grid_columns(n), cols, n)


class Keys(unittest.TestCase):
    def test_digits_map_to_workspaces(self):
        self.assertEqual(wc.key_to_workspace("1"), 1)
        self.assertEqual(wc.key_to_workspace("9"), 9)
        self.assertEqual(wc.key_to_workspace("0"), 10)
        self.assertEqual(wc.key_to_workspace("KP_4"), 4)
        self.assertIsNone(wc.key_to_workspace("a"))
        self.assertIsNone(wc.key_to_workspace("Escape"))


class Thumbs(unittest.TestCase):
    def test_thumb_path(self):
        self.assertEqual(wc.thumb_path(7, Path("/c")), Path("/c/ws-7.png"))

    def test_stale_thumbs(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            for i in (1, 2, 5):
                (d / f"ws-{i}.png").touch()
            (d / "ws-junk.png").touch()
            (d / "other.png").touch()
            self.assertEqual(wc.stale_thumbs({1, 5}, d), [d / "ws-2.png"])
            self.assertEqual(wc.stale_thumbs({1, 2, 5}, d), [])


if __name__ == "__main__":
    unittest.main()
