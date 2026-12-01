import unittest
from xml.etree.ElementTree import Element, SubElement, fromstring

from hermes.callouts import find_callouts
from hermes.layout import Span, profile_layout, read_spans
from hermes.links import resolve_links
from hermes.passages import mark_indented_passages
from hermes.preview import assemble_blocks, classify_rows, follows_caption, is_running_label, render_blocks
from hermes.prose import Line, Run, append_line, page_rows
from hermes.regions import attach_captions


class ProseRegressionTests(unittest.TestCase):
    def test_inset_numbered_list_reflows_inside_the_passage(self):
        layout = {"body_horizontal_bounds_pt": [70, 430]}
        def line(left, top, value, kind="paragraph", marker=None):
            return Line(2, (left, top, left + 150, top + 10), top, (Run(value),), kind,
                        marker=marker, font=("Serif", 9))
        lines = [
            line(70, 80, "Read this as follows:"),
            line(88, 98, "Both conditions must hold:"),
            line(96, 116, "First condition", "list_item", "1"),
            line(108, 128, "continues here."),
            line(96, 145, "Second condition.", "list_item", "2"),
            line(88, 166, "Return the result."),
            line(70, 182, "Body resumes."),
        ]
        blocks = []
        assemble_blocks(blocks, mark_indented_passages(lines, layout["body_horizontal_bounds_pt"], 11),
                        layout, 11, set())
        root = fromstring("<main>" + render_blocks(blocks) + "</main>")
        inset = root.find("./div[@class='indented-passage']")
        self.assertEqual([item.text for item in inset.findall("./ol/li")],
                         ["First condition continues here.", "Second condition."])
        self.assertEqual(inset.findall("p")[-1].text, "Return the result.")
        self.assertEqual(root.findall("p")[-1].text, "Body resumes.")

    def test_mixed_monospace_and_prose_keep_inline_code(self):
        page = fromstring("""<page number="2" width="500" height="660">
          <text left="70" top="175" width="100" height="11" font="1">clock_gettime()</text>
          <text left="170" top="175" width="3" height="11" font="0">.</text>
        </page>""")
        layout = {"heading_candidates": [], "caption_candidates": [], "margin_candidates": [],
                  "body_horizontal_bounds_pt": [70, 430]}
        rows = page_rows(page, {"0": ("Serif", 11), "1": ("Mono", 10)}, layout, 11)[(0, 0)]
        [line] = list(classify_rows(rows, 2, 660, layout, None, 11, 0, None))
        self.assertEqual(line.kind, "paragraph")
        self.assertEqual(line.runs[0].styles, ("code",))
        self.assertEqual(line.text, "clock_gettime().")

    def test_dictionary_repairs_split_words_without_rewriting_compounds(self):
        examples = (
            ("practi-", "cally", set(), {"practically"}, "practically", False),
            ("compare-and-", "set", {"compare-and-set"}, set(), "compare-and-set", False),
            ("re-", "cover", set(), {"re", "cover", "recover"}, "re-cover", True),
            ("real‑", "time", set(), set(), "real‑time", False),
        )
        for left, right, words, dictionary, expected, review in examples:
            runs = [Run(left)]
            self.assertEqual(append_line(runs, [Run(right)], words, dictionary), review)
            self.assertEqual("".join(run.text for run in runs), expected)

    def test_confirmed_compounds_and_suspended_hyphens_leave_the_review_queue(self):
        examples = (
            ("a well-", "developed practice", {"well", "developed"}, "a well-developed practice"),
            ("a mid-", "to senior-level role", set(), "a mid- to senior-level role"),
        )
        for prefix, suffix, dictionary, expected in examples:
            runs = [Run(prefix)]
            self.assertFalse(append_line(runs, [Run(suffix)], set(), dictionary))
            self.assertEqual("".join(run.text for run in runs), expected)

        words = {"recover", "re-cover"}
        runs = [Run("can re-")]
        self.assertFalse(append_line(runs, [Run("cover data")], words, neighbors={("recover", "data")}))
        self.assertEqual("".join(run.text for run in runs), "can recover data")
        runs = [Run("may re-")]
        self.assertTrue(append_line(runs, [Run("cover this")], words))
        self.assertEqual("".join(run.text for run in runs), "may re-cover this")

    def test_signed_quote_and_colon_introduced_inset_keep_their_structure(self):
        layout = {"body_horizontal_bounds_pt": [70, 430]}
        def line(left, top, value, styles=(), kind="paragraph"):
            return Line(2, (left, top, left + 150, top + 10), top, (Run(value, styles),), kind,
                        font=("Serif", 9) if kind == "review" else ("Serif", 11))
        lines = [
            line(88, 110, "An opening quotation", ("em",), "review"),
            line(88, 122, "across two lines.", ("em",), "review"),
            line(102, 135, "—The author", kind="review"),
            line(70, 160, "The author offered this example:"),
            line(89, 175, "A separate block of prose"),
            line(89, 187, "with a second line."),
            line(70, 210, "Ordinary body text continues."),
            line(70, 230, "Another example:"),
            line(85, 245, "This is a normal first-line indent"),
            line(70, 258, "followed by ordinary prose."),
        ]
        blocks = []
        assemble_blocks(blocks, mark_indented_passages(lines, layout["body_horizontal_bounds_pt"], 11),
                        layout, 11, set())
        self.assertEqual([block["kind"] for block in blocks][:5],
                         ["quotation", "quote_credit", "paragraph", "inset", "paragraph"])
        rendered = fromstring("<main>" + render_blocks(blocks, image_sources={}) + "</main>")
        self.assertEqual(len(rendered.findall("div")), 1)
        self.assertEqual("".join(rendered.find("blockquote/p").itertext()),
                         "An opening quotation across two lines.")

    def test_regular_weight_inset_quotes_reflow_as_prose(self):
        layout = {"body_horizontal_bounds_pt": [70, 430]}
        def line(left, top, right, text, kind="review", font=9):
            return Line(2, (left, top, right, top + 10), top, (Run(text),), kind, font=("Serif", font))
        lines = [
            line(70, 85, 270, "Here is an example:", "paragraph", 11),
            line(88, 98, 420, "The definition is"),
            line(88, 110, 340, "continued here."),
            line(88, 127, 340, "This is a new paragraph."),
            line(102, 141, 320, "—The source"),
            line(70, 152, 270, "A second example:", "paragraph", 11),
            line(88, 165, 420, "This definition also"),
            line(88, 177, 340, "spans two lines."),
            line(70, 206, 396, "Normal paragraph.", "paragraph", 11),
        ]
        blocks = []
        assemble_blocks(blocks, mark_indented_passages(lines, layout["body_horizontal_bounds_pt"], 11),
                        layout, 11, set())
        html = fromstring("<main>" + render_blocks(blocks, image_sources={}) + "</main>")
        self.assertEqual([p.text for p in html.findall("blockquote/p")],
                         ["The definition is continued here.", "This is a new paragraph."])
        self.assertEqual(html.find("div/p").text, "This definition also spans two lines.")
        self.assertIsNone(html.find("aside"))

    def test_recurring_symbols_pair_with_a_text_lane_on_either_side(self):
        def paragraph(top, left, right, text):
            return Line(2, (left, top, right, top + 10), top, (Run(text),), "paragraph")

        lines = [
            paragraph(90, 110, 380, "First note."),
            paragraph(102, 110, 350, "Continuation."),
            paragraph(126, 60, 400, "The chapter continues here."),
            paragraph(180, 60, 335, "Note on the other side."),
            paragraph(192, 60, 250, "Another short line."),
            paragraph(203, 60, 400, "Back to full-width text."),
        ]
        left, right = (62, 91, 98, 120), (349, 181, 384, 218)
        self.assertEqual(list(find_callouts(lines, [left, right], 11, [])),
                         [(left, "left", 0, 2), (right, "right", 3, 5)])

    def test_running_labels_are_discarded_only_at_the_page_edges(self):
        self.assertTrue(is_running_label("Preface for the Third Edition", (240, 29, 400, 40), 660, small_type=True))
        self.assertTrue(is_running_label("C H A P T E R 3", (110, 29, 230, 40), 660, small_type=True))
        self.assertTrue(is_running_label("xiv | Preface", (70, 620, 172, 634), 660))
        self.assertTrue(is_running_label("xii", (430, 18, 460, 28), 660))
        self.assertFalse(is_running_label("xiv | Preface", (70, 320, 172, 334), 660))
        self.assertFalse(is_running_label("Contents", (70, 18, 250, 28), 660))
        self.assertTrue(is_running_label("X I I I", (420, 609, 432, 621), 661, small_type=True))
        self.assertTrue(is_running_label("xiv | Preface", (72, 610, 123, 621), 661, small_type=True))
        self.assertFalse(is_running_label("X I I I", (70, 320, 172, 334), 660, small_type=True))
        self.assertFalse(is_running_label("D", (70, 610, 90, 621), 661, small_type=True))
        for label in ("Foreword", "Foreword-XV", "X I V — About This Guide", "A Quick Start | XVI"):
            self.assertTrue(is_running_label(label, (70, 610, 160, 621), 661, small_type=True))
            self.assertFalse(is_running_label(label, (70, 320, 160, 331), 661, small_type=True))
        self.assertFalse(is_running_label("Foreword — CIVIL", (70, 610, 160, 621), 661, small_type=True))

    def test_running_roman_sequence_is_removed_even_for_a_single_capital(self):
        root = Element("pdf2xml")
        for number, label in enumerate(("I", "II", "I I I"), 2):
            page = SubElement(root, "page", number=str(number), width="500", height="660")
            SubElement(page, "text", font="0", left="70", top="200", width="160", height="10").text = "Body text"
            SubElement(page, "text", font="0", left="70", top="610", width="10", height="10").text = label
        layout = profile_layout(root, {"0": ("Serif", 11)}, [])["pages"]
        self.assertEqual([page["margin_candidates"][0]["signal"] for page in layout],
                         ["page_number_sequence"] * 3)

    def test_small_numbered_footnotes_keep_wrapped_lines_and_links(self):
        page = fromstring("""<page number="2" width="500" height="660">
          <text left="70" top="250" width="130" height="10" font="1">A quoted definition.</text>
          <text left="200" top="250" width="3" height="6" font="2">1</text>
          <text left="70" top="500" width="185" height="9" font="1">3. An unrelated small numbered item.</text>
          <text left="70" top="517" width="185" height="9" font="1">4. A table row with a border.</text>
          <text left="70" top="552" width="3" height="7" font="3">1</text>
          <text left="80" top="551" width="190" height="8" font="4">A definition that wraps onto</text>
          <text left="80" top="562" width="140" height="8" font="4">a continuation line.</text>
          <text left="70" top="575" width="165" height="8" font="4">2) Another note under the rule.</text>
          <text left="70" top="610" width="160" height="9" font="1">Foreword — XV</text>
        </page>""")
        fonts = {"1": ("Serif", 9), "2": ("Serif", 6), "3": ("Serif", 7), "4": ("Serif", 8)}
        layout = {"heading_candidates": [], "caption_candidates": [], "margin_candidates": [],
                  "body_horizontal_bounds_pt": [70, 430]}
        rows = page_rows(page, fonts, layout, 11)[(0, 0)]
        blocks = []
        lines = classify_rows(rows, 2, 660, layout, None, 11, 0, None,
                              get_rules=lambda: [(70, 506, 300, 507), (70, 513, 300, 514),
                                                 (70, 525, 300, 526), (70, 545, 160, 546)])
        assemble_blocks(blocks, lines, layout, 11, set())
        self.assertEqual(resolve_links(blocks)["footnotes"], 1)
        first, second = [block for block in blocks if block["kind"] == "footnote"]
        self.assertEqual([first["marker"], second["marker"]], ["1", "2"])
        self.assertEqual("".join(run.text for run in first["runs"]),
                         "1 A definition that wraps onto a continuation line.")
        rendered = render_blocks(blocks, image_sources={})
        self.assertIn('epub:type="noteref"', rendered)
        self.assertIn('epub:type="footnote"', rendered)
        self.assertIn('role="doc-backlink"', rendered)
        self.assertIn("An unrelated small numbered item.", rendered)
        self.assertIn("A table row with a border.", rendered)
        self.assertNotIn("Foreword", rendered)

    def test_list_items_consume_all_leading_bullets_but_keep_inline_symbols(self):
        page = fromstring("""<page number="2" width="500" height="660">
          <text left="80" top="80" width="5" height="10" font="0">•</text>
          <text left="80" top="80" width="5" height="10" font="0">•</text>
          <text left="90" top="80" width="160" height="10" font="0"><b>First item</b></text>
          <text left="80" top="103" width="190" height="10" font="0">■■ Second item with • inside.</text>
          <text left="80" top="126" width="175" height="10" font="0">1. Numbered item.</text>
        </page>""")
        layout = {"heading_candidates": [], "caption_candidates": [], "margin_candidates": [],
                  "body_horizontal_bounds_pt": [72, 430]}
        rows = page_rows(page, {"0": ("Serif", 11)}, layout, 11)[(0, 0)]
        blocks = []
        assemble_blocks(blocks, classify_rows(rows, 2, 660, layout, None, 11, 0, None), layout, 11, set())
        html = fromstring("<main>" + render_blocks(blocks, image_sources={}) + "</main>")
        self.assertEqual(["".join(li.itertext()) for li in html.findall(".//li")],
                         ["First item", "Second item with • inside.", "Numbered item."])
        self.assertEqual(html.find("./ul/li/strong").text, "First item")
        self.assertEqual(html.find("./ol/li").get("value"), "1")

    def test_outdented_paragraph_on_the_next_page_clears_the_list(self):
        layout = {"body_horizontal_bounds_pt": [72, 432]}
        blocks = []
        item = Line(20, (81, 573, 399, 584), 573, (Run("An earlier list item"),), "list_item", marker="•")
        para = Line(21, (72, 52, 169, 64), 52, (Run("And you will be able to:"),), "paragraph")
        assemble_blocks(blocks, [item], layout, 11, set())
        assemble_blocks(blocks, [para], layout, 11, set())
        self.assertEqual([block["kind"] for block in blocks], ["list_item", "paragraph"])

    def test_figure_caption_wraps_are_rendered_with_the_figure(self):
        root = Element("pdf2xml")
        page = SubElement(root, "page", number="2", width="500", height="660")
        fonts = {"0": ("Serif", 11), "1": ("Caption", 9)}
        for font, left, top, width, value in (
            ("0", 70, 70, 360, "This establishes the main body typeface used for the prose on this page."),
            ("1", 70, 100, 45, "Figure 2.1"),
            ("1", 122, 100, 265, "A long description that wraps to"),
            ("1", 70, 112, 65, "the figure's left edge."),
            ("0", 70, 124, 300, "The prose that follows belongs to the chapter."),
            ("1", 70, 170, 45, "Figure 2.2"),
            ("1", 122, 170, 300, "The first sentence fills most of the source line."),
            ("1", 122, 182, 125, "This is also part of the caption."),
            ("1", 122, 194, 155, "A separate short technical note."),
            ("1", 70, 240, 45, "Figure 2.3"),
            ("1", 122, 240, 120, "The illustration shows:"),
            ("1", 122, 252, 108, "• The first example."),
            ("1", 122, 264, 165, "• The second example"),
            ("1", 127, 276, 95, "with a wrapped line."),
            ("0", 70, 310, 360, "Ordinary body text has a different font and a different line spacing from the caption."),
            ("0", 70, 325, 360, "The main section continues here with another full line of body text across the page."),
            ("0", 70, 340, 360, "Several lines make up this paragraph, written in the same familiar typeface."),
            ("0", 70, 355, 360, "This continues the chapter narrative and never belongs to the description above."),
            ("0", 70, 370, 360, "These sentences represent the font used for the rest of the surrounding chapter."),
        ):
            span = SubElement(page, "text", font=font, left=str(left), top=str(top), width=str(width), height="9")
            span.text = value

        report = profile_layout(root, fonts, [])
        [layout] = report["pages"]
        layout["body_horizontal_bounds_pt"] = [70, 430]
        rows = page_rows(page, fonts, layout, 11)[(0, 0)]
        lines = list(classify_rows(rows, 2, 660, layout, report["typical_body_font"], 11, 0, None))
        for number, top in enumerate((100, 170, 240), 1):
            asset = {"caption_label": f"Figure 2.{number}", "description": "A figure."}
            lines.append(Line(2, (70, top - 20, 390, top - 6), top - 20, (), "figure", asset=asset))
        blocks = []
        assemble_blocks(blocks, sorted(lines, key=lambda line: line.flow_top), layout, 11, set())
        blocks = attach_captions(blocks)
        images = {block["id"]: "art.png" for block in blocks if block["kind"] == "figure"}
        html = fromstring("<section>" + render_blocks(blocks, image_sources=images) + "</section>")
        captions = html.findall("./figure/figcaption")
        self.assertEqual(["".join(element.itertext()) for element in captions[:2]], [
            "Figure 2.1 A long description that wraps to the figure's left edge.",
            "Figure 2.2 The first sentence fills most of the source line. This is also part of the caption.",
        ])
        self.assertEqual([br.tail for br in captions[2].findall("br")],
                         ["• The first example.", "• The second example with a wrapped line."])
        self.assertIn("The prose that follows belongs to the chapter.", [p.text for p in html.findall("p")])
        self.assertEqual(html.find("./aside/pre").text, "A separate short technical note.")

    def test_cross_page_figure_links_are_inline_references(self):
        root = Element("pdf2xml")
        page = SubElement(root, "page", number="2", width="500", height="660")
        fonts = {"0": ("Serif", 11), "1": ("Sans", 9)}
        body = SubElement(page, "text", left="65", top="70", width="350", height="11", font="0")
        body.text = "A long paragraph that establishes the body font for this test."
        for top, label, target in (
            ("150", "Figure 1-1", "book.html#1"),
            ("250", "Figure 1-2", "book.html#2"),
            ("350", "Figure 1-3", "https://example.com/book.html#1"),
            ("450", "Figure 1-4. A full caption.", "book.html#1"),
        ):
            text = SubElement(page, "text", left="70", top=top, width="150", height="9", font="1")
            anchor = SubElement(text, "a", href=target)
            SubElement(anchor, "i").text = label

        [layout] = profile_layout(root, fonts, [])["pages"]
        self.assertEqual(
            [(entry["label"], entry["possible_inline_reference"]) for entry in layout["caption_candidates"]],
            [("1-1", True), ("1-2", False), ("1-3", False), ("1-4", False)],
        )

    def test_nearby_technical_columns_are_not_caption_continuations(self):
        font = ("Sans", 9)
        caption = Line(1, (70, 100, 280, 109), 100, (Run("Figure 2.28 Data grouped by"),), "caption",
                       font=font, caption_body_left=124)
        first = Span("Column one", 124, 112, 45, 9, font)
        second = Span("Column two", 190, 112, 45, 9, font)
        self.assertFalse(follows_caption(caption, [first, second]))
        self.assertFalse(follows_caption(caption, [Span("New section", 124, 120, 55, 9, font)]))

    def test_small_caption_continuations_keep_text_styles_and_links(self):
        page = Element("page", number="1", width="500", height="660")
        fonts = {"0": ("Serif", 11), "1": ("Sans-Bold", 9), "2": ("Sans", 9)}
        for font, x, y, width, value in (
            ("1", 70, 100, 42, "Figure 2.28"), ("2", 124, 100, 135, "Data are grouped by"),
            ("2", 124, 112, 130, "subject area in the"), ("2", 124, 124, 74, "example."),
            ("2", 124, 136, 120, "A separate technical note."),
            ("0", 70, 155, 215, "The next paragraph remains separate."),
        ):
            element = SubElement(page, "text", left=str(x), top=str(y), width=str(width), height="9", font=font)
            if value == "example.":
                link = SubElement(element, "a", href="https://example.com/spec")
                SubElement(link, "i").text = value
            else:
                element.text = value

        caption = next(read_spans(page, fonts))
        layout = {"heading_candidates": [], "caption_candidates": [{**caption.evidence(), "possible_inline_reference": False}],
                  "margin_candidates": [], "body_horizontal_bounds_pt": [70, 430]}
        rows = page_rows(page, fonts, layout, 11)[(0, 0)]
        lines = classify_rows(rows, 1, 660, layout, {"family": "Serif", "size_pt": 11}, 11, 0, None)
        blocks = []
        assemble_blocks(blocks, lines, layout, 11, set())
        links = resolve_links(blocks)
        self.assertEqual([block["kind"] for block in blocks], ["caption", "review", "paragraph"])
        self.assertEqual("".join(run.text for run in blocks[0]["runs"]),
                         "Figure 2.28 Data are grouped by subject area in the example.")
        self.assertEqual(blocks[0]["source_regions"][0]["bbox_pt"], [70, 100, 259, 133])
        self.assertEqual(blocks[0]["runs"][-1].styles, ("em",))
        self.assertEqual(blocks[0]["runs"][-1].href, "https://example.com/spec")
        self.assertEqual(links["external"], 1)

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
