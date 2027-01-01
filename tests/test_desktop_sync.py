import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import movie_guide as guide
import wifi_sync as sync


class DesktopSyncTests(unittest.TestCase):
    def setUp(self):
        self.app = SimpleNamespace(store=SimpleNamespace(config={}, lock=threading.RLock(), touch=lambda: None))
        self.sender = sync.Group()
        self.target = sync.Group()
        self.ip = "192.168.1.20"
        self.source = "192.168.1.21"
        self.key = "a" * 43
        for p in (patch.object(guide, "_TRUSTQ", {}), patch.object(guide.RELAY, "tv_on", return_value=True),
                  patch.object(guide.RELAY, "push"), patch.object(sync, "discover", return_value={self.ip:(47800,"Study")}),
                  patch.object(sync, "exchange", self.exchange)):
            p.start()
            self.addCleanup(p.stop)

    def exchange(self, ip, port, name, data):
        self.assertEqual(ip, self.ip)
        self.assertNotIn(self.key, str(data))
        return self.target.handshake(name, data, self.source, guide._sync_tokens(self.app.store.config), "ready", None)

    def pair(self, approve):
        r = guide._trust_request(self.app, self.key, "Living room", desktop=True)
        self.assertEqual(r["state"], "pending")
        item = next(iter(guide._TRUSTQ.values()))
        guide._trust_answer(self.app, {"id":item["id"], "ok":approve})
        self.sender.links[self.ip] = {"key":self.key}

    def test_no_phone_or_remote_control_access(self):
        self.pair(True)
        self.assertNotIn(self.key, guide._tokens(self.app))
        self.assertIn(self.key, guide._sync_tokens(self.app.store.config))
        peer = self.sender.scan(sync.DESKTOP, [], [])["pcs"][0]
        self.assertEqual(peer["mode"], "ready")
        r = self.sender.apply(sync.DESKTOP, [peer["id"]], 47800, "movie.mp4")
        self.assertFalse(r["errors"])
        _, ticket, trusted = self.target.take(guide._sync_tokens(self.app.store.config))
        self.assertEqual(trusted, self.key)
        self.sender.prune({})
        self.assertTrue(self.sender.authorize(ticket, self.ip, {}, clock=True))
        self.assertTrue(self.sender.track(ticket, {"path":"old.mp4"}, False)["waitingForPlay"])
        self.sender.track(ticket, {"path":"movie.mp4"}, True)
        self.assertTrue(self.sender.authorize(ticket, self.ip, {}, "movie.mp4"))
        self.assertFalse(self.sender.authorize(ticket, self.ip, {}, "old.mp4"))
        self.sender.apply(sync.DESKTOP, [], 47800)
        self.assertFalse(self.sender.authorize(ticket, self.ip, {}, clock=True))

    def test_denied_pairing_cannot_play(self):
        self.pair(False)
        peer = self.sender.scan(sync.DESKTOP, [], [])["pcs"][0]
        self.assertTrue(peer["pairable"])
        self.assertIn("error", self.sender.apply(sync.DESKTOP, [peer["id"]], 47800, "movie.mp4"))
        self.assertIsNone(self.target.incoming)

    def test_removed_connection_needs_approval_again(self):
        self.pair(True)
        self.app.store.config["syncPeers"].clear()
        peer = self.sender.scan(sync.DESKTOP, [], [])["pcs"][0]
        self.assertTrue(peer["pairable"])
