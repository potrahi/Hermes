import io
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch
from zipfile import ZipFile

from hermes.jobs import ARTIFACTS, Jobs, read_json, write_json


class JobTests(unittest.TestCase):
    def test_completed_book_with_ocr_error_can_be_retried_from_saved_upload(self):
        with tempfile.TemporaryDirectory() as path:
            root = Path(path)
            job_id = "a" * 32
            attempt = root / job_id / "attempt-1"
            attempt.mkdir(parents=True)
            (attempt / "book.epub").write_bytes(b"first EPUB")
            source = attempt.parent / "source.pdf"
            source.write_bytes(b"%PDF-1.4")
            jobs = Jobs(root, None, root)
            try:
                jobs.update({"id": job_id}, status="completed", attempt=1, ocr="rus", ocr_error="Missing rus")
                with patch.object(jobs.queue, "put") as enqueue:
                    retried = jobs.retry(job_id)
                    enqueue.assert_called_once_with(job_id)
                self.assertEqual((retried["status"], retried["attempt"], retried["ocr"]), ("queued", 2, "rus"))
                self.assertIsNone(retried["ocr_error"])
                self.assertEqual(jobs.source_path(retried).read_bytes(), b"%PDF-1.4")
                self.assertEqual((attempt / "book.epub").read_bytes(), b"first EPUB")
            finally:
                jobs.close()

    def test_concurrent_revisions_merge_distinct_corrections_to_the_same_pdf(self):
        labels = ("Figure 1-1", "Figure 1-2")
        original = "a" * 32
        fingerprint = "b" * 64
        with tempfile.TemporaryDirectory() as path:
            root = Path(path)
            jobs = Jobs(root, None, root, workers=2)
            try:
                attempt = root / original / "attempt-1"
                attempt.mkdir(parents=True)
                job = jobs.update({"id": original, "filename": "shared.pdf", "size": 20,
                                   "artwork_detection": "geometry"},
                                  status="completed", attempt=1)
                write_json(attempt / "analysis.json", {
                    "source": {"sha256": fingerprint}, "page_count": 1,
                    "pages": [{"width_pt": 200, "height_pt": 200}],
                    "layout": {"pages": [{"page": 1, "caption_candidates": [
                        {"type": "figure", "label": label.split()[1], "possible_inline_reference": False}
                        for label in labels
                    ]}]},
                })
                with ZipFile(attempt / "book.epub", "w"):
                    pass
                changes = [{"page": 1, "caption": label, "description": label, "bbox_pt": box}
                           for label, box in zip(labels, ([10, 10, 40, 40], [80, 10, 110, 40]), strict=True)]
                with patch.object(jobs.queue, "put"):
                    with ThreadPoolExecutor(max_workers=2) as executor:
                        revisions = list(executor.map(lambda change: jobs.revise(job, change), changes))
                self.assertEqual({revision["source_id"] for revision in revisions}, {original})
                self.assertEqual({revision["artwork_detection"] for revision in revisions}, {"geometry"})
                latest = read_json(jobs.local_profiles / f"{fingerprint}.json")
                self.assertEqual({region["caption"] for region in latest["regions"]}, set(labels))
                with self.assertRaisesRegex(ValueError, "changed in a newer conversion"):
                    jobs.revise(job, changes[0])
            finally:
                jobs.close()

    def test_two_workers_isolate_failures_and_keep_third_job_queued(self):
        release = threading.Event()
        source = b"%PDF-1.4"

        def worker(args, **kwargs):
            name = next(arg for arg in args if arg.startswith("--filename="))
            self.assertEqual("--crop-model" in args, name != "--filename=good.pdf")
            destination = Path(args[4])

            def wait():
                release.wait(timeout=5)
                if name == "--filename=bad.pdf":
                    return 1
                for filename, _, _ in ARTIFACTS.values():
                    (destination / filename).write_bytes(name.encode())
                return 0

            return Mock(wait=wait, poll=lambda: None, terminate=release.set)

        def reach(ids, states):
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                status = [jobs.get(job_id)["status"] for job_id in ids]
                if status == states:
                    return
                time.sleep(.01)
            self.assertEqual(status, states)

        with tempfile.TemporaryDirectory() as path, patch("hermes.jobs.subprocess.Popen", side_effect=worker):
            root = Path(path)
            jobs = Jobs(root, None, root, root / "model", workers=2)
            try:
                ids = [jobs.submit(name, io.BytesIO(source), len(source), artwork_detection=detection)["id"]
                       for name, detection in (("bad.pdf", "auto"), ("good.pdf", "geometry"), ("later.pdf", "auto"))]
                reach(ids, ["running", "running", "queued"])
                with self.assertLogs("hermes.jobs", "ERROR"):
                    release.set()
                    reach(ids, ["failed", "completed", "completed"])
                for name, job_id in zip(("good.pdf", "later.pdf"), ids[1:], strict=True):
                    self.assertIn("downloads", jobs.public(jobs.get(job_id)))
                    result = root / job_id / "attempt-1" / "book.epub"
                    self.assertEqual(result.read_text(), f"--filename={name}")
            finally:
                release.set()
                jobs.close()

    def test_deleting_original_keeps_source_until_the_last_revision_is_deleted(self):
        with tempfile.TemporaryDirectory() as path:
            root = Path(path)
            original, revision = "a" * 32, "b" * 32
            jobs = Jobs(root, None, root)
            try:
                for job_id, fields in ((original, {}), (revision, {"source_id": original, "revised_from": original})):
                    folder = root / job_id
                    for attempt in (1, 2):
                        output = folder / f"attempt-{attempt}"
                        output.mkdir(parents=True)
                        (output / "book.epub").write_bytes(b"test")
                    jobs.update({"id": job_id}, status="completed", attempt=2, **fields)
                source = root / original / "source.pdf"
                source.write_bytes(b"%PDF-1.4")
                profile = jobs.local_profiles / "saved.json"
                write_json(profile, {"reviews": [], "regions": []})
                self.assertTrue(jobs.delete(original))
                self.assertIsNone(jobs.get(original))
                self.assertEqual(list((root / original).iterdir()), [source])
                self.assertEqual(jobs.source_path(jobs.get(revision)).read_bytes(), b"%PDF-1.4")
                self.assertTrue(jobs.delete(revision))
                self.assertFalse(jobs.delete(revision))
                self.assertFalse((root / original).exists())
                self.assertFalse((root / revision).exists())
                self.assertTrue(profile.is_file())
            finally:
                jobs.close()

    def test_active_conversion_cannot_be_deleted(self):
        with tempfile.TemporaryDirectory() as path:
            root = Path(path)
            jobs = Jobs(root, None, root)
            try:
                job_id = "a" * 32
                directory = root / job_id
                directory.mkdir()
                jobs.update({"id": job_id}, status="running")
                with self.assertRaisesRegex(ValueError, "finish"):
                    jobs.delete(job_id)
                self.assertTrue(jobs.record_path(job_id).is_file())
            finally:
                jobs.close()

    def test_interrupted_cleanup_hides_downloads_and_can_be_retried(self):
        with tempfile.TemporaryDirectory() as path:
            root = Path(path)
            jobs = Jobs(root, None, root)
            try:
                job_id = "a" * 32
                attempt = root / job_id / "attempt-1"
                attempt.mkdir(parents=True)
                jobs.update({"id": job_id}, status="completed", attempt=1)
                with patch("hermes.jobs.shutil.rmtree", side_effect=PermissionError("File is in use")):
                    with self.assertRaises(PermissionError):
                        jobs.delete(job_id)
                pending = jobs.get(job_id)
                self.assertEqual(pending["status"], "deleting")
                self.assertNotIn("downloads", jobs.public(pending))
                self.assertTrue(jobs.delete(job_id))
                self.assertFalse(attempt.parent.exists())
            finally:
                jobs.close()

    def test_interrupted_job_uses_original_pdf_and_a_new_attempt_on_retry(self):
        with tempfile.TemporaryDirectory() as path:
            root = Path(path)
            job_id = "a" * 32
            directory = root / job_id
            directory.mkdir()
            first_attempt = directory / "attempt-1"
            first_attempt.mkdir()
            first_attempt.joinpath("book.epub").write_bytes(b"incomplete")
            source = directory / "source.pdf"
            source.write_bytes(b"%PDF-1.4")
            write_json(directory / "job.json", {
                "id": job_id, "filename": "-example.pdf", "attempt": 1,
                "status": "running", "created_at": "2026-01-01", "percent": 60,
            })

            def worker(args, **kwargs):
                self.assertEqual(Path(args[3]).read_bytes(), b"%PDF-1.4")
                self.assertIn("--filename=-example.pdf", args)
                destination = Path(args[4])
                self.assertEqual(destination, directory / "attempt-2")
                for filename, _, _ in ARTIFACTS.values():
                    (destination / filename).write_bytes(b"finished")
                return Mock(wait=Mock(return_value=0), poll=Mock(return_value=0))

            with patch("hermes.jobs.subprocess.Popen", side_effect=worker) as start:
                jobs = Jobs(root, None, root)
                try:
                    self.assertEqual(jobs.get(job_id)["status"], "interrupted")
                    jobs.retry(job_id)
                    deadline = time.monotonic() + 4
                    while time.monotonic() < deadline:
                        job = jobs.get(job_id)
                        if job["status"] == "completed":
                            break
                        time.sleep(.01)
                    self.assertEqual(job["status"], "completed")
                    self.assertEqual(set(jobs.public(job)["downloads"]), set(ARTIFACTS))
                    self.assertEqual(first_attempt.joinpath("book.epub").read_bytes(), b"incomplete")
                    start.assert_called_once()
                finally:
                    jobs.close()


if __name__ == "__main__":
    unittest.main()
