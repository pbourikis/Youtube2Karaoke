"""Loopback-only UI, no external web server or remote speech API."""

from __future__ import annotations

import hashlib
import json
import mimetypes
import re
import secrets
import tempfile
import threading
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, urlsplit

from .catalog import search
from .common import ASSETS, ROOT, Options, UserError
from .engine import GUIDE, LRC, PROJECT, TRACK, VIDEO, create, revise
from .lyrics import read_json
from .media import youtube_url
from .syncjob import Reference, realign

STATIC = {
    "/" + name: ROOT / "web" / name
    for name in ("app.js", "style.css", "poster.jpg", "sample.mp4", "icon.svg")
}
STATIC["/Inter.woff2"] = ASSETS / "Inter.woff2"
ALLOWED = {VIDEO, PROJECT, TRACK, LRC}
MAX_BODY = 2 * 1024**3
MAX_JSON = 8 * 1024**2


def project_id(folder: Path) -> str:
    return hashlib.sha256(folder.name.encode("utf-8")).hexdigest()[:20]


def valid_project(folder: Path) -> bool:
    return (
        not folder.name.startswith(".")
        and not folder.is_symlink()
        and folder.is_dir()
        and all((folder / f).is_file() and not (folder / f).is_symlink() for f in ALLOWED)
    )


class Studio:
    def __init__(self, parent: Path):
        self.parent = parent.expanduser().resolve()
        self.parent.mkdir(parents=True, exist_ok=True)
        self.token = secrets.token_urlsafe(32)
        self.lock = threading.Lock()
        self.cancel = threading.Event()
        self.status = {"state": "idle"}

    def project(self, key: str) -> Path:
        for folder in self.parent.iterdir():
            if project_id(folder) == key and valid_project(folder):
                return folder
        raise UserError("Δεν βρέθηκε το έργο σε αυτόν τον φάκελο.")

    def projects(self) -> list:
        rows = []
        for folder in self.parent.iterdir():
            if not valid_project(folder):
                continue
            try:
                data = read_json(folder / PROJECT)
                rows.append(
                    {
                        "id": project_id(folder),
                        "title": str(data["title"]),
                        "name": folder.name,
                        "duration": data["duration"],
                        "updated": (folder / VIDEO).stat().st_mtime,
                    }
                )
            except (UserError, KeyError, TypeError, OSError):
                continue
        return sorted(rows, key=lambda row: row["updated"], reverse=True)

    def update(self, percent, message):
        if self.cancel.is_set() and percent < 100:
            raise UserError("Η δημιουργία ακυρώθηκε.")
        with self.lock:
            self.status.update(percent=min(99, percent), message=message)

    def run(self, action, upload=None, preview_id=None):
        with self.lock:
            if self.status["state"] == "running":
                raise UserError("Μια εργασία βρίσκεται ήδη σε εξέλιξη.")
            self.cancel.clear()
            self.status = {"state": "running", "percent": 0, "message": "Προετοιμασία"}

        def worker():
            try:
                result = action(self.update)
                if preview_id is not None:
                    status = {"state": "aligned", "id": preview_id, "changes": result}
                else:
                    status = {
                        "state": "done",
                        "id": project_id(result.folder),
                        "percent": 100,
                        "message": "Το βίντεο είναι έτοιμο.",
                    }
            except Exception as error:  # noqa: BLE001  Keep the worker boundary visible to the UI.
                if not isinstance(error, UserError):
                    traceback.print_exc()
                reason = (
                    str(error)
                    if isinstance(error, (UserError, OSError, ValueError))
                    else f"Η επεξεργασία απέτυχε. {str(error)[:300]}"
                )
                status = {"state": "error", "message": reason}
            finally:
                if upload is not None:
                    try:
                        upload.unlink(missing_ok=True)
                    except OSError:
                        traceback.print_exc()
            with self.lock:
                self.status = status

        threading.Thread(target=worker, daemon=False, name="kyma-export").start()


class Handler(BaseHTTPRequestHandler):
    studio: Studio

    def log_message(self, fmt, *args):
        # Keep terminal output readable. Never log URLs, titles, or user input.
        return

    def allowed_host(self):
        return self.headers.get("Host", "") == "127.0.0.1:" + str(self.server.server_port)

    def headers_for(self, code, size, mime, extra=None):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; object-src 'none'; "
            "frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
        )
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()

    def respond(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.headers_for(code, len(body), "application/json; charset=utf-8")
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_file(self, path: Path, attachment=False):
        if not path.is_file():
            raise UserError("Το αρχείο δεν υπάρχει.")
        size = path.stat().st_size
        start, end = 0, size - 1
        code = 200
        extra = {"Accept-Ranges": "bytes"}
        if attachment:
            name = path.parent.name + path.suffix
            extra["Content-Disposition"] = (
                f"attachment; filename=\"{path.name}\"; filename*=UTF-8''{quote(name)}"
            )
        if "Range" in self.headers:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers["Range"])
            if not match or not any(match.groups()):
                self.headers_for(416, 0, "text/plain", {"Content-Range": f"bytes */{size}"})
                return
            a, b = match.groups()
            if a:
                start, end = int(a), min(int(b), end) if b else end
            else:
                start = max(0, size - int(b))
            if start > end:
                self.headers_for(416, 0, "text/plain", {"Content-Range": f"bytes */{size}"})
                return
            code = 206
            extra["Content-Range"] = f"bytes {start}-{end}/{size}"
        mime = (
            {
                ".js": "text/javascript",
                ".css": "text/css",
                ".woff2": "font/woff2",
                ".lrc": "text/plain; charset=utf-8",
                ".flac": "audio/flac",
                ".mp4": "video/mp4",
                ".m4a": "audio/mp4",
            }.get(path.suffix)
            or mimetypes.guess_type(str(path))[0]
            or "application/octet-stream"
        )
        length = end - start + 1
        with path.open("rb") as stream:
            self.headers_for(code, length, mime, extra)
            if self.command == "HEAD":
                return
            stream.seek(start)
            while length > 0:
                chunk = stream.read(min(length, 256 * 1024))
                if not chunk:
                    break
                self.wfile.write(chunk)
                length -= len(chunk)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if not self.allowed_host():
            return self.respond({"error": "Τοπική πρόσβαση μόνο."}, 403)
        target = urlsplit(self.path)
        path = target.path
        try:
            if path == "/":
                source = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
                body = source.replace("__SECRET__", self.studio.token).encode("utf-8")
                self.headers_for(200, len(body), "text/html; charset=utf-8")
                if self.command != "HEAD":
                    self.wfile.write(body)
            elif path in STATIC:
                self.send_file(STATIC[path])
            elif path == "/api/status":
                with self.studio.lock:
                    status = self.studio.status.copy()
                self.respond(status)
            elif path == "/api/projects":
                self.respond(self.studio.projects())
            elif path.startswith("/api/project/"):
                folder = self.studio.project(path.split("/")[-1])
                guide = folder / GUIDE
                self.respond(
                    {
                        **read_json(folder / PROJECT),
                        "folder": str(folder),
                        "guide": guide.is_file() and not guide.is_symlink(),
                    }
                )
            elif path.startswith("/files/"):
                parts = path.split("/")
                if len(parts) != 4 or parts[-1] not in ALLOWED | {GUIDE}:
                    raise UserError("Μη έγκυρο αρχείο.")
                folder = self.studio.project(parts[-2])
                if (folder / parts[-1]).is_symlink():
                    raise UserError("Μη έγκυρο αρχείο.")
                self.send_file(folder / parts[-1], attachment="download=1" in target.query)
            else:
                self.respond({"error": "Δεν βρέθηκε."}, 404)
        except (BrokenPipeError, ConnectionResetError):
            return
        except (OSError, ValueError, UserError) as error:
            self.respond({"error": str(error)}, 404)

    def do_POST(self):
        token = self.headers.get("X-Kyma-Token", "")
        if (
            not self.allowed_host()
            or not token.isascii()
            or not secrets.compare_digest(self.studio.token, token)
        ):
            return self.respond({"error": "Ανανέωσε τη σελίδα και δοκίμασε ξανά."}, 403)
        s = self.studio
        upload = None
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if self.path == "/api/local":
                if not 0 < length <= MAX_BODY:
                    raise UserError("Επίλεξε αρχείο έως 2 GB ή χρησιμοποίησε τη γραμμή εντολών.")
                size = int(self.headers.get("X-Kyma-Metadata-Size", "0"))
                if not 0 < size < min(length, MAX_JSON):
                    raise UserError("Λάθος μέγεθος δεδομένων εισόδου.")
                data = json.loads(self.rfile.read(size))
                ref = Reference(**data.get("reference", {}))
                options = Options(**data["options"])
                name = Path(data["name"]).stem
                with tempfile.NamedTemporaryFile(
                    dir=s.parent, prefix=".audio-", delete=False
                ) as out:
                    upload = Path(out.name)
                    remaining = length - size
                    while remaining:
                        chunk = self.rfile.read(min(remaining, 1024 * 512))
                        if not chunk:
                            raise UserError("Η ανάγνωση του αρχείου διακόπηκε.")
                        out.write(chunk)
                        remaining -= len(chunk)
                s.run(
                    lambda callback, file=upload: create(
                        file, s.parent, options, callback, local_title=name, reference=ref
                    ),
                    upload,
                )
                upload = None
            else:
                if not 0 <= length <= MAX_JSON:
                    raise UserError("Το αρχείο στίχων είναι πολύ μεγάλο.")
                data = json.loads(self.rfile.read(length) or b"{}")
                if self.path == "/api/new":
                    opts = Options(**data["options"])
                    demo = data.get("demo") is True
                    source = None if demo else youtube_url(data["source"])
                    ref = Reference(**data.get("reference", {}))
                    s.run(
                        lambda callback: create(
                            source, s.parent, opts, callback, demo=demo, reference=ref
                        )
                    )
                elif self.path == "/api/search":
                    return self.respond(search(data["query"], data.get("artist", "")))
                elif self.path == "/api/align":
                    folder = s.project(data["id"])
                    ref = Reference(**data["reference"])
                    s.run(
                        lambda callback: realign(folder, ref, callback, data.get("current")),
                        preview_id=data["id"],
                    )
                elif self.path == "/api/revise":
                    folder = s.project(data["id"])
                    s.run(lambda callback: revise(folder, data["changes"], callback))
                elif self.path == "/api/cancel":
                    s.cancel.set()
                else:
                    return self.respond({"error": "Άγνωστη εντολή."}, 404)
            self.respond({"ok": True}, 202)
        except (ValueError, KeyError, TypeError, AttributeError, OSError, UserError) as error:
            self.respond({"error": str(error)}, 400)
        finally:
            if upload is not None:
                upload.unlink(missing_ok=True)


def serve(parent: Path, port: int = 0, open_browser: bool = True):
    class Session(Handler):
        studio = Studio(parent)

    with ThreadingHTTPServer(("127.0.0.1", port), Session) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(
            f"Κύμα  •  {url}\nΦάκελος έργων  •  {Session.studio.parent}\n"
            "Για κλείσιμο πάτησε Ctrl+C εδώ.",
            flush=True,
        )
        if open_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            Session.studio.cancel.set()
