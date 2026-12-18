"""Test gap detection and second-pass timestamps without downloading a model."""

import json
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from studio.common import Options, UserError
from studio.lyrics import Word
from studio.recognize import SR, missed_vocals, recover, transcribe
from studio.syncjob import Reference, realign, review_gaps


def segment(text, start=0.5, spacing=0.6, confidence=0.9):
    tokens = [
        SimpleNamespace(
            word=word,
            start=start + i * spacing,
            end=start + (i + 1) * spacing,
            probability=confidence,
        )
        for i, word in enumerate(text.split())
    ]
    return SimpleNamespace(
        text=text,
        words=tokens,
        end=tokens[-1].end,
        no_speech_prob=0.05,
        avg_logprob=-0.2,
    )


def no_progress(*_):
    pass


class RecognitionTests(unittest.TestCase):
    def test_only_checks_sustained_activity_outside_recognized_speech(self):
        audio = np.zeros(74 * SR, dtype="f")
        audio[SR : SR * 3] = 0.6
        audio[SR * 10 : SR * 42] = 0.7
        audio[SR * 50 : SR * 55] = 0.7
        audio[SR * 60 : SR * 74] = 0.02
        words = [Word("go", 10, 11), Word("on", 41, 42)]
        clips = [0, 9, 10, 42, 50, 55, 60, 74]
        self.assertEqual(missed_vocals(audio, clips, words), [(11, 26), (26, 41)])
        self.assertEqual(missed_vocals(audio[:SR], [0, 1], []), [])

    def test_keep_existing_words_and_discard_context(self):
        audio = np.ones(10 * SR, dtype="f")
        words = [Word("before", 0.1, 1), Word("after", 9, 9.5)]
        model = Mock()
        model.transcribe.return_value = (
            [segment("before", 0, 0.35), segment("και το φως", 1.0), segment("after", 8.6, 0.3)],
            None,
        )
        result = recover(model, audio, "el", [0, 10], words, no_progress)
        self.assertEqual(result[0], words[0])
        self.assertEqual(result[-1], words[-1])
        self.assertEqual([w.text for w in result[1:-1]], ["και", "το", "φως"])
        self.assertAlmostEqual(result[1].start, 1.5)
        model.transcribe.assert_called_once()

    def test_scaled_analysis_uses_original_clock(self):
        audio = np.ones(16 * SR, dtype="f")
        before = audio.copy()
        model = Mock()
        model.transcribe.side_effect = [
            ([segment("Υπότιτλοι AUTHORWAVE")], None),
            ([segment("tres nuevas palabras", 2, 1)], None),
        ]
        result = recover(model, audio, "es", [4, 15], [], no_progress)
        self.assertEqual(model.transcribe.call_count, 2)
        self.assertAlmostEqual(result[0].start, 3.5 + 2 * 0.84)
        self.assertAlmostEqual(result[-1].end, 3.5 + 5 * 0.84)
        self.assertEqual(model.transcribe.call_args.kwargs["language"], "es")
        np.testing.assert_array_equal(audio, before)

    def test_reject_credits_low_confidence_and_repetition(self):
        audio = np.ones(SR * 9, dtype="f")
        for example in (
            segment("♪"),
            segment("Υπότιτλοι AUTHORWAVE"),
            segment("music"),
            segment("Thank you"),
            segment("yes no " * 7),
            segment("three quiet words", confidence=0.1),
        ):
            with self.subTest(text=example.text):
                model = Mock()
                model.transcribe.return_value = ([example], None)
                self.assertEqual(recover(model, audio, "en", [0, 9], [], no_progress), [])

    @patch("studio.recognize.load_model")
    def test_recover_when_the_whole_transcript_was_a_tag(self, loader):
        audio = np.ones(12 * SR, dtype="f")
        model = loader.return_value
        model.detect_language.return_value = (None, None, [("el", 0.83), ("en", 0.1)])
        model.transcribe.side_effect = [
            ([segment("Υπότιτλοι AUTHORWAVE")], None),
            ([segment("λέξεις στο φως")], None),
        ]
        words, language, confidence = transcribe(audio, 12, Options(), no_progress)
        self.assertEqual((language, confidence), ("el", 0.83))
        self.assertEqual([w.text for w in words], ["λέξεις", "στο", "φως"])

    @patch("studio.recognize.load_model")
    def test_original_mix_does_not_trigger_retries_from_instruments(self, loader):
        audio = np.ones(12 * SR, dtype="f")
        loader.return_value.transcribe.return_value = ([segment("♪")], None)
        opts = Options(vocals=100, language="en")
        self.assertEqual(transcribe(audio, 12, opts, no_progress, True)[0], [])
        loader.return_value.transcribe.assert_called_once()
        with self.assertRaises(UserError):
            transcribe(audio, 12, opts, no_progress)


class GapEditorTests(unittest.TestCase):
    def test_only_report_missing_isolated_vocals(self):
        audio = np.ones(SR * 45, dtype="f")
        words = [Word("start", 0, 1), Word("end", 43, 44)]
        stats = {}
        review_gaps(words, audio, Options(), stats)
        self.assertEqual(stats["gaps"], [[1, 43]])
        for sample, options in (
            (audio, Options(vocals=100)),
            (audio * 0, Options()),
            (None, Options()),
        ):
            review_gaps(words, sample, options, stats)
            self.assertNotIn("gaps", stats)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.words = [asdict(Word("first", 1, 2)), asdict(Word("last", 10, 11))]
        self.saved = self.folder / "lyrics.json"
        self.saved.write_text(
            json.dumps({"language": "es", "title": "Test", "duration": 11, "words": self.words}),
            encoding="utf-8",
        )
        (self.folder / "voice.flac").touch()
        mock = patch("studio.media.convert", return_value=np.ones(SR * 11, dtype="<f4").tobytes())
        mock.start()
        self.addCleanup(mock.stop)

    @patch("studio.syncjob.refine", return_value={0: (0.2, 0.7)})
    def test_fit_gap_on_its_own_clock_keeping_surrounding_edits(self, refine):
        original = self.saved.read_bytes()
        self.words[0]["text"] = "Edited"
        result = realign(
            self.folder, Reference("canta conmigo"), no_progress, self.words, gap=[2, 10]
        )
        self.assertEqual(len(refine.call_args.args[0]), SR * 8)
        words = result["words"]
        self.assertEqual((words[0], words[-1]), tuple(self.words))
        self.assertEqual([w["text"] for w in words[1:3]], ["canta", "conmigo"])
        self.assertEqual(words[1]["start"], 2.2)
        self.assertLessEqual(words[1]["end"], words[2]["start"])
        self.assertLessEqual(words[2]["end"], 10)
        self.assertEqual(result["alignment"]["aligned"], 1)
        self.assertEqual(result["alignment"]["estimated"], 1)
        self.assertEqual(original, self.saved.read_bytes())

    @patch("studio.syncjob.refine", side_effect=AssertionError)
    def test_invalid_gap_or_reference_never_overwrites_a_word(self, refine):
        for gap in ([-1, 5], [0, 12], [10, 10], [1.5, 9], [2, 10.1], ["a", 4], [True, 6], []):
            with self.subTest(gap=gap), self.assertRaises(UserError):
                realign(self.folder, Reference("hola"), no_progress, self.words, gap=gap)
        for reference in (Reference("[00:01]Canta"), Reference(online=True)):
            with self.assertRaises(UserError):
                realign(self.folder, reference, no_progress, self.words, gap=[2, 10])
        refine.assert_not_called()
