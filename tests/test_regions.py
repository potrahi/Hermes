import unittest

from hermes.layout import Span
from hermes.preview import render_preview
from hermes.prose import Run
from hermes.regions import Region, attach_captions, recover_table


class RegionTests(unittest.TestCase):
    def test_grid_recovers_multiline_headers_and_preserves_cell_values(self):
        region = Region((0, 0, 100, 40), "Table 1-1", "A test table.", (0, 50, 100), (0, 25, 40))
        spans = [
            Span("Result", 55, 5, 20, 5, None), Span("Date", 5, 5, 20, 5, None),
            Span("Key", 5, 13, 15, 5, None), Span("42", 55, 30, 10, 5, None),
            Span("001", 5, 30, 12, 5, None),
        ]
        self.assertEqual(recover_table(spans, region), ([["Date Key", "Result"], ["001", "42"]], None))

    def test_table_rejects_text_that_crosses_a_cell_boundary(self):
        region = Region((0, 0, 100, 50), "Table 1-1", "A test table.", (0, 50, 100), (0, 25, 50))
        self.assertEqual(
            recover_table([Span("Two cells", 30, 5, 45, 10, None)], region),
            (None, "text_crosses_table_cell_boundary"),
        )

    def test_caption_moves_into_figure_with_original_link_id(self):
        caption = {
            "id": "caption-1", "kind": "caption", "runs": [Run("Figure 1-1. Diagram")],
            "source_regions": [{"page": 5}], "review_flags": [],
        }
        figure = {
            "id": "figure-1", "kind": "figure", "runs": [],
            "source_regions": [{"page": 5}], "review_flags": [],
            "asset": {"caption_label": "Figure 1-1", "description": "A diagram.", "image_base64": "AAAA"},
        }
        blocks = attach_captions([figure, caption])
        self.assertEqual(len(blocks), 1)
        html = render_preview({"title": "A chapter", "blocks": blocks})
        self.assertIn('<figcaption id="caption-1">Figure 1-1. Diagram</figcaption>', html)

    def test_caption_printed_above_figure_stays_above_it(self):
        caption = {
            "id": "caption", "kind": "caption", "runs": [Run("Figure 2-1. Workflow")],
            "source_regions": [{"page": 5, "bbox_pt": [12, 20, 140, 32]}], "review_flags": [],
        }
        figure = {
            "id": "figure", "kind": "figure", "runs": [],
            "source_regions": [{"page": 5, "bbox_pt": [12, 36, 150, 180]}], "review_flags": [],
            "asset": {"caption_label": "Figure 2-1", "description": "A workflow.", "image_base64": "AAAA"},
        }
        html = render_preview({"title": "A chapter", "blocks": attach_captions([caption, figure])})
        self.assertLess(html.index('<figcaption id="caption">'), html.index('<img src="data:'))


if __name__ == "__main__":
    unittest.main()
