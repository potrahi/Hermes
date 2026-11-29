import tempfile
import unittest
from pathlib import Path

from hermes.links import resolve_links
from hermes.profiles import BookProfile, apply_headings, load_profile, review_report
from hermes.prose import Run


class BookProfileTests(unittest.TestCase):
    def test_profile_rejects_a_different_pdf(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "profile.json"
            path.write_text('{"schema_version": 1, "sha256": "another-edition"}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "fingerprint does not match"):
                load_profile(path, {"source": {"sha256": "this-edition"}})

    def test_heading_override_preserves_original_link_label(self):
        heading = {
            "id": "p2-100-200", "kind": "heading", "level": 2,
            "runs": [Run("Original title")], "source_regions": [{"page": 2}], "review_flags": [],
        }
        paragraph = {
            "id": "p1-100-200", "kind": "paragraph", "runs": [Run("Original title", source_href="book.html#2")],
            "source_regions": [{"page": 1}], "review_flags": [],
        }
        profile = BookProfile(headings={
            heading["id"]: {"expected_text": "Original title", "text": "Corrected title", "level": 3}
        })
        blocks = [paragraph, heading]
        self.assertEqual(apply_headings(blocks, profile, 1, 2), [])
        self.assertEqual(resolve_links(blocks)["internal"], 1)
        self.assertEqual(paragraph["runs"][0].href, "#p2-100-200")
        self.assertEqual((heading["runs"][0].text, heading["level"]), ("Corrected title", 3))

    def test_reviews_distinguish_open_accepted_and_unapplied(self):
        block = {
            "id": "p1-100-200", "kind": "paragraph", "runs": [],
            "source_regions": [{"page": 1, "bbox_pt": [1, 2, 3, 4]}],
            "review_flags": ["flag_a", "flag_b"],
        }
        profile = BookProfile(reviews={
            (block["id"], "flag_a"): {"action": "accept", "reason": "Checked."},
            (block["id"], "flag_b"): {"action": "defer", "reason": "Pending."},
            ("p1-900-200", "flag_c"): {"action": "accept", "reason": "Old block."},
            ("p3-900-200", "flag_c"): {"action": "accept", "reason": "Outside the preview."},
        })
        report = review_report([block], profile, 1, 2, [])
        self.assertEqual(report["accepted"][0]["flag"], "flag_a")
        self.assertEqual(report["unresolved"][0]["decision"]["action"], "defer")
        self.assertEqual(report["unresolved"][0]["source_regions"], block["source_regions"])
        self.assertEqual([entry["block_id"] for entry in report["unapplied_corrections"]], ["p1-900-200"])

    def test_stale_heading_reports_source_location_without_editing(self):
        heading = {
            "id": "p2-100-200", "kind": "heading", "level": 2,
            "runs": [Run("Current title")],
            "source_regions": [{"page": 2, "bbox_pt": [1, 2, 3, 4]}],
            "review_flags": [],
        }
        profile = BookProfile(headings={
            heading["id"]: {"expected_text": "Old title", "text": "Replacement title"}
        })
        [issue] = apply_headings([heading], profile, 1, 2)
        self.assertEqual(issue["reason"], "heading_text_changed")
        self.assertEqual(issue["source_regions"], heading["source_regions"])
        self.assertEqual(heading["runs"], [Run("Current title")])


if __name__ == "__main__":
    unittest.main()
