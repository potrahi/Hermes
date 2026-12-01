import io
import logging
import math
import os
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from threading import Lock

from .callouts import legend_label
from .crop_boundaries import local_ink_bounds, refine_scan_candidates
from .figure_discovery import area, document_geometry, envelope, figure_candidates, near, plausible_figure, same_region
from .inspection import render_pdf_page
from .layout import CAPTION_PREFIX, normalized_heading, read_spans
from .regions import Region, intersects, render_crop_png
from .table_crops import complete_table, ruled_tables, table_bands, table_header, table_rules


LOGGER = logging.getLogger(__name__)
MODEL_NAME = "PP-DocLayout-S"
MODEL_FILES = ("inference.json", "inference.pdiparams", "inference.yml")
DEFAULT_MODEL = Path(__file__).resolve().parent.parent / "models" / MODEL_NAME
IMAGE_LABELS = {"figure", "image", "chart"}
AUTO_CONFIDENCE = 0.75
SUGGEST_CONFIDENCE = 0.40


@dataclass(frozen=True)
class Detection:
    box: tuple[float, float, float, float]
    score: float
    sources: tuple[str, ...] = ()
    label: str = "image"

    @property
    def confirmed_boundary(self):
        return bool({"panel_group", "internal_label", "caption_geometry", "caption_pdf_objects",
                     "caption_typeset", "caption_raster", "pdf_table_rules"}.intersection(self.sources)) or (
            "layout_table" in self.sources and "focused_model" in self.sources
        ) or (
            "pdf_image" in self.sources and ("pdf_drawing" in self.sources or self.score >= 0.60)
        )


def configured_crop_model(directory):
    if directory is not None:
        return directory
    return DEFAULT_MODEL if DEFAULT_MODEL.is_dir() else None


class CropDetector:
    def __init__(self, directory):
        self.directory = directory.resolve()
        self.lock = Lock()
        self.model = None

    def detect(self, source, page, geometry, poppler_bin):
        if self.model is None and any(not (self.directory / name).is_file() for name in MODEL_FILES):
            raise ValueError(f"{MODEL_NAME} model files are missing from {self.directory}. "
                             "See the setup steps in the README.")
        data = render_pdf_page(source, page, poppler_bin, scale=1300)
        return self.detect_image(data, (0, 0, geometry["width_pt"], geometry["height_pt"]), page)

    def detect_region(self, source, page, window, poppler_bin):
        data = render_crop_png(source, page, window, poppler_bin, scale=4)
        return self.detect_image(data, window, page)

    def detect_image(self, data, bounds, page):
        try:
            import numpy as np
            from PIL import Image
        except ImportError as error:
            raise ValueError("Install the optional PaddleOCR runtime in the Python environment running Hermes.") from error
        try:
            with Image.open(io.BytesIO(data)) as image:
                width, height = image.size
                pixels = np.asarray(image.convert("RGB"))[:, :, ::-1].copy()
            with self.lock:
                if self.model is None:
                    os.environ.setdefault("PADDLE_PDX_CACHE_HOME", str(self.directory / ".paddlex-cache"))
                    os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"
                    from paddleocr import LayoutDetection

                    self.model = LayoutDetection(model_name=MODEL_NAME, model_dir=str(self.directory), device="cpu",
                                                 cpu_threads=2, enable_mkldnn=False)
                [result] = self.model.predict(pixels, batch_size=1, threshold=SUGGEST_CONFIDENCE)
            scale = ((bounds[2] - bounds[0]) / width, (bounds[3] - bounds[1]) / height)
            return [
                Detection(tuple(round(bounds[index % 2] + float(value) * scale[index % 2], 2)
                                for index, value in enumerate(item["coordinate"])), float(item["score"]),
                          label=item["label"].lower())
                for item in result["boxes"] if item["label"].lower() in IMAGE_LABELS | {"table"}
            ]
        except Exception as error:
            raise ValueError(f"{MODEL_NAME} could not process PDF page {page}: {error}") from error


def numbered_captions(layout, kind="figure"):
    candidates = [
        (f'{kind.title()} {entry["label"]}', entry)
        for entry in layout["caption_candidates"]
        if entry["type"] == kind and not entry["possible_inline_reference"]
    ]
    counts = Counter(normalized_heading(label) for label, _ in candidates)
    return [(label, entry) for label, entry in candidates if counts[normalized_heading(label)] == 1]


def caption_box(entry):
    return entry.get("caption_bbox_pt", entry["bbox_pt"])


def column_at(box, bands):
    for index, band in enumerate(bands):
        if band.top <= box[1] and box[3] <= band.bottom:
            low, high = band.gutter
            if box[2] <= low:
                return index, 0
            if box[0] >= high:
                return index, 1
    return None


def horizontal_overlap(a, b):
    return max(0, min(a[2], b[2]) - max(a[0], b[0]))


def caption_distance(box, caption):
    shared = horizontal_overlap(box, caption)
    if shared < 0.35 * min(box[2] - box[0], caption[2] - caption[0]):
        return math.inf
    return max(0, caption[1] - box[3], box[1] - caption[3])


def boundary_candidates(detections, discovered, excluded, spans):
    refined = [
        Detection(item["bbox_pt"], item.get("model_confidence", 0), tuple(item["sources"]))
        for item in discovered
    ]
    usable = [
        item for item in refined
        if (item.confirmed_boundary or "raster_edges" in item.sources
            or ("pdf_drawing" in item.sources and item.score >= AUTO_CONFIDENCE))
        and not any(intersects(item.box, box) for box in excluded)
        and not crosses_text(item.box, spans)
    ]
    return usable + [
        detection for detection in detections
        if not any(same_region(detection.box, item.box, True) for item in usable)
    ]


def rank_crops(detections, caption, geometry, caption_boxes, bands):
    bounds = caption_box(caption)
    caption_column = column_at(bounds, bands)
    candidates = []
    for detection in detections:
        if (detection.label == "table") != (caption.get("type") == "table"):
            continue
        x1, y1, x2, y2 = detection.box
        if not math.isfinite(detection.score) or not (
            0 <= x1 < x2 <= geometry["width_pt"] and 0 <= y1 < y2 <= geometry["height_pt"]
        ):
            continue
        gap = caption_distance(detection.box, bounds)
        crop_column = column_at(detection.box, bands)
        if ((detection.score < SUGGEST_CONFIDENCE and not detection.confirmed_boundary)
                or gap > (35 if detection.label == "table" else 75) or x2 - x1 < 20 or y2 - y1 < 14
                or (caption_column is not None and crop_column is not None and caption_column != crop_column)
                or any(intersects(detection.box, box) for box in caption_boxes)):
            continue
        if "panel_group" in detection.sources and (
            (caption_column is not None and crop_column != caption_column)
            or any(box != bounds and caption_distance(detection.box, box) <= gap + 12 for box in caption_boxes)
        ):
            continue
        corridor = (x1, min(y2, bounds[3]), x2, max(y1, bounds[1]))
        if any(box != bounds and intersects(corridor, box)
               and caption_distance(detection.box, box) < gap for box in caption_boxes):
            continue
        score = max(AUTO_CONFIDENCE, detection.score) if detection.confirmed_boundary else detection.score
        left_offset = min(8, abs(x1 - bounds[0]) * .05)
        table_penalty = 12 if detection.label == "table" and y2 <= bounds[1] else 0
        candidates.append((gap + left_offset + table_penalty + 24 * (1 - score), detection))
    groups = [detection.box for _, detection in candidates if "panel_group" in detection.sources]
    if groups:
        candidates = [entry for entry in candidates if "panel_group" in entry[1].sources
                      or not any(panel_inside(entry[1].box, group) for group in groups)]
    return sorted(candidates, key=lambda entry: entry[0])


def choose_crop(detections, caption, geometry, caption_boxes):
    candidates = rank_crops(detections, caption, geometry, caption_boxes, ())
    if not candidates:
        return None, "no_matching_detection"
    rank, best = candidates[0]
    if any(other_rank - rank < 9 and not similar_boxes(best.box, other.box)
           for other_rank, other in candidates[1:]):
        return None, "ambiguous_detection"
    return padded_crop(best, geometry, caption_boxes), None


def padded_crop(best, geometry, caption_boxes):
    # Extend each edge independently. A caption below the figure should not
    # remove the safety margin above or to the sides of the artwork.
    bounds = expand_box(best.box, geometry, 2)
    box = list(best.box)
    for side, limit in enumerate(bounds):
        trial = box.copy()
        trial[side] = limit
        for obstacle in caption_boxes:
            if intersects(trial, obstacle) and not intersects(box, obstacle):
                trial[side] = obstacle[(side + 2) % 4]
        box = trial
    return Detection(tuple(box), best.score, best.sources, best.label)


def expand_box(box, geometry, margin):
    x1, y1, x2, y2 = box
    return (max(0, x1 - margin), max(0, y1 - margin), min(geometry["width_pt"], x2 + margin),
            min(geometry["height_pt"], y2 + margin))


def assign_crops(detections, captions, geometry, caption_boxes, bands):
    options = {label: rank_crops(detections, caption, geometry, caption_boxes, bands)
               for label, caption in captions}
    eligible = {label for label, ranked in options.items() if ranked}
    matches = {}
    while options:
        clear = []
        for label, ranked in options.items():
            if not ranked:
                continue
            cost, best = ranked[0]
            if any(other_cost - cost < 9 and not similar_boxes(best.box, other.box)
                   for other_cost, other in ranked[1:]):
                continue
            if any(other_cost - cost < 9 and similar_boxes(best.box, other.box)
                   for other_label, alternatives in options.items() if label != other_label
                   for other_cost, other in alternatives):
                continue
            clear.append((cost, label, best))
        if not clear:
            break
        _, label, best = min(clear, key=lambda match: match[0])
        matches[label] = padded_crop(best, geometry, caption_boxes), None
        del options[label]
        for other_label, ranked in options.items():
            options[other_label] = [(cost, item) for cost, item in ranked if not similar_boxes(item.box, best.box)]
    for label, _ in captions:
        if label not in matches:
            matches[label] = None, "ambiguous_detection" if label in eligible else "no_matching_detection"
    return matches


def similar_boxes(a, b):
    overlap = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))
    return overlap >= 0.8 * max((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))


def panel_inside(panel, bounds):
    height = max(0, min(panel[3], bounds[3]) - max(panel[1], bounds[1]))
    return horizontal_overlap(panel, bounds) * height >= 0.90 * area(panel)


def adjacent_panels(a, b):
    for axis in (0, 1):
        first, second = sorted((a, b), key=lambda box: box[axis])
        gap = second[axis] - first[axis + 2]
        shared_axis = 1 - axis
        shared = min(a[shared_axis + 2], b[shared_axis + 2]) - max(a[shared_axis], b[shared_axis])
        short_side = min(a[shared_axis + 2] - a[shared_axis], b[shared_axis + 2] - b[shared_axis])
        if 0 <= gap <= 96 and shared >= 0.55 * short_side:
            return True
    return False


def panel_groups(detections, images, drawings, discovered, geometry, excluded, spans, prose):
    supports = [(box, "pdf_image") for box in images] + [(box, "pdf_drawing") for box in drawings]
    refined = [item["bbox_pt"] for item in discovered if "raster_edges" in item["sources"]]
    groups = []
    for index, first in enumerate(detections):
        for second in detections[index + 1:]:
            if not adjacent_panels(first.box, second.box):
                continue
            combined = envelope(first.box, second.box)
            evidence = [(bounds, source) for bounds, source in supports
                        if area(envelope(combined, bounds)) <= 1.20 * area(combined)
                        and panel_inside(first.box, bounds) and panel_inside(second.box, bounds)]
            if evidence:
                native, source = min(evidence, key=lambda item: area(envelope(combined, item[0])))
                combined = envelope(combined, native)
            else:
                first_edge = next((box for box in refined if similar_boxes(first.box, box)), None)
                second_edge = next((box for box in refined if similar_boxes(second.box, box)), None)
                if not first_edge or not second_edge or not adjacent_panels(first_edge, second_edge):
                    continue
                combined, source = envelope(first_edge, second_edge), "raster_edges"
            candidate = Detection(combined, max(first.score, second.score), ("panel_group", source, "layout_model"))
            padded = padded_crop(candidate, geometry, excluded)
            if (any(intersects(combined, box) for box in excluded)
                    or crop_problem(padded, excluded, spans, prose, images)
                    or any(similar_boxes(combined, group.box) for group in groups)):
                continue
            groups.append(candidate)
    return groups


def crosses_text(box, spans):
    x1, y1, x2, y2 = box
    inner = (x1 + 1, y1 + 1, x2 - 1, y2 - 1)
    return any(intersects(inner, span) and (
        span[0] < x1 - 1 or span[1] < y1 - 1 or span[2] > x2 + 1 or span[3] > y2 + 1
    ) for span in spans)


def protected_prose(spans, font, *, minimum_length=42):
    if not font:
        return []
    return [
        span.evidence()["bbox_pt"] for span in spans
        if span.font == (font["family"], font["size_pt"]) and len(span.text) >= minimum_length
    ]


def frame_paths(box, paths):
    limit = (box[0] - 22, box[1] - 22, box[2] + 22, box[3] + 22)
    return [path for path in paths if area(path) > 0
            and all(start <= end for start, end in zip(limit[:2], path[:2]))
            and all(start <= end for start, end in zip(path[2:], limit[2:]))
            and min(path[2], box[2]) - max(path[0], box[0]) >= 0.72 * (path[2] - path[0])
            and min(path[3], box[3]) - max(path[1], box[1]) >= 0.72 * (path[3] - path[1])]


def short_label(span):
    return len(span.text) <= 36 and len(span.text.split()) <= 6


def repair_edges(match, geometry, paths, text, excluded, prose):
    box = match.box
    local = frame_paths(box, paths)
    if not local:
        return match
    spans = [(span, span.evidence()["bbox_pt"]) for span in text]
    crossed = [(span, bounds) for span, bounds in spans if crosses_text(box, [bounds])]
    for span, bounds in crossed:
        if not short_label(span) or not any(near(bounds, path, 3) for path in local):
            return match
    bounds = box
    sources = list(match.sources)
    if crossed:
        for _, label in crossed:
            bounds = envelope(bounds, expand_box(label, geometry, 1.5))
        sources.append("internal_label")
    label_bounds = bounds
    for path in local:
        if (max(path[2] - path[0], path[3] - path[1]) >= 18
                and any(abs(a - b) >= 2 for a, b in zip(box, envelope(box, path)))):
            bounds = envelope(bounds, expand_box(path, geometry, 1.5))
    if (bounds == box or max(abs(a - b) for a, b in zip(box, bounds)) > 24
            or not similar_boxes(bounds, box)):
        return match
    if (any(intersects(bounds, other) for other in [*excluded, *prose])
            or any(intersects(bounds, other) and not intersects(box, other) for _, other in spans)
            or crosses_text(bounds, [other for _, other in spans])):
        return match
    if bounds != label_bounds:
        sources.append("pdf_frame")
    return Detection(bounds, match.score, tuple(sources), match.label)


def complete_label_frame(match, geometry, drawings, text, excluded, prose):
    if "internal_label" not in match.sources:
        return match
    box = match.box
    spans = [(span, span.evidence()["bbox_pt"]) for span in text]
    for drawing in sorted(drawings, key=lambda item: area(envelope(box, item))):
        if not similar_boxes(box, drawing) or not any(abs(a - b) >= 5 for a, b in zip(box, envelope(box, drawing))):
            continue
        bounds = envelope(box, expand_box(drawing, geometry, 1.5))
        if (max(abs(a - b) for a, b in zip(box, bounds)) > 24
                or any(intersects(bounds, other) for other in [*excluded, *prose])
                or crosses_text(bounds, [other for _, other in spans])):
            continue
        if any(intersects(bounds, other) and not intersects(box, other)
               and (not short_label(span) or not panel_inside(other, drawing)) for span, other in spans):
            continue
        sources = tuple(dict.fromkeys((*match.sources, "pdf_frame")))
        return Detection(bounds, match.score, sources, match.label)
    return match


def crop_problem(match, region_boxes, spans, prose, images):
    box = match.box
    if any(similar_boxes(box, other) for other in region_boxes):
        return "duplicate_crop"
    if any(intersects(box, other) for other in region_boxes):
        return "overlaps_existing_crop"
    if crosses_text(box, spans):
        return "crosses_extracted_text"
    if any(intersects(box, other) for other in prose):
        return "overlaps_body_prose"
    if any(same_region(box, image, True) and area(envelope(box, image)) > area(box) * 1.07
           for image in images if area(image) > area(box)):
        return "possible_clipped_artwork"
    if match.score < AUTO_CONFIDENCE and not match.confirmed_boundary:
        return "low_confidence"
    return None


def recover_drawing_crop(match, caption, drawings, context, obstacles):
    _, geometry, caption_boxes, bands, spans, prose, images = context
    bounds = caption_box(caption)
    column = column_at(bounds, bands)
    candidates = []
    for drawing in drawings:
        if not similar_boxes(match.box, drawing):
            continue
        sources = tuple(dict.fromkeys((*match.sources, "layout_model", "pdf_drawing", "caption_geometry")))
        native = padded_crop(Detection(drawing, match.score, sources), geometry, caption_boxes)
        box = envelope(native.box, match.box)
        gap = caption_distance(box, bounds)
        if (gap > 28 or max(abs(a - b) for a, b in zip(box, match.box)) > 24
                or (column is not None and column_at(box, bands) != column)
                or any(other != bounds and caption_distance(box, other) <= gap + 12 for other in caption_boxes)
                or any(intersects(box, other) for other in caption_boxes)):
            continue
        corridor = (box[0], min(box[3], bounds[3]), box[2], max(box[1], bounds[1]))
        if any(intersects(corridor, line) for line in prose):
            continue
        if any(intersects(box, span) and not intersects(match.box, span) and not panel_inside(span, drawing)
               for span in spans):
            continue
        candidate = Detection(box, match.score, sources, match.label)
        if not crop_problem(candidate, obstacles, spans, prose, images):
            candidates.append(candidate)
    if not candidates:
        return None
    best = min(candidates, key=lambda candidate: area(candidate.box))
    return best if all(similar_boxes(best.box, candidate.box) for candidate in candidates) else None


def search_pdf_objects(caption, drawings, context, obstacles, *, below=False):
    _, geometry, caption_boxes, bands, spans, prose, images = context
    bounds = caption_box(caption)
    column = column_at(bounds, bands)
    if bands and column is None:
        return None
    separators = [box for box in (*caption_boxes, *prose, *obstacles) if column_at(box, bands) == column]
    if below:
        top = bounds[3]
        bottom = min((box[1] for box in separators if box[1] >= top), default=geometry["height_pt"])
    else:
        bottom = bounds[1]
        top = max((box[3] for box in separators if box[3] <= bottom), default=0)
    available = [(tuple(box), kind) for boxes, kind in ((images, "pdf_image"), (drawings, "pdf_drawing"))
                 for box in boxes if top <= box[1] < box[3] <= bottom and column_at(box, bands) == column]
    seeds = [entry for entry in available if caption_distance(entry[0], bounds) <= 20]
    if not seeds:
        return None
    chosen = set(seeds[:1])
    while attached := {entry for entry in available if entry not in chosen
                       and any(adjacent_panels(entry[0], other[0]) or near(entry[0], other[0], 3) for other in chosen)}:
        chosen.update(attached)
    if any(seed not in chosen for seed in seeds):
        return None
    parts = [entry[0] for entry in chosen]
    box = (min(b[0] for b in parts), min(b[1] for b in parts), max(b[2] for b in parts), max(b[3] for b in parts))
    if any(other != bounds and caption_distance(box, other) <= caption_distance(box, bounds) + 12
           for other in caption_boxes):
        return None
    # Diagram labels can sit just outside a vector frame. Keep nearby text
    # only inside the caption's search band and away from body prose.
    frame = box
    near_box = expand_box(frame, geometry, 14)
    drawing_seed = any(kind == "pdf_drawing" for _, kind in chosen)
    included_side_label = False
    for span in spans:
        side_label = (
            drawing_seed and column_at(span, bands) == column
            and frame[1] <= span[1] < span[3] <= frame[3] and span[3] - span[1] <= 16
            and span[2] - span[0] <= min(100, frame[2] - frame[0])
            and (0 <= frame[0] - span[2] <= 8 or 0 <= span[0] - frame[2] <= 8)
        )
        if (span[1] >= top and span[3] <= bottom and (panel_inside(span, near_box) or side_label)
                and not any(intersects(span, other) for other in separators)):
            box = envelope(box, span)
            included_side_label |= side_label
    sources = ("caption_pdf_objects", *sorted({kind for _, kind in chosen}))
    if included_side_label:
        sources += ("attached_side_label",)
    candidate = padded_crop(Detection(box, 0, sources), geometry, [*caption_boxes, *prose])
    if ((candidate.box[3] > bottom if below else candidate.box[1] < top)
            or any(intersects(candidate.box, other) for other in caption_boxes)
            or crop_problem(candidate, obstacles, spans, prose, images)):
        return None
    return candidate


def search_typeset_figure(caption, text, body_font, context, obstacles):
    _, geometry, caption_boxes, bands, spans, prose, images = context
    bounds = caption_box(caption)
    column = column_at(bounds, bands)
    if not body_font or (bands and column is None):
        return None
    small = []
    separators = [*caption_boxes, *obstacles, *prose]
    for span in text:
        box = tuple(span.evidence()["bbox_pt"])
        if box[3] > bounds[1] or column_at(box, bands) != column:
            continue
        if not span.font or span.font[1] > body_font["size_pt"] - 1.5:
            separators.append(box)
        elif box[1] >= geometry["height_pt"] * .08:
            small.append(box)
    top = max((box[3] for box in separators if box[3] <= bounds[1] and column_at(box, bands) == column), default=0)
    band = []
    boundary = bounds[1]
    for box in sorted(small, key=lambda item: item[3], reverse=True):
        if box[1] < top:
            continue
        if boundary - box[3] > (34 if band else 25):
            break
        band.append(box)
        boundary = min(boundary, box[1])
    if len(band) < 6 or len({round(box[1] / 3) for box in band}) < 4:
        return None
    box = (min(b[0] for b in band), min(b[1] for b in band), max(b[2] for b in band), max(b[3] for b in band))
    candidate = padded_crop(Detection(box, 0, ("caption_typeset",)), geometry, separators)
    if (caption_distance(box, bounds) > 25 or (column is not None and column_at(candidate.box, bands) != column)
            or any(intersects(candidate.box, other) for other in separators)
            or crop_problem(candidate, obstacles, spans, prose, images)):
        return None
    return candidate


def recover_visible_figure(prepared, page, match, caption, context, obstacles, margins):
    """Confirm a candidate's extent on the same side of its caption."""
    _, geometry, caption_boxes, bands, spans, prose, images = context
    bounds = caption_box(caption)
    below = match.box[1] >= bounds[3]
    if not below and match.box[3] > bounds[1]:
        return None
    width, height = geometry["width_pt"], geometry["height_pt"]
    column = column_at(bounds, bands)
    if bands and column is None:
        return None
    wide = match.box[2] - match.box[0] >= .9 * width
    margin_left, margin_right = (0, width) if wide else (.065 * width, .945 * width)
    x1 = max(margin_left, match.box[0] - 42)
    x2 = min(margin_right, match.box[2] + 42)
    if column is not None:
        band, side = column
        left, right = bands[band].gutter
        x1, x2 = (x1, min(x2, left)) if side == 0 else (max(x1, right), x2)
    lane = (x1, 0, x2, 0)
    if below:
        top = bounds[3] + 2
        bottom = min(height * .945, match.box[3] + 42)
        following_margins = [box for box in margins if box[1] >= match.box[3]]
        for other in [*caption_boxes, *prose, *obstacles, *following_margins]:
            if bounds[3] <= other[1] < bottom and horizontal_overlap(lane, other) > 0:
                bottom = other[1] - 2
    else:
        top = max(height * .055, match.box[1] - 42)
        preceding_margins = [box for box in margins if box[3] <= match.box[1]]
        for other in [*caption_boxes, *prose, *obstacles, *preceding_margins]:
            if top < other[3] <= bounds[1] and horizontal_overlap(lane, other) > 0:
                top = other[3] + 2
        bottom = bounds[1] - 2
    window = (x1, top, x2, bottom)
    if x2 - x1 < 45 or bottom - top < 35:
        return None
    try:
        data = render_crop_png(prepared.source, page, window, prepared.poppler_bin, scale=3)
        ink = local_ink_bounds(data, window, 3)
    except (ImportError, OSError, ValueError) as failure:
        LOGGER.warning("Could not verify artwork pixels on PDF page %s: %s", page, failure)
        return None
    if (not ink or not plausible_figure(ink, width, height) or not same_region(ink, match.box, True)
            or caption_distance(ink, bounds) > 28):
        return None
    sources = tuple(dict.fromkeys((*match.sources, "caption_raster")))
    candidate = padded_crop(Detection(ink, match.score, sources), geometry, [*caption_boxes, *prose])
    # Sparse marks can extend past the pixel projection. Keep complete PDF text runs
    # when their full bounds still fit inside this isolated artwork window.
    expanded = candidate.box
    for span in spans:
        if crosses_text(candidate.box, [span]):
            expanded = envelope(expanded, expand_box(span, geometry, 1))
    if expanded != candidate.box:
        if (envelope(expanded, window) != window or max(abs(a - b) for a, b in zip(expanded, candidate.box)) > 18
                or any(intersects(expanded, span) and not intersects(candidate.box, span) for span in spans)):
            return None
        candidate = Detection(expanded, match.score, sources)
    if (any(other != bounds and caption_distance(ink, other) <= caption_distance(ink, bounds) + 12
            for other in caption_boxes)
            or crop_problem(candidate, obstacles, spans, prose, images)):
        return None
    return candidate


def retry_window(match, caption, geometry, caption_boxes, bands, *, below=False):
    width, height = geometry["width_pt"], geometry["height_pt"]
    bounds = caption_box(caption)
    if match:
        window = expand_box(match.box, geometry, 24)
    else:
        distance = min(300, height * .5)
        top, bottom = ((bounds[3], min(height, bounds[3] + distance)) if below
                       else (max(0, bounds[1] - distance), bounds[1]))
        window = (max(0, min(bounds[0] - 24, width * .12)), top,
                  min(width, max(bounds[2] + 24, width * .88)), bottom)
    x1, y1, x2, y2 = window
    lane = column_at(bounds, bands)
    if lane is not None:
        band, side = lane
        left, right = bands[band].gutter
        x1, x2 = (x1, min(x2, left)) if side == 0 else (max(x1, right), x2)
    neighbours = [box for box in caption_boxes if horizontal_overlap((x1, y1, x2, y2), box) > 0]
    if below:
        y2 = min([y2, *(box[1] for box in neighbours if y1 <= box[1] < y2)])
    elif match is None or match.box[3] <= bounds[1]:
        y2 = min(y2, bounds[1])
        anchor = match.box[1] if match else y2
        y1 = max([y1, *(box[3] for box in neighbours if y1 < box[3] <= anchor)])
    elif match.box[1] >= bounds[3]:
        y1 = max(y1, bounds[3])
        y2 = min([y2, *(box[1] for box in neighbours if match.box[3] <= box[1] < y2)])
    window = (math.floor(x1), math.floor(y1), min(width, math.ceil(x2)), min(height, math.ceil(y2)))
    return window if window[2] - window[0] >= 45 and window[3] - window[1] >= 40 else None


def recover_table_figure(tables, focused, label, captions, geometry, caption_boxes, table_captions, bands, prose):
    candidates = [
        Detection(table.box, table.score, ("layout_table", "focused_model"))
        for table in tables if table.score >= 0.60
        and any(image.score >= 0.50 and similar_boxes(table.box, image.box) for image in focused)
    ]
    if not candidates:
        return None
    candidate, _ = assign_crops(candidates, captions, geometry, caption_boxes, bands)[label]
    if not candidate:
        return None
    bounds = caption_box(dict(captions)[label])
    box = candidate.box
    gap = caption_distance(box, bounds)
    if gap > 24 or any(caption_distance(box, other) <= gap for other in table_captions):
        return None
    corridor = (box[0], min(box[3], bounds[3]), box[2], max(box[1], bounds[1]))
    if gap > 0 and any(intersects(corridor, line) for line in prose):
        return None
    return candidate


def retry_crop(detector, prepared, page, label, match, reason, context, tables, table_captions, repair, *, below=False):
    captions, geometry, caption_boxes, bands, spans, prose, images = context
    caption = dict(captions)[label]
    window = retry_window(match, caption, geometry, [*caption_boxes, *prose] if below else caption_boxes,
                          bands, below=below)
    if not window:
        return None, {"initial_reason": reason, "reason": "no_retry_window"}
    attempt = {"initial_reason": reason, "window_pt": window}
    try:
        detections = detector.detect_region(prepared.source, page, window, prepared.poppler_bin)
    except (OSError, ValueError) as error:
        LOGGER.warning("Focused figure detection failed on PDF page %s: %s", page, error)
        return None, {**attempt, "reason": "retry_failed"}
    # A locally detected box that touches the artificial window may still be clipped.
    detections = [
        Detection(item.box, item.score, ("focused_model",))
        for item in detections
        if item.label in IMAGE_LABELS
        and item.box[0] >= window[0] + 1.5 and item.box[1] >= window[1] + 1.5
        and item.box[2] <= window[2] - 1.5 and item.box[3] <= window[3] - 1.5
    ]
    updated, issue = assign_crops(detections, captions, geometry, caption_boxes, bands)[label]
    region_boxes = [region.box for region in prepared.regions.get(page, ())]
    if updated:
        updated = repair(updated)
        issue = crop_problem(updated, region_boxes, spans, prose, images)
        if below and caption_distance(updated.box, caption_box(caption)) > 24:
            issue = "too_far_from_caption"
        if not issue and match and reason not in ("crosses_extracted_text", "overlaps_body_prose"):
            if not same_region(match.box, updated.box, True) or area(updated.box) < area(match.box) * .85:
                issue = "retry_changed_subject"
        if not issue:
            return updated, {**attempt, "status": "applied"}
    # Corroboration can rescue a weak detection, but should not break ties
    # between captions or override a failed geometry check.
    if issue not in ("low_confidence", "no_matching_detection") or reason in ("ambiguous_detection", "shared_detection"):
        return None, {**attempt, "reason": issue}
    recovered = recover_table_figure(tables, detections, label, captions, geometry, caption_boxes,
                                     table_captions, bands, prose)
    if recovered and (match is None or similar_boxes(match.box, recovered.box)):
        recovered = repair(recovered)
        table_issue = crop_problem(recovered, region_boxes, spans, prose, images)
        if not table_issue:
            return recovered, {**attempt, "status": "applied"}
        return None, {**attempt, "reason": table_issue}
    return None, {**attempt, "reason": issue}


def caption_description(label, caption):
    match = CAPTION_PREFIX.match(caption["text"])
    content = caption.get("caption_text", caption["text"])[match.end():].strip() if match else ""
    fallback = label if caption.get("type") == "table" else f"Illustration for {label}."
    return (content or fallback)[:1000]


def unlabelled_crops(prepared, page, candidates, caption_boxes, spans, bands, *, geometry_only=False):
    regions = prepared.regions.get(page, [])
    used_labels = {region.caption for region in regions}
    results = []
    for index, candidate in enumerate(candidates, 1):
        box = candidate["bbox_pt"]
        sources = set(candidate["sources"])
        label = f"Illustration without a caption ({index})"
        page_geometry = prepared.report["pages"][page - 1] if geometry_only else None
        substantial_image = (page_geometry is not None
                             and area(box) >= page_geometry["width_pt"] * page_geometry["height_pt"] * .10)
        if ("pdf_image" not in sources or not (substantial_image or sources.intersection({"pdf_drawing", "layout_model"}))
                or label in used_labels
                or any(caption_distance(box, other) <= 75 for other in caption_boxes)
                or any(intersects(box, region.box) for region in regions)
                or any(intersects(box, span) for span in spans)):
            continue
        column = column_at(box, bands)
        if bands and column is None:
            continue
        if not any(column_at(span, bands) == column and horizontal_overlap(box, span) > 0
                   and (span[3] <= box[1] or span[1] >= box[3]) for span in spans):
            continue
        description = f"Illustration from PDF page {page}."
        regions = prepared.regions.setdefault(page, regions)
        regions.append(Region(box, label, description, unlabelled=True))
        results.append({
            "page": page, "caption": label, "status": "applied", "unlabelled": True,
            "bbox_pt": box, "description": description, "confidence": candidate.get("model_confidence"),
            "boundary_sources": candidate["sources"],
        })
    return results


def table_candidates(detections, paths, spans):
    rules, headers = table_rules(paths), table_bands(paths)
    ruled = [Detection(box, 0, ("pdf_table_rules",), "table") for box in ruled_tables(rules, headers, spans)]
    return ruled + [
        Detection(complete_table(detection.box, rules, headers), detection.score, ("layout_model",), "table")
        for detection in detections
        if not any(panel_inside(detection.box, item.box) or panel_inside(item.box, detection.box)
                   or same_region(detection.box, item.box, True) for item in ruled)
    ]


def include_table_note(match, text, geometry):
    if "pdf_table_rules" not in match.sources:
        return match
    left, top, right, bottom = match.box
    for marker in text:
        if (len(marker.text) != 1 or not marker.text.isalnum() or not marker.font
                or not left <= marker.left <= left + 14 or not bottom - 3 <= marker.top <= bottom + 2):
            continue
        inside = any(span.text == marker.text and top <= span.top < bottom - 6
                     and left <= span.left < right and span.font and abs(span.font[1] - marker.font[1]) <= 1
                     for span in text)
        if not inside:
            continue
        note = [span for span in text if abs(span.top - marker.top) <= 2
                and marker.left < span.left < right and span.left + span.width <= right]
        if note:
            note_bottom = max(span.top + span.height for span in note)
            return Detection((left, top, right, min(geometry["height_pt"], note_bottom + 1)),
                             match.score, (*match.sources, "table_note"), "table")
    return match


def apply_page_tables(prepared, page, captions, candidates, geometry, caption_boxes, bands, text, spans, prose,
                      previous_table):
    outcomes = []
    assignments = assign_crops(candidates, captions, geometry, caption_boxes, bands)
    for label, caption in captions:
        match, reason = assignments[label]
        result = {"page": page, "caption": label, "kind": "table", "status": "needs_review"}
        if match:
            if crosses_text(match.box, spans):
                match = include_table_note(match, text, geometry)
            bounds = caption_box(caption)
            box = match.box
            corridor = (box[0], min(box[3], bounds[3]), box[2], max(box[1], bounds[1]))
            reason = crop_problem(match, [region.box for region in prepared.regions.get(page, ())], spans, prose, [])
            if not reason and any(intersects(box, label_box) for label_box in caption_boxes):
                reason = "overlaps_caption"
            if not reason and any(intersects(corridor, line) for line in prose):
                reason = "body_text_between_table_and_caption"
            record_crop(result, match, caption_description(label, caption))
        if reason:
            result["reason"] = reason
        else:
            apply_crop(prepared, result)
        outcomes.append(result)

    if previous_table:
        label, previous_box, previous_header = previous_table
        continuations = [candidate for candidate in candidates if candidate.confirmed_boundary
                         and candidate.box[1] < geometry["height_pt"] * .15
                         and abs((candidate.box[2] - candidate.box[0]) - (previous_box[2] - previous_box[0])) <= 10
                         and table_header(text, candidate.box) == previous_header]
        if len(continuations) == 1:
            match = padded_crop(continuations[0], geometry, caption_boxes)
            if (not any(intersects(match.box, box) for box in caption_boxes)
                    and not crop_problem(match, [r.box for r in prepared.regions.get(page, ())], spans, prose, [])):
                continued = f"{label} (continued)"
                result = {"page": page, "caption": continued, "kind": "table", "continued": True}
                record_crop(result, match, continued)
                apply_crop(prepared, result)
                outcomes.append(result)
    page_end = None
    for item in outcomes:
        if item["status"] == "applied" and item["bbox_pt"][3] >= geometry["height_pt"] * .86:
            box = item["bbox_pt"]
            if header := table_header(text, box):
                page_end = (item["caption"].removesuffix(" (continued)"), box, header)
    return outcomes, page_end


def add_automatic_crops(prepared, detector, progress):
    report = prepared.report
    front_matter = report.get("front_matter", {})
    layouts = [layout for layout in report["layout"]["pages"]
               if layout["page"] != 1 and front_matter.get(layout["page"]) != "back_cover"
               and layout["page"] not in report.get("omitted_pages", ())]
    progress("Reading PDF image and drawing geometry", 7)
    native_errors = []
    icons_by_page = {}
    try:
        native, native_errors = document_geometry(
            prepared.source, [(layout["page"], report["pages"][layout["page"] - 1]) for layout in layouts],
            icons_by_page=icons_by_page,
        )
    except (ImportError, OSError, ValueError, RuntimeError) as failure:
        if detector is None:
            return
        native = {}
        native_errors = [{"message": str(failure)[:1000]}]
        LOGGER.warning("Figure discovery is using visual evidence only: %s", failure)

    occurrences = defaultdict(set)
    for page, icons in icons_by_page.items():
        for digest, _ in icons:
            occurrences[digest].add(page)
    labels = defaultdict(set)
    body_font = report["layout"].get("typical_body_font")
    size = body_font["size_pt"] if body_font else 11
    for page, icons in icons_by_page.items():
        spans = list(read_spans(prepared.pages[page - 1], prepared.fonts))
        for digest, box in icons:
            if label := legend_label(spans, box, size):
                labels[digest].add(label)
    descriptions = {digest: next(iter(values)) for digest, values in labels.items() if len(values) == 1}
    prepared.callout_icons = {
        page: {box: descriptions.get(digest, "Callout symbol") for digest, box in icons if len(occurrences[digest]) >= 2}
        for page, icons in icons_by_page.items()
    }

    targets = []
    preceding_table_page = None
    for layout in layouts:
        number = layout["page"]
        saved = {normalized_heading(region.caption) for region in prepared.regions.get(number, ())}
        captions = [(label, entry) for label, entry in numbered_captions(layout) if normalized_heading(label) not in saved]
        printed_tables = numbered_captions(layout, "table")
        table_labels = [(label, entry) for label, entry in printed_tables if normalized_heading(label) not in saved]
        geometry = report["pages"][number - 1]
        images, drawings, raster_page, paths = native.get(number, ([], [], False, ()))
        if detector is None and (raster_page or not geometry["text_span_count"]):
            continue
        signals = []
        if captions:
            signals.append("figure_caption")
        if table_labels:
            signals.append("table_caption")
        if preceding_table_page == number - 1 and paths:
            signals.append("table_continuation_candidate")
        if printed_tables:
            preceding_table_page = number
        if images:
            signals.append("pdf_image")
        if drawings:
            signals.append("pdf_drawing")
        if raster_page or not geometry.get("text_span_count", 1):
            signals.append("scan_or_graphic_page")
        if not signals and number not in native:
            signals.append("native_geometry_unavailable")
        if signals:
            targets.append((layout, captions, table_labels, geometry, images, drawings, paths, signals))
    outcomes = []
    discovered = []
    error = None
    model_pages = 0
    previous_table = None
    previous_page = None
    for index, (layout, captions, table_labels, geometry, images, drawings, paths, signals) in enumerate(targets, 1):
        page = layout["page"]
        progress(f"Finding artwork and tables ({index}/{len(targets)})", 8 + index * 6 // len(targets))
        detections = []
        if error is None and detector is not None:
            try:
                detections = detector.detect(prepared.source, page, geometry, prepared.poppler_bin)
                model_pages += 1
            except (OSError, ValueError) as failure:
                error = str(failure)[:1000]
                LOGGER.warning("Visual figure detection stopped: %s", error)
        tables = [item for item in detections if item.label == "table"]
        detections = [item for item in detections if item.label in IMAGE_LABELS]
        page_candidates = figure_candidates(images, drawings, detections, geometry)
        if "scan_or_graphic_page" in signals and not images and any(
            candidate["sources"] == ["layout_model"] for candidate in page_candidates
        ):
            try:
                refine_scan_candidates(prepared.source, page, geometry, prepared.poppler_bin, page_candidates)
            except (ImportError, OSError, ValueError) as failure:
                LOGGER.warning("Could not refine scan boundaries on PDF page %s: %s", page, failure)
        discovered.append({
            "page": page, "signals": signals,
            "candidates": page_candidates,
        })
        caption_boxes = [caption_box(entry) for entry in layout["caption_candidates"]
                         if not entry["possible_inline_reference"]]
        text = list(read_spans(prepared.pages[page - 1], prepared.fonts))
        spans = [span.evidence()["bbox_pt"] for span in text]
        prose = protected_prose(text, report["layout"].get("typical_body_font"))
        bands = prepared.profile.reading_order.get(page, ())
        if table_labels or (previous_table and previous_page == page - 1):
            table_results, previous_table = apply_page_tables(
                prepared, page, table_labels, table_candidates(tables, paths, spans), geometry, caption_boxes,
                bands, text, spans, prose, previous_table if previous_page == page - 1 else None,
            )
            outcomes.extend(table_results)
        else:
            previous_table = None
        previous_page = page
        excluded = [*caption_boxes, *(region.box for region in prepared.regions.get(page, ()))]
        boundaries = boundary_candidates(detections, page_candidates, excluded, spans)
        if captions:
            boundaries += panel_groups(detections, images, drawings, page_candidates, geometry, excluded, spans, prose)
        assignments = assign_crops(boundaries, captions, geometry, caption_boxes, bands)
        proposals = [(label, entry, *assignments[label]) for label, entry in captions]

        def repair(match, competitors=()):
            obstacles = [*caption_boxes, *competitors, *(region.box for region in prepared.regions.get(page, ()))]
            refined = repair_edges(match, geometry, paths, text, obstacles, prose)
            refined = complete_label_frame(refined, geometry, drawings, text, obstacles, prose)
            column = column_at(match.box, bands)
            return match if column is not None and column_at(refined.box, bands) != column else refined

        pending = []
        for label, caption, match, reason in proposals:
            result = {"page": page, "caption": label, "status": "needs_review"}
            if error:
                reason = "model_unavailable"
            if match:
                competitors = [other.box for other_label, _, other, _ in proposals
                               if other_label != label and other is not None]
                match = repair(match, competitors)
                box = match.box
                regions = prepared.regions.get(page, ())
                reason = crop_problem(match, [region.box for region in regions], spans, prose, images)
                if not reason and any(intersects(box, other) for other in competitors):
                    reason = "shared_detection"
                record_crop(result, match, caption_description(label, caption))
            if reason:
                result["reason"] = reason
                pending.append((caption, match, result))
            else:
                apply_crop(prepared, result)
            outcomes.append(result)
        if error is None and detector is not None:
            context = captions, geometry, caption_boxes, bands, spans, prose, images
            body_font = report["layout"].get("typical_body_font")
            full_prose = protected_prose(text, body_font, minimum_length=0)
            raster_context = captions, geometry, caption_boxes, bands, spans, full_prose, images
            table_captions = [caption_box(entry) for entry in layout["caption_candidates"]
                              if entry["type"] == "table" and not entry["possible_inline_reference"]]
            for caption, match, result in pending:
                label = result["caption"]
                refined, attempt = retry_crop(detector, prepared, page, label, match, result["reason"], context,
                                              tables, table_captions, repair)
                result["retry"] = attempt
                if refined is None and result["reason"] != "shared_detection":
                    obstacles = [region.box for region in prepared.regions.get(page, ())]
                    obstacles.extend(other.box for name, _, other, _ in proposals if name != label and other)
                    if match and result["reason"] in ("low_confidence", "crosses_extracted_text"):
                        refined = recover_drawing_crop(match, caption, drawings, context, obstacles)
                    below_caption = match is not None and match.box[1] >= caption_box(caption)[3]
                    if refined is None and not below_caption:
                        refined = search_pdf_objects(caption, drawings, context, obstacles)
                    margins = [row["bbox_pt"] for row in layout.get("margin_candidates", ())]
                    if refined is None and result["reason"] == "no_matching_detection":
                        typeset = search_typeset_figure(caption, text, body_font, context, obstacles)
                        if typeset and (drawings or images):
                            body_lines = [span.evidence()["bbox_pt"] for span in text if span.font
                                          and span.font[1] > body_font["size_pt"] - 1.5]
                            typeset_context = captions, geometry, caption_boxes, bands, spans, body_lines, images
                            refined = recover_visible_figure(prepared, page, typeset, caption, typeset_context,
                                                             obstacles, margins)
                        else:
                            refined = typeset
                    if refined is None and match and result["reason"] in ("low_confidence", "crosses_extracted_text"):
                        refined = recover_visible_figure(prepared, page, match, caption, raster_context, obstacles, margins)
                    if refined is None and (below_caption or result["reason"] == "no_matching_detection"):
                        refined = search_pdf_objects(caption, drawings, raster_context, obstacles, below=True)
                        if refined is None and match is None:
                            refined, below_attempt = retry_crop(
                                detector, prepared, page, label, None, result["reason"], raster_context,
                                tables, table_captions, repair, below=True,
                            )
                            if refined:
                                result["retry"] = below_attempt
                if refined:
                    record_crop(result, refined, caption_description(label, caption))
                    result.pop("reason")
                    apply_crop(prepared, result)
        if "scan_or_graphic_page" not in signals:
            margins = {tuple(entry["bbox_pt"]) for entry in layout.get("margin_candidates", [])}
            body = [box for box in spans if tuple(box) not in margins]
            outcomes.extend(unlabelled_crops(prepared, page, page_candidates, caption_boxes, body, bands,
                                             geometry_only=detector is None))
    report["automatic_crops"] = {
        "model": MODEL_NAME if detector is not None else "pdf_geometry", "items": outcomes, "target_pages": len(targets),
        "discovery": {
            "pages_examined": len(layouts), "model_pages": model_pages, "pages": discovered,
        },
    }
    if native_errors:
        report["automatic_crops"]["discovery"]["native_errors"] = native_errors
    if error:
        report["automatic_crops"]["error"] = error


def record_crop(result, match, description):
    result.update(bbox_pt=match.box, confidence=round(match.score, 3) if match.score else None,
                  description=description)
    if match.sources:
        result["boundary_sources"] = match.sources


def apply_crop(prepared, result):
    prepared.regions.setdefault(result["page"], []).append(
        Region(result["bbox_pt"], result["caption"], result["description"], continued=result.get("continued", False))
    )
    result["status"] = "applied"
