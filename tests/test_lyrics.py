import json
import random
import unittest
from dataclasses import asdict
from unittest.mock import patch

import numpy as np

from studio.alignment import match, sync
from studio.catalog import _candidate, auto_search, search
from studio.common import ASSETS, UserError
from studio.lyrics import (
    Word,
    lrc,
    phrases,
    read_words,
    shifted,
    split_token,
    tidy_recognition,
)
from studio.recognize import tighten_silence
from studio.reference import key, parse, plain
from studio.stage import width


def speech(text):
    return [Word(t, i + 0.5, i + 1.0) for i, t in enumerate(text.split())]


class AlignmentTests(unittest.TestCase):
    def test_accents_case_and_punctuation(self):
        self.assertEqual(key("Κόσμος!"), key("ΚΟΣΜΟΣ"))
        self.assertEqual(key("CAN’T"), key("can't"))
        self.assertEqual(key("¡corazón!"), "corazon")
        heard = speech("αγαπη ΜΟΥ como estas")
        words, stats = sync("Αγάπη μου\n¿cómo estás?", heard, 6)
        self.assertEqual(stats["matches"], 4)
        self.assertEqual(words[0].text, "Αγάπη")
        self.assertEqual(words[3].text, "estás?")
        self.assertTrue(words[1].break_after)
        self.assertEqual([w.start for w in words], [w.start for w in heard])

    def test_repeated_choruses_with_insertions_and_deleted_words(self):
        text = "come back to me\nfar away\ncome back to me"
        heard = speech("come back me stray far away come back two me")
        words, info = sync(text, heard, 12)
        self.assertEqual([w.text for w in words], text.split())
        self.assertEqual(words[0].start, 0.5)
        self.assertEqual(words[6].start, 6.5)
        self.assertGreater(words[2].start, words[1].start)
        self.assertLess(words[2].start, words[3].start)
        self.assertEqual(info["estimated"], 2)

    def test_fragment_leaves_surrounding_timestamps_unchanged(self):
        raw = speech("antes brilla mi luna hoy después")
        corrected, stats = sync("brilla la luna hoy", raw, 9, partial=True)
        self.assertTrue(stats["partial"])
        self.assertEqual(raw[0], corrected[0])
        self.assertEqual(raw[-1], corrected[-1])
        self.assertEqual(
            [w.text for w in corrected], ["antes", "brilla", "la", "luna", "hoy", "después"]
        )
        with self.assertRaises(UserError):
            sync("unrelated fragment", raw, 9, partial=True)

    def test_chorus_repeat_mark_is_checked_against_the_performance(self):
        chorus = "sail away\ninto the sun"
        opening = chorus + "\nfind our way\n"
        text = opening + chorus + " (χ4)"
        sung = opening + "\n".join([chorus] * 3)
        raw = speech(sung)
        words, stats = sync(text, raw, 35)
        self.assertEqual(stats["repeats"], [[3, 4]])
        self.assertEqual([w.text for w in words], sung.split())
        self.assertEqual([w.start for w in words], [w.start for w in raw])
        self.assertEqual(sum(w.break_after for w in words), len(sung.splitlines()))

    def test_repeat_mark_never_adds_unsupported_lyrics(self):
        for mark in ("(x3)", "(Χ3)", "[3x]", "\n(× 3)"):
            for count in (1, 2, 3):
                with self.subTest(mark=mark, count=count):
                    text = "Start\nUna vez " + mark + "\nFinal"
                    raw = speech("Start " + "Una vez " * count + "Final")
                    words, stats = sync(text, raw, 12)
                    self.assertEqual(stats["repeats"], [[count, 3]])
                    self.assertEqual([w.text for w in words], [w.text for w in raw])
        words, _ = sync("Stay with me (x3)", [], 8)
        self.assertEqual([w.text for w in words], ["Stay", "with", "me"])
        self.assertEqual(plain(parse("Test X3 today\nHome (again)")), "Test X3 today\nHome (again)")

    def test_timed_lyrics_and_passages_do_not_grow_from_a_mark(self):
        raw = speech("We go We go")
        words, stats = sync("[00:00.50]We go (x2)", raw, 6)
        self.assertEqual([w.text for w in words], ["We", "go"])
        self.assertNotIn("repeats", stats)
        words, stats = sync("We go (x2)", raw, 6, partial=True)
        self.assertNotIn("repeats", stats)
        self.assertEqual(len(words), len(raw))

    def test_multiple_markers_do_not_use_the_next_verses_as_evidence(self):
        text = "Moon light (x3)\nOne more day\nMoon light (x2)\nEnd"
        raw = speech("Moon light One more day Moon light Moon light End")
        words, stats = sync(text, raw, 14)
        self.assertEqual(stats["repeats"], [[1, 3], [2, 2]])
        self.assertEqual([w.text for w in words], [w.text for w in raw])

    def test_misplaced_neighbour_does_not_swallow_earlier_or_later_choruses(self):
        for lyrics, transcript in (
            ("sing the word\nnow we fly (x3)", "sing the now we fly now we fly word now we fly"),
            (
                "hold tight\nnow we fly (x3)\nword at last",
                "hold tight now we fly word now we fly now we fly at last",
            ),
        ):
            with self.subTest(lyrics=lyrics):
                raw = speech(transcript)
                words, stats = sync(lyrics, raw, 20)
                self.assertEqual(stats["repeats"], [[3, 3]])
                self.assertEqual(
                    [w.start for w in words if w.text == "now"],
                    [w.start for w in raw if w.text == "now"],
                )

    def test_adjacent_marks_cannot_claim_the_same_repeat(self):
        for count in range(2, 7):
            raw = speech("now we fly " * count)
            words, stats = sync("now we fly (x3)\nnow we fly (x3)", raw, 22)
            self.assertEqual(sum(n for n, _ in stats["repeats"]), count)
            self.assertEqual([w.start for w in words], [w.start for w in raw])

    def test_force_callback_fills_missing_word(self):
        raw = speech("I hear music")
        result, info = sync("I hear the music", raw, 5, refine=lambda _c, _i: {2: (2.02, 2.38)})
        self.assertEqual(info["aligned"], 1)
        self.assertEqual(result[2].start, 2.02)
        self.assertEqual(result[2].end, 2.38)

    def test_silence_around_singer(self):
        audio = np.zeros(16000 * 10, dtype="f")
        audio[16000 * 2 : 16000 * 4] = 0.45
        audio[16000 * 7 : 16000 * 9] = 0.45
        words, stats = sync("summer evening two stars", [], 10, audio=audio)
        self.assertEqual(stats["estimated"], 4)
        self.assertGreater(words[0].start, 1.9)
        self.assertLess(words[-1].end, 9.1)
        self.assertTrue(all(not 4.1 < word.start < 6.9 for word in words))

    def test_long_instrumental_before_missing_word(self):
        audio = np.zeros(16000 * 10, dtype="f")
        audio[8000:16000] = 0.4
        audio[7 * 16000 : 9 * 16000] = 0.4
        raw = [Word("αρχή", 0.5, 1.05), Word("τέλος", 8.5, 9)]
        result, _ = sync("αρχή μέση τέλος", raw, 10, audio=audio)
        self.assertAlmostEqual(result[1].start, 7, delta=0.05)

    def test_timing_of_first_sung_syllable(self):
        voice = np.zeros(16000 * 6, dtype="f")
        voice[24000:32000] = 0.6
        voice[16000] = 0.7
        voice[64000:80000] = 0.65
        raw = [Word("αρχή", 0.9, 2.4), Word("τέλος", 3.7, 5.4)]
        result = tighten_silence(raw, voice)
        self.assertAlmostEqual(result[0].start, 1.50, delta=0.045)
        self.assertAlmostEqual(result[0].end, 2.0, delta=0.080)
        self.assertAlmostEqual(result[1].start, 4.0, delta=0.045)

    def test_word_reference_adjusts_to_longer_intro(self):
        text = "[00:02.00]<00:02.00>hold <00:02.50>my <00:03.00>hand<00:03.80>"
        heard = [Word("hold", 7, 7.4), Word("hand", 8, 8.7)]
        result, stats = sync(text, heard, 12)
        self.assertEqual(stats["shift"], 5)
        self.assertEqual(stats["timed"], 3)
        self.assertEqual([w.start for w in result], [7, 7.5, 8])
        self.assertEqual(result[-1].end, 8.8)

    def test_word_lrc_roundtrip(self):
        content = json.loads((ASSETS / "demo.json").read_text(encoding="utf-8"))
        original = read_words(content["words"], 24)
        lines = phrases(original, width)
        result, info = sync(lrc(lines), [], 24)
        self.assertEqual(info.get("timed"), len(original))
        self.assertEqual([w.text for w in original], [w.text for w in result])
        for a, b in zip(original, result):
            self.assertAlmostEqual(a.start, b.start, delta=0.006)

    def test_plain_tags_multiple_stamps_and_newlines(self):
        cues = parse("[ar:Artist]\n[offset:100]\n[00:10.20][00:30.10] Hola mundo\n[00:20]Adiós")
        self.assertEqual(plain(cues), "Hola mundo\nAdiós\nHola mundo")
        self.assertAlmostEqual(cues[0].start, 10.1)
        self.assertAlmostEqual(cues[2].start, 19.9)
        self.assertAlmostEqual(cues[3].start, 30)
        self.assertEqual(
            plain(parse("[Κουπλέ]\nΑπόψε πάμε\n[Chorus] Sing with me")), "Απόψε πάμε\nSing with me"
        )

    def test_invalid_times_rejected(self):
        for items in (
            [],
            [{"start": 0, "end": float("nan"), "text": "a"}],
            [{"start": -2, "end": 1, "text": "a"}],
            [{"start": 0, "end": 3, "text": "a"}, {"start": 2, "end": 3, "text": "b"}],
        ):
            with self.assertRaises(UserError):
                read_words(items, 10)
        with self.assertRaises(UserError):
            shifted(speech("test"), 3, 2)
        with self.assertRaises(UserError):
            parse("[chorus]\n")

    def test_whisper_fragments_and_layout(self):
        raw = [Word("Μόνο", 0.4, 0.4), Word("εσύ", 0.4, 1.3), Word("!", 1.3, 1.3)]
        out = tidy_recognition(raw, 3)
        self.assertEqual(len(out), 2)
        self.assertEqual(out[1].text, "εσύ!")
        self.assertGreaterEqual(out[1].start, out[0].end)
        line = split_token(
            "Θα τραγουδήσουμε πάλι μαζί στον ήλιο στην αμμουδιά και κάτω απ’ τα αστέρια", 0, 6
        )
        lines = phrases(line, width)
        self.assertGreater(len(lines), 1)
        self.assertEqual([w for group in lines for w in group], line)
        self.assertTrue(all(width(" ".join(w.text for w in group)) < 1600 for group in lines))

    def test_dense_words_share_the_same_rounded_boundary(self):
        heard = [Word("one", 0.2, 0.4), Word("two", 4.02, 4.04), Word("three", 4.05, 4.4)]
        words, _ = sync("one two three", heard, 5)
        self.assertEqual(words[1].end, words[2].start)
        self.assertEqual(read_words([asdict(w) for w in words], 5), words)

    def test_fuzz_no_dropped_or_overlapping_words(self):
        rng = random.Random(913)
        for _ in range(75):
            heard = speech(
                " ".join(rng.choices(["the", "song", "go", "la", "δεν"], k=rng.randint(1, 80)))
            )
            text = " ".join(
                rng.choices(
                    ["music", "la", "go", "sing", "the", "δεν", "más"], k=rng.randint(1, 90)
                )
            )
            duration = max(10, len(heard) + 1)
            result, _ = sync(text, heard, duration)
            self.assertEqual(text.split(), [w.text for w in result])
            self.assertEqual(len(read_words([asdict(w) for w in result], duration)), len(result))
            positions = list(match(parse(text), heard).pairs.values())
            self.assertEqual(positions, sorted(set(positions)))


class CatalogueTests(unittest.TestCase):
    def test_local_fixture_preserves_word_sync(self):
        data = {
            "id": 13,
            "trackName": "Kyma",
            "artistName": "Test",
            "duration": 50,
            "hasWordSync": True,
            "lyricsfile": """lines:
- text: Ένα κύμα
  start_ms: 4200
  end_ms: 5600
  words:
  - {text: 'Ένα ', start_ms: 4200}
  - {text: κύμα, start_ms: 4700}
""",
        }
        item = _candidate(data)
        self.assertEqual(item["text"], "Ένα κύμα")
        self.assertEqual(item["quality"], "word")
        self.assertAlmostEqual(parse(item["reference"])[1].start, 4.7)
        data["lyricsfile"] = "lines: &x [*x]"
        data["syncedLyrics"] = "[00:01.00]Ένα κύμα"
        self.assertEqual(_candidate(data)["quality"], "line")

    @patch("studio.catalog.requests.get")
    def test_search_only_sends_requested_metadata(self, http):
        http.return_value.json.return_value = [
            {"id": 1, "trackName": "test", "plainLyrics": "Hello world"}
        ]
        http.return_value.content = b"{}"
        items = search("test", "Someone")
        self.assertEqual(items[0]["text"], "Hello world")
        self.assertEqual(
            http.call_args.kwargs["params"], {"track_name": "test", "artist_name": "Someone"}
        )
        http.return_value.status_code = 429
        with self.assertRaises(UserError):
            search("test")

    @patch("studio.catalog.search")
    def test_automatic_rejects_mismatched_release(self, lookup):
        raw = speech("sail away forever")
        base = {
            "title": "Across the sea",
            "artist": "Kyma",
            "duration": 175,
            "quality": "plain",
            "text": "Other unrelated text",
        }
        lookup.return_value = [base]
        self.assertIsNone(auto_search("Kyma - Across the sea", 300, raw))
        lookup.return_value = [base, {**base, "text": "Sail away forever"}]
        self.assertEqual(
            auto_search("Kyma - Across the sea", 175, raw)["text"], "Sail away forever"
        )

    @patch("studio.catalog.search")
    def test_tagged_collaboration_uses_the_full_credit_before_the_lead(self, lookup):
        words = speech("sail away forever")
        result = {
            "title": "Across the sea",
            "artist": "Kyma",
            "duration": 175,
            "quality": "plain",
            "text": "Sail away forever",
        }
        lookup.side_effect = [[], [result]]
        self.assertIs(auto_search("Across the sea", 175, words, "Kyma/Sol"), result)
        self.assertEqual(
            [c.args for c in lookup.call_args_list],
            [("Across the sea", "Kyma/Sol"), ("Across the sea", "Kyma")],
        )
        lookup.side_effect = [[{**result, "artist": "Someone else"}]]
        self.assertIsNone(auto_search("Across the sea", 175, words, "Kyma/Sol"))
        lookup.reset_mock()
        lookup.side_effect = [[], [], [result]]
        self.assertIs(auto_search("Kyma, Sol - Across the sea", 175, words), result)
        self.assertEqual(
            [c.args for c in lookup.call_args_list],
            [
                ("Kyma, Sol - Across the sea",),
                ("Across the sea", "Kyma, Sol"),
                ("Across the sea", "Kyma"),
            ],
        )

    @patch("studio.catalog.search")
    def test_extra_video_intro_needs_consistent_timestamps(self, lookup):
        # Only one word survived in each line. An audio edit starts six seconds later.
        labels = ["αέρας", "φως", "κύμα", "άνεμος", "γη", "φεγγάρι", "νερό", "ήλιος"]
        heard = [Word(word, 6 + i * 5, 6.5 + i * 5) for i, word in enumerate(labels)]
        lines = [f"[00:{i * 5:02d}]{word} ταξίδι" for i, word in enumerate(labels)]
        base = {
            "title": "Μια νύχτα",
            "artist": "Kyma",
            "duration": 40,
            "quality": "line",
            "text": " ".join(word + " ταξίδι" for word in labels),
            "reference": "\n".join(lines),
        }
        lookup.return_value = [base]
        self.assertIs(auto_search("Μια νύχτα", 54, heard, "Kyma"), base)
        different = [Word(w.text, 6 + i * 6, 6.5 + i * 6) for i, w in enumerate(heard)]
        self.assertIsNone(auto_search("Μια νύχτα", 54, different, "Kyma"))
        self.assertIsNone(auto_search("Μια νύχτα", 54, [], "Kyma"))
        self.assertIsNone(auto_search("Μια νύχτα", 54, heard[:4], "Kyma"))
        lookup.return_value = [{**base, "quality": "plain"}]
        self.assertIsNone(auto_search("Μια νύχτα", 54, heard, "Kyma"))


if __name__ == "__main__":
    unittest.main()
