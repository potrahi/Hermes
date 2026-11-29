import unittest
from xml.etree import ElementTree as ET

from hermes.equations import MATHML_NAMESPACE, presentation_mathml, render_mathml
from hermes.layout import Span
from hermes.regions import check_equation_bounds, parse_regions
from hermes.web_review import revised_profile


REPORT = {"page_count": 1, "pages": [{"width_pt": 300, "height_pt": 400}]}
MATHML = "<math><mfrac><msubsup><mi>x</mi><mi>i</mi><mn>2</mn></msubsup><mn>2</mn></mfrac></math>"
EQUATION = {
    "page": 1, "kind": "equation", "caption": "Equation 1", "description": "A fraction.",
    "bbox_pt": [60, 70, 145, 120], "mathml": MATHML,
}


class EquationTests(unittest.TestCase):
    def test_mathml_preserves_grouping_and_escapes_fallback_text(self):
        source = MATHML.replace("<math>", f'<math xmlns="{MATHML_NAMESPACE}">')
        normal = presentation_mathml(source)
        root = ET.fromstring(render_mathml(normal, 'x & "i"', "images/formula.png"))
        self.assertEqual(root.attrib["altimg"], "images/formula.png")
        self.assertEqual(root.attrib["alttext"], 'x & "i"')
        namespace = {"m": MATHML_NAMESPACE}
        self.assertEqual([node.text for node in root.findall("m:mfrac/m:msubsup/*", namespace)], ["x", "i", "2"])

    def test_rejects_unverified_markup_structure_and_external_content(self):
        for markup in (
            '<math><mi onclick="example">x</mi></math>',
            '<math><mfrac><mi>x</mi></mfrac></math>',
            '<math><apply><plus/><ci>x</ci></apply></math>',
            '<!DOCTYPE math [<!ENTITY x "example">]><math><mi>&x;</mi></math>',
            '<math><mtd><mi>x</mi></mtd></math>',
            '<math><mi xmlns="urn:other">x</mi></math>',
        ):
            with self.subTest(markup=markup), self.assertRaises(ValueError):
                presentation_mathml(markup)

    def test_crop_must_preserve_nearby_text_spans(self):
        with self.assertRaisesRegex(ValueError, "page 1 cuts through"):
            check_equation_bounds((50, 40, 100, 75), [Span("A longer text line", 10, 45, 110, 10, None)], 1)
        check_equation_bounds((50, 40, 100, 75), [
            Span("x", 70, 48, 10, 10, None), Span("Following text", 10, 85, 110, 10, None),
        ], 1)

    def test_browser_revision_keeps_reviewed_mathml(self):
        profile = {"regions": [EQUATION]}
        changes = {"page": 1, "caption": "Equation 1", "bbox_pt": [58, 67, 149, 127], "description": "Updated."}
        revised = revised_profile(REPORT, profile, profile, [EQUATION], changes)
        [region] = parse_regions(revised["regions"], REPORT)[1]
        self.assertEqual(region.kind, "equation")
        self.assertEqual(region.mathml, MATHML)
        self.assertEqual(region.description, "Updated.")
        self.assertEqual(profile["regions"][0]["description"], "A fraction.")
