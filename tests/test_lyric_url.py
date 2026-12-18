"""Local fixtures for a public page, direct text links and their network boundaries."""

import gzip
import json
import socket
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import karaoke
from studio.common import UserError
from studio.lyric_html import extract, prepare
from studio.lyric_url import MAX_BYTES, import_url, page_url
from studio.reference import parse

URL = "https://lyrics.example/track"
SAMPLE = """<html><title>Song, North x Singer B – lyrics</title>
<article><h1>A song</h1><button>Watch video</button>
<script>function unused(){return 'Ignore me'}</script>
<div id="konten"></div>
<p>North</p>
<p>Φως στο νερό<br>Τραγουδώ ξανά</p>
<p>Singer B<br/>Ένα κύμα<br>Πάμε μαζί</p>
<p>North (verse 1)</p>
<p>Όλα αλλάζουν<br>Όλα αλλάζουν<br>Singer B<br>Ένα κύμα<br>Πάμε μαζί</p>
<div id="konten"></div>
<p>More by this artist</p></article><footer>Privacy</footer></html>"""
EXPECTED = (
    "Φως στο νερό\nΤραγουδώ ξανά\nΈνα κύμα\nΠάμε μαζί\n"
    "Όλα αλλάζουν\nΌλα αλλάζουν\nΈνα κύμα\nΠάμε μαζί"
)


def response(body=b"", status=200, mime="text/html", **headers):
    result = Mock(status=status, headers={"Content-Type": mime, **headers})
    result.stream.return_value = [body]
    return result


class LyricPages(unittest.TestCase):
    def test_marked_verses_keep_all_choruses_without_names_or_navigation(self):
        text = extract(SAMPLE)
        self.assertEqual(text, EXPECTED)
        result = prepare(text, "lyrics.example")
        self.assertEqual(result["lines"], 8)
        self.assertEqual(result["words"], 17)

    def test_nested_containers_and_inline_markup(self):
        page = """
        <div id="lyrics"><div data-lyrics-container="true">
        [Verse 1: Artist]<br>Camino <b>junto</b> a <a href="/note">ti</a><br>Una canción &amp; un beso
        <span aria-hidden="true">Remove</span><span style="display: none">Hidden</span>
        <script>alert(1)</script><div class="advertisement">Ads</div></div></div>
        <div data-lyrics-container="true"><span class="lyric-line">Under the bridge</span>
        <span class="lyric-line">I sing to you</span></div>"""
        self.assertEqual(
            extract(page),
            "Camino junto a ti\nUna canción & un beso\nUnder the bridge\nI sing to you",
        )

    def test_preview_preserves_repeat_marks_without_counting_them_as_words(self):
        page = "<div class='lyrics'>Το φως<br>Πέφτει αργά (χ4)<br>Una vez<br>[x2]</div>"
        item = prepare(extract(page), "lyrics.example")
        self.assertEqual(item["text"], "Το φως\nΠέφτει αργά (χ4)\nUna vez\n[x2]")
        self.assertTrue(item["repeat_marks"])
        self.assertEqual(item["words"], 6)
        self.assertEqual([w.repeat for w in parse(item["text"])], [1, 1, 1, 4, 1, 2])

    def test_structured_data_but_no_arbitrary_javascript(self):
        item = {"@type": "MusicRecording", "lyrics": {"text": "We sing together\nA new day"}}
        raw = json.dumps({"@graph": [item]})
        self.assertEqual(
            extract(f'<script type="application/ld+json">{raw}</script>'), item["lyrics"]["text"]
        )
        for content in (
            f"<script>{raw}</script>",
            "<html><title>Lyrics</title><main>Sign in to see this song</main></html>",
            "<div class='lyrics' hidden>One long line<br>Another line</div>",
            "<nav>Verse one<br>Open now<br>Open again<br>Donate here</nav>",
            "<div>" * 180,
        ):
            with self.subTest(content=content[:18]), self.assertRaises(UserError):
                extract(content)

    def test_static_preformatted_or_article_lines(self):
        self.assertEqual(extract(f"<pre id='lyrics'>{EXPECTED}</pre>"), EXPECTED)
        self.assertEqual(
            extract("<article><p>" + EXPECTED.replace("\n", "<br>") + "</p></article>"), EXPECTED
        )

    @patch("studio.lyric_url._get")
    def test_direct_lyrics_keep_line_and_word_timestamps(self, get):
        text = "[00:01.20]<00:01.20>Hola <00:01.60>mundo\n[00:02.00]Otra vez"
        get.return_value = response(text.encode(), mime="text/plain; charset=UTF-8")
        item = import_url(URL + ".lrc?version=live#ignored")
        self.assertEqual(item["text"], text)
        self.assertEqual(parse(item["text"])[1].start, 1.6)
        self.assertNotIn("version", json.dumps(item))
        self.assertEqual(get.call_args.args[0], URL + ".lrc?version=live")
        get.return_value.close.assert_called_once()

    @patch("studio.lyric_url._get")
    def test_generic_download_requires_a_text_extension_and_valid_text(self, get):
        content = b"Hola mundo\nUna vez"
        get.return_value = response(content, mime="application/octet-stream")
        self.assertEqual(import_url(URL + ".LRC?version=1")["text"], content.decode())
        with self.assertRaises(UserError):
            import_url(URL + ".exe?filename=.lrc")
        get.return_value = response(b"abc\x00\nabc", mime="application/octet-stream")
        with self.assertRaises(UserError):
            import_url(URL + ".txt")

    @patch("studio.lyric_url._get")
    def test_gzip_and_greek_encoding(self, get):
        body = gzip.compress(SAMPLE.encode("cp1253"))
        get.return_value = response(
            body, mime="text/html; charset=windows-1253", **{"Content-Encoding": "gzip"}
        )
        self.assertEqual(import_url(URL)["text"], EXPECTED)

    @patch("studio.lyric_url._get")
    def test_bounded_input_and_errors(self, get):
        for mocked in (
            response(b"bad", 403),
            response(b"bad", mime="video/mp4"),
            response(b"bad", **{"Content-Length": str(MAX_BYTES + 1)}),
            response(b"0" * (MAX_BYTES + 1)),
            response(gzip.compress(b"x" * (MAX_BYTES + 1)), **{"Content-Encoding": "gzip"}),
            response(b"not a song\x00\nhello", mime="text/plain"),
            response(b"bad", **{"Content-Encoding": "gzip"}),
        ):
            get.return_value = mocked
            with self.assertRaises(UserError):
                import_url(URL)
            mocked.close.assert_called_once()

    @patch("studio.lyric_url.socket.getaddrinfo")
    def test_private_or_malformed_links_never_connect(self, dns):
        self.assertEqual(page_url(" lyrics.example/track#top "), URL)
        for value in (
            None,
            "",
            "localhost",
            "https://192.168.0.1",
            "https://[::1]/x",
            "file:///tmp/song",
            "https://127.0.0.1",
            "http://lyrics.example",
            "https://lyrics.example:88/tracks",
            "https://name:password@lyrics.example",
            "https://box.local",
            "https://host.internal/",
            "https://lyrics.example\\wrong",
            "https://lyrics.example/\nHeader",
        ):
            with self.subTest(value=value), self.assertRaises(UserError):
                import_url(value)
        dns.assert_not_called()

    @patch("studio.lyric_url.urllib3.HTTPSConnectionPool")
    @patch("studio.lyric_url.requests.utils.get_environ_proxies", return_value={})
    @patch("studio.lyric_url.socket.getaddrinfo")
    def test_public_ip_is_bound_and_all_redirect_addresses_rechecked(self, dns, proxies, pool):
        def records(*addresses):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443)) for ip in addresses]

        redirect = response(status=302, Location="https://elsewhere.example/redirected")
        connection = pool.return_value
        connection.urlopen.return_value = redirect
        for private in ("127.0.0.1", "169.254.169.254", "10.0.0.1", "::ffff:127.0.0.1", "ff02::1"):
            dns.side_effect = [records("93.184.216.34"), records("93.184.216.34", private)]
            with self.assertRaises(UserError):
                import_url(URL)
            self.assertEqual(pool.call_count, 1)
            self.assertEqual(pool.call_args.args[0], "93.184.216.34")
            self.assertEqual(pool.call_args.kwargs["server_hostname"], "lyrics.example")
            self.assertEqual(pool.call_args.kwargs["assert_hostname"], "lyrics.example")
            self.assertEqual(pool.call_args.kwargs["cert_reqs"], "CERT_REQUIRED")
            opts = connection.urlopen.call_args.kwargs
            self.assertFalse(opts["redirect"])
            self.assertNotIn("Cookie", opts["headers"])
            self.assertNotIn("Authorization", opts["headers"])
            pool.reset_mock()

    @patch("studio.lyric_url._get")
    def test_redirects_are_bounded_and_cannot_downgrade(self, get):
        get.side_effect = [response(status=301, Location="/moved"), response(SAMPLE.encode())]
        self.assertEqual(import_url(URL)["text"], EXPECTED)
        self.assertEqual(get.call_args.args[0], "https://lyrics.example/moved")
        get.side_effect = None
        get.return_value = response(status=301, Location="http://lyrics.example/moved")
        with self.assertRaises(UserError):
            import_url(URL)
        get.return_value = response(status=302, Location="/loop")
        with self.assertRaisesRegex(UserError, "redirects"):
            import_url(URL)

    @patch("studio.engine.create")
    @patch("studio.lyric_url.import_url")
    def test_cli_uses_imported_text_for_a_new_video(self, fetch, create):
        fetch.return_value = prepare(EXPECTED, "lyrics.example")
        create.return_value = SimpleNamespace(
            project={"language": "el"}, video=Path("karaoke.mp4"), folder=Path("sample")
        )
        with patch("builtins.print"):
            code = karaoke.main(
                ["https://youtu.be/abc_DEF-123", "--lyrics-url", URL, "--lang", "el"]
            )
        self.assertEqual(code, 0)
        fetch.assert_called_once_with(URL)
        ref = create.call_args.kwargs["reference"]
        self.assertEqual(ref.text, EXPECTED)
        self.assertFalse(ref.online)


if __name__ == "__main__":
    unittest.main()
