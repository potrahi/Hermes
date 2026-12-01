import unittest

from hermes.layout import Span
from hermes.links import resolve_links
from hermes.preview import format_code_block
from hermes.prose import Fragment, Line, Run, code_block_kind, read_code_row


class CodeAndLinkTests(unittest.TestCase):
    def test_code_uses_geometry_for_spaces_and_keeps_literal_characters(self):
        mono = ("ExampleMono", 9)
        parts = [("list", 16), ("<", 32), ("string", 36), (">", 60), ("value", 68)]
        row = [
            Fragment(Span(text, left, 10, len(text) * 4, 8, mono), (Run(text),))
            for text, left in parts
        ]
        row.insert(1, row[0])
        text, pitch = read_code_row(row)
        lines = [
            Line(1, (8, 0, 12, 8), 0, (Run("{"),), "code", code_pitch=4),
            Line(1, (16, 10, 88, 18), 10, (Run(text),), "code", code_pitch=pitch),
            Line(1, (8, 20, 12, 28), 20, (Run("}"),), "code", code_pitch=4),
        ]
        self.assertEqual(format_code_block(lines), "{\n  list<string> value\n}")

    def test_code_and_program_output_have_distinct_structures(self):
        self.assertEqual(code_block_kind("WHERE product_sk IN (30, 68, 69):"), "code")
        self.assertEqual(code_block_kind("S3://example-bucket/data.json"), "code")
        self.assertEqual(code_block_kind("482 /index.html\n 59 /favicon.ico"), "program_output")
        self.assertEqual(code_block_kind("NAME     City\nAlbert   London"), "review")

    def test_links_require_matching_labels_and_footnotes_get_backlinks(self):
        blocks = [
            {
                "id": "paragraph", "kind": "paragraph", "source_regions": [{"page": 2}],
                "runs": [
                    Run("“Storage” on page 9", source_href="book.html#3"),
                    Run("unrelated text", source_href="book.html#3"),
                    Run("malformed", source_href="javascript:alert(1)"),
                    Run("i", ("sup",)),
                ],
            },
            {
                "id": "section", "kind": "heading", "level": 2,
                "source_regions": [{"page": 3}], "runs": [Run("Storage")],
            },
            {
                "id": "note", "kind": "footnote", "marker": "i",
                "source_regions": [{"page": 2}], "runs": [Run("i. A footnote.")],
            },
        ]
        summary = resolve_links(blocks)
        self.assertEqual(summary, {"internal": 1, "external": 0, "footnotes": 1, "unresolved_pdf_runs": 2})
        self.assertEqual([run.href for run in blocks[0]["runs"]], ["#section", None, None, "#note"])
        self.assertEqual(blocks[2]["backlinks"], [blocks[0]["runs"][3].anchor])


if __name__ == "__main__":
    unittest.main()
