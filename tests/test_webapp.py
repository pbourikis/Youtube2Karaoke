from __future__ import annotations

import json
import re
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import av
import numpy as np

from studio.common import ROOT
from studio.webapp import Handler, Studio


class WebTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.folder = Path(cls.temp.name)
        cls.recorded = threading.Event()

        class TestSession(Handler):
            studio = Studio(cls.folder)

            def recording(self, length):
                super().recording(length)
                cls.recorded.set()

        cls.token = TestSession.studio.token
        cls.http = ThreadingHTTPServer(("127.0.0.1", 0), TestSession)
        cls.thread = threading.Thread(target=cls.http.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown()
        cls.thread.join()
        cls.http.server_close()
        cls.temp.cleanup()

    def call(self, method, path, body=b"", headers=None):
        client = HTTPConnection("127.0.0.1", self.http.server_port, timeout=10)
        try:
            client.request(method, path, body, headers or {})
            response = client.getresponse()
            return response.status, response.headers, response.read()
        finally:
            client.close()

    def test_ui_elements_have_unique_ids(self):
        code, headers, content = self.call("GET", "/")
        self.assertEqual(code, 200)
        self.assertIn(self.token.encode(), content)
        ids = re.findall(rb'\bid="([^"]+)"', content)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertEqual(headers["Cross-Origin-Resource-Policy"], "same-origin")

    def test_player_supports_seeking(self):
        code, headers, body = self.call("GET", "/sample.mp4", headers={"Range": "bytes=200-399"})
        self.assertEqual(code, 206)
        self.assertEqual(headers["Content-Length"], "200")
        self.assertEqual(body, (ROOT / "web" / "sample.mp4").read_bytes()[200:400])
        self.assertEqual(self.call("GET", "/sample.mp4", headers={"Range": "bytes=99-5"})[0], 416)

    def test_local_restrictions(self):
        self.assertEqual(self.call("GET", "/", headers={"Host": "invalid.example"})[0], 403)
        self.assertEqual(self.call("POST", "/api/new", b"{}")[0], 403)
        self.assertEqual(self.call("GET", "/../studio/engine.py")[0], 404)
        self.assertEqual(self.call("GET", "/files/../.env")[0], 404)
        payload = json.dumps({"options": {}, "source": "file:///etc/hosts"}).encode()
        code, _, body = self.call("POST", "/api/new", payload, {"X-Kyma-Token": self.token})
        self.assertEqual(code, 400)
        self.assertIn("YouTube", json.loads(body)["error"])

    @patch("studio.webapp.search", return_value=[])
    def test_catalogue_is_opt_in(self, search):
        self.call("GET", "/")
        self.call("GET", "/api/projects")
        search.assert_not_called()
        payload = json.dumps({"query": "Κύμα", "artist": "Μουσική"}).encode()
        code, _, body = self.call("POST", "/api/search", payload, {"X-Kyma-Token": self.token})
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body), [])
        search.assert_called_once_with("Κύμα", "Μουσική")

    @patch("studio.webapp.import_url")
    def test_lyrics_page_is_explicit_and_needs_the_local_token(self, fetch):
        link = "https://lyrics.example/a-song"
        payload = json.dumps({"url": link}).encode()
        self.call("GET", "/")
        self.assertEqual(self.call("POST", "/api/lyrics-url", payload)[0], 403)
        fetch.assert_not_called()
        fetch.return_value = {
            "text": "Μια φορά\nOtra vez",
            "lines": 2,
            "words": 4,
            "host": "lyrics.example",
        }
        code, _, body = self.call("POST", "/api/lyrics-url", payload, {"X-Kyma-Token": self.token})
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body), fetch.return_value)
        fetch.assert_called_once_with(link)

    @patch(
        "studio.webapp.spotify.lookup",
        return_value={"artist": "Artist", "title": "Title", "duration": 12},
    )
    def test_spotify_is_opt_in_and_requires_token(self, lookup):
        body = json.dumps({"url": "spotify:track:4uLU6hMCjMI75M1A2tKUQC"}).encode()
        self.call("GET", "/")
        self.assertEqual(self.call("POST", "/api/spotify", body)[0], 403)
        lookup.assert_not_called()
        status, _, data = self.call("POST", "/api/spotify", body, {"X-Kyma-Token": self.token})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data)["title"], "Title")
        lookup.assert_called_once()

    def test_live_pcm_returns_flac_and_cleans_up(self):
        samples = np.arange(48000, dtype=np.float32) / 48000
        x = np.column_stack([0.6 * np.sin(samples * 2 * np.pi * f) for f in (196, 440)]).astype(
            "<f4"
        )
        headers = {
            "X-Kyma-Token": self.token,
            "X-Kyma-Sample-Rate": "48000",
            "X-Kyma-Channels": "2",
        }
        self.assertEqual(self.call("POST", "/api/recording", x.tobytes())[0], 403)
        self.assertEqual(self.call("POST", "/api/recording", b"1234", headers)[0], 400)
        self.assertEqual(
            self.call("POST", "/api/recording", x.tobytes(), {**headers, "X-Kyma-Channels": "9"})[
                0
            ],
            400,
        )
        code, h, body = self.call("POST", "/api/recording", x.tobytes(), headers)
        self.assertEqual((code, h["Content-Type"], body[:4]), (200, "audio/flac", b"fLaC"))
        with av.open(BytesIO(body)) as audio:
            stream = audio.streams.audio[0]
            self.assertEqual(stream.codec_context.sample_rate, 48000)
            self.assertEqual(len(stream.codec_context.layout.channels), 2)
            pcm = np.concatenate([frame.to_ndarray().ravel() for frame in audio.decode(stream)])
            np.testing.assert_allclose(pcm / float(2**31), x.ravel(), atol=2e-7)
        # The client may have finished reading while the server is still
        # exiting the temporary directory context.
        self.assertTrue(self.recorded.wait(5))
        self.assertFalse(any(self.folder.glob(".record-*")))


if __name__ == "__main__":
    unittest.main()
