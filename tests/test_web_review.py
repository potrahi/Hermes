import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
from zipfile import ZipFile

from hermes.web_review import (
    accept_layout_item, converted_block, layout_items, revised_profile, review_items, suggest_crop,
)


class ReviewTests(unittest.TestCase):
    def test_opening_matter_does_not_enter_the_browser_layout_queue(self):
        items = [{"block_id": f"p{page}-100-100", "flag": "technical_content_pending",
                  "source_regions": [{"page": page}]} for page in (4, 6, 8, 20)]
        report = {"page_count": 200, "review_report": {"unresolved": items}}
        self.assertEqual(layout_items(report, {}), items[-1:])
        self.assertEqual(report["review_report"]["unresolved"], items)

    def test_uncertain_ocr_on_an_opening_page_remains_reviewable(self):
        item = {"block_id": "p1-100-100-ocr-1", "flag": "ocr_text_needs_review",
                "source_regions": [{"page": 1}]}
        report = {"page_count": 200, "review_report": {"unresolved": [item]}}
        self.assertEqual(layout_items(report, {}), [item])

    def test_unresolved_table_can_be_saved_as_an_image_crop(self):
        analysis = {
            "page_count": 1, "pages": [{"width_pt": 200, "height_pt": 200}],
            "layout": {"pages": [{"page": 1, "caption_candidates": [
                {"type": "table", "label": "1-1", "possible_inline_reference": False},
            ]}]},
        }
        profile = {"regions": []}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.epub"
            with ZipFile(path, "w"):
                pass
            [item] = review_items(analysis, profile, path)
            self.assertEqual((item["kind"], item["caption"]), ("table", "Table 1-1"))
            changes = {**item, "bbox_pt": [10, 20, 40, 50], "description": "Sample data."}
            revised = revised_profile(analysis, profile, profile, [item], changes)
            self.assertEqual(revised["regions"][0]["kind"], "figure")
            with ZipFile(path, "w") as archive:
                archive.writestr("EPUB/images/p1-1000-2000.png", b"image")
            self.assertEqual(review_items(analysis, revised, path), [])

    def test_layout_queue_keeps_deferred_flags_and_preserves_other_decisions(self):
        technical = {"block_id": "p1-1000-1000", "flag": "technical_content_pending"}
        hyphen = {"block_id": "p1-1000-1000", "flag": "ambiguous_line_end_hyphen"}
        code = {"block_id": "p1-1000-1000", "flag": "monospace_content_needs_review"}
        crop = {"block_id": "p2-1000-1000", "flag": "caption_not_matched"}
        deferred = {**technical, "action": "defer", "reason": "Check the PDF."}
        report = {"review_report": {"unresolved": [technical, hyphen, code, crop], "accepted": []}}
        profile = {"regions": [{"page": 2}], "reviews": [deferred]}
        self.assertEqual(layout_items(report, profile), [technical, code])
        latest = accept_layout_item(report, profile, code)
        self.assertEqual(layout_items(report, latest), [technical])
        self.assertEqual(latest["regions"], profile["regions"])
        self.assertEqual(latest["reviews"][0], deferred)
        self.assertEqual(accept_layout_item(report, latest, code), latest)
        with self.assertRaisesRegex(ValueError, "unavailable"):
            accept_layout_item(report, latest, crop)

    def test_layout_excerpt_uses_the_flagged_block_and_keeps_code_indented(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.epub"
            with ZipFile(path, "w") as archive:
                archive.writestr("EPUB/section-001.xhtml", '<main><p>Unrelated prose</p>'
                                 '<aside class="technical-review" id="p1-1000-1000" '
                                 'data-review="monospace_content_needs_review">'
                                 '<p>Layout needs review · PDF 1</p>'
                                 '<pre>  a = 1\n    b = 2</pre></aside></main>')
                archive.writestr("EPUB/section-002.xhtml",
                                 '<main><figure id="p2-1000-1000"><img alt="Formula" /></figure></main>')
                archive.writestr("EPUB/images/p2-1000-1000.png", b"image")
            self.assertEqual(converted_block(path, "p1-1000-1000"),
                             {"text": "  a = 1\n    b = 2", "has_image": False, "preformatted": True})
            self.assertEqual(converted_block(path, "p2-1000-1000"),
                             {"text": "", "has_image": True, "preformatted": False})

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
