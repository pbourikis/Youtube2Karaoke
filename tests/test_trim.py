"""Verify non-destructive edge trimming and a single timeline for lyrics and audio."""

import json
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import numpy as np

from studio.alignment import sync
from studio.common import Options, UserError
from studio.engine import TRACK, create, revise
from studio.lyrics import Word
from studio.media import RATE, trim_bounds
from studio.syncjob import Reference, realign


def no_progress(*_):
    pass


def tone(length: int) -> np.ndarray:
    t = np.arange(length) / RATE
    # Inverting one channel must not cancel the sound when checking for silence.
    values = np.sin(t * 2 * np.pi * 315) * 0.6
    return np.column_stack((values, -values)).astype("f")


def quiet(length: int) -> np.ndarray:
    return np.zeros((length, 2), dtype="f")


class TrimTests(unittest.TestCase):
    def test_silence_only(self):
        song = np.vstack(
            (quiet(RATE * 2), tone(RATE), quiet(RATE * 5), tone(RATE), quiet(2 * RATE))
        )
        original = song.copy()
        for smart in (False, True):
            a, b = trim_bounds(song, smart=smart)
            self.assertEqual((a, b), (int(1.75 * RATE), int(9.25 * RATE)))
            np.testing.assert_array_equal(song, original)
            np.testing.assert_array_equal(
                song[a:b][int(1.25 * RATE) : int(6.25 * RATE)], quiet(5 * RATE)
            )

    def test_musical_edges(self):
        fade = tone(RATE * 3)
        fade[:, 0] = 0
        fade[:, 1] *= np.linspace(0, 0.02, len(fade))
        for song in (
            fade,
            fade[::-1],
            quiet(RATE * 4),
            tone(200),
            np.vstack((quiet(RATE // 2), tone(RATE), quiet(RATE // 2))),
        ):
            self.assertEqual(trim_bounds(song), (0, len(song)))
        with self.assertRaises(UserError):
            trim_bounds(np.full((RATE, 2), np.nan, dtype="f"))

    def test_only_smart_mode_drops_isolated_edge_noises(self):
        core = tone(9 * RATE)
        sound = tone(RATE // 5)
        part = np.vstack((quiet(3 * RATE), sound, quiet(RATE), sound, quiet(5 * RATE)))
        song = np.vstack((core, part))
        self.assertEqual(trim_bounds(song)[1], len(song) - round(4.75 * RATE))
        self.assertEqual(trim_bounds(song, smart=True), (0, len(core) + RATE // 4))
        self.assertEqual(trim_bounds(song[::-1], smart=True), (len(part) - RATE // 4, len(song)))
        substantial = np.vstack((core, quiet(3 * RATE), tone(3 * RATE)))
        self.assertEqual(trim_bounds(substantial, smart=True), (0, len(substantial)))
        with self.assertRaises(UserError):
            Options(trim="all")

    def test_timed_text_respects_trim(self):
        result, stats = sync("[00:02.30]one two", [], 3, trimmed_start=1.75)
        self.assertAlmostEqual(result[0].start, 0.55)
        self.assertEqual(stats["shift"], -1.75)

    def test_audio_and_json_rebased_once(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            source = folder / "song.wav"
            x = np.vstack((quiet(RATE), tone(2 * RATE), quiet(RATE)))
            with wave.open(str(source), "wb") as stream:
                stream.setparams((2, 2, RATE, 0, "NONE", ""))
                stream.writeframes((x * 32768).astype("<i2").tobytes())
            before = source.read_bytes()
            timed = folder / "reference.json"
            timed.write_text(
                json.dumps(
                    [
                        {"text": "start", "start": 1.1, "end": 1.4},
                        {"text": "end", "start": 2.5, "end": 2.9},
                    ]
                )
            )
            result = create(
                source,
                folder,
                Options(vocals=100, trim="silence", height=720),
                no_progress,
                lyrics=timed,
            )
            self.assertEqual(result.project["duration"], 2.5)
            self.assertAlmostEqual(result.project["words"][0]["start"], 0.35)
            self.assertAlmostEqual(result.project["words"][1]["end"], 2.15)
            self.assertEqual(
                result.project["trim"], {"leading": 0.75, "trailing": 0.75, "mode": "silence"}
            )
            self.assertEqual(source.read_bytes(), before)
            audio = (result.folder / TRACK).read_bytes()
            second = revise(result.folder, {"theme": "ocean"}, no_progress)
            self.assertEqual(second.project["trim"], result.project["trim"])
            self.assertEqual(second.project["words"][0]["start"], 0.35)
            self.assertEqual((second.folder / TRACK).read_bytes(), audio)
            with self.assertRaisesRegex(UserError, "no saved vocal"):
                realign(result.folder, Reference(), no_progress, retry=Options(model="tiny"))

    def test_retry_uses_the_saved_voice_and_previews_without_saving(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            lyrics = folder / "lyrics.json"
            lyrics.write_text(
                json.dumps(
                    {
                        "duration": 3,
                        "title": "Test",
                        "language": "en",
                        "model": "small",
                        "words": [{"text": "before", "start": 1, "end": 2}],
                    }
                )
            )
            (folder / "voice.flac").touch()
            saved = lyrics.read_bytes()
            opts = Options(language="el", model="large-v3")
            with (
                patch("studio.media.convert", return_value=np.zeros(16000, dtype="<f4").tobytes()),
                patch(
                    "studio.recognize.transcribe", return_value=([Word("Φως", 1, 2)], "el", None)
                ) as model,
                patch("studio.media.download", side_effect=AssertionError),
            ):
                draft = realign(folder, Reference("ΦΩΣ"), no_progress, retry=opts)
                self.assertEqual(model.call_args.args[2], opts)
                self.assertTrue(model.call_args.args[0].flags.writeable)
                self.assertEqual(draft["recognition"]["model"], "large-v3")
                self.assertEqual(draft["words"][0]["text"], "ΦΩΣ")
                self.assertEqual(draft["words"][0]["start"], 1)
                self.assertEqual(lyrics.read_bytes(), saved)
                new = realign(folder, Reference("Φως!"), no_progress, previous=draft["recognition"])
                self.assertEqual(new["alignment"]["matches"], 1)
                model.assert_called_once()
