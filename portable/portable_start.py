"""First-run portable tools and local project paths. Only Python's standard library is needed."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from zipfile import ZipFile

APP = Path(__file__).resolve().parent
DATA = APP.parent.parent
MANIFEST = APP / "wheels.lock"


def verified(path: Path, size: int, digest: str) -> bool:
    if not path.is_file() or path.stat().st_size != size:
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == digest


def fetch(entry: tuple[str, int, str], downloads: Path) -> Path:
    digest, size, url = entry
    if not url.startswith("https://files.pythonhosted.org/packages/") or not url.endswith(".whl"):
        raise ValueError("Invalid tool source")
    wheel = downloads / url.rsplit("/", 1)[1]
    if verified(wheel, size, digest):
        return wheel
    for attempt in range(3):
        try:
            with tempfile.TemporaryDirectory(dir=downloads) as tmp:
                part = Path(tmp) / "download"
                with urllib.request.urlopen(url, timeout=90) as response, part.open("wb") as stream:
                    while block := response.read(512 * 1024):
                        stream.write(block)
                        if stream.tell() > size:
                            raise ValueError(f"Oversized download for {wheel.name}")
                if not verified(part, size, digest):
                    raise OSError(f"SHA-256 check failed for {wheel.name}")
                os.replace(part, wheel)
                return wheel
        except OSError:
            if attempt == 2:
                raise
    raise AssertionError("unreachable")


def unpack(wheel: Path, target: Path) -> None:
    """Install importable files unchanged. Only Deno and the C++ DLLs need special paths."""
    with ZipFile(wheel) as archive:
        for member in archive.infolist():
            if member.is_dir():
                continue
            path = Path(member.filename)
            if path.is_absolute() or path.drive or ".." in path.parts:
                raise ValueError("Invalid path in tool archive")
            if path.parts[0].endswith(".data"):
                rest = path.parts[1:]
                if rest == ("scripts", "deno.exe") or (
                    wheel.name.startswith("msvc_runtime-")
                    and len(rest) == 2
                    and rest[0] == "data"
                    and path.suffix == ".dll"
                ):
                    path = Path("bin") / path.name
                else:
                    # Man pages, shell completions and duplicate development files.
                    continue
            out = target / path
            out.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as src, out.open("wb") as dst:
                shutil.copyfileobj(src, dst, 512 * 1024)


def prepare(data: Path, manifest: Path) -> Path:
    lock = manifest.read_bytes()
    version = hashlib.sha256(lock).hexdigest()[:12]
    tools = data / ("tools-" + version)
    if (tools / ".ready").is_file():
        return tools
    entries = [
        (digest, int(size), url)
        for digest, size, url in (line.split() for line in lock.decode("ascii").splitlines())
    ]
    size = sum(item[1] for item in entries)
    if shutil.disk_usage(data).free < size * 4:
        raise OSError("Free at least 1 GB on the drive containing Kyma.exe and try again.")
    downloads = data / ("downloads-" + version)
    downloads.mkdir(exist_ok=True)
    print(f"First run - downloading portable tools from PyPI ({size / 1e6:.0f} MB).")
    print("Keep this window open. The next launch uses the saved tools.")
    wheels = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [pool.submit(fetch, item, downloads) for item in entries]
        for future in as_completed(jobs):
            wheel = future.result()
            wheels.append(wheel)
            print(f"  {len(wheels):2d}/{len(entries)}  Verified {wheel.name.split('-')[0]}")
    print("Unpacking tools in KymaData...")
    with tempfile.TemporaryDirectory(dir=data, prefix=".setup-") as tmp:
        stage = Path(tmp) / "tools"
        for wheel in sorted(wheels):
            unpack(wheel, stage)
        if not (stage / "bin" / "deno.exe").is_file():
            raise OSError("Could not prepare Deno.")
        (stage / ".ready").write_text(version, encoding="ascii")
        try:
            stage.rename(tools)
        except FileExistsError:
            if not (tools / ".ready").is_file():
                raise
    # Delete only the individual verified files we stored in our own cache.
    for wheel in wheels:
        wheel.unlink(missing_ok=True)
    try:
        downloads.rmdir()
    except OSError:
        pass
    return tools


def configure(tools: Path, data: Path):
    bin_dir = tools / "bin"
    sys.path.insert(1, str(tools))
    os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")
    models = data / "Models"
    previous = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    previous_hf = Path(os.environ.get("HF_HOME", previous / "huggingface"))
    previous_hub = os.environ.get("HF_HUB_CACHE", previous_hf / "hub")
    # Avoid processor-pinning APIs that are missing on some virtual Windows systems.
    os.environ.setdefault("KMP_AFFINITY", "disabled")
    os.environ.update(
        {
            "KYMA_PORTABLE_MODELS": str(models),
            "KYMA_PREVIOUS_UVR": str(previous / "kyma"),
            "KYMA_PREVIOUS_HUB": str(previous_hub),
            "XDG_CACHE_HOME": str(models),
            "HF_HOME": str(models / "huggingface"),
            "HF_HUB_CACHE": str(models / "huggingface" / "hub"),
            "HF_HUB_DISABLE_SYMLINKS": "1",
            "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1",
            "HF_HUB_DISABLE_TELEMETRY": "1",
            "DENO_DIR": str(data / "Deno"),
            "DENO_NO_UPDATE_CHECK": "1",
        }
    )
    return os.add_dll_directory(str(bin_dir))


def smoke_test() -> None:
    import faster_whisper
    import onnxruntime
    import yt_dlp
    import yt_dlp_ejs

    from studio.media import ffmpeg

    print("Whisper", faster_whisper.__version__, "ONNX", onnxruntime.__version__)
    print("yt-dlp", yt_dlp.version.__version__, "EJS", yt_dlp_ejs.__name__)
    subprocess.run([shutil.which("deno"), "--version"], check=True)
    for option, name in (("-filters", b" ass "), ("-encoders", b" libx264 ")):
        if name not in subprocess.check_output([ffmpeg(), "-hide_banner", option]):
            raise RuntimeError(f"Missing FFmpeg component {name.decode().strip()}")
    print("All portable tools are ready.")


def main():
    import msvcrt

    # Concurrent launches must never unpack from or clean up the same wheel
    # cache at once. Windows releases the file lock if setup is interrupted.
    with (DATA / "setup.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise OSError("Kyma is already preparing the tools in another window.") from exc
        tools = prepare(DATA, MANIFEST)
    with configure(tools, DATA):
        if sys.argv[1:] == ["--check"]:
            smoke_test()
            return 0
        import karaoke

        args = sys.argv[1:] or ["--web"]
        return karaoke.main(["--output", str(DATA / "Videos"), *args])


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (KeyboardInterrupt, EOFError):
        sys.exit(130)
    except Exception as exc:  # noqa: BLE001  Keep first-run errors visible on double-click.
        print(f"\n{exc}", file=sys.stderr)
        if "karaoke" not in sys.modules:
            print("Check your connection and free disk space. Open Kyma.exe again to retry.")
        sys.exit(1)
