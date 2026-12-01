import base64
import io
import json
import math
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass

from .equations import presentation_mathml
from .inspection import poppler_directory, run_poppler
from .layout import normalized_heading, read_spans
from .links import block_link_labels
from .prose import normalize_prose


@dataclass(frozen=True)
class Region:
    box: tuple[float, float, float, float]
    caption: str
    description: str
    columns: tuple[float, ...] = ()
    rows: tuple[float, ...] = ()
    row_headers: bool = False
    kind: str = "figure"
    mathml: str | None = None
    unlabelled: bool = False
    continued: bool = False
    rotation: int = 0


def read_regions(path, report):
    if path is None:
        return {}
    spec = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(spec, dict) or spec.get("sha256") != report["source"]["sha256"]:
        raise ValueError("The region file fingerprint does not match this PDF.")
    return parse_regions(spec.get("regions"), report)


def parse_regions(items, report):
    if not isinstance(items, list):
        raise ValueError("The region file must contain a regions list.")

    result = defaultdict(list)
    for index, item in enumerate(items, 1):
        if not isinstance(item, dict):
            raise ValueError(f"Region {index} must be an object.")
        page = item.get("page")
        if type(page) is not int or not 1 <= page <= report["page_count"]:
            raise ValueError(f"Region {index} has an invalid PDF page.")
        geometry = report["pages"][page - 1]
        cols = coordinates(item.get("columns_pt", []))
        rows = coordinates(item.get("rows_pt", []))
        kind = item.get("kind")
        if kind == "table" and len(cols) >= 3 and len(rows) >= 3:
            box = (cols[0], rows[0], cols[-1], rows[-1])
        elif kind in ("figure", "equation") and not cols and not rows:
            box = coordinates(item.get("bbox_pt"))
        else:
            raise ValueError(f"Region {index} needs a table grid, a figure box, or an equation box.")
        if (len(box) != 4 or not 0 <= box[0] < box[2] <= geometry["width_pt"]
                or not 0 <= box[1] < box[3] <= geometry["height_pt"]):
            raise ValueError(f"Region {index} lies outside the PDF page or is empty.")
        if cols and (any(a >= b for a, b in zip(cols, cols[1:])) or any(a >= b for a, b in zip(rows, rows[1:]))):
            raise ValueError(f"Table region {index} must have increasing grid coordinates.")
        caption, description = item.get("caption"), item.get("description")
        if not isinstance(caption, str) or not caption.strip() or not isinstance(description, str) or not description.strip():
            raise ValueError(f"Region {index} needs a caption label and a description.")
        for other in result[page]:
            if intersects(box, other.box) or normalized_heading(caption) == normalized_heading(other.caption):
                raise ValueError(f"Region {index} overlaps or reuses a caption on PDF page {page}.")
        row_headers = item.get("row_headers", False)
        if type(row_headers) is not bool:
            raise ValueError(f"Region {index} row_headers must be true or false.")
        mathml = None
        if "mathml" in item:
            if kind != "equation":
                raise ValueError(f"Region {index} must be an equation to include MathML.")
            try:
                mathml = presentation_mathml(item["mathml"])
            except ValueError as error:
                raise ValueError(f"Region {index} on PDF page {page}: {error}") from error
        unlabelled = item.get("unlabelled", False)
        if type(unlabelled) is not bool or (unlabelled and kind != "figure"):
            raise ValueError(f"Only a figure can be unlabelled in region {index}.")
        rotation = item.get("rotation", 0)
        if type(rotation) is not int or rotation not in (0, 90, 180, 270) or (rotation and kind != "figure"):
            raise ValueError(f"Only figure regions support quarter-turn rotation (region {index}).")
        result[page].append(Region(box, caption.strip(), description.strip(), cols, rows, row_headers,
                                   kind, mathml, unlabelled, rotation=rotation))
    return result


def coordinates(values):
    if not isinstance(values, list) or any(
        type(value) not in (int, float) or not math.isfinite(value) for value in values
    ):
        raise ValueError("Region coordinates must be a list of finite numbers.")
    return tuple(values)


def intersects(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def contains_center(box, span):
    x = span.left + span.width / 2
    y = span.top + span.height / 2
    return box[0] <= x < box[2] and box[1] <= y < box[3]


def check_equation_bounds(box, spans, page):
    left, top, right, bottom = box
    tolerance = 0.5
    inner = (left + tolerance, top + tolerance, right - tolerance, bottom - tolerance)
    for span in spans:
        span_box = (span.left, span.top, span.left + span.width, span.top + span.height)
        if intersects(inner, span_box) and (
            span_box[0] < left - tolerance or span_box[1] < top - tolerance
            or span_box[2] > right + tolerance or span_box[3] > bottom + tolerance
        ):
            raise ValueError(f"An equation crop on PDF page {page} cuts through an extracted text span. "
                             "Adjust the crop to cover the full displayed equation.")


def recover_table(spans, region):
    cols, rows = region.columns, region.rows
    cells = [[[] for _ in cols[:-1]] for _ in rows[:-1]]
    tolerance = 0.8
    interior = (cols[0] + tolerance, rows[0] + tolerance, cols[-1] - tolerance, rows[-1] - tolerance)
    for span in spans:
        if not contains_center(region.box, span):
            box = (span.left, span.top, span.left + span.width, span.top + span.height)
            if intersects(interior, box):
                return None, "text_crosses_table_cell_boundary"
            continue
        col = bisect_right(cols, span.left + span.width / 2) - 1
        row = bisect_right(rows, span.top + span.height / 2) - 1
        if "\ufffd" in span.text:
            return None, "empty_or_unreadable_table_cell"
        if (span.left < cols[col] - tolerance or span.left + span.width > cols[col + 1] + tolerance
                or span.top < rows[row] - tolerance or span.top + span.height > rows[row + 1] + tolerance):
            return None, "text_crosses_table_cell_boundary"
        cells[row][col].append(span)
    if any(not cell for row in cells for cell in row):
        return None, "empty_or_unreadable_table_cell"

    table = []
    for row in cells:
        values = []
        for cell in row:
            parts = dict.fromkeys(
                (round(span.top, 1), round(span.left, 1), normalize_prose(span.text))
                for span in sorted(cell, key=lambda span: (round(span.top, 1), span.left))
            )
            value = ""
            for _, _, part in parts:
                value += (" " if value and not value.endswith("-") else "") + part
            values.append(value)
        table.append(values)
    return table, None


def render_crop(source, page, box, directory):
    return base64.b64encode(render_crop_png(source, page, box, directory)).decode("ascii")


def render_crop_png(source, page, box, directory, *, scale=3):
    left, top = (math.floor(value * scale) for value in box[:2])
    right, bottom = (math.ceil(value * scale) for value in box[2:])
    png = run_poppler(
        poppler_directory(directory), "pdftoppm",
        "-q", "-png", "-singlefile", "-r", str(72 * scale), "-hide-annotations",
        "-f", str(page), "-l", str(page), "-x", str(left), "-y", str(top),
        "-W", str(right - left), "-H", str(bottom - top), str(source.resolve()),
    )
    if not png.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError(f"Poppler did not render a PNG for PDF page {page}.")
    return png


def build_region(region, source, page, fonts, directory):
    number = int(page.attrib["number"])
    data = {"caption_label": region.caption, "description": region.description}
    if region.unlabelled:
        data["unlabelled"] = True
    if region.continued:
        data["continued"] = True
    if region.kind == "equation":
        check_equation_bounds(region.box, read_spans(page, fonts), number)
        data["image_base64"] = render_crop(source, number, region.box, directory)
        if region.mathml:
            data["mathml"] = region.mathml
        else:
            data["fallback_reason"] = "equation_preserved_as_image"
        return "equation", data
    if region.columns:
        table, reason = recover_table(read_spans(page, fonts), region)
        if table is not None:
            return "table", {**data, "rows": table, "row_headers": region.row_headers}
        data["fallback_reason"] = reason
    if region.rotation:
        png = render_crop_png(source, number, region.box, directory)
        try:
            from PIL import Image
        except ImportError:
            pass
        else:
            with Image.open(io.BytesIO(png)) as image, io.BytesIO() as output:
                image.rotate(-region.rotation, expand=True).save(output, "PNG")
                png = output.getvalue()
        data["image_base64"] = base64.b64encode(png).decode("ascii")
    else:
        data["image_base64"] = render_crop(source, number, region.box, directory)
    return "figure", data


def attach_captions(blocks):
    captions = defaultdict(list)
    for block in blocks:
        if block["kind"] == "caption":
            page = block["source_regions"][0]["page"]
            for label in block_link_labels(block):
                captions[page, label].append(block)
    attached = set()
    for block in blocks:
        if block["kind"] not in ("table", "figure"):
            continue
        if block["asset"].get("unlabelled") or block["asset"].get("continued"):
            continue
        page = block["source_regions"][0]["page"]
        matches = captions[page, normalized_heading(block["asset"]["caption_label"])]
        if len(matches) == 1:
            block["caption"] = matches[0]
            attached.add(matches[0]["id"])
        else:
            block["review_flags"].append("caption_not_matched")
    return [block for block in blocks if block["id"] not in attached]
