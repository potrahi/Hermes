import unittest
from xml.etree.ElementTree import Element, SubElement

from hermes.layout import profile_layout
from hermes.preview import assemble_blocks
from hermes.prose import Line, Run


class ProseRegressionTests(unittest.TestCase):
    def test_repeated_reference_fragments_are_kept_as_body_text(self):
        root = Element("pdf2xml")
        fonts = {"0": ("Serif", 11), "1": ("Sans", 9)}
        for number in range(1, 4):
            page = SubElement(root, "page", number=str(number), width="500", height="660")
            for font, top, text in (
                ("0", "52", "["),
                ("0", "65", "doi:"),
                ("0", "212", "A line in the body with the most common font."),
                ("1", "610", f"References | {number + 100}"),
            ):
                span = SubElement(page, "text", left="72", top=top, width="150", height="12", font=font)
                span.text = text

        report = profile_layout(root, fonts, [])
        for page in report["pages"]:
            [candidate] = page["margin_candidates"]
            self.assertEqual(candidate["signal"], "page_number_sequence")

    def test_continuations_keep_both_regions_and_references_stay_separate(self):
        layout = {"body_horizontal_bounds_pt": [72, 432]}
        blocks = []
        assemble_blocks(
            blocks, [Line(1, (72, 540, 432, 555), 540, (Run("Text con‐"),), "paragraph")],
            layout, 11, set(),
        )
        assemble_blocks(
            blocks, [
                Line(2, (72, 50, 432, 65), 50, (Run("tinues on the next page"),), "paragraph"),
                Line(2, (72, 74, 432, 89), 74, (Run("[12] A bibliography entry"),), "reference"),
            ],
            layout, 11, set(),
        )
        self.assertEqual("".join(run.text for run in blocks[0]["runs"]), "Text continues on the next page")
        self.assertEqual([region["page"] for region in blocks[0]["source_regions"]], [1, 2])
        self.assertEqual(blocks[1]["kind"], "reference")


if __name__ == "__main__":
    unittest.main()
