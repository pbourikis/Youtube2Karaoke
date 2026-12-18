"""Only the remote metadata lookup is substituted. yt-dlp downloads a local audio stream."""

import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from yt_dlp.extractor.youtube import YoutubeIE

from studio.common import ASSETS, UserError
from studio.media import decode, download, youtube_url

ID = "abc_DEF-123"
URL = "https://www.youtube.com/watch?v=" + ID


class YouTubeTests(unittest.TestCase):
    def test_allowed_urls(self):
        for value in (
            URL,
            URL + "&list=ignored",
            "https://youtu.be/" + ID + "?si=42",
            "youtube.com/shorts/" + ID,
            "https://music.youtube.com/watch?v=" + ID,
            "https://m.youtube.com/watch?v=" + ID,
            "youtube-nocookie.com/embed/" + ID,
        ):
            with self.subTest(value=value):
                self.assertEqual(youtube_url(value), URL)

    def test_reject_unsafe_and_playlist_urls(self):
        for value in (
            "",
            "file:///etc/hosts",
            "https://youtube.com@invalid.com/watch?v=" + ID,
            "https://youtube.com.evil.example/watch?v=" + ID,
            "https://youtube.com:8080/watch?v=" + ID,
            "https://www.youtube.com/playlist?list=" + ID,
            "https://youtu.be/abcd",
            "http://127.0.0.1/watch?v=" + ID,
        ):
            with self.subTest(value=value), self.assertRaises(UserError):
                youtube_url(value)

    def test_actual_download_with_local_fixture(self):
        content = (ASSETS / "demo.flac").read_bytes()
        requested = []

        class Audio(BaseHTTPRequestHandler):
            def do_GET(self):
                requested.append(self.path)
                self.send_response(200)
                self.send_header("Content-Type", "audio/flac")
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)

            def log_message(self, fmt, *args):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Audio) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{server.server_port}"
            formats = [
                {
                    "format_id": tag,
                    "url": base + "/" + tag,
                    "ext": "flac",
                    "vcodec": "none",
                    "acodec": "flac",
                    "abr": bitrate,
                }
                for tag, bitrate in [("low", 64), ("high", 320)]
            ]
            response = {"id": ID, "title": "Τεστ — música", "duration": 24, "formats": formats}
            try:
                with (
                    tempfile.TemporaryDirectory() as name,
                    patch.object(YoutubeIE, "_real_extract", return_value=response) as mock,
                ):
                    folder = Path(name)
                    calls = []
                    file, title = download(
                        "https://youtu.be/" + ID + "?list=x",
                        folder,
                        lambda p, _msg: calls.append(p),
                    )
                    self.assertEqual(mock.call_args.args[-1], URL)
                    self.assertEqual(requested, ["/high"])
                    self.assertEqual(title, "Τεστ — música")
                    self.assertEqual(content, file.read_bytes())
                    self.assertGreater(max(calls), 9)
                    mix = decode(file, folder / "test.f32")
                    self.assertEqual(mix.shape, (24 * 44100, 2))
                    mix._mmap.close()
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main()
