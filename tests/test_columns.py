import unittest
from pathlib import Path
from xml.etree.ElementTree import fromstring

from hermes.columns import ColumnFlow, detect_lanes, load_columns, reference_guidewords
from hermes.layout import Span
from hermes.preview import PreviewSource, reconstruct_preview
from hermes.profiles import BookProfile


class ColumnTests(unittest.TestCase):
    rule = {"page": 1, "band_pt": [50, 200], "gutter_pt": [140, 160]}

    def test_reference_guideword_requires_a_separate_header_and_a_matching_entry(self):
        header = Span("Transaction", 72, 30, 45, 10, ("Serif", 9))
        entry = Span("Transaction: a unit of work", 72, 77, 134, 10, ("Serif", 10))
        self.assertEqual([item["text"] for item in reference_guidewords([entry, header], 500, 660, 11)],
                         ["Transaction"])
        index_term = Span("transaction", 72, 53, 45, 10, ("Serif", 9))
        subentry = Span("definition, 123", 84, 64, 56, 10, ("Serif", 9))
        self.assertEqual(reference_guidewords([index_term, subentry], 500, 660, 11), [])

    def reconstruct(self, rule):
        report = {
            "page_count": 1, "pages": [{"width_pt": 300, "height_pt": 400}],
            "layout": {
                "pages": [{
                    "heading_candidates": [], "caption_candidates": [], "margin_candidates": [],
                    "body_horizontal_bounds_pt": [10, 290],
                }],
                "typical_body_font": {"size_pt": 11, "family": "Serif"},
            },
        }
        page = fromstring("""<page number="1" height="400">
            <text top="20" left="10" width="220" height="10" font="0">Full-width opening.</text>
            <text top="70" left="170" width="85" height="10" font="0">Right start</text>
            <text top="70" left="10" width="85" height="10" font="0">Left start</text>
            <text top="83" left="170" width="85" height="10" font="0">and right end.</text>
            <text top="83" left="10" width="85" height="10" font="0">and left end.</text>
            <text top="225" left="10" width="220" height="10" font="0">Full-width closing.</text>
        </page>""")
        profile = BookProfile(reading_order=load_columns([rule], report))
        preview = PreviewSource(Path("columns.pdf"), None, report, [page], {"0": ("Serif", 11)},
                                profile, {}, {}, set())
        _, blocks, _ = reconstruct_preview(preview, 1, 1, "Columns")
        return ["".join(run.text for run in block["runs"]) for block in blocks], report["reading_order"][0]

    def test_columns_stay_separate_and_full_width_text_stays_in_place(self):
        expected = ["Full-width opening.", "Left start and left end.", "Right start and right end.",
                    "Full-width closing."]
        blocks, result = self.reconstruct(self.rule)
        self.assertEqual(blocks, expected)
        self.assertEqual(result["status"], "applied")
        blocks, _ = self.reconstruct({**self.rule, "direction": "rtl"})
        self.assertEqual(blocks, [expected[0], expected[2], expected[1], expected[3]])

    def test_gutter_conflict_is_reported_and_content_remains(self):
        blocks, result = self.reconstruct({**self.rule, "gutter_pt": [90, 160]})
        self.assertEqual(result["status"], "needs_review")
        self.assertEqual(result["conflicting_boxes_pt"], [(10, 70, 95, 80), (10, 83, 95, 93)])
        self.assertIn("Right start", " ".join(blocks))
        self.assertIn("Left start", " ".join(blocks))

    def test_overlapping_bands_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "overlap"):
            load_columns([self.rule, {**self.rule, "band_pt": [150, 220]}], {
                "page_count": 1, "pages": [{"width_pt": 300, "height_pt": 400}],
            })

    def test_detected_three_column_band_follows_a_full_width_intro(self):
        intro = (30, 40, 355, 52)
        columns = [(x, y, x + 88, y + 10) for x in (30, 150, 270) for y in (90, 103, 116)]
        boxes = [intro, *columns]
        band = detect_lanes(boxes, boxes, 390, 300, 10, 60)
        self.assertIsNotNone(band)
        flow = ColumnFlow((band,))
        self.assertEqual([flow.position(box) for box in (intro, columns[0], columns[3], columns[6])],
                         [(0, 0), (1, 0), (1, 1), (1, 2)])
        self.assertFalse(flow.conflicts)
