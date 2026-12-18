"""Network-free tests for metadata, source selection and CLI routing."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests

from karaoke import resolve_source
from studio import spotify
from studio.common import UserError

ID = "4uLU6hMCjMI75M1A2tKUQC"
URL = "https://open.spotify.com/track/" + ID
TRACK = {"title": "Όλα & Más", "artist": "Artist", "duration": 215, "url": URL}


def page(body):
    response = MagicMock(status_code=200)
    response.__enter__.return_value = response
    response.iter_content.return_value = [body.encode("utf-8")]
    return response


class TrackLinks(unittest.TestCase):
    def test_canonicalize(self):
        for value in (
            URL,
            URL + "?si=test#id",
            "open.spotify.com/intl-el/track/" + ID,
            "spotify:track:" + ID,
            "https://open.spotify.com/embed/track/" + ID,
        ):
            with self.subTest(value=value):
                self.assertEqual(spotify.spotify_url(value), URL)

    @patch("studio.spotify.requests.get")
    def test_deny_other_sources_before_network(self, get):
        for value in (
            "",
            "spotify:playlist:" + ID,
            URL.replace("track", "album"),
            URL.replace("track", "episode"),
            URL.replace("track", "playlist"),
            URL.replace("open.spotify.com", "open.spotify.com.evil.example"),
            URL.replace("open.spotify.com", "open.spotify.com@127.0.0.1"),
            URL.replace("open.spotify.com", "test@open.spotify.com"),
            URL.replace(".com", ".com:443"),
            "javascript:alert(1)",
            "file:///etc/hosts",
            URL[:-1],
            URL + "/../../redirect",
        ):
            with self.subTest(value=value), self.assertRaises(UserError):
                spotify.lookup(value)
        get.assert_not_called()

    @patch("studio.spotify.requests.get")
    def test_public_page(self, get):
        get.return_value = page(
            '<head><meta property="og:title" content="Όλα &amp; Más">'
            '<meta name="music:musician_description" content="Artist">'
            '<meta name="music:duration" content="215"/></head>'
            '<meta name="music:duration" content="900"/>'
        )
        self.assertEqual(spotify.lookup(URL + "?si=secret"), TRACK)
        self.assertEqual(get.call_args.args[0], URL)
        self.assertFalse(get.call_args.kwargs["allow_redirects"])
        self.assertNotIn("Authorization", get.call_args.kwargs["headers"])

    @patch("studio.spotify.requests.get")
    def test_fallbacks(self, get):
        get.return_value = page(
            '<meta property="og:title" content="Mar"><meta property="og:description" content="Jorge · Album · Song · 2000">'
        )
        self.assertEqual(spotify.lookup(URL)["artist"], "Jorge")
        embed = MagicMock(status_code=200, content=b"{}")
        embed.json.return_value = {"title": "Only the title"}
        get.side_effect = [requests.Timeout(), embed]
        self.assertEqual(
            spotify.lookup(URL),
            {"title": "Only the title", "artist": "", "duration": 0, "url": URL},
        )
        get.side_effect = requests.Timeout()
        with self.assertRaises(UserError):
            spotify.lookup(URL)

    @patch("yt_dlp.YoutubeDL")
    def test_only_safe_recorded_suggestions(self, downloader):
        client = downloader.return_value.__enter__.return_value
        first = {
            "id": "aaaaabbbbbb",
            "title": "Artist - Όλα & Más",
            "channel": "Artist - Topic",
            "duration": 216,
        }
        cover = {"id": "cccccdddddd", "title": "Artist - Όλα & Más (cover)", "duration": 316}
        client.extract_info.return_value = {
            "entries": [
                None,
                cover,
                dict(first, is_live=True, id="live0000000"),
                dict(first, id="../bad"),
                first,
                first,
            ]
        }
        rows = spotify.suggestions(TRACK["title"], TRACK["artist"], TRACK["duration"])
        self.assertEqual([x["title"] for x in rows], [first["title"], cover["title"]])
        self.assertEqual(rows[0]["url"], "https://www.youtube.com/watch?v=aaaaabbbbbb")
        self.assertFalse(client.extract_info.call_args.kwargs["download"])
        self.assertTrue(client.extract_info.call_args.args[0].startswith("ytsearch6:"))
        self.assertTrue(downloader.call_args.args[0]["extract_flat"])

    @patch("studio.spotify.suggestions")
    @patch("studio.spotify.lookup", return_value=TRACK)
    def test_explicit_audio_avoids_search(self, lookup, search):
        with tempfile.TemporaryDirectory() as folder:
            song = Path(folder) / "my own recording.wav"
            song.touch()
            source, title = resolve_source(URL, str(song))
            self.assertEqual(source, song.resolve())
            self.assertEqual(title, "Artist - Όλα & Más")
        source, _ = resolve_source("spotify:track:" + ID, "https://youtu.be/AAAAABBBBBB?list=foo")
        self.assertEqual(source, "https://www.youtube.com/watch?v=AAAAABBBBBB")
        self.assertEqual(lookup.call_count, 2)
        search.assert_not_called()
        with self.assertRaises(UserError):
            resolve_source(URL, "http://127.0.0.1")
        with self.assertRaises(UserError):
            resolve_source("https://youtu.be/AAAAABBBBBB", "other.wav")

    @patch("sys.stdin.isatty", return_value=True)
    @patch("builtins.input", return_value="1")
    @patch("studio.spotify.lookup", return_value=TRACK)
    @patch(
        "studio.spotify.suggestions",
        return_value=[
            {
                "title": "Song",
                "channel": "Artist",
                "duration": 215,
                "url": "https://youtu.be/AAAAABBBBBB",
            }
        ],
    )
    def test_cli_uses_chosen_recording(self, *_):
        source, title = resolve_source(URL)
        self.assertEqual(source, "https://www.youtube.com/watch?v=AAAAABBBBBB")
        self.assertEqual(title, "Artist - Όλα & Más")

    @patch("sys.stdin.isatty", return_value=True)
    @patch("builtins.input", return_value="https://youtu.be/AAAAABBBBBB")
    @patch("studio.spotify.lookup", return_value=TRACK)
    @patch("studio.spotify.suggestions", side_effect=UserError("Search unavailable"))
    def test_interactive_link_if_search_fails(self, *_):
        source, title = resolve_source(URL)
        self.assertEqual(source, "https://www.youtube.com/watch?v=AAAAABBBBBB")
        self.assertEqual(title, "Artist - Όλα & Más")
