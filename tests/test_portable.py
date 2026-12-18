"""Verify Windows packaging without running foreign binaries in the unit suite."""

import hashlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from portable import portable_start
from studio import models
from studio.common import MODELS


class PortableTests(unittest.TestCase):
    def test_locked_sources(self):
        names = set()
        for line in (
            (Path(__file__).parents[1] / "portable" / "wheels.lock").read_text().splitlines()
        ):
            digest, size, url = line.split()
            self.assertRegex(digest, r"^[0-9a-f]{64}$")
            self.assertGreater(int(size), 0)
            self.assertTrue(url.startswith("https://files.pythonhosted.org/packages/"))
            self.assertTrue(url.endswith(("-any.whl", "-win_amd64.whl")))
            name = url.rsplit("/", 1)[1].split("-", 1)[0]
            self.assertNotIn(name, names)
            names.add(name)
        self.assertTrue(
            {
                "deno",
                "msvc_runtime",
                "onnxruntime",
                "imageio_ffmpeg",
                "faster_whisper",
                "yt_dlp_ejs",
            }.issubset(names)
        )

    def test_setup_survives_move_and_keeps_user_data(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder) / "KymaData"
            data.mkdir()
            (data / "Videos").mkdir()
            (data / "Videos" / "my song").write_bytes(b"private")
            manifest = data / "wheels.lock"
            payload = io.BytesIO()
            with ZipFile(payload, "w") as whl:
                whl.writestr("deno-2.0.data/scripts/deno.exe", b"fixture")
                whl.writestr("module/__init__.py", b"example")
            content = payload.getvalue()
            digest = hashlib.sha256(content).hexdigest()
            manifest.write_text(
                f"{digest} {len(content)} https://files.pythonhosted.org/packages/deno-local.whl\n"
            )
            with patch("urllib.request.urlopen", return_value=io.BytesIO(content)) as remote:
                tools = portable_start.prepare(data, manifest)
                self.assertEqual((tools / "bin" / "deno.exe").read_bytes(), b"fixture")
                self.assertEqual((tools / "module" / "__init__.py").read_bytes(), b"example")
                new = data.rename(Path(folder) / "Moved φάκελος")
                self.assertEqual(portable_start.prepare(new, new / manifest.name), new / tools.name)
                self.assertEqual((new / "Videos" / "my song").read_bytes(), b"private")
                remote.assert_called_once()

    def test_reject_unsafe_or_modified_tool(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            broken = root / "broken.whl"
            with ZipFile(broken, "w") as whl:
                whl.writestr("../outside", b"should never escape")
            with self.assertRaises(ValueError):
                portable_start.unpack(broken, root / "sandbox")
            self.assertFalse((root / "outside").exists())
            self.assertFalse(portable_start.verified(broken, broken.stat().st_size, "0" * 64))
            with self.assertRaises(ValueError):
                portable_start.fetch(("0" * 64, 1, "https://malicious.example/example.whl"), root)
            with (
                patch("urllib.request.urlopen", side_effect=lambda *a, **k: io.BytesIO(b"x")),
                self.assertRaises(OSError),
            ):
                portable_start.fetch(
                    ("0" * 64, 1, "https://files.pythonhosted.org/packages/example.whl"), root
                )
            self.assertFalse((root / "example.whl").exists())


class ModelTests(unittest.TestCase):
    def test_assets_and_sizes(self):
        self.assertEqual(set(MODELS), set(models.REPOS))
        self.assertEqual(set(MODELS), set(models.SIZES_MB))
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for name in (*models.FILES, "vocabulary.json"):
                (folder / name).write_bytes(b"fixture")
            self.assertTrue(models.ready("small", folder))
            self.assertFalse(models.ready("large-v3", folder))
            (folder / "preprocessor_config.json").write_text("{}")
            self.assertTrue(models.ready("large-v3", folder))
            (folder / "model.bin").write_bytes(b"")
            self.assertFalse(models.ready("large-v3", folder))

    @patch("huggingface_hub.snapshot_download", side_effect=AssertionError)
    def test_import_only_requested_weights_no_token_and_no_network(self, network):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old = root / "previous"
            old.mkdir()
            for item in (*models.FILES, "vocabulary.txt", "token", "unrelated.bin"):
                (old / item).write_bytes(b"fixture")
            env = {"KYMA_PORTABLE_MODELS": str(root / "Models"), "KYMA_PREVIOUS_HUB": str(old)}
            with (
                patch.dict(os.environ, env),
                patch("studio.models._snapshot", side_effect=[None, old]),
            ):
                path = models.model_folder("small", lambda *_: None)
                self.assertNotEqual(path, old)
                self.assertEqual(
                    {f.name for f in path.iterdir()}, {*models.FILES, "vocabulary.txt"}
                )
                self.assertEqual(models.cached("small"), path)
                self.assertTrue((old / "model.bin").exists())
            network.assert_not_called()
