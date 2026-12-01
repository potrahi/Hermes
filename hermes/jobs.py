import json
import logging
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from queue import Queue
from uuid import UUID, uuid4

from .web_review import accept_layout_item, editable_profile, layout_items, review_items, revised_profile


ARTIFACTS = {
    "epub": ("book.epub", "application/epub+zip", ".epub"),
    "analysis": ("analysis.json", "application/json", "-analysis.json"),
    "review": ("review.json", "application/json", "-review.json"),
}
ACTIVE = {"queued", "running"}
LOGGER = logging.getLogger(__name__)
FILE_RETRY_DELAYS = (0.01, 0.03, 0.08, None)


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def write_json(path, data):
    draft = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            draft = Path(stream.name)
            json.dump(data, stream, ensure_ascii=False, indent=2)
        # On Windows a brief reader can hold the destination open during replace.
        for delay in FILE_RETRY_DELAYS:
            try:
                draft.replace(path)
                break
            except PermissionError:
                if delay is None:
                    raise
                time.sleep(delay)
    finally:
        if draft is not None:
            draft.unlink(missing_ok=True)


def read_json(path):
    for delay in FILE_RETRY_DELAYS:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except PermissionError:
            if delay is None:
                raise
            time.sleep(delay)


def attempt_directory(directory, job):
    return directory / job["id"] / f'attempt-{job["attempt"]}'


def diagnostic_log(directory, job):
    path = attempt_directory(directory, job) / "worker.log"
    if (job["status"] in ("failed", "interrupted") or job.get("crop_error") or job.get("ocr_error")) and path.is_file():
        return path
    return None


def lock_directory(directory):
    lock = (directory / "server.lock").open("a+b")
    try:
        if sys.platform == "win32":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        lock.close()
        raise OSError(f"Another Hermes server may be using {directory}.") from error
    return lock


class Jobs:
    def __init__(self, directory, poppler_bin, profiles, crop_model=None, *, workers=1):
        if type(workers) is not int or not 1 <= workers <= 2:
            raise ValueError("Choose one or two conversion workers.")
        self.directory = directory.resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.directory_lock = lock_directory(self.directory)
        self.poppler_bin = poppler_bin
        self.profiles = profiles
        self.crop_model = crop_model
        self.local_profiles = self.directory / "book-profiles"
        self.local_profiles.mkdir(exist_ok=True)
        self.queue = Queue()
        self.lock = threading.Lock()
        self.closed = False
        self.processes = {}
        self.threads = []
        try:
            for job in self.records():
                if job["status"] in ACTIVE:
                    self.update(job, status="interrupted", stage="Conversion interrupted")
            for index in range(workers):
                thread = threading.Thread(target=self.run, name=f"hermes-worker-{index + 1}", daemon=True)
                thread.start()
                self.threads.append(thread)
        except Exception:
            self.directory_lock.close()
            raise

    def record_path(self, job_id):
        return self.directory / job_id / "job.json"

    def source_path(self, job):
        return self.directory / job.get("source_id", job["id"]) / "source.pdf"

    def review_context(self, job):
        attempt = attempt_directory(self.directory, job)
        analysis = read_json(attempt / "analysis.json")
        saved = attempt / "profile.json"
        profile = editable_profile(analysis["source"]["sha256"], self.profiles, saved if saved.is_file() else None)
        return attempt, analysis, profile

    def layout_review(self, job):
        attempt, analysis, baseline = self.review_context(job)
        profile_path = self.local_profiles / f'{analysis["source"]["sha256"]}.json'
        latest = read_json(profile_path) if profile_path.is_file() else baseline
        report = read_json(attempt / "review.json")
        for item in layout_items(report, latest):
            yield {
                **item,
                "source_regions": [
                    {**region, **{key: analysis["pages"][region["page"] - 1][key]
                                 for key in ("width_pt", "height_pt")}}
                    for region in item["source_regions"]
                ],
            }

    def accept_layout_review(self, job, selection):
        with self.lock:
            job = self.get(job["id"])
            if not job or job["status"] != "completed":
                raise ValueError("This conversion is no longer available for layout review.")
            attempt, analysis, baseline = self.review_context(job)
            report = read_json(attempt / "review.json")
            profile_path = self.local_profiles / f'{analysis["source"]["sha256"]}.json'
            latest = read_json(profile_path) if profile_path.is_file() else baseline
            profile = accept_layout_item(report, latest, selection)
            if profile != latest:
                write_json(profile_path, profile)

    def records(self):
        for path in self.directory.glob("*/job.json"):
            if job := self.get(path.parent.name):
                yield job

    @staticmethod
    def valid_id(job_id):
        try:
            return UUID(job_id).hex == job_id
        except ValueError:
            return False

    def update(self, job, **updates):
        job = {**job, **updates, "updated_at": timestamp()}
        write_json(self.record_path(job["id"]), job)
        return job

    def get(self, job_id):
        if not self.valid_id(job_id):
            return None
        try:
            return read_json(self.record_path(job_id))
        except FileNotFoundError:
            return None

    def public(self, job):
        if job["status"] == "running":
            try:
                current = read_json(attempt_directory(self.directory, job) / "progress.json")
                job = {**job, "stage": current["stage"], "percent": current["percent"]}
            except FileNotFoundError:
                pass
        if job["status"] == "completed":
            job = {**job, "downloads": {key: f'/api/jobs/{job["id"]}/download/{key}' for key in ARTIFACTS}}
        if diagnostic_log(self.directory, job):
            job = {**job, "diagnostic_log": f'/api/jobs/{job["id"]}/log'}
        return job

    def list(self):
        return sorted(
            (self.public(job) for job in self.records()),
            key=lambda job: (job["created_at"], job["id"]), reverse=True,
        )

    def submit(self, filename, stream, length, *, ocr="eng", artwork_detection="auto"):
        job_id = uuid4().hex
        directory = self.directory / job_id
        directory.mkdir()
        source = directory / "source.pdf"
        try:
            with source.open("wb") as output:
                header = stream.read(min(length, 1024))
                if b"%PDF-" not in header:
                    raise ValueError("The upload does not contain a PDF header.")
                output.write(header)
                remaining = length - len(header)
                while remaining:
                    chunk = stream.read(min(remaining, 1024 * 1024))
                    if not chunk:
                        raise ValueError("The PDF upload ended before all bytes arrived.")
                    output.write(chunk)
                    remaining -= len(chunk)
            with self.lock:
                if self.closed:
                    raise ValueError("Hermes is shutting down. Start it again before submitting a conversion.")
                job = self.update(
                    {"id": job_id, "filename": filename, "size": length, "created_at": timestamp(), "ocr": ocr,
                     "artwork_detection": artwork_detection},
                    attempt=1, status="queued", stage="Waiting for the conversion worker", percent=0, error=None,
                )
                self.queue.put(job_id)
        except (OSError, ValueError):
            source.unlink(missing_ok=True)
            directory.rmdir()
            raise
        return self.public(job)

    def retry(self, job_id):
        with self.lock:
            job = self.get(job_id)
            if job is None:
                return None
            if job["status"] not in ("failed", "interrupted") and not (job["status"] == "completed" and job.get("ocr_error")):
                raise ValueError("Only failed, interrupted, or incomplete OCR jobs can be retried.")
            frozen = self.record_path(job_id).with_name("profile.json")
            previous = attempt_directory(self.directory, job) / "profile.json"
            if not frozen.exists() and previous.is_file():
                write_json(frozen, read_json(previous))
            job = self.update(
                job, attempt=job["attempt"] + 1, status="queued",
                stage="Waiting for the conversion worker", percent=0, error=None, ocr_error=None, crop_error=None,
            )
            self.queue.put(job_id)
            return self.public(job)

    def revise(self, job, changes):
        with self.lock:
            job = self.get(job["id"])
            if not job or job["status"] != "completed":
                raise ValueError("This conversion is no longer available for revision.")
            attempt, analysis, baseline = self.review_context(job)
            candidates = review_items(analysis, baseline, attempt / "book.epub")
            profile_path = self.local_profiles / f'{analysis["source"]["sha256"]}.json'
            latest = read_json(profile_path) if profile_path.is_file() else baseline
            profile = revised_profile(analysis, baseline, latest, candidates, changes)
            job_id = uuid4().hex
            record = self.record_path(job_id)
            record.parent.mkdir()
            try:
                write_json(record.with_name("profile.json"), profile)
                revision = self.update(
                    {"id": job_id, "filename": job["filename"], "size": job["size"], "created_at": timestamp(),
                     "source_id": job.get("source_id", job["id"]), "revised_from": job["id"],
                     "ocr": job.get("ocr", "eng"), "artwork_detection": job.get("artwork_detection", "auto")},
                    attempt=1, status="queued", stage="Waiting for the conversion worker", percent=0, error=None,
                )
                write_json(profile_path, profile)
            except OSError:
                record.unlink(missing_ok=True)
                record.with_name("profile.json").unlink(missing_ok=True)
                record.parent.rmdir()
                raise
            self.queue.put(job_id)
        return self.public(revision)

    def delete(self, job_id):
        with self.lock:
            job = self.get(job_id)
            if job is None:
                return False
            if job["status"] in ACTIVE:
                raise ValueError("Wait for this conversion to finish before deleting it.")

            source_id = job.get("source_id", job_id)
            if not self.valid_id(source_id):
                raise OSError("Invalid source ID in the conversion record.")
            directory = self.directory / job_id
            source_dir = self.directory / source_id
            if directory.resolve() != directory or source_dir.resolve() != source_dir:
                raise OSError("Conversion directories must stay inside the jobs directory.")
            keep_source = any(other["id"] != job_id and other.get("source_id", other["id"]) == source_id
                              for other in self.records())

            attempts = [entry for entry in directory.iterdir() if re.fullmatch(r"attempt-[1-9]\d*", entry.name)]
            if any(entry.resolve() != entry for entry in attempts):
                raise OSError("Conversion attempts must stay inside the jobs directory.")
            # Keep interrupted cleanup retryable, and stop advertising downloads once deletion begins.
            self.update(job, status="deleting", stage="Deletion pending")
            for entry in attempts:
                shutil.rmtree(entry)
            (directory / "profile.json").unlink(missing_ok=True)
            if not keep_source:
                (source_dir / "source.pdf").unlink(missing_ok=True)
                if source_dir != directory and source_dir.is_dir() and not any(source_dir.iterdir()):
                    source_dir.rmdir()
            self.record_path(job_id).unlink()
            if not any(directory.iterdir()):
                try:
                    directory.rmdir()
                except OSError:
                    LOGGER.warning("Could not remove empty job directory %s", directory)
            return True

    def run(self):
        while (job_id := self.queue.get()) is not None:
            with self.lock:
                if self.closed:
                    return
                job = self.get(job_id)
                if not job or job["status"] != "queued":
                    continue
                job = self.update(job, status="running", stage="Starting the conversion worker", percent=2)
                attempt = attempt_directory(self.directory, job)
                args = [
                    sys.executable, "-m", "hermes.web_worker",
                    str(self.source_path(job)), str(attempt),
                ]
                if self.profiles is not None:
                    args.append(str(self.profiles))
                args.extend([
                    f'--filename={job["filename"]}',
                    "--local-profiles", str(self.local_profiles),
                ])
                profile = self.record_path(job_id).with_name("profile.json")
                if profile.is_file():
                    args.extend(("--profile", str(profile)))
                if self.poppler_bin:
                    args.extend(("--poppler-bin", str(self.poppler_bin)))
                if self.crop_model and job.get("artwork_detection", "auto") == "auto":
                    args.extend(("--crop-model", str(self.crop_model)))
                args.append(f'--ocr={job.get("ocr", "eng")}')
                try:
                    attempt.mkdir()
                    with (attempt / "worker.log").open("wb") as log:
                        process = subprocess.Popen(
                            args, stdout=log, stderr=subprocess.STDOUT,
                            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
                        )
                except OSError as error:
                    LOGGER.exception("Could not start job %s attempt %s", job_id, job["attempt"])
                    self.update(job, status="failed", stage="Conversion failed",
                                error=f"The conversion worker could not start. {error}")
                    continue
                self.processes[job_id] = process
            code = process.wait()
            with self.lock:
                del self.processes[job_id]
                if code == 0 and all((attempt / file).is_file() for file, _, _ in ARTIFACTS.values()):
                    try:
                        summary = read_json(attempt / "progress.json")
                    except (OSError, ValueError):
                        summary = {}
                    self.update(job, status="completed", stage="Ready to download", percent=100,
                                crop_error=summary.get("crop_error"), ocr_error=summary.get("ocr_error"))
                elif self.closed:
                    self.update(job, status="interrupted", stage="Conversion interrupted")
                else:
                    error_path = attempt / "error.json"
                    try:
                        error = read_json(error_path)["message"]
                    except (OSError, ValueError, KeyError):
                        error = f"The conversion worker stopped without producing all files (exit code {code})."
                    LOGGER.error("Job %s attempt %s failed (exit code %s): %s", job_id, job["attempt"], code, error)
                    self.update(job, status="failed", stage="Conversion failed", error=error)

    def close(self):
        with self.lock:
            if self.closed:
                return
            self.closed = True
            for _ in self.threads:
                self.queue.put(None)
            for job in self.records():
                if job["status"] == "queued":
                    self.update(job, status="interrupted", stage="Conversion interrupted")
            for process in self.processes.values():
                if process.poll() is None:
                    try:
                        process.terminate()
                    except ProcessLookupError:
                        pass
        deadline = time.monotonic() + 5
        for thread in self.threads:
            thread.join(timeout=max(0, deadline - time.monotonic()))
        with self.lock:
            for process in self.processes.values():
                if process.poll() is None:
                    try:
                        process.kill()
                    except ProcessLookupError:
                        pass
        for thread in self.threads:
            thread.join()
        self.directory_lock.close()
