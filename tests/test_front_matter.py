import unittest
from pathlib import Path
from xml.etree.ElementTree import Element, SubElement, fromstring

from hermes.front_matter import identify_front_matter
from hermes.preview import PreviewSource, reconstruct_preview, render_blocks
from hermes.profiles import BookProfile


class FrontMatterTests(unittest.TestCase):
    def test_back_cover_and_attributed_reviews_use_separate_layouts(self):
        fonts = {"0": ("Serif", 10), "1": ("Display", 20)}
        pages = [Element("page", number=str(n), width="500", height="650") for n in range(1, 6)]
        for page, lines in (
            (pages[1], [(80, 110, 200, "1", "An Example Book"), (70, 560, 60, "0", "$45.00"),
                        (70, 580, 170, "0", "ISBN: 978-1-098-10830-4")]),
            (pages[2], [(90, 100, 320, "1", "Praise for An Example Book"),
                        (70, 200, 340, "0", "A useful book about"),
                        (165, 212, 245, "0", "a difficult subject."),
                        (170, 228, 240, "0", "There is more to say."),
                        (295, 244, 115, "0", "—Example Writer,"),
                        (320, 256, 90, "0", "Local Publisher")]),
            (pages[3], [(100, 60, 310, "0", "Another endorsement."),
                        (250, 76, 160, "0", "—Another Writer")]),
            (pages[4], [(65, 60, 350, "0", "Copyright and availability information.")]),
        ):
            for x, y, width, font, text in lines:
                element = SubElement(page, "text", left=str(x), top=str(y), width=str(width), height="10", font=font)
                element.text = text
        layouts = [{"heading_candidates": [], "caption_candidates": [], "margin_candidates": [],
                    "body_horizontal_bounds_pt": None} for _ in pages]
        bookmarks = [{"page": 5, "depth": 0, "title": "Copyright"}]
        identified = identify_front_matter(pages, layouts, fonts, 11, "An Example Book", bookmarks)
        self.assertEqual(identified, {2: "back_cover", 3: "endorsements", 4: "endorsements"})
        source = PreviewSource(
            Path("example.pdf"), None,
            {"layout": {"pages": layouts, "typical_body_font": {"family": "Serif", "size_pt": 11}}},
            pages, fonts, BookProfile(), {}, {}, set(), front_matter=identified,
        )
        _, blocks, _ = reconstruct_preview(source, 2, 5)
        html = fromstring("<main>" + render_blocks(blocks) + "</main>")
        self.assertEqual([p.text for p in html.findall("./blockquote/p")], [
            "A useful book about a difficult subject.", "There is more to say.", "Another endorsement.",
        ])
        self.assertEqual([p.text for p in html.findall("./p[@class='endorsement-credit']")], [
            "—Example Writer, Local Publisher", "—Another Writer",
        ])
