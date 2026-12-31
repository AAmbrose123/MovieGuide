import io
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import movie_guide as app


class ConverterSetup(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.use(patch.object(app, "FFMPEG_DIR", self.root))
        self.use(patch.object(app, "_FFGET", {"state": "idle"}))
        self.detect = self.use(patch.object(app, "_ffmpeg", return_value=None))
        self.download = self.use(patch.object(app.urllib.request, "urlopen"))
        self.check = self.use(patch.object(app.subprocess, "run"))

    def use(self, mock):
        self.addCleanup(mock.stop)
        return mock.start()

    def wait(self):
        deadline = time.monotonic() + 5
        while app._FFGET["state"] == "busy" and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertNotEqual(app._FFGET["state"], "busy")

    def archive(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as z:
            z.writestr("build/bin/ffmpeg.exe", b"test")
        data.seek(0)
        data.headers = {}
        return data

    def test_existing_install_skips_download(self):
        self.detect.return_value = "existing"
        self.assertTrue(app._ffmpeg_get(automatic=True)["ready"])
        self.download.assert_not_called()

    def test_concurrent_requests_share_install(self):
        gate = threading.Event()
        self.download.side_effect = lambda *a, **kw: (gate.wait(3), self.archive())[1]
        self.check.return_value.stdout = b" A..... aac AAC"
        try:
            for auto in (True, True, False):
                self.assertEqual(app._ffmpeg_get(automatic=auto)["state"], "busy")
            self.assertFalse((self.root / "ffmpeg.exe").exists())
        finally:
            gate.set()
        self.wait()
        self.download.assert_called_once()
        self.assertEqual((self.root / "ffmpeg.exe").read_bytes(), b"test")

    def test_failure_and_retry(self):
        self.download.side_effect = [OSError("offline"), self.archive()]
        self.check.return_value.stdout = b"no AAC encoder"
        app._ffmpeg_get(automatic=True)
        self.wait()
        self.assertEqual(app._ffmpeg_get(automatic=True)["state"], "error")
        self.download.assert_called_once()
        app._ffmpeg_get()
        self.wait()
        self.assertEqual(self.download.call_count, 2)
        self.assertIn("AAC", app._FFGET["error"])
        self.assertFalse((self.root / "ffmpeg.exe").exists())
