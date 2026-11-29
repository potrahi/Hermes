import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from xml.etree.ElementTree import fromstring

from hermes.crop_boundaries import extend_edge
from hermes.crop_detection import Detection, add_automatic_crops, boundary_candidates, choose_crop
from hermes.figure_discovery import drawing_groups, figure_candidates, page_frame, pdf_box
from hermes.regions import Region


CAPTION = {"type": "figure", "label": "1-1", "text": "Figure 1-1. A star schema.",
           "bbox_pt": [60, 230, 320, 244], "possible_inline_reference": False}
PAGE = {"width_pt": 400, "height_pt": 600}


class CropDetectionTests(unittest.TestCase):
    def test_matching_native_boundary_replaces_a_partial_model_box(self):
        model = Detection((70, 130, 300, 220), .68)
        bounds = (65, 90, 312, 224)
        evidence = [{"bbox_pt": bounds, "sources": ["pdf_image", "pdf_drawing", "layout_model"],
                     "model_confidence": model.score}]
        [candidate] = boundary_candidates([model], evidence, [CAPTION["bbox_pt"]], [])
        self.assertEqual(candidate.box, bounds)
        self.assertTrue(candidate.confirmed_boundary)
        self.assertEqual(boundary_candidates([model], evidence, [(330, 70, 380, 104)],
                                             [(60, 95, 110, 110)]), [model])
        drawings_only = [{**evidence[0], "sources": ["pdf_drawing", "layout_model"]}]
        self.assertEqual(boundary_candidates([model], drawings_only, [], []), [model])

    def test_raster_edge_stops_at_blank_gutter_and_ignores_separated_prose(self):
        projection = [True, True, False, False, False, True, True, False, True, True, True]
        self.assertEqual(extend_edge(projection, 9, -1, 9, 3), 5)
        self.assertEqual(extend_edge([True] * 7, 3, -1, 2, 3), 3)
        self.assertEqual(extend_edge([True] * 7, 3, -1, 5, 3), 0)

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

    @patch("hermes.crop_detection.document_geometry", return_value=({2: ([], [], False)}, []))
    def test_auto_crop_preserves_existing_regions_and_reports_unsafe_boxes(self, geometry):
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

    @patch("hermes.crop_detection.document_geometry")
    def test_discovery_runs_on_unlabelled_art_and_skips_text_only_pages(self, geometry):
        box = (60, 65, 250, 175)
        geometry.return_value = ({2: ([box], [], False), 3: ([], [], False)}, [])
        detector = Mock()
        detector.detect.return_value = [Detection((62, 67, 249, 173), .87)]
        source = SimpleNamespace(
            source=Path("book.pdf"), poppler_bin=None, regions={},
            report={"pages": [PAGE, PAGE, PAGE], "layout": {"pages": [
                {"page": page, "caption_candidates": []} for page in (1, 2, 3)
            ]}},
        )
        add_automatic_crops(source, detector, Mock())
        detector.detect.assert_called_once_with(source.source, 2, PAGE, None)
        result = source.report["automatic_crops"]
        self.assertEqual(result["items"], [])
        self.assertEqual(result["discovery"]["pages"][0]["candidates"], [{
            "bbox_pt": box, "sources": ["pdf_image", "layout_model"], "model_confidence": .87,
        }])
        self.assertEqual(source.regions, {})

    def test_drawings_group_locally_and_page_furniture_is_filtered(self):
        paths = [(60, 90, 100, 115), (103, 95, 155, 112), (155, 90, 200, 115), (103, 114, 155, 133),
                 (250, 290, 310, 323)]
        self.assertEqual(list(drawing_groups(paths)), [((60, 90, 200, 133), 4), ((250, 290, 310, 323), 1)])
        self.assertEqual(figure_candidates([(220, 8, 400, 210)], [],
                                          [Detection((330, 560, 398, 597), .98)], PAGE), [])

    def test_native_bounds_use_rotated_media_coordinates_when_crop_box_is_smaller(self):
        page = Mock()
        page.get_mediabox.return_value = (20, 40, 440, 600)
        page.get_bbox.return_value = (30, 60, 420, 580)
        page.get_rotation.return_value = 90
        geometry = {"width_pt": 560, "height_pt": 420}
        frame, rotation = page_frame(page, geometry)
        image = Mock(container=None)
        image.get_bounds.return_value = (95, 295, 365, 430)
        self.assertEqual(pdf_box(image, frame, rotation, geometry), (255, 75, 390, 345))
