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
        print("Χρειάζεται Python 3.11 ή νεότερη 64-bit. Προτείνεται η 3.12.")
        return 2
    os.environ.setdefault("PYTHONUTF8", "1")
    if not PYTHON.is_file():
        print("Δημιουργία τοπικού περιβάλλοντος Python…", flush=True)
        venv.EnvBuilder(with_pip=True).create(ENV)
    fingerprint = hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest()
    update = "--update" in sys.argv[1:]
    if update or not MARKER.is_file() or MARKER.read_text().strip() != fingerprint:
        print("Εγκατάσταση εργαλείων για το Κύμα. Η πρώτη φορά χρειάζεται σύνδεση.", flush=True)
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
            f"Η εγκατάσταση ή η εκκίνηση διακόπηκε.\n{exc}\n"
            "Έλεγξε τη σύνδεση και την έκδοση Python. Δες το README.md."
        )
        sys.exit(1)
