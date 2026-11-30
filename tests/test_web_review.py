import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
from zipfile import ZipFile

from hermes.web_review import revised_profile, review_items, suggest_crop


class ReviewTests(unittest.TestCase):
    def test_uncaptioned_crop_can_be_saved_as_an_uncaptioned_revision(self):
        analysis = {
            "page_count": 1, "pages": [{"width_pt": 200, "height_pt": 200}],
            "automatic_crops": {"items": [{
                "page": 1, "caption": "Illustration without a caption (1)", "bbox_pt": [10, 20, 40, 50],
                "description": "Illustration from PDF page 1.", "unlabelled": True, "status": "needs_review",
            }]},
        }
        profile = {"regions": []}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.epub"
            with ZipFile(path, "w"):
                pass
            [item] = review_items(analysis, profile, path)
        self.assertTrue(item["unlabelled"])
        self.assertIsNone(item["asset"])
        change = {**item, "bbox_pt": [10, 20, 40, 50], "description": "A workflow diagram."}
        revised = revised_profile(analysis, profile, profile, [item], change)
        self.assertTrue(revised["regions"][0]["unlabelled"])

    def test_suggestion_reuses_refined_bounds_recorded_by_conversion(self):
        detector = Mock()
        suggestion = {"bbox_pt": [20, 30, 100, 160], "confidence": None, "description": "A diagram."}
        analysis = {
            "page_count": 1,
            "layout": {"pages": [{"caption_candidates": [
                {"type": "figure", "label": "1-1", "possible_inline_reference": False},
            ]}]},
            "automatic_crops": {"items": [{"page": 1, "caption": "Figure 1-1", **suggestion}]},
        }
        self.assertEqual(suggest_crop(detector, Path("book.pdf"), analysis, 1, "Figure 1-1", None),
                         {"suggestion": suggestion})
        detector.detect.assert_not_called()

    def test_review_lists_only_figures_that_need_a_crop_check(self):
        profile = {
            "regions": [
                {"page": 1, "kind": "figure", "caption": "Figure 1-1", "bbox_pt": [10, 20, 40, 50],
                 "description": "An image."},
                {"page": 1, "kind": "table", "caption": "Figure 1-3"},
            ],
        }
        candidates = [
            {"type": "figure", "label": label, "possible_inline_reference": inline}
            for label, inline in (("1-1", False), ("1-2", False), ("1-3", False), ("1-4", True),
                                  ("1-5", False), ("1-6", False))
        ]
        automatic = {"items": [
            {"page": 1, "caption": "Figure 1-5", "status": "applied", "bbox_pt": [60, 25, 90, 50]},
            {"page": 1, "caption": "Figure 1-6", "status": "applied", "bbox_pt": [100, 25, 135, 50]},
        ]}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.epub"
            with ZipFile(path, "w") as archive:
                archive.writestr("EPUB/images/p1-1000-2000.png", b"image")
                archive.writestr("EPUB/images/p1-6000-2500.png", b"image")
                archive.writestr("EPUB/images/p1-10000-2500.png", b"image")
                archive.writestr("EPUB/section-001.xhtml",
                                 '<main><figure id="p1-10000-2500" data-review="caption_not_matched"/></main>')
            analysis = {"layout": {"pages": [{"page": 1, "caption_candidates": candidates}]},
                        "automatic_crops": automatic}
            items = review_items(analysis, profile, path)
        self.assertEqual([item["caption"] for item in items], ["Figure 1-2", "Figure 1-6"])
        self.assertIsNone(items[0]["bbox_pt"])
        self.assertEqual(items[1]["reason"], "caption_not_matched")

    def test_batch_validates_all_regions_before_returning_a_revision(self):
        analysis = {"page_count": 1, "pages": [{"width_pt": 200, "height_pt": 200}]}
        profile = {"regions": []}
        changes = [
            {"page": 1, "caption": "Figure 1-1", "bbox_pt": [10, 15, 55, 60], "description": "First."},
            {"page": 1, "caption": "Figure 1-2", "bbox_pt": [10, 80, 55, 120], "description": "Second."},
        ]
        result = revised_profile(analysis, profile, profile, changes, {"changes": changes})
        self.assertEqual([r["caption"] for r in result["regions"]], ["Figure 1-1", "Figure 1-2"])
        for invalid, reason in [
            (changes[:1] * 2, "only once"),
            ([changes[0], {**changes[1], "bbox_pt": [20, 20, 40, 40]}], "overlaps"),
        ]:
            with self.assertRaisesRegex(ValueError, reason):
                revised_profile(analysis, profile, profile, changes, {"changes": invalid})
        self.assertEqual(profile["regions"], [])

    def test_stale_edit_is_rejected_and_other_regions_are_preserved(self):
        analysis = {"page_count": 1, "pages": [{"width_pt": 200, "height_pt": 200}]}
        figure = {"page": 1, "kind": "figure", "caption": "Figure 1-1", "description": "Original.",
                  "bbox_pt": [20, 20, 50, 50]}
        other = {"page": 1, "kind": "figure", "caption": "Figure 1-2", "description": "Second image.",
                 "bbox_pt": [60, 100, 100, 140]}
        baseline = {"regions": [figure]}
        latest = {"regions": [figure, other]}
        changes = {"page": 1, "caption": "Figure 1-1", "bbox_pt": [10, 15, 55, 60], "description": "Updated."}
        profile = revised_profile(analysis, baseline, latest, [figure], changes)
        self.assertEqual(profile["regions"][0]["bbox_pt"], changes["bbox_pt"])
        self.assertEqual(profile["regions"][1], other)
        self.assertEqual(latest["regions"][0], figure)
        with self.assertRaisesRegex(ValueError, "newer conversion"):
            revised_profile(analysis, baseline, profile, [figure], changes)


if __name__ == "__main__":
    unittest.main()
