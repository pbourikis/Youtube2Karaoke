"""Local Whisper model discovery and first-run downloads with user-visible progress."""

from __future__ import annotations

import logging
import os
import shutil
import tempfile
from pathlib import Path

from .common import MODELS, Progress

# Set these before importing faster-whisper or huggingface_hub. Real files keep
# a portable Windows model folder movable without elevation or Developer Mode.
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
if os.name == "nt":
    # Use huggingface_hub's resumable HTTPS downloader. The optional Xet client
    # uses a separate TLS stack and can stall on some Windows certificate stores.
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS", "1")
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

SIZES_MB = {
    "tiny": 78,
    "base": 148,
    "small": 486,
    "medium": 1531,
    "large-v3-turbo": 1622,
    "large-v3": 3091,
}
REPOS = {name: "Systran/faster-whisper-" + name for name in MODELS}
REPOS["large-v3-turbo"] = "mobiuslabsgmbh/faster-whisper-large-v3-turbo"
FILES = ("config.json", "model.bin", "tokenizer.json")


def ready(name: str, folder: Path) -> bool:
    def present(path: Path) -> bool:
        return path.is_file() and path.stat().st_size > 0

    required = FILES
    if name.startswith("large-v3"):
        required = (*required, "preprocessor_config.json")
    return all(present(folder / f) for f in required) and any(
        present(folder / f) for f in ("vocabulary.txt", "vocabulary.json")
    )


def _snapshot(name: str, root: str | None = None) -> Path | None:
    from huggingface_hub import try_to_load_from_cache

    file = try_to_load_from_cache(REPOS[name], "model.bin", cache_dir=root)
    if isinstance(file, str) and ready(name, Path(file).parent):
        return Path(file).parent
    return None


def cached(name: str) -> Path | None:
    """Check only on-disk files, including earlier portable imports."""
    root = os.environ.get("KYMA_PORTABLE_MODELS")
    if root:
        folder = Path(root) / "Whisper" / name
        if ready(name, folder):
            return folder
    return _snapshot(name)


def _import_model(name: str, progress: Progress) -> Path | None:
    """Reuse a selected source-install model without copying tokens or symlinks."""
    root = os.environ.get("KYMA_PORTABLE_MODELS")
    hub = os.environ.get("KYMA_PREVIOUS_HUB")
    if not root or not hub:
        return None
    old = _snapshot(name, hub)
    if not old:
        return None
    dest = Path(root) / "Whisper" / name
    if dest.exists():
        return None
    progress(47, f"Copying your existing {name} model to the portable folder")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        stage = Path(tmp) / name
        stage.mkdir()
        for item in (*FILES, "preprocessor_config.json", "vocabulary.txt", "vocabulary.json"):
            if (old / item).is_file():
                shutil.copyfile(old / item, stage / item)
        if not ready(name, stage):
            return None
        stage.rename(dest)
    return dest


class _PublicDownload(logging.Filter):
    def filter(self, record):
        if record.getMessage().startswith(
            "Warning: You are sending unauthenticated requests to the HF Hub."
        ):
            record.msg = (
                "Downloading a public model. No account is needed. Download speed may vary."
            )
            record.args = ()
        return True


def model_folder(name: str, progress: Progress) -> Path:
    from huggingface_hub import snapshot_download
    from tqdm import tqdm

    folder = cached(name) or _import_model(name, progress)
    if folder:
        return folder

    expected = SIZES_MB[name]
    progress(47, f"Downloading Whisper · {name} · about {expected:,} MB")

    class DownloadProgress(tqdm):
        """Forward aggregate byte counts without printing overlapping terminal bars."""

        def __init__(self, *args, **kwargs):
            self.payload = kwargs.get("unit") == "B" and not kwargs.get("desc", "").startswith(
                "Downloading bytes"
            )
            self.received = kwargs.get("initial") or 0
            self.last = 0
            kwargs["disable"] = True
            super().__init__(*args, **kwargs)

        def update(self, n=1):
            if not self.payload:
                return
            self.received += n or 0
            mb = int(self.received / 1e6)
            if mb <= self.last:
                return
            self.last = mb
            progress(
                47 + 1.9 * min(1, mb / expected),
                f"Downloading Whisper · {name} · {mb:,} MB of about {expected:,} MB",
            )

    # Keep errors and rate-limit warnings intact. Only clarify the optional account notice.
    logger = logging.getLogger("huggingface_hub.utils._http")
    notice = _PublicDownload()
    logger.addFilter(notice)
    try:
        folder = Path(
            snapshot_download(
                REPOS[name],
                allow_patterns=[*FILES, "preprocessor_config.json", "vocabulary.*"],
                tqdm_class=DownloadProgress,
            )
        )
    finally:
        logger.removeFilter(notice)
    if not ready(name, folder):
        raise OSError("Some Whisper files are missing. Reconnect and try again.")
    return folder
