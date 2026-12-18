#!/usr/bin/env python3
"""Bootstrap Kyma in its own virtual environment, then launch the local app."""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ENV = ROOT / ".venv"
PYTHON = ENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
REQUIREMENTS = ROOT / "requirements.txt"
MARKER = ENV / ".installed"


def main() -> int:
    if sys.version_info < (3, 11) or sys.maxsize < 2**32:
        print("Use 64-bit Python 3.11 or newer. We recommend 3.12 or 3.13.")
        return 2
    os.environ.setdefault("PYTHONUTF8", "1")
    if not PYTHON.is_file():
        print("Creating a private Python environment…", flush=True)
        venv.EnvBuilder(with_pip=True).create(ENV)
    fingerprint = hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest()
    update = "--update" in sys.argv[1:]
    if update or not MARKER.is_file() or MARKER.read_text().strip() != fingerprint:
        print("Preparing Kyma. The first run needs an internet connection.", flush=True)
        subprocess.run([str(PYTHON), "-m", "pip", "install", "--upgrade", "pip"], check=True)
        subprocess.run(
            [str(PYTHON), "-m", "pip", "install", "--upgrade", "-r", str(REQUIREMENTS)], check=True
        )
        subprocess.run([str(PYTHON), "-m", "pip", "check"], check=True)
        MARKER.write_text(fingerprint, encoding="ascii")
    args = [arg for arg in sys.argv[1:] if arg != "--update"] or ["--web"]
    return subprocess.call([str(PYTHON), "-X", "utf8", str(ROOT / "karaoke.py"), *args])


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except (OSError, subprocess.CalledProcessError) as exc:
        print(
            f"Kyma could not start.\n{exc}\n"
            "Check your internet connection and Python version. See README.md for help."
        )
        sys.exit(1)
