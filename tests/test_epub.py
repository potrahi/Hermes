import base64
import tempfile
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZIP_STORED, ZipFile

from hermes.epub import write_epub
from hermes.prose import Run


class EpubTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
