"""Offline audio/video integration tests. No model downloads or YouTube access."""

from __future__ import annotations

import json
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import av
import numpy as np

from studio import media
from studio.common import ASSETS, Options, UserError, project_folder, safe_stem
from studio.engine import TRACK, create, revise
from studio.lyrics import Word
from studio.separate import CORE, LENGTH, reconstruct, separate, spectrum
from studio.syncjob import Reference, realign
from studio.visual import ass_time, literal


def quiet(_percent, _msg):
    pass


class AudioTests(unittest.TestCase):
    def test_opt_in_lookup_uses_only_song_tags_and_respects_title_override(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            file = root / ".audio-no-extension"
            media.convert(
                "-i",
                ASSETS / "demo.flac",
                "-t",
                2,
                "-metadata",
                "title=Η θάλασσα",
                "-metadata",
                "artist=Kyma/Sol",
                "-metadata",
                "comment=never send",
                "-f",
                "flac",
                file,
            )
            heard = [Word("ένα", 0.5, 1), Word("κύμα", 1, 1.5)]
            item = {
                "id": 7,
                "title": "Η θάλασσα",
                "artist": "Kyma",
                "duration": 2,
                "quality": "plain",
                "text": "Ένα κύμα",
                "reference": "Ένα κύμα",
            }
            options = Options(vocals=100, height=720)
            online = Reference(online=True)
            with (
                patch("studio.recognize.transcribe", return_value=(heard, "el", 0.9)),
                patch("studio.catalog.search") as search,
                patch("studio.media.song_tags", wraps=media.song_tags) as tags,
                patch("studio.media.encode"),
            ):
                create(file, root, options, quiet, local_title="private")
                tags.assert_not_called()
                search.assert_not_called()
                search.return_value = []
                create(
                    file,
                    root,
                    Options(title="Override", vocals=100),
                    quiet,
                    local_title="private",
                    reference=online,
                )
                tags.assert_not_called()
                search.assert_called_once_with("Override")
                search.reset_mock()
                search.side_effect = [[], [item], [item]]
                output = create(
                    file,
                    root,
                    options,
                    quiet,
                    local_title="private",
                    reference=online,
                )
                tags.assert_called_once_with(file)
                self.assertEqual(output.project["title"], "private")
                self.assertEqual(output.project["alignment"]["lrclib_id"], 7)
                self.assertEqual(output.project["alignment"]["catalog_artist"], "Kyma")
                self.assertNotIn("never send", json.dumps(output.project))
                draft = realign(output.folder, online, quiet)
                self.assertEqual(draft["alignment"]["matches"], 2)
                self.assertEqual(
                    [c.args for c in search.call_args_list],
                    [
                        ("Η θάλασσα", "Kyma/Sol"),
                        ("Η θάλασσα", "Kyma"),
                        ("Η θάλασσα", "Kyma"),
                    ],
                )

    def test_missing_or_invalid_tags_fall_back_to_the_title(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / "upload"
            path.write_bytes(b"invalid input")
            self.assertIsNone(media.song_tags(path))
            media.convert(
                "-i",
                ASSETS / "demo.flac",
                "-t",
                0.5,
                "-map_metadata",
                -1,
                "-metadata",
                "title=By itself",
                "-f",
                "flac",
                path,
            )
            self.assertIsNone(media.song_tags(path))

    def test_analysis_synthesis_recovers_stereo(self):
        time = np.arange(LENGTH) / media.RATE
        src = np.array([0.7 * np.sin(time * 2 * np.pi * f) for f in (196, 440)], dtype="f").T
        restored = reconstruct(spectrum(src))
        self.assertEqual(restored.shape, src.shape)
        np.testing.assert_allclose(restored[500:-500], src[500:-500], atol=2e-5)

    @patch("onnxruntime.InferenceSession")
    @patch("studio.separate.model_file", return_value=Path("placeholder.onnx"))
    @patch("studio.separate.predict", side_effect=lambda tile, *_: tile * 0.8)
    def test_smooth_seams_preserve_alignment_and_gain(self, *_):
        rng = np.random.default_rng(42)
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            music, voice = folder / "music", folder / "voice"
            for samples in (500, CORE, CORE + 1, CORE * 3 + 123):
                with self.subTest(samples=samples):
                    src = rng.uniform(-0.45, 0.45, (samples, 2)).astype("f")
                    gain = separate(src, music, voice, 25, quiet)
                    self.assertEqual(gain, 1)
                    out = np.fromfile(music, "<f4").reshape(-1, 2)
                    isolated = np.fromfile(voice, "<f4").reshape(-1, 2)
                    np.testing.assert_allclose(out, 0.85 * src, atol=1e-6)
                    np.testing.assert_allclose(isolated, 0.20 * src, atol=1e-6)

    def test_safe_paths_and_text(self):
        self.assertEqual(ass_time(3661.999), "1:01:02.00")
        self.assertNotIn("{", literal(r"{\pos(10,20)}\N"))
        self.assertNotIn("\\", literal(r"\N"))
        self.assertEqual(safe_stem("A/B: C?"), "A_B_ C_")
        self.assertEqual(safe_stem("CON"), "Kyma")
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            self.assertNotEqual(project_folder(root, "ίδιο"), project_folder(root, "ίδιο"))
        with self.assertRaises(UserError):
            Options(offset=float("nan"))


class VideoTests(unittest.TestCase):
    def test_word_colour_and_revision(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "Έργα με κενά & símbolos"
            root.mkdir()
            source = root / "input.wav"
            t = np.arange(3 * media.RATE) / media.RATE
            signal = np.column_stack([np.sin(2 * np.pi * f * t) for f in (261.6, 392)])
            with wave.open(str(source), "wb") as stream:
                stream.setnchannels(2)
                stream.setsampwidth(2)
                stream.setframerate(media.RATE)
                stream.writeframes((signal * 8050).astype("<i2").tobytes())
            text = root / "timing.json"
            text.write_text(
                json.dumps(
                    {
                        "words": [
                            {"text": "Πάμε", "start": 0.50, "end": 1.00},
                            {"text": "junto", "start": 1.0, "end": 1.60},
                            {"text": "together", "start": 1.60, "end": 2.35, "break_after": True},
                            {"text": "ξανά", "start": 2.4, "end": 2.9},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            opts = Options(vocals=100, height=720, theme="violet")
            result = create(source, root, opts, quiet, lyrics=text)
            self.assertTrue(result.video.is_file())
            with av.open(str(result.video)) as container:
                v, a = container.streams.video[0], container.streams.audio[0]
                self.assertEqual((v.codec_context.width, v.codec_context.height), (1280, 720))
                self.assertEqual(v.codec_context.name, "h264")
                self.assertEqual(a.codec_context.name, "aac")
                self.assertEqual(a.codec_context.sample_rate, 44100)
                self.assertEqual(len(a.codec_context.layout.channels), 2)
                self.assertAlmostEqual(float(a.duration * a.time_base), 3, delta=0.035)
                centers = []
                frames = 0
                for index, frame in enumerate(container.decode(v)):
                    frames += 1
                    if index in (12, 15, 29, 30, 47, 48, 70):
                        # Top band of the yellow word highlight, above all glyphs.
                        pixels = frame.to_ndarray(format="rgb24")[283:294]
                        mask = (
                            (pixels[:, :, 0] > 208)
                            & (pixels[:, :, 1] > 185)
                            & (pixels[:, :, 2] < 145)
                        )
                        if index < 15:
                            self.assertLess(mask.sum(), 10)
                        else:
                            self.assertGreater(mask.sum(), 320)
                            centers.append(np.nonzero(mask)[1].mean())
                self.assertEqual(frames, 90)
                self.assertEqual(len(centers), 6)
                np.testing.assert_allclose(centers[::2], centers[1::2], atol=2)
                self.assertTrue(centers[0] < centers[2] < centers[4])
            saved = (result.folder / TRACK).read_bytes()
            with patch("studio.media.download", side_effect=AssertionError):
                changed = revise(result.folder, {"offset": 0.05, "theme": "ocean"}, quiet)
            self.assertEqual(changed.project["theme"], "ocean")
            self.assertEqual(changed.project["offset"], 0.05)
            self.assertEqual(saved, (result.folder / TRACK).read_bytes())
            with self.assertRaises(UserError):
                revise(result.folder, {"words": []}, quiet)
            self.assertTrue(changed.video.is_file())


if __name__ == "__main__":
    unittest.main()
