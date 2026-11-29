import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from hermes.jobs import ARTIFACTS, Jobs, write_json


class JobTests(unittest.TestCase):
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
