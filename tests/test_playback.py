import unittest
from types import SimpleNamespace
from unittest.mock import patch
import movie_guide as app


class PlaybackTests(unittest.TestCase):
    def setUp(self):
        self.session = app.Playback()
        swap = patch.object(app, "PLAYBACK", self.session)
        swap.start()
        self.addCleanup(swap.stop)
        self.pc = SimpleNamespace(vlc=lambda a: app._vlc(None, a))
        self.video = dict(path="episode.mp4", time=45, state="playing", rate=1)
        self.session.tick(self.video)

    def test_offer_only_visible_to_selected_receiver_once(self):
        for name in ("phone", "laptop"):
            self.session.receive(name, name)
        devices = self.session.devices(self.pc, {})["devices"]
        self.assertEqual(len(devices), 2)
        request = dict(to=devices[0]["id"], path="episode.mp4")
        self.assertTrue(self.session.devices(self.pc, request)["ok"])
        self.assertIsNone(self.session.receive("laptop","laptop")["offer"])
        self.assertEqual(self.session.receive("phone","phone")["offer"], request["path"])
        self.assertIsNone(self.session.receive("phone","phone")["offer"])

    def test_stale_transfer_does_not_pause_new_episode(self):
        app._shared_clock(self.pc, dict(pauseSource=True,path="other.mp4"))
        self.assertFalse(self.session.tick(self.video)["commands"])
        app._shared_clock(self.pc, dict(pauseSource=True,path="episode.mp4"))
        self.assertEqual(self.session.tick(self.video)["commands"], [["hold",None]])

    def test_multiple_followers_read_same_paused_position(self):
        self.session.tick(dict(self.video,state="paused"))
        for _ in range(3):
            self.assertEqual(app._shared_clock(self.pc,{})["time"],45)
        self.assertEqual(self.session.tick(self.video)["commands"],[])

    def test_toggle_uses_current_vlc_state(self):
        self.session.tick({})
        for state,cmd in (("playing","pl_forcepause"),("paused","pl_forceresume")):
            with patch.object(app,"_vlc_req",return_value={"state":state}) as vlc:
                self.pc.vlc({"cmd":"toggle"})
                vlc.assert_any_call({"command":cmd})

    def test_local_toggle_delivered_once(self):
        self.pc.vlc({"cmd":"toggle"})
        self.assertEqual(self.session.tick(self.video)["commands"],[["toggle",None]])
        self.assertFalse(self.session.tick(self.video)["commands"])
