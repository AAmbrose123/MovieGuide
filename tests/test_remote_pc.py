import tempfile
import unittest
from pathlib import Path
from remote_pc import HomePC, endpoint


class DesktopRemoteTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.home = HomePC(self.folder)
        self.address = "100.64.0.8"

    def test_only_movie_guide_tailscale_addresses(self):
        self.assertEqual(endpoint(self.address), "100.64.0.8:47800")
        self.assertEqual(endpoint("100.127.255.255:47809"), "100.127.255.255:47809")
        for value in ("localhost", "100.128.0.1", "127.0.0.1", "100.64.0.8:22", "100.64.0.8/path"):
            with self.assertRaises(ValueError):
                endpoint(value)

    def test_pair_remember_and_disconnect(self):
        def request(client, name, args=None):
            return {"hello": {"app": "MovieGuide"}, "trust_request": {"state": "pending"},
                    "trust_status": {"state": "trusted"}}[name]
        self.home.request = request
        args = {"address": self.address, "auto": True}
        self.assertEqual(self.home.call("connect", args)["state"], "pending")
        self.assertIn("error", self.home.call("library", {}))
        self.assertEqual(self.home.call("status", args)["state"], "trusted")
        info = HomePC(self.folder).call("info", {})
        self.assertTrue(info["auto"])
        self.assertEqual(info["address"], self.address)
        self.home.call("disconnect", {})
        self.assertFalse(self.home.call("info", {})["auto"])
        self.assertIn("error", self.home.call("library", {}))

    def test_player_only_receives_local_media_urls(self):
        self.home.client = (endpoint(self.address), "test-key")
        self.home.request = lambda *args: {"url": "/remote/stream/film.mp4?t=test-key"}
        result = self.home.call("play", {"path": "film.mp4"})
        self.assertTrue(result["url"].startswith(self.home.prefix))
        self.assertNotIn("test-key", str(result))
        self.home.request = lambda *args: {"url": "https://example.com/other"}
        self.assertIn("error", self.home.call("play", {"path": "film.mp4"}))
        self.home.call("disconnect", {})
        self.assertFalse(self.home.media)

    def test_subtitle_tickets_keep_home_paths_private(self):
        self.home.client = (endpoint(self.address), "test-key")
        self.home.request = lambda *args: {
            "url": "/remote/stream/example.mp4?t=test-key",
            "subs": [{"id": "x0", "kind": "text", "file": True, "lang": "en"},
                     {"id": "../wrong", "kind": "text"}, {"id": "s4", "kind": "pic"}],
        }
        result = self.home.call("play", {"path": "library/example.mp4"})
        self.assertEqual(len(result["subs"]), 1)
        url = result["subs"][0]["url"]
        self.assertTrue(url.startswith(self.home.prefix))
        self.assertNotIn("example.mp4", url)
        self.assertNotIn("test-key", str(result))
        self.assertIn("s=x0", self.home.media[url.removeprefix(self.home.prefix)])
