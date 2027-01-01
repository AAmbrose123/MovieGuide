import unittest
from unittest.mock import patch
import wifi_sync as wifi
import wake_lan


class WakeTests(unittest.TestCase):
    ip = "192.168.2.5"
    owner = "paired-phone"
    mac = "02123456789a"

    def setUp(self):
        self.pc = wifi.Group()
        self.mode = "ready"
        self.directory = {}
        self.source = wifi.Group(persist=self.directory.update)

        def request(ip, port, route, data):
            if self.mode == "offline":
                raise OSError("Offline")
            return self.pc.handshake(route, data, "192.168.2.3", [self.owner], self.mode,
                                     lambda: setattr(self, "mode", "ready"), ip)

        for mock in (patch.object(wifi, "exchange", request),
                     patch.object(wifi, "discover", return_value={self.ip:(47800,"Bedroom")}),
                     patch.object(wake_lan, "adapter_mac", side_effect=lambda ip:self.mac),
                     patch.object(wifi.time, "sleep")):
            mock.start()
            self.addCleanup(mock.stop)

    def remember(self):
        first = self.source.scan(self.owner, [], [])
        self.assertTrue(first["pcs"][0]["remembered"])
        self.assertNotIn(self.mac, str(first))
        self.mode = "offline"
        self.source = wifi.Group(self.directory)
        with patch.object(wifi, "discover", return_value={}):
            self.assertFalse(self.source.scan("other-phone", [], [])["pcs"])
            row = self.source.scan(self.owner, [], [])["pcs"][0]
            self.assertEqual(row["mode"], "wake")
            return [row["id"]]

    def test_wake_then_launch_and_join(self):
        ids = self.remember()
        def wake(ip, mac):
            self.assertEqual((ip, mac), (self.ip, self.mac))
            self.mode = "start"
            return True
        with patch.object(wake_lan, "wake", wake):
            result = self.source.apply(self.owner, ids, 47800)
        self.assertFalse(result["errors"])
        self.assertEqual(len(result["members"]),1)
        self.assertIsNotNone(self.pc.take([self.owner]))

    def test_changed_adapter_not_invited(self):
        ids = self.remember()
        self.mac = "024444444444"
        self.mode = "ready"
        with patch.object(wake_lan, "wake", return_value=True):
            result = self.source.apply(self.owner, ids, 47800)
        self.assertIn("adapter changed", result["errors"][0])
        self.assertIsNone(self.pc.take([self.owner]))

    def test_timeout(self):
        ids = self.remember()
        ticks = iter(range(0,200))
        with patch.object(wake_lan, "wake", return_value=True), patch.object(wifi.time, "monotonic", side_effect=lambda:next(ticks)):
            result = self.source.apply(self.owner, ids, 47800)
        self.assertFalse(result["members"])
        self.assertIn("didn’t reconnect", result["errors"][0])

    def test_packet(self):
        source = "192.168.2.3"
        with patch.object(wake_lan, "interfaces",return_value={source:(self.mac,"255.255.255.0")}), patch.object(wake_lan.socket,"socket") as sock:
            self.assertTrue(wake_lan.wake(self.ip,self.mac))
            sender = sock.return_value.__enter__.return_value
            sender.bind.assert_called_once_with((source,0))
            sender.sendto.assert_any_call(b"\xff"*6 + bytes.fromhex(self.mac)*16,("192.168.2.255",9))
            self.assertFalse(wake_lan.wake("192.168.3.2",self.mac))
            self.assertFalse(wake_lan.wake(self.ip,"ffffffffffff"))

    def test_unsigned_address_not_saved(self):
        original = wifi.exchange
        with patch.object(wifi,"exchange") as rpc:
            def changed(*args):
                response=original(*args)
                response["mac"]="021111111111"
                return response
            rpc.side_effect=changed
            row=self.source.scan(self.owner, [], [])["pcs"][0]
            self.assertFalse(row["remembered"])
            self.assertFalse(self.directory)
