from xml.etree import ElementTree as ET


MATHML_NAMESPACE = "http://www.w3.org/1998/Math/MathML"
TOKENS = {"mi", "mn", "mo", "mtext"}
CONTAINERS = {"math", "mrow", "msqrt", "mtd"}
ARGUMENTS = {
    "mfrac": 2, "msub": 2, "msup": 2, "mroot": 2, "munder": 2, "mover": 2,
    "msubsup": 3, "munderover": 3,
}
MATRIX = {"mtable": "mtr", "mtr": "mtd"}
MATH_VARIANTS = {"normal", "bold", "italic", "bold-italic", "double-struck", "script", "fraktur",
                 "sans-serif", "monospace"}


def presentation_mathml(markup):
    if not isinstance(markup, str) or len(markup) > 16000 or "<!" in markup or "<?" in markup:
        raise ValueError("Expected a Presentation MathML expression without XML declarations or processing instructions.")
    try:
        root = ET.fromstring(markup)
    except ET.ParseError as error:
        raise ValueError(f"Invalid MathML XML: {error}") from error
    if root.tag not in ("math", f"{{{MATHML_NAMESPACE}}}math"):
        raise ValueError("Presentation MathML must have a math root.")

    for node in root.iter():
        tag = node.tag.removeprefix(f"{{{MATHML_NAMESPACE}}}")
        node.tag = tag
        if tag == "math" and node is not root:
            raise ValueError("MathML must contain a single math root.")
        if tag not in TOKENS and tag not in CONTAINERS and tag not in ARGUMENTS and tag not in MATRIX:
            raise ValueError(f"Unsupported Presentation MathML element: {tag}.")
        attributes = dict(node.attrib)
        variant = attributes.pop("mathvariant", None) if tag in TOKENS else None
        if node is root:
            display = attributes.pop("display", "block")
            if display != "block":
                raise ValueError("Equation regions require display MathML.")
        if attributes or (variant is not None and variant not in MATH_VARIANTS):
            raise ValueError(f"Unsupported Presentation MathML attributes on {tag}.")
        if tag in TOKENS:
            if len(node) or not (node.text or "").strip():
                raise ValueError(f"MathML {tag} must contain text.")
        elif (not len(node) or (node.text or "").strip() or
              any((child.tail or "").strip() for child in node)):
            raise ValueError(f"MathML {tag} must contain child elements.")
        if tag in ARGUMENTS and len(node) != ARGUMENTS[tag]:
            raise ValueError(f"MathML {tag} requires {ARGUMENTS[tag]} arguments.")

    for node in root.iter():
        child_tags = {child.tag for child in node}
        if node.tag in MATRIX:
            if child_tags != {MATRIX[node.tag]}:
                raise ValueError(f"MathML {node.tag} must contain {MATRIX[node.tag]} elements.")
        elif child_tags & {"mtr", "mtd"}:
            raise ValueError("MathML rows and cells require a matrix.")
    root.attrib.clear()
    try:
        return ET.tostring(root, encoding="unicode")
    except RecursionError as error:
        raise ValueError("MathML is nested too deeply.") from error


def render_mathml(markup, description, fallback):
    root = ET.fromstring(markup)
    root.attrib.update({
        "xmlns": MATHML_NAMESPACE, "display": "block", "alttext": description, "altimg": fallback,
    })
    return ET.tostring(root, encoding="unicode")


def equation_report(blocks):
    return [
        {
            "block_id": block["id"], "source_regions": block["source_regions"],
            "description": block["asset"]["description"], "label": block["asset"]["caption_label"],
            "format": "mathml_with_crop" if block["asset"].get("mathml") else "image",
        }
        for block in blocks if block["kind"] == "equation"
    ]
