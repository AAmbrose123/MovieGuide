import unittest
from unittest.mock import patch

import wifi_sync as wifi


class WifiTests(unittest.TestCase):
    def setUp(self):
        self.group = wifi.Group()
        self.key = "paired-phone"
        self.ip = "192.168.4.2"
        self.receivers = {"192.168.4.3": wifi.Group(), "192.168.4.4": wifi.Group()}
        self.started = []
        self.modes = {}
        self.calls = []

        def request(ip, port, route, data):
            self.calls.append(data)
            def start():
                self.started.append(ip)
                self.modes[ip] = "ready"
            return self.receivers[ip].handshake(route, data, self.ip, [self.key],
                                                self.modes.get(ip, "ready"), start)

        peers = {ip: (47800, ip) for ip in self.receivers}
        for mock in (patch.object(wifi, "exchange", request),
                     patch.object(wifi, "discover", return_value=peers)):
            mock.start()
            self.addCleanup(mock.stop)

    def select(self):
        choices = self.group.scan(self.key, [], [])["pcs"]
        return [p["id"] for p in choices]

    def test_network(self):
        for ip in ("192.168.1.8", "172.16.2.5", "10.1.2.3"):
            self.assertTrue(wifi.local(ip))
        for ip in ("127.0.0.1", "100.64.0.3", "8.8.8.8", "localhost", "169.254.1.1"):
            self.assertFalse(wifi.local(ip))

    def test_group(self):
        ids = self.select()
        result = self.group.apply(self.key, ids, 47800)
        self.assertEqual(len(result["members"]), 2)
        self.assertNotIn(self.key, str(self.calls))
        for ip, pc in self.receivers.items():
            address, ticket, key = pc.take([self.key])
            self.assertEqual(address, self.ip+":47800")
            self.assertEqual(key, self.key)
            self.assertTrue(self.group.authorize(ticket, ip, [key], clock=True))
            self.assertFalse(self.group.authorize(ticket, ip, [], clock=True))
            self.assertFalse(self.group.authorize(ticket, self.ip, [key], clock=True))
            self.assertTrue(self.group.track(ticket, {}, False)["waitingForPlay"])
            self.group.track(ticket, {"path":"episode.mp4"}, True)
            self.assertTrue(self.group.authorize(ticket, ip, [key], "episode.mp4"))
            self.assertFalse(self.group.authorize(ticket, ip, [key], "other.mp4"))
        self.assertEqual(len(self.group.apply(self.key, ids[:1], 47800)["members"]), 1)
        self.assertFalse(self.group.apply(self.key, [], 47800)["members"])

    def test_wrong_phone_cannot_invite(self):
        pcs = self.group.scan("unpaired", [], [])["pcs"]
        self.assertTrue(all("error" in p for p in pcs))
        self.assertIn("error", self.group.apply("unpaired", self.select(), 47800))
        self.assertFalse(self.group.members)

    def test_launcher_and_busy(self):
        a,b = self.receivers
        self.modes = {a:"start", b:"busy"}
        with patch.object(wifi.time, "sleep"):
            result = self.group.apply(self.key, self.select(), 47800)
        self.assertEqual(self.started, [a])
        self.assertEqual(len(result["members"]), 1)
        self.assertEqual(len(result["errors"]), 1)

    def test_invitation_only_once(self):
        self.group.apply(self.key, self.select()[:1], 47800)
        pc = next(iter(self.receivers.values()))
        self.assertTrue(pc.take([self.key]))
        again = pc.handshake("wifi_join", self.calls[-1], self.ip, [self.key], "ready", None)
        self.assertIn("error", again)
        self.assertIsNone(pc.take([self.key]))

    def test_expired_selection(self):
        ids = self.select()
        with patch.object(wifi.time, "monotonic", return_value=10**13):
            self.assertIn("error",self.group.apply(self.key, ids, 47800))

    def test_title_selection_waits_for_correct_video(self):
        result = self.group.apply(self.key, self.select(), 47800, "episode.mp4")
        self.assertFalse(result["errors"])
        for ticket in self.group.members:
            old = self.group.track(ticket, {"path": "previous.mp4"}, False)
            self.assertEqual(old, {"waitingForPlay": True})
            state = {"path": "episode.mp4", "time": 0}
            self.assertEqual(self.group.track(ticket, state, True), state)
            following = {"path": "next.mp4", "time": 0}
            self.assertEqual(self.group.track(ticket, following, True), following)

    def test_failed_title_group_does_not_leave_new_receivers(self):
        self.modes[next(iter(self.receivers))] = "busy"
        result = self.group.apply(self.key, self.select(), 47800, "movie.mp4")
        self.assertTrue(result["errors"])
        self.assertFalse(result["members"])
