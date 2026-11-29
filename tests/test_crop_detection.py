import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from xml.etree.ElementTree import fromstring

from hermes.crop_detection import Detection, add_automatic_crops, choose_crop
from hermes.regions import Region


CAPTION = {"type": "figure", "label": "1-1", "text": "Figure 1-1. A star schema.",
           "bbox_pt": [60, 230, 320, 244], "possible_inline_reference": False}
PAGE = {"width_pt": 400, "height_pt": 600}


class CropDetectionTests(unittest.TestCase):
    def test_captions_are_excluded_from_crop_and_ambiguous_matches_are_rejected(self):
        boxes = [CAPTION["bbox_pt"]]
        central = Detection((62, 80, 310, 227), .92)
        overlapping_caption = Detection((60, 80, 320, 235), .99)
        match, reason = choose_crop([overlapping_caption, central], CAPTION, PAGE, boxes)
        self.assertIsNone(reason)
        self.assertEqual(match.box, (60, 78, 312, 229))
        different = Detection((60, 160, 180, 226), .9)
        self.assertEqual(choose_crop([central, different], CAPTION, PAGE, boxes),
                         (None, "ambiguous_detection"))

    def test_auto_crop_preserves_existing_regions_and_reports_unsafe_boxes(self):
        original = Region((50, 50, 90, 76), "Figure 1-2", "Reviewed.")
        page = fromstring('<page number="2"><text left="240" top="90" width="130"'
                          ' height="12">Nearby paragraph</text></page>')
        source = SimpleNamespace(
            source=Path("book.pdf"), poppler_bin=None, fonts={}, pages=[None, page], regions={2: [original]},
            report={"pages": [PAGE, PAGE], "layout": {"pages": [
                {"page": 1, "caption_candidates": []},
                {"page": 2, "caption_candidates": [CAPTION, {**CAPTION, "label": "1-2",
                                                          "bbox_pt": [60, 40, 100, 49]}]},
            ]}},
        )
        detector = Mock()
        detector.detect.return_value = [Detection((62, 80, 310, 227), .92)]
        add_automatic_crops(source, detector, Mock())
        [item] = source.report["automatic_crops"]["items"]
        self.assertEqual(item["reason"], "crosses_extracted_text")
        self.assertEqual(source.regions[2], [original])

        page.remove(page.find("text"))
        add_automatic_crops(source, detector, Mock())
        [item] = source.report["automatic_crops"]["items"]
        self.assertEqual((item["status"], item["description"]), ("applied", "A star schema."))
        self.assertEqual(source.regions[2][0], original)
