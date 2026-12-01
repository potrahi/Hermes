import base64
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET
from zipfile import ZIP_STORED, ZipFile

from hermes.book import Section, book_sections, insert_page_markers, page_inventory
from hermes.inspection import blank_raster
from hermes.epub import write_book_epub, write_epub
from hermes.prose import Run


class EpubTests(unittest.TestCase):
    def test_unresolved_page_content_is_reported_without_original_links(self):
        report = {"pages_without_text": [], "layout": {"pages": [
            {"page": 2, "flags": ["body_geometry_shift"]},
            {"page": 5, "flags": ["body_geometry_shift"]},
        ]}, "automatic_crops": {
            "items": [{"page": 2, "status": "applied"}, {"page": 4, "status": "needs_review"}],
            "discovery": {"pages": [
                {"page": page, "signals": ["pdf_image"], "candidates": [
                    {"sources": ["pdf_image"], "bbox_pt": [25, 30, 95, 98]},
                ]}
                for page in (2, 3)
            ]},
        }}
        blocks = [
            {"kind": "figure", "runs": [], "source_regions": [{"page": 2, "bbox_pt": [20, 20, 110, 110]}]},
            *({"kind": "paragraph", "runs": [Run("Readable text")], "source_regions": [{"page": number}]}
              for number in (3, 4, 5)),
        ]
        sections = [Section("Example", 2, 5, 0)]
        inventory = page_inventory(SimpleNamespace(report=report), blocks, sections)
        markers = [block for block in insert_page_markers(blocks, sections[0], inventory) if block["kind"] == "pagebreak"]
        self.assertEqual([marker.get("original") for marker in markers],
                         [None] * 4)
        self.assertEqual(inventory[3]["fallback_reason"], "unmatched_illustration")
        self.assertEqual(inventory[4]["fallback_reason"], "figure_crop_needs_review")

    def test_captionless_drawing_page_is_reported_when_model_fails(self):
        automatic = {
            "error": "Model unavailable",
            "discovery": {"pages": [{
                "page": 2, "signals": ["pdf_drawing"], "candidates": [{"sources": ["pdf_drawing"]}],
            }]},
        }
        prepared = SimpleNamespace(report={
            "automatic_crops": automatic, "pages_without_text": [], "layout": {"pages": [{"page": 2, "flags": []}]},
        })
        blocks = [{"kind": "paragraph", "runs": [Run("Chapter text")], "source_regions": [{"page": 2}]}]
        sections = [Section("A chapter", 2, 2, 0)]
        inventory = page_inventory(prepared, blocks, sections)
        self.assertEqual(inventory[2]["fallback_reason"], "unmatched_illustration")
        self.assertNotIn("original", insert_page_markers(blocks, sections[0], inventory)[0])
        del automatic["error"]
        self.assertEqual(page_inventory(prepared, blocks, sections)[2]["status"], "reflowed")

    def test_sparse_trim_marks_are_blank_but_central_ink_is_preserved(self):
        image = bytearray(b"\xff" * 10000)
        image[3] = 0
        self.assertTrue(blank_raster(image, 100, 100))
        image[5050] = 0
        self.assertFalse(blank_raster(image, 100, 100))

    def test_package_preserves_navigation_code_and_embedded_images(self):
        png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAACklEQVQIHWP4DwABAQEAWb2ncQAAAABJRU5ErkJggg=="

        def block(kind, block_id, text, **fields):
            return {
                "kind": kind, "id": block_id, "runs": [Run(text)],
                "source_regions": [{"page": 1}], "review_flags": [], **fields,
            }

        preview = {
            "title": "A chapter", "metadata": {"title": "An example book", "language": "en", "author": "A & B"},
            "source": {"sha256": "example"}, "page_range": [1, 2],
            "blocks": [
                block("heading", "chapter-title", "A chapter", level=1),
                block("heading", "section-title", "A section", level=2),
                block("code", "code-example", "if x < y:\n    print(x)"),
                block("figure", "figure-example", "", asset={
                    "caption_label": "Figure 1-1", "description": "An example.", "image_base64": png,
                }),
            ],
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "example.epub"
            write_epub(preview, path)
            with ZipFile(path) as archive:
                self.assertIsNone(archive.testzip())
                mime = archive.infolist()[0]
                self.assertEqual((mime.filename, mime.compress_type, mime.extra), ("mimetype", ZIP_STORED, b""))
                self.assertEqual(archive.read(mime), b"application/epub+zip")
                self.assertEqual(archive.read("EPUB/images/figure-example.png"), base64.b64decode(png))
                package = ET.fromstring(archive.read("EPUB/package.opf"))
                self.assertEqual(package.find(".//{*}creator").text, "A & B")
                self.assertEqual(package.find(".//{*}itemref").get("idref"), "chapter")
                navigation = ET.fromstring(archive.read("EPUB/nav.xhtml"))
                targets = [link.get("href") for link in navigation.findall(".//{*}a")]
                self.assertEqual(targets, ["chapter.xhtml#chapter-title", "chapter.xhtml#section-title"])
                chapter = ET.fromstring(archive.read("EPUB/chapter.xhtml"))
                self.assertEqual(chapter.find(".//{*}pre/{*}code").text, "if x < y:\n    print(x)")
                self.assertEqual(chapter.find(".//{*}img").get("src"), "images/figure-example.png")

    def test_full_book_interleaves_page_markers_and_links_across_sections(self):
        png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAACklEQVQIHWP4DwABAQEAWb2ncQAAAABJRU5ErkJggg==")
        outline = [
            {"page": 3, "depth": 0, "title": "Part One"},
            {"page": 5, "depth": 1, "title": "Chapter 1. A chapter"},
            {"page": 5, "depth": 2, "title": "A section"},
        ]
        sections = book_sections(outline, 5)
        self.assertEqual([(span.first_page, span.last_page) for span in sections], [(2, 2), (3, 4), (5, 5)])
        inventory = {
            1: {"status": "cover"}, 2: {"status": "reflowed", "fallback_reason": "printed_contents"},
            3: {"status": "reflowed", "fallback_reason": "unmatched_illustration"},
            4: {"status": "source_image_only"}, 5: {"status": "reflowed"},
        }
        book = {
            "title": "Example", "metadata": {"language": "en"}, "source": {"sha256": "example"},
            "inventory": inventory, "snapshots": {1: png, 4: png}, "sections": [
                {"title": section.title, "depth": section.depth, "pages": [section.first_page, section.last_page],
                 "blocks": insert_page_markers([], section, inventory)}
                for section in sections
            ],
        }
        book["sections"][0]["blocks"].append({
            "kind": "contents", "id": "book-contents", "source_regions": [{"page": 2}],
            "review_flags": [], "runs": [],
        })
        book["sections"][1]["blocks"].insert(1, {
            "id": "ref-3", "kind": "paragraph", "source_regions": [{"page": 3}], "review_flags": [],
            "runs": [Run("See Chapter 1", href="#pdf-page-5")],
        })
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "complete.epub"
            write_book_epub(book, path)
            with ZipFile(path) as archive:
                chapter = ET.fromstring(archive.read("EPUB/section-002.xhtml"))
                links = [node.get("href") for node in chapter.findall(".//{*}a")]
                self.assertEqual(links, ["section-003.xhtml#pdf-page-5"])
                contents = ET.fromstring(archive.read("EPUB/section-001.xhtml")).find(".//{*}nav")
                self.assertEqual([node.get("href") for node in contents.findall(".//{*}a")], [
                    "section-002.xhtml#pdf-page-3", "section-003.xhtml#pdf-page-5",
                ])
                nav = ET.fromstring(archive.read("EPUB/nav.xhtml"))
                page_list = nav.find('.//{*}nav[@{http://www.idpf.org/2007/ops}type="page-list"]')
                self.assertEqual([node.text for node in page_list.findall(".//{*}a")], ["1", "2", "3", "4", "5"])
                package = ET.fromstring(archive.read("EPUB/package.opf"))
                self.assertEqual(package.find('.//{*}item[@properties="cover-image"]').get("href"), "images/source-0001.png")
                self.assertEqual(package.findall('.//{*}itemref[@linear="no"]'), [])
                self.assertNotIn("EPUB/source-0003.xhtml", archive.namelist())
                self.assertEqual(chapter.find(".//{*}img").get("src"), "images/source-0004.png")


if __name__ == "__main__":
    unittest.main()
