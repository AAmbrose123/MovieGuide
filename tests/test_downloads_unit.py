import io
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from remote_pc import HomePC


class DownloadTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.profile=Path(folder.name)/"RemotePC"
        self.home=HomePC(self.profile)
        self.home.client=("100.64.0.1:47800","private-token")
        self.home.request=Mock(return_value={"url":"/remote/stream/a.mp4?t=private-token","size":6})
        self.args={"path":"movies/a.mp4","title":"Sample"}

    def transfer(self, body, retry=None):
        response=io.BytesIO(body)
        response.status=200
        response.getheader=lambda k,*a: {"Content-Length":"6","Content-Type":"video/mp4"}[k]
        self.home.connect=Mock()
        self.home.connect.return_value.getresponse.return_value=response
        dl=self.home.downloads
        with dl.lock:
            self.home.call("downloads_retry",{"id":retry}) if retry else self.home.call("downloads_add",self.args)
            thread=dl.worker
        thread.join(4)
        self.assertFalse(thread.is_alive())
        return self.home.call("downloads_list",{})["items"][0]

    def test_offline_restart_seek_and_remove(self):
        row=self.transfer(b"abcdef")
        self.assertEqual(row["state"],"ready")
        new=HomePC(self.profile)
        result=new.call("downloads_play",{"id":row["id"]})
        self.assertNotIn("private-token",str(result))
        h=Mock(path=result["url"],headers={"Range":"bytes=1-3"},wfile=io.BytesIO())
        new.downloads.serve(h)
        h.send_response.assert_called_once_with(206)
        self.assertEqual(h.wfile.getvalue(),b"bcd")
        self.assertFalse(new.call("downloads_remove",{"id":row["id"]})["items"])
        self.assertFalse(list(new.downloads.root.iterdir()))

    def test_partial_never_ready_and_retry(self):
        row=self.transfer(b"abc")
        self.assertEqual(row["state"],"error")
        self.assertIn("error",self.home.call("downloads_play",{"id":row["id"]}))
        self.assertFalse(list(self.home.downloads.root.glob("*.part")))
        self.assertEqual(self.transfer(b"abcdef",row["id"])["state"],"ready")

    def test_full_disk(self):
        with patch("offline_video.shutil.disk_usage",return_value=SimpleNamespace(free=3)):
            row=self.transfer(b"abcdef")
        self.assertEqual(row["state"],"error")
        self.assertIn("space",row["error"])

    def test_download_needs_connection(self):
        self.home.client=None
        self.assertIn("error",self.home.call("downloads_add",self.args))
        self.assertFalse(self.home.call("downloads_list",{})["items"])

    def test_no_arbitrary_file_access(self):
        h=Mock(path=self.home.downloads.prefix+"../private/video")
        self.home.downloads.serve(h)
        h.send_error.assert_called_once_with(404)
