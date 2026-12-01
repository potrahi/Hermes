import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from hermes.book import book_sections, page_inventory
from hermes.ocr import OcrSelection, load_ocr, read_tsv, recover_page


HEADER = "level\tblock_num\tpar_num\tleft\ttop\twidth\theight\tconf\ttext\n"
RASTER = "1\t0\t0\t0\t0\t1200\t800\t-1\t\n"
GEOMETRY = {"text_span_count": 0, "width_pt": 600, "height_pt": 400}


class OcrTests(unittest.TestCase):
    def test_missing_language_is_reported_without_rendering_the_scan(self):
        source = SimpleNamespace(profile=SimpleNamespace(ocr=load_ocr({"pages": [1], "language": "rus"}, 1)),
                                 regions={}, report={"pages": [GEOMETRY]})
        with patch("hermes.ocr.tesseract_executable", return_value="tesseract"), \
                patch("hermes.ocr.installed_languages", return_value=("eng",)), \
                patch("hermes.ocr.render_pdf_page") as render, self.assertLogs("hermes.ocr", "WARNING"):
            result, blocks = recover_page(source, 1)
        self.assertEqual(result["status"], "unavailable")
        self.assertIn("rus", result["message"])
        self.assertEqual(blocks, [])
        render.assert_not_called()

    def test_recovers_paragraphs_with_page_coordinates_and_review_flags(self):
        blocks, stats = read_tsv(HEADER + RASTER + (
            '5\t1\t1\t100\t50\t200\t20\t91.2\t"Scanned"\n'
            "5\t1\t1\t330\t50\t90\t20\t92\ttext.\n"
            "5\t2\t1\t100\t190\t200\t22\t24\tAnother\n"
        ), 2, GEOMETRY)
        self.assertEqual(stats, {"word_count": 3, "paragraph_count": 2, "mean_confidence": 69.1,
                                 "low_confidence_words": 1})
        self.assertEqual(blocks[0]["runs"][0].text, '"Scanned" text.')
        self.assertEqual(blocks[0]["source_regions"], [{"page": 2, "bbox_pt": [50, 25, 210, 35]}])
        self.assertEqual(blocks[1]["review_flags"], ["ocr_text_needs_review"])

    def test_low_confidence_noise_does_not_become_searchable_text(self):
        blocks, stats = read_tsv(HEADER + RASTER + "5\t1\t1\t5\t6\t200\t21\t10\tNoise\n", 1, GEOMETRY)
        self.assertEqual(blocks, [])
        self.assertEqual(stats["word_count"], 1)
        self.assertEqual(stats["low_confidence_words"], 1)

    def test_automatic_ocr_retains_sparse_artwork_and_reviews_only_uncertain_paragraphs(self):
        strong = "5\t1\t1\t5\t6\t20\t21\t95\tword\n"
        weak = "5\t2\t1\t5\t55\t20\t21\t60\tword\n"
        sparse, _ = read_tsv(HEADER + RASTER + strong * 2, 1, GEOMETRY, automatic=True)
        self.assertEqual(sparse, [])
        blocks, _ = read_tsv(HEADER + RASTER + strong * 8 + weak, 1, GEOMETRY, automatic=True)
        self.assertEqual([block["review_flags"] for block in blocks], [[], ["ocr_text_needs_review"]])

    def test_automatic_ocr_skips_blank_pages_without_calling_tesseract(self):
        source = SimpleNamespace(
            profile=SimpleNamespace(ocr=None), automatic_ocr=OcrSelection(frozenset({2}), "eng"), regions={},
            report={"pages": [GEOMETRY, GEOMETRY], "pages_without_text": [1, 2]},
        )
        with patch("hermes.ocr.is_blank_page", return_value=True), patch("hermes.ocr.tesseract_executable") as lookup:
            self.assertIsNone(recover_page(source, 1))
            self.assertEqual(recover_page(source, 2)[0]["status"], "blank")
        lookup.assert_not_called()
        inventory = page_inventory(source, [], book_sections([], 2))
        self.assertEqual(inventory[2]["status"], "blank")

    def test_selected_native_page_is_preserved_and_missing_engine_reports_fallback(self):
        profile = SimpleNamespace(ocr=load_ocr({"pages": [2, 3]}, 3))
        source = SimpleNamespace(profile=profile, regions={}, report={
            "pages": [GEOMETRY, {**GEOMETRY, "text_span_count": 5}, GEOMETRY], "pages_without_text": [1, 3],
            "layout": {"pages": []},
        })
        with patch("hermes.ocr.tesseract_executable", return_value=None) as lookup:
            self.assertIsNone(recover_page(source, 1))
            self.assertEqual(recover_page(source, 2)[0]["status"], "skipped_native_text")
            with self.assertLogs("hermes.ocr", "WARNING"):
                self.assertEqual(recover_page(source, 3)[0]["status"], "unavailable")
        lookup.assert_called_once()
        blocks = [{"kind": "paragraph", "runs": [], "source_regions": [{"page": 2}]}]
        inventory = page_inventory(source, blocks, book_sections([], 3))
        self.assertEqual(inventory[2]["status"], "reflowed")
        self.assertEqual(inventory[3]["status"], "source_image_only")
        self.assertEqual(inventory[3]["fallback_reason"], "ocr_unavailable")

    def test_invalid_page_selection_and_language_are_rejected(self):
        for settings in ({"pages": [True]}, {"pages": [2, 2]}, {"pages": [4]},
                         {"pages": [1], "language": "-invalid"}):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                load_ocr(settings, 3)
