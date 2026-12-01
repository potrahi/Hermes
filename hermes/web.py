import errno
import json
import logging
import os
import shutil
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from logging.handlers import RotatingFileHandler
from pathlib import Path, PureWindowsPath
from urllib.parse import quote, unquote, urlsplit
from zipfile import ZipFile

from .crop_detection import CropDetector
from .inspection import poppler_directory, poppler_executable
from .jobs import ARTIFACTS, Jobs, attempt_directory, diagnostic_log, read_json
from .ocr import available_languages, missing_language_error, ocr_language
from .profiles import BLOCK_ID
from .web_review import converted_block, converted_page_text, review_items, source_image, suggest_crop


STATIC = Path(__file__).with_name("static")
LOGGER = logging.getLogger(__name__)
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/review.js": ("review.js", "text/javascript; charset=utf-8"),
    "/layout-review.js": ("layout-review.js", "text/javascript; charset=utf-8"),
}


class LocalServer(ThreadingHTTPServer):
    allow_reuse_address = False

    def handle_error(self, request, client_address):
        LOGGER.exception("Unhandled request error")

    def __init__(self, port, jobs_dir, poppler_bin, profiles, crop_model=None, *, workers=1,
                 bind="127.0.0.1", browser_port=None):
        self.crop_detector = CropDetector(crop_model) if crop_model else None
        self.ocr_languages = available_languages()
        super().__init__((bind, port), Handler)
        self.allowed_hosts = {f"{host}:{number}" for host in ("127.0.0.1", "localhost")
                              for number in (self.server_port, browser_port) if number is not None}
        if 80 in (self.server_port, browser_port):
            self.allowed_hosts.update(("127.0.0.1", "localhost"))
        try:
            self.jobs = Jobs(jobs_dir, poppler_bin, profiles,
                             self.crop_detector.directory if self.crop_detector else None, workers=workers)
        except Exception:
            self.server_close()
            raise


class Handler(BaseHTTPRequestHandler):
    timeout = 30

    def log_request(self, code="-", size="-"):
        if isinstance(code, int) and code >= 400:
            LOGGER.warning("%s returned %s", self.command, code)

    def log_error(self, format, *args):
        LOGGER.warning(format, *args)

    def local_request(self):
        host, origin = self.headers.get("Host"), self.headers.get("Origin")
        if host in self.server.allowed_hosts and (origin is None or origin == f"http://{host}"):
            return True
        self.json_response({"error": "This request did not come from the local app."}, HTTPStatus.FORBIDDEN)
        return False

    def headers_for(self, status, content_type, length):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
        )

    def json_response(self, payload, status=HTTPStatus.OK):
        content = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.headers_for(status, "application/json; charset=utf-8", len(content))
        self.end_headers()
        self.wfile.write(content)

    def file_response(self, path, content_type, name=None):
        try:
            stream = path.open("rb")
        except FileNotFoundError:
            self.json_response({"error": "The file was not found."}, HTTPStatus.NOT_FOUND)
            return
        with stream:
            self.headers_for(HTTPStatus.OK, content_type, os.fstat(stream.fileno()).st_size)
            if name:
                self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(name, safe='')}")
            self.end_headers()
            try:
                shutil.copyfileobj(stream, self.wfile)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def review_response(self, job, parts):
        if job["status"] != "completed":
            self.json_response({"error": "Review is available after conversion."}, HTTPStatus.CONFLICT)
            return
        jobs = self.server.jobs
        attempt = attempt_directory(jobs.directory, job)
        epub = attempt / "book.epub"
        try:
            if not parts:
                _, analysis, profile = jobs.review_context(job)
                self.json_response({"items": review_items(analysis, profile, epub),
                                    "can_suggest_crop": self.server.crop_detector is not None})
                return
            if parts == ["layout"]:
                self.json_response({"items": list(jobs.layout_review(job))})
                return
            if len(parts) == 2:
                action, value = parts
                if action == "layout" and BLOCK_ID.fullmatch(value):
                    self.json_response(converted_block(epub, value))
                    return
                if action == "crop" and BLOCK_ID.fullmatch(value):
                    with ZipFile(epub) as archive:
                        content = archive.read(f"EPUB/images/{value}.png")
                elif action in ("page", "source") and value.isascii() and value.isdigit() and len(value) < 10:
                    page = int(value)
                    analysis = read_json(attempt / "analysis.json")
                    if not 1 <= page <= analysis["page_count"]:
                        raise KeyError(page)
                    geometry = analysis["pages"][page - 1]
                    if action == "page":
                        self.json_response({
                            "width_pt": geometry["width_pt"], "height_pt": geometry["height_pt"],
                            "converted_text": converted_page_text(epub, page),
                        })
                        return
                    content = source_image(jobs.source_path(job), page, jobs.poppler_bin)
                else:
                    raise KeyError(value)
                self.headers_for(HTTPStatus.OK, "image/png", len(content))
                self.end_headers()
                try:
                    self.wfile.write(content)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                return
        except (KeyError, FileNotFoundError):
            pass
        except (OSError, ValueError) as error:
            self.json_response({"error": str(error)}, HTTPStatus.BAD_REQUEST)
            return
        self.json_response({"error": "The requested review item was not found."}, HTTPStatus.NOT_FOUND)

    def do_GET(self):
        if not self.local_request():
            return
        path = urlsplit(self.path).path
        if path in ASSETS:
            file, content_type = ASSETS[path]
            self.file_response(STATIC / file, content_type)
            return
        if path == "/api/jobs":
            self.json_response({"jobs": self.server.jobs.list(), "ocr_languages": self.server.ocr_languages,
                                "has_layout_model": self.server.crop_detector is not None})
            return
        parts = path.strip("/").split("/")
        if len(parts) >= 3 and parts[:2] == ["api", "jobs"]:
            job = self.server.jobs.get(parts[2])
            if job and len(parts) == 3:
                self.json_response(self.server.jobs.public(job))
                return
            if job and len(parts) >= 4 and parts[3] == "review":
                self.review_response(job, parts[4:])
                return
            if job and parts[3:] == ["log"] and (log := diagnostic_log(self.server.jobs.directory, job)):
                self.file_response(log, "text/plain; charset=utf-8", f'hermes-attempt-{log.parent.name.removeprefix("attempt-")}.log')
                return
            if job and len(parts) == 5 and parts[3] == "download" and parts[4] in ARTIFACTS:
                if job["status"] != "completed":
                    self.json_response({"error": "Downloads are available after conversion."}, HTTPStatus.CONFLICT)
                    return
                file, content_type, suffix = ARTIFACTS[parts[4]]
                path = attempt_directory(self.server.jobs.directory, job) / file
                self.file_response(path, content_type, Path(job["filename"]).stem + suffix)
                return
        self.json_response({"error": "The requested resource was not found."}, HTTPStatus.NOT_FOUND)

    def do_DELETE(self):
        if not self.local_request():
            return
        parts = urlsplit(self.path).path.strip("/").split("/")
        if len(parts) == 3 and parts[:2] == ["api", "jobs"]:
            try:
                if self.server.jobs.delete(parts[2]):
                    self.json_response({"deleted": True})
                    return
            except ValueError as error:
                self.json_response({"error": str(error)}, HTTPStatus.CONFLICT)
                return
            except OSError:
                LOGGER.exception("Could not delete local job")
                self.json_response({"error": "Could not delete the conversion. Close any open files and try again."},
                                   HTTPStatus.INTERNAL_SERVER_ERROR)
                return
        self.json_response({"error": "The requested conversion was not found."}, HTTPStatus.NOT_FOUND)

    def do_POST(self):
        if not self.local_request():
            return
        path = urlsplit(self.path).path
        try:
            if path == "/api/jobs":
                if self.headers.get_content_type() != "application/pdf":
                    self.json_response({"error": "Choose a PDF file."}, HTTPStatus.UNSUPPORTED_MEDIA_TYPE)
                    return
                length = int(self.headers.get("Content-Length", "0"))
                if length < 1 or self.headers.get("Transfer-Encoding"):
                    raise ValueError("The PDF upload requires a positive Content-Length.")
                name = PureWindowsPath(unquote(self.headers.get("X-Filename", "book.pdf"))).name
                name = "".join(character for character in name if character.isprintable()).strip()
                if not name.lower().endswith(".pdf"):
                    raise ValueError("The source filename must end in .pdf.")
                language = self.headers.get("X-OCR-Language", "eng").strip()
                if language:
                    ocr_language(language)
                    if self.server.ocr_languages and (message := missing_language_error(language, self.server.ocr_languages)):
                        raise ValueError(message)
                artwork_detection = self.headers.get("X-Artwork-Detection", "auto")
                if artwork_detection not in ("auto", "geometry"):
                    raise ValueError("Choose automatic or PDF geometry artwork detection.")
                job = self.server.jobs.submit(name, self.rfile, length, ocr=language,
                                              artwork_detection=artwork_detection)
                self.json_response(job, HTTPStatus.ACCEPTED)
                return
            parts = path.strip("/").split("/")
            if len(parts) == 4 and parts[:2] == ["api", "jobs"] and parts[3] == "retry":
                job = self.server.jobs.retry(parts[2])
                if job:
                    self.json_response(job, HTTPStatus.ACCEPTED)
                    return
            if len(parts) == 5 and parts[:2] == ["api", "jobs"] and parts[3:] == ["review", "suggestion"]:
                job = self.server.jobs.get(parts[2])
                if job and job["status"] == "completed" and self.server.crop_detector:
                    length = int(self.headers.get("Content-Length", "0"))
                    if self.headers.get_content_type() != "application/json" or not 1 <= length <= 2048:
                        raise ValueError("Send the figure label and PDF page number as JSON.")
                    selection = json.loads(self.rfile.read(length))
                    if not isinstance(selection, dict):
                        raise ValueError("Choose a figure with a detected caption.")
                    _, analysis, _ = self.server.jobs.review_context(job)
                    self.json_response(suggest_crop(
                        self.server.crop_detector, self.server.jobs.source_path(job), analysis,
                        selection.get("page"), selection.get("caption"), self.server.jobs.poppler_bin,
                    ))
                    return
            if len(parts) == 5 and parts[:2] == ["api", "jobs"] and parts[3:] == ["review", "layout"]:
                job = self.server.jobs.get(parts[2])
                if job:
                    length = int(self.headers.get("Content-Length", "0"))
                    if self.headers.get_content_type() != "application/json" or not 1 <= length <= 2048:
                        raise ValueError("Send the selected layout issue as JSON.")
                    self.server.jobs.accept_layout_review(job, json.loads(self.rfile.read(length)))
                    self.json_response({"reviewed": True})
                    return
            if len(parts) == 4 and parts[:2] == ["api", "jobs"] and parts[3] == "revisions":
                job = self.server.jobs.get(parts[2])
                if job:
                    length = int(self.headers.get("Content-Length", "0"))
                    if self.headers.get_content_type() != "application/json" or not 1 <= length <= 2_000_000:
                        raise ValueError("Send valid crop corrections as JSON.")
                    changes = json.loads(self.rfile.read(length))
                    revision = self.server.jobs.revise(job, changes)
                    self.json_response(revision, HTTPStatus.ACCEPTED)
                    return
        except ValueError as error:
            self.json_response({"error": str(error)}, HTTPStatus.BAD_REQUEST)
            return
        except OSError:
            LOGGER.exception("Could not save local job")
            self.json_response({"error": "The local job could not be saved. Check the job directory."}, HTTPStatus.INTERNAL_SERVER_ERROR)
            return
        self.json_response({"error": "The requested resource was not found."}, HTTPStatus.NOT_FOUND)


def serve(port, jobs_dir, poppler_bin, profiles, crop_model=None, *, workers=1,
          bind="127.0.0.1", browser_port=None):
    jobs_dir = jobs_dir.resolve()
    log_path = jobs_dir / "server.log"
    try:
        jobs_dir.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(log_path, maxBytes=1024 * 1024, backupCount=1, encoding="utf-8")
    except OSError as error:
        raise OSError(f"Cannot write the Hermes log at {log_path}. Use --jobs-dir with a writable directory. {error}") from error
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    logger = logging.getLogger("hermes")
    level = logger.level
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)
    try:
        directory = poppler_directory(poppler_bin).resolve()
        for program in ("pdfinfo", "pdftohtml", "pdftoppm"):
            poppler_executable(directory, program)
        try:
            server = LocalServer(port, jobs_dir, directory, profiles, crop_model, workers=workers,
                                 bind=bind, browser_port=browser_port)
        except OSError as error:
            if error.errno == errno.EADDRINUSE or getattr(error, "winerror", None) == 10048:
                raise OSError(
                    f"Port {port} is already in use. If Hermes is open, use its existing window. "
                    "Otherwise stop the process using the port or choose another with --port."
                ) from error
            raise
        with server:
            address = f"http://127.0.0.1:{browser_port or server.server_port}/"
            LOGGER.info("Listening at %s with Poppler in %s", address, directory)
            print(f"Hermes is running at {address}\nServer log: {log_path}", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                server.jobs.close()
    except (OSError, ValueError) as error:
        LOGGER.exception("Hermes startup or server failure")
        raise ValueError(f"{error}\nServer log: {log_path}") from error
    finally:
        logger.removeHandler(handler)
        logger.setLevel(level)
        handler.close()
