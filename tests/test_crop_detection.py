import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from xml.etree.ElementTree import fromstring

from hermes.crop_boundaries import extend_edge
from hermes.crop_detection import (
    CropDetector, Detection, add_automatic_crops, assign_crops, boundary_candidates, choose_crop, panel_groups,
    complete_label_frame, recover_drawing_crop, recover_visible_figure, repair_edges, search_pdf_objects,
    include_table_note, search_typeset_figure, table_candidates,
)
from hermes.figure_discovery import drawing_groups, figure_candidates, page_frame, pdf_box
from hermes.layout import Span
from hermes.profiles import BookProfile
from hermes.regions import Region


CAPTION = {"type": "figure", "label": "1-1", "text": "Figure 1-1. A star schema.",
           "bbox_pt": [60, 230, 320, 244], "possible_inline_reference": False}
PAGE = {"width_pt": 400, "height_pt": 600}


class CropDetectionTests(unittest.TestCase):
    def test_captioned_short_table_uses_its_drawn_header_and_bottom_rule(self):
        table = {**CAPTION, "type": "table", "bbox_pt": [60, 120, 180, 132]}
        paths = [(60, 138, 150, 152), (150, 138, 250, 152),
                 (59.75, 166, 150.25, 166.5), (149.75, 166, 250.25, 166.5)]
        spans = [(63, 140, 100, 150), (153, 140, 185, 150), (65, 155, 110, 165)]
        candidates = table_candidates([], paths, spans)
        crop, reason = choose_crop(candidates, table, PAGE, [table["bbox_pt"]])
        self.assertIsNone(reason)
        self.assertEqual(crop.label, "table")
        self.assertEqual(crop.box, (57.75, 136, 252.25, 168.5))
        self.assertIsNone(choose_crop(candidates, CAPTION, PAGE, [CAPTION["bbox_pt"]])[0])

    def test_native_figure_keeps_adjacent_labels_but_stops_before_prose(self):
        shape = (140, 124, 315, 224)
        label = (78, 162, 134, 172)
        prose = (72, 100, 315, 113)
        context = ([], PAGE, [CAPTION["bbox_pt"]], (), [label, prose], [prose], [])
        result = search_pdf_objects(CAPTION, [shape], context, [])
        self.assertEqual(result.box, (76, 122, 317, 226))
        self.assertIn("attached_side_label", result.sources)

    def test_table_note_is_kept_with_its_matching_superscript(self):
        crop = Detection((60, 120, 300, 240), 0, ("pdf_table_rules",), "table")
        marker = Span("a", 64, 238, 4, 6, ("Serif", 6))
        note = Span("An explanation of the units.", 70, 239, 120, 10, ("Serif", 8))
        cell = Span("a", 110, 150, 4, 6, ("Serif", 6))
        self.assertEqual(include_table_note(crop, [marker, note], PAGE), crop)
        self.assertEqual(include_table_note(crop, [cell, marker, note], PAGE).box, (60, 120, 300, 250))

    def test_native_artwork_below_a_caption_stops_at_body_text(self):
        caption = {**CAPTION, "bbox_pt": [60, 70, 320, 84]}
        shapes = [(62, 90, 315, 130), (64, 150, 313, 185), (60, 239, 315, 284)]
        context = ([], PAGE, [caption["bbox_pt"]], (), [], [(60, 196, 320, 211)], [])
        result = search_pdf_objects(caption, shapes, context, [], below=True)
        self.assertEqual(result.box, (60, 88, 317, 187))
        blocked = ([], PAGE, [caption["bbox_pt"]], (), [], [(60, 85, 320, 89)], [])
        self.assertIsNone(search_pdf_objects(caption, shapes, blocked, [], below=True))

    @patch("hermes.crop_detection.render_crop_png", return_value=b"raster")
    @patch("hermes.crop_detection.local_ink_bounds", return_value=(65, 96, 310, 181))
    def test_raster_recovery_uses_the_space_below_a_top_caption(self, ink, render):
        caption = {**CAPTION, "bbox_pt": [60, 70, 320, 84]}
        match = Detection((62, 93, 315, 183), .63)
        context = ([], PAGE, [caption["bbox_pt"]], (), [], [(60, 196, 320, 211)], [])
        prepared = SimpleNamespace(source=Path("book.pdf"), poppler_bin=None)
        crop = recover_visible_figure(prepared, 2, match, caption, context, [], [])
        self.assertEqual(crop.box, (63, 94, 312, 183))
        render.assert_called_once_with(prepared.source, 2, (26, 86, 357, 194), None, scale=3)

    def test_page_assignment_separates_stacked_figures_and_leaves_ties_unmatched(self):
        second = {**CAPTION, "bbox_pt": [60, 450, 320, 464]}
        captions = [("Figure 1-1", CAPTION), ("Figure 1-2", second)]
        boxes = [item["bbox_pt"] for _, item in captions]
        upper = Detection((65, 80, 315, 224), .84)
        lower = Detection((65, 278, 315, 439), .95)
        result = assign_crops([lower, upper], captions, PAGE, boxes, ())
        self.assertEqual(result["Figure 1-1"][0].box[1], 78)
        self.assertEqual(result["Figure 1-2"][0].box[1], 276)
        tied = [(label, {**CAPTION, "bbox_pt": [62, y, 273, y + 10]})
                for label, y in (("Figure 1-1", 67), ("Figure 1-2", 227))]
        self.assertTrue(all(result[0] is None for result in
                            assign_crops([upper], tied, PAGE, [item["bbox_pt"] for _, item in tied], ()).values()))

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

    def test_shared_drawing_groups_panels_without_crossing_caption_or_prose(self):
        panels = [Detection((65, 45, 305, 112), .48), Detection((74, 145, 311, 222), .57)]
        drawing = (66, 43, 312, 224)
        caption_boxes = [CAPTION["bbox_pt"]]
        groups = panel_groups(panels, [], [drawing], [], PAGE, caption_boxes, [], [])
        [group] = groups
        self.assertEqual(group.box, (65, 43, 312, 224))
        match, reason = choose_crop([*panels, group], CAPTION, PAGE, caption_boxes)
        self.assertIsNone(reason)
        self.assertEqual(match.box, (63, 41, 314, 226))

        between = (70, 120, 300, 136)
        self.assertEqual(panel_groups(panels, [], [drawing], [], PAGE, [*caption_boxes, between], [], []), [])
        self.assertEqual(panel_groups(panels, [], [drawing], [], PAGE, caption_boxes, [between], [between]), [])
        self.assertEqual(panel_groups(panels, [], [], [], PAGE, caption_boxes, [], []), [])

    def test_scan_panels_with_distinct_captions_are_not_combined(self):
        panels = [Detection((60, 80, 170, 223), .84), Detection((192, 79, 315, 222), .82)]
        edges = [{"bbox_pt": panel.box, "sources": ["layout_model", "raster_edges"]} for panel in panels]
        left, right = (60, 230, 170, 244), (192, 230, 316, 244)
        combined = panel_groups(panels, [], [], edges, PAGE, [left, right], [], [])
        self.assertEqual(len(combined), 1)
        matched = assign_crops([*panels, *combined], [
            ("Figure 1-1", {**CAPTION, "bbox_pt": left}), ("Figure 1-2", {**CAPTION, "bbox_pt": right}),
        ], PAGE, [left, right], ())
        self.assertEqual([item[0].box for item in matched.values()], [(58, 78, 172, 225), (190, 77, 317, 224)])

    def test_edge_repair_requires_a_short_label_attached_to_a_local_drawing(self):
        match = Detection((60, 70, 315, 220), .61)
        bounds = (100, 215, 150, 225)
        label = SimpleNamespace(text="transaction", evidence=lambda: {"bbox_pt": bounds})
        path = (80, 130, 250, 216)
        repaired = repair_edges(match, PAGE, [path], [label], [CAPTION["bbox_pt"]], [])
        self.assertEqual(repaired.box, (60, 70, 315, 226.5))
        self.assertEqual(repaired.sources, ("internal_label",))
        self.assertTrue(repaired.confirmed_boundary)
        self.assertEqual(repair_edges(match, PAGE, [], [label], [], []), match)
        self.assertEqual(repair_edges(match, PAGE, [path], [label], [], [bounds]), match)
        self.assertEqual(repair_edges(match, PAGE, [path], [label], [(80, 226, 290, 239)], []), match)
        wide_label = SimpleNamespace(text="Wide label", evidence=lambda: {"bbox_pt": (30, 150, 100, 163)})
        self.assertEqual(repair_edges(match, PAGE, [path], [wide_label], [], []), match)
        label.text = "The following section describes a different transaction."
        self.assertEqual(repair_edges(match, PAGE, [path], [label], [], []), match)

    def test_frame_repair_can_preserve_a_border_without_collecting_new_text(self):
        match = Detection((60, 70, 315, 220), .82)
        frame = (280, 90, 326, 150)
        repaired = repair_edges(match, PAGE, [frame], [], [], [])
        self.assertEqual(repaired.box, (60, 70, 327.5, 220))
        self.assertEqual(repaired.sources, ("pdf_frame",))
        heading = SimpleNamespace(text="Next chart", evidence=lambda: {"bbox_pt": (317, 145, 365, 153)})
        self.assertEqual(repair_edges(match, PAGE, [frame], [heading], [], []), match)
        self.assertEqual(repair_edges(match, PAGE, [(310, 90, 326, 150)], [], [], []), match)

    def test_recovered_label_uses_a_matching_frame_for_remaining_header_fragments(self):
        match = Detection((60, 91, 315, 220), .61, ("internal_label", "pdf_frame"))
        drawing = (62, 69, 320, 219)
        fragment = SimpleNamespace(text=")", evidence=lambda: {"bbox_pt": (302, 72, 305, 80)})
        self.assertEqual(complete_label_frame(match, PAGE, [drawing], [fragment], [], []).box,
                         (60, 67.5, 321.5, 220.5))
        heading = SimpleNamespace(text="Next chart", evidence=lambda: {"bbox_pt": (45, 72, 72, 80)})
        self.assertEqual(complete_label_frame(match, PAGE, [drawing], [heading], [], []), match)
        self.assertEqual(complete_label_frame(match, PAGE, [drawing], [fragment], [(60, 65, 130, 80)], []),
                         match)

    def test_drawing_geometry_recovers_a_weak_match_with_one_clear_caption(self):
        match = Detection((62, 80, 307, 214), .46)
        drawing = (64, 78, 312, 219)
        caption_boxes = [CAPTION["bbox_pt"]]
        context = ([], PAGE, caption_boxes, (), [], [], [])
        result = recover_drawing_crop(match, CAPTION, [drawing], context, [])
        self.assertEqual(result.box, (62, 76, 314, 221))
        self.assertEqual(result.score, .46)
        self.assertIn("caption_geometry", result.sources)
        self.assertTrue(result.confirmed_boundary)

        self.assertIsNone(recover_drawing_crop(match, CAPTION, [(65, 80, 170, 219)], context, []))
        self.assertIsNone(recover_drawing_crop(match, CAPTION, [drawing], context, [(305, 90, 330, 110)]))
        blocked = ([], PAGE, caption_boxes, (), [], [(70, 222, 300, 229)], [])
        self.assertIsNone(recover_drawing_crop(match, CAPTION, [drawing], blocked, []))
        competing = ([], PAGE, [*caption_boxes, (65, 64, 280, 70)], (), [], [], [])
        self.assertIsNone(recover_drawing_crop(match, CAPTION, [drawing], competing, []))

    def test_caption_search_keeps_two_panels_and_stops_at_prose(self):
        shapes = [(62, 125, 315, 160), (64, 180, 313, 220), (60, 30, 315, 62)]
        caption_boxes = [CAPTION["bbox_pt"]]
        context = ([], PAGE, caption_boxes, (), [], [(60, 72, 325, 92)], [])
        result = search_pdf_objects(CAPTION, shapes, context, [])
        self.assertEqual(result.box, (60, 123, 317, 222))
        self.assertIn("caption_pdf_objects", result.sources)
        self.assertIsNone(search_pdf_objects(CAPTION, shapes, context, [(60, 176, 320, 230)]))

    def test_caption_search_recovers_a_typeset_figure_without_model_shapes(self):
        coords = [(x, y, x+70, y+8) for x in (65, 160) for y in (172, 184, 196, 208)]
        text = [SimpleNamespace(font=("Small", 9), evidence=lambda box=box: {"bbox_pt": box}) for box in coords]
        body = {"family": "Body", "size_pt": 11}
        context = ([], PAGE, [CAPTION["bbox_pt"]], (), coords, [], [])
        result = search_typeset_figure(CAPTION, text, body, context, [])
        self.assertEqual(result.box, (63, 170, 232, 218))
        self.assertEqual(result.sources, ("caption_typeset",))
        text[-1].font = ("Body", 11)
        self.assertIsNone(search_typeset_figure(CAPTION, text, body, context, []))

    @patch("hermes.crop_detection.render_crop_png", return_value=b"image")
    @patch("hermes.crop_detection.local_ink_bounds", return_value=(62, 96, 315, 218))
    def test_visible_artwork_respects_prose_and_matches_the_detection(self, ink, render):
        prepared = SimpleNamespace(source=Path("book.pdf"), poppler_bin=None)
        match = Detection((55, 75, 320, 221), .55)
        context = ([], PAGE, [CAPTION["bbox_pt"]], (), [], [(60, 35, 320, 92)], [])
        accepted = recover_visible_figure(prepared, 2, match, CAPTION, context, [], [])
        self.assertEqual(accepted.box, (60, 94, 317, 220))
        self.assertEqual(accepted.sources, ("caption_raster",))
        render.assert_called_once_with(prepared.source, 2, (26, 94, 362, 228), None, scale=3)
        self.assertIsNone(recover_visible_figure(prepared, 2, match, CAPTION, context, [(100, 105, 120, 140)], []))
        dotted_rule = (95, 170, 330, 179)
        context = ([], PAGE, [CAPTION["bbox_pt"]], (), [dotted_rule], [], [])
        accepted = recover_visible_figure(prepared, 2, match, CAPTION, context, [], [])
        self.assertEqual(accepted.box, (60, 94, 331, 220))
        context = ([], PAGE, [CAPTION["bbox_pt"]], (), [dotted_rule], [dotted_rule], [])
        self.assertIsNone(recover_visible_figure(prepared, 2, match, CAPTION, context, [], []))
        ink.return_value = (64, 195, 135, 218)
        self.assertIsNone(recover_visible_figure(prepared, 2, match, CAPTION, context, [], []))

    @patch("hermes.crop_detection.document_geometry", return_value=({2: ([], [], False, ())}, []))
    @patch("hermes.crop_detection.render_crop_png", return_value=b"image")
    @patch("hermes.crop_detection.local_ink_bounds", return_value=(63, 103, 315, 218))
    def test_raster_recovery_keeps_short_preceding_prose_outside_the_crop(self, ink, render, geometry):
        page = fromstring('<page number="2"><text left="60" top="80" width="80" height="11" '
                          'font="0">End of paragraph.</text></page>')
        source = SimpleNamespace(
            source=Path("book.pdf"), poppler_bin=None, regions={}, profile=BookProfile(), pages=[None, page],
            fonts={"0": ("Body", 11)}, report={"pages": [PAGE, PAGE], "layout": {
                "typical_body_font": {"family": "Body", "size_pt": 11},
                "pages": [{"page": 2, "caption_candidates": [CAPTION]}],
            }},
        )
        detector = Mock()
        detector.detect.return_value = [Detection((62, 77, 315, 222), .55)]
        detector.detect_region.return_value = []
        add_automatic_crops(source, detector, Mock())
        [item] = source.report["automatic_crops"]["items"]
        self.assertEqual(item["status"], "applied")
        self.assertEqual(item["bbox_pt"], (61, 101, 317, 220))
        render.assert_called_once_with(source.source, 2, (26, 93, 359, 228), None, scale=3)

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
        close_to_caption = Detection((62, 80, 310, 229), .92)
        self.assertEqual(choose_crop([close_to_caption], CAPTION, PAGE, boxes)[0].box, (60, 78, 312, 230))
        different = Detection((60, 160, 180, 226), .9)
        self.assertEqual(choose_crop([central, different], CAPTION, PAGE, boxes),
                         (None, "ambiguous_detection"))

    @patch("hermes.crop_detection.document_geometry", return_value=({2: ([], [], False, ())}, []))
    @patch("hermes.crop_detection.recover_visible_figure", return_value=None)
    def test_auto_crop_preserves_existing_regions_and_reports_unsafe_boxes(self, artwork, geometry):
        original = Region((50, 50, 90, 76), "Figure 1-2", "Reviewed.")
        page = fromstring('<page number="2"><text left="240" top="90" width="130"'
                          ' height="12">Nearby paragraph</text></page>')
        source = SimpleNamespace(
            source=Path("book.pdf"), poppler_bin=None, fonts={}, pages=[None, page], regions={2: [original]},
            profile=BookProfile(),
            report={"pages": [PAGE, PAGE], "layout": {"pages": [
                {"page": 1, "caption_candidates": []},
                {"page": 2, "caption_candidates": [CAPTION, {**CAPTION, "label": "1-2",
                                                          "bbox_pt": [60, 40, 100, 49]}]},
            ]}},
        )
        detector = Mock()
        detector.detect.return_value = [Detection((62, 80, 310, 227), .92)]
        detector.detect_region.return_value = [Detection((62, 80, 310, 227), .91)]
        add_automatic_crops(source, detector, Mock())
        [item] = source.report["automatic_crops"]["items"]
        self.assertEqual(item["reason"], "crosses_extracted_text")
        self.assertEqual(item["retry"]["reason"], "crosses_extracted_text")
        self.assertEqual(source.regions[2], [original])

        page.remove(page.find("text"))
        add_automatic_crops(source, detector, Mock())
        [item] = source.report["automatic_crops"]["items"]
        self.assertEqual((item["status"], item["description"]), ("applied", "A star schema."))
        self.assertEqual(source.regions[2][0], original)

    @patch("hermes.crop_detection.document_geometry", return_value=({2: ([], [], False, ())}, []))
    def test_focused_detection_recovers_a_weak_match(self, geometry):
        detector = Mock()
        detector.detect.return_value = [Detection((62, 82, 308, 222), .65)]
        detector.detect_region.return_value = [Detection((61, 80, 310, 226), .86)]
        source = SimpleNamespace(
            source=Path("book.pdf"), poppler_bin=None, regions={}, profile=BookProfile(), fonts={},
            pages=[None, fromstring('<page number="2" />')],
            report={"pages": [PAGE, PAGE], "layout": {"pages": [{"page": 2, "caption_candidates": [CAPTION]}]}},
        )
        add_automatic_crops(source, detector, Mock())
        [item] = source.report["automatic_crops"]["items"]
        self.assertEqual(item["retry"], {
            "initial_reason": "low_confidence", "window_pt": (36, 56, 334, 230), "status": "applied",
        })
        self.assertEqual(item["boundary_sources"], ("focused_model",))
        self.assertEqual(source.regions[2][0].box, (59, 78, 312, 228))

    @patch("hermes.crop_detection.document_geometry", return_value=({2: ([], [], False, ())}, []))
    def test_table_candidate_requires_a_figure_caption_and_visual_agreement(self, geometry):
        table = Detection((62, 82, 308, 222), .64, label="table")
        image = Detection((61, 80, 310, 224), .54)
        table_caption = {**CAPTION, "type": "table", "text": "Table 1-2. Sales.",
                         "label": "1-2", "bbox_pt": [60, 67, 220, 79]}
        for name, captions, focused, prose, expected in (
            ("confirmed figure", [CAPTION], [image], [], True),
            ("printed table caption", [table_caption, CAPTION], [image], [], False),
            ("no figure caption", [table_caption], [image], [], False),
            ("no agreement", [CAPTION], [Detection((61, 165, 310, 224), .54)], [], False),
            ("table twice", [CAPTION], [table], [], False),
            ("intervening prose", [CAPTION], [image], [(65, 227, 315, 229)], False),
        ):
            with self.subTest(name=name), patch("hermes.crop_detection.protected_prose", return_value=prose):
                detector = Mock()
                detector.detect.return_value = [table]
                detector.detect_region.return_value = focused
                source = SimpleNamespace(
                    source=Path("book.pdf"), poppler_bin=None, regions={}, profile=BookProfile(), fonts={},
                    pages=[None, fromstring('<page number="2" />')],
                    report={"pages": [PAGE, PAGE], "layout": {"pages": [{"page": 2, "caption_candidates": captions}]}},
                )
                add_automatic_crops(source, detector, Mock())
                self.assertEqual(bool(source.regions), expected)
                if expected:
                    [item] = source.report["automatic_crops"]["items"]
                    self.assertEqual(item["boundary_sources"], ("layout_table", "focused_model"))
                    self.assertEqual(item["status"], "applied")
                    self.assertEqual(source.regions[2][0].box, (60, 80, 310, 224))

    @patch("hermes.crop_detection.document_geometry", return_value=({2: ([], [], False, ())}, []))
    def test_missing_model_files_leave_caption_available_for_source_fallback(self, geometry):
        source = SimpleNamespace(
            source=Path("book.pdf"), poppler_bin=None, regions={}, profile=BookProfile(), fonts={},
            pages=[None, fromstring('<page number="2" />')],
            report={"pages": [PAGE, PAGE], "layout": {"pages": [{"page": 2, "caption_candidates": [CAPTION]}]}},
        )
        with tempfile.TemporaryDirectory() as folder, self.assertLogs("hermes.crop_detection", "WARNING"):
            add_automatic_crops(source, CropDetector(Path(folder)), Mock())
        result = source.report["automatic_crops"]
        self.assertIn("model files are missing", result["error"])
        self.assertEqual(result["items"], [{
            "page": 2, "caption": "Figure 1-1", "status": "needs_review", "reason": "model_unavailable",
        }])
        self.assertEqual(source.regions, {})

    @patch("hermes.crop_detection.document_geometry")
    def test_discovery_runs_on_unlabelled_art_and_skips_text_only_pages(self, geometry):
        box = (60, 65, 250, 175)
        geometry.return_value = ({2: ([box], [], False, ()), 3: ([], [], False, ())}, [])
        detector = Mock()
        detector.detect.return_value = [Detection((62, 67, 249, 173), .87)]
        page = fromstring('<page number="2"><text left="60" top="190" width="150"'
                          ' height="12">Text below the diagram.</text></page>')
        source = SimpleNamespace(
            source=Path("book.pdf"), poppler_bin=None, regions={}, profile=BookProfile(),
            fonts={}, pages=[None, page, None],
            report={"pages": [PAGE, PAGE, PAGE], "layout": {"pages": [
                {"page": page, "caption_candidates": []} for page in (1, 2, 3)
            ]}},
        )
        add_automatic_crops(source, detector, Mock())
        detector.detect.assert_called_once_with(source.source, 2, PAGE, None)
        result = source.report["automatic_crops"]
        [region] = source.regions[2]
        self.assertTrue(region.unlabelled)
        self.assertTrue(result["items"][0]["unlabelled"])
        self.assertEqual(result["discovery"]["pages"][0]["candidates"], [{
            "bbox_pt": box, "sources": ["pdf_image", "layout_model"], "model_confidence": .87,
        }])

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
