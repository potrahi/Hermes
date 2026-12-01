import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from hermes.jobs import ARTIFACTS, Jobs, write_json


class JobTests(unittest.TestCase):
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
