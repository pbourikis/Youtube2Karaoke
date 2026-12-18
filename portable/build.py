"""Build the portable Windows x64 executable on Windows or Linux. See portable/README.md."""

from __future__ import annotations

import argparse
import hashlib
import io
import os
import shutil
import subprocess
import tempfile
import urllib.request
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
PYTHON_URL = "https://www.python.org/ftp/python/3.13.17/python-3.13.17-embed-amd64.zip"
PYTHON_SHA256 = "9e35319bffedab8b36ad44d8f377cb4f1733bcec257a0b6d04d94f01486ddb38"


def payload(path: Path, python: bytes, go_root: Path):
    if hashlib.sha256(python).hexdigest() != PYTHON_SHA256:
        raise ValueError("Python archive failed verification")
    with ZipFile(path, "w") as out:

        def add(name: str, data: bytes):
            info = ZipInfo(name)
            info.compress_type = ZIP_DEFLATED
            out.writestr(info, data)

        with ZipFile(io.BytesIO(python)) as runtime:
            for name in sorted(runtime.namelist()):
                if name != "python313._pth":
                    add(name, runtime.read(name))
        add("python313._pth", b"python313.zip\n.\napp\n")
        add("GO-LICENSE.txt", (go_root / "LICENSE").read_bytes())
        for name in ("karaoke.py", "README.md"):
            add("app/" + name, (PROJECT / name).read_bytes())
        for name in ("wheels.lock", "portable_start.py"):
            add("app/" + name, (HERE / name).read_bytes())
        for pattern in (
            "studio/*.py",
            "assets/*.ttf",
            "assets/*.woff2",
            "assets/OFL.txt",
            "assets/demo.flac",
            "assets/demo.json",
            "web/*.html",
            "web/*.js",
            "web/*.css",
            "web/icon.svg",
            "web/poster.jpg",
            "web/sample.mp4",
        ):
            for resource in sorted(PROJECT.glob(pattern)):
                add("app/" + resource.relative_to(PROJECT).as_posix(), resource.read_bytes())


def build(out: Path, archive: Path | None):
    out.mkdir(parents=True, exist_ok=True)
    target = out.resolve() / "Kyma.exe"
    if archive:
        python = archive.read_bytes()
    else:
        with urllib.request.urlopen(PYTHON_URL, timeout=90) as response:
            python = response.read()
    go_root = Path(subprocess.check_output(["go", "env", "GOROOT"], text=True).strip())
    with tempfile.TemporaryDirectory() as folder:
        temp = Path(folder)
        payload(temp / "runtime.zip", python, go_root)
        # A fixed module path keeps random staging names out of Go's build
        # metadata. The launcher has no dependencies outside the standard library.
        (temp / "go.mod").write_text(
            "module github.com/pbourikis/Youtube2Karaoke/portable\n\ngo 1.24.0\n",
            encoding="ascii",
            newline="\n",
        )
        for name in ("launcher.go", "Kyma.ico", "kyma.rc"):
            shutil.copyfile(HERE / name, temp / name)
        windres = (
            os.environ.get("WINDRES") or shutil.which("x86_64-w64-mingw32-windres") or "windres"
        )
        cc = os.environ.get("CC") or shutil.which("x86_64-w64-mingw32-gcc") or "gcc"
        subprocess.run(
            [
                windres,
                "--preprocessor",
                cc,
                "--preprocessor-arg=-E",
                "--preprocessor-arg=-xc",
                "-F",
                "pe-x86-64",
                "kyma.rc",
                "-O",
                "coff",
                "-o",
                "icon_windows_amd64.syso",
            ],
            check=True,
            cwd=temp,
        )
        subprocess.run(
            [
                "go",
                "build",
                "-buildvcs=false",
                "-trimpath",
                "-ldflags=-s -w -buildid=",
                "-o",
                str(target),
                ".",
            ],
            cwd=temp,
            check=True,
            env={
                **os.environ,
                "GOOS": "windows",
                "GOARCH": "amd64",
                "CGO_ENABLED": "0",
                "GO111MODULE": "on",
                "GOWORK": "off",
                "GOPROXY": "off",
            },
        )
    checksum = hashlib.sha256(target.read_bytes()).hexdigest()
    (out / "SHA256SUMS.txt").write_text(
        f"{checksum}  {target.name}\n", encoding="ascii", newline="\n"
    )
    print(f"{target}  ({target.stat().st_size / 1e6:.1f} MB)\nSHA-256  {checksum}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--python-zip", type=Path, help="Local copy of the exact official embeddable ZIP"
    )
    parser.add_argument("--out", type=Path, default=PROJECT / "dist")
    args = parser.parse_args()
    build(args.out, args.python_zip)
