import threading
import unittest
from unittest.mock import Mock, patch

import sync_vlc as sync
import movie_guide as guide


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.player = Mock()
        self.player.hold.return_value = True
        self.room = sync.Room("vlc", ["first", "second"], {"a":"Den", "b":"Office"},
                              Mock(), Mock())

    def test_no_vlc_never_falls_back(self):
        with patch.object(guide, "_find_vlc", return_value=None):
            result = guide._sync_play(Mock(), "owner", 47800, {"ids":["a"], "path":"movie.mp4"})
        self.assertIn("VLC", result["error"])

    def test_unready_member_aborts_before_source_resume(self):
        with patch.object(sync, "Player", return_value=self.player), patch.object(sync, "now", side_effect=[0, 1, 1, 34]):
            self.room.run()
        self.player.resume.assert_not_called()
        self.assertIn("Office", self.room.error)
        self.assertTrue(self.room.stop.is_set())

    def test_receiver_failure_cancels_start(self):
        started = threading.Event()
        self.player.hold.side_effect = lambda: started.set() or True
        with patch.object(sync, "Player", return_value=self.player):
            thread = threading.Thread(target=self.room.run, daemon=True)
            thread.start()
            self.assertTrue(started.wait(2))
            state = self.room.clock("a", {})
            self.room.clock("a", dict(generation=state["generation"], ready=True))
            self.room.clock("b", dict(generation=state["generation"], failed=True))
            thread.join(2)
            self.assertFalse(thread.is_alive())
        self.player.resume.assert_not_called()
        self.assertIn("Office", self.room.error)

    def test_previous_episode_cannot_unlock_new_start(self):
        room = self.room
        room.generation, room.path = "two", "second"
        room.ready, room.armed, room.deadline = {}, set(), None
        report = dict(ready=True, armed=True, generation="one")
        self.assertTrue(room.clock("stranger", report)["ended"])
        self.assertEqual(room.clock("a", report)["path"], "second")
        self.assertEqual(room.ready, {})
        room.clock("a", dict(report, generation="two"))
        self.assertIn("a", room.ready)
        self.assertFalse(room.armed)

    def test_pause_seek_and_adjust(self):
        state = dict(state="paused", time=30, age=0)
        self.player.request.return_value = dict(state="playing", length=60, position=.1)
        sync.correct(self.player, state, 0, -100)
        self.player.request.assert_any_call({"command":"seek", "val":"50.00000%"})
        self.player.request.assert_any_call({"command":"pl_forcepause"})
        self.player.request.return_value["position"] = .495
        sync.correct(self.player, dict(state,state="playing"), 0, -100)
        self.player.request.assert_any_call({"command":"rate", "val":1.03})

    def test_final_buffer_can_have_a_stale_position(self):
        room = self.room
        room.files = ["first"]
        room.player = self.player
        room.stage = Mock()
        room.stop.wait = Mock(return_value=False)
        self.player.request.side_effect = [
            dict(state="playing", length=3, position=.08),
            dict(state="playing", length=3, position=.08),
            dict(state="stopped")]
        with patch.object(sync, "now", side_effect=range(30)):
            room.run()
        self.assertIsNone(room.error)
        self.assertEqual(room.index, 1)
