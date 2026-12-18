"""Pin every portable tool to a specific Windows wheel from PyPI, with a SHA-256 digest."""

from __future__ import annotations

import hashlib
import json
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


def entry(wheel: Path) -> str:
    name, version, *_ = wheel.name.split("-")
    url = f"https://pypi.org/pypi/{name}/{version}/json"
    with urllib.request.urlopen(url, timeout=30) as response:
        files = json.load(response)["urls"]
    item = next(f for f in files if f["filename"] == wheel.name)
    with wheel.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest != item["digests"]["sha256"] or item["yanked"]:
        raise ValueError(f"Unverified or withdrawn wheel: {wheel.name}")
    return f"{digest} {item['size']} {item['url']}\n"


if __name__ == "__main__":
    wheels = sorted(Path(sys.argv[1]).glob("*.whl"))
    if not wheels:
        raise SystemExit("Pass the folder with the resolved Windows wheels.")
    with ThreadPoolExecutor(5) as pool:
        rows = list(pool.map(entry, wheels))
    Path(__file__).with_name("wheels.lock").write_text(
        "".join(rows), encoding="ascii", newline="\n"
    )
