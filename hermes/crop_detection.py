import io
import logging
import math
import os
from collections import Counter
from dataclasses import dataclass
from threading import Lock

from .crop_boundaries import refine_scan_candidates
from .figure_discovery import document_geometry, figure_candidates, same_region
from .inspection import render_pdf_page
from .layout import CAPTION_PREFIX, normalized_heading, read_spans
from .regions import Region, intersects


LOGGER = logging.getLogger(__name__)
MODEL_NAME = "PP-DocLayout-S"
MODEL_FILES = ("inference.json", "inference.pdiparams", "inference.yml")
IMAGE_LABELS = {"figure", "image", "chart"}
AUTO_CONFIDENCE = 0.75
SUGGEST_CONFIDENCE = 0.40


@dataclass(frozen=True)
class Detection:
    box: tuple[float, float, float, float]
    score: float
    sources: tuple[str, ...] = ()

    @property
    def confirmed_boundary(self):
        return "pdf_image" in self.sources and ("pdf_drawing" in self.sources or self.score >= 0.60)


def check_model_dir(directory):
    directory = directory.resolve()
    if any(not (directory / name).is_file() for name in MODEL_FILES):
        raise ValueError(f"PP-DocLayout-S model files are missing from {directory}. See the setup steps in the README.")
    return directory


class CropDetector:
    def __init__(self, directory):
        self.directory = check_model_dir(directory)
        self.lock = Lock()
        self.model = None

    def detect(self, source, page, geometry, poppler_bin):
        try:
            import numpy as np
            from PIL import Image
        except ImportError as error:
            raise ValueError("Install the optional PaddleOCR runtime in the Python environment running Hermes.") from error
        data = render_pdf_page(source, page, poppler_bin, scale=1300)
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
            scale = (geometry["width_pt"] / width, geometry["height_pt"] / height)
            return [
                Detection(tuple(round(float(value) * scale[index % 2], 2)
                                for index, value in enumerate(item["coordinate"])), float(item["score"]))
                for item in result["boxes"] if item["label"].lower() in IMAGE_LABELS
            ]
        except Exception as error:
            raise ValueError(f"{MODEL_NAME} could not process PDF page {page}: {error}") from error


def figure_captions(layout):
    candidates = [
        (f'Figure {entry["label"]}', entry)
        for entry in layout["caption_candidates"]
        if entry["type"] == "figure" and not entry["possible_inline_reference"]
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
        x1, y1, x2, y2 = detection.box
        if not math.isfinite(detection.score) or not (
            0 <= x1 < x2 <= geometry["width_pt"] and 0 <= y1 < y2 <= geometry["height_pt"]
        ):
            continue
        gap = caption_distance(detection.box, bounds)
        crop_column = column_at(detection.box, bands)
        if ((detection.score < SUGGEST_CONFIDENCE and not detection.confirmed_boundary)
                or gap > 75 or x2 - x1 < 20 or y2 - y1 < 14
                or (caption_column is not None and crop_column is not None and caption_column != crop_column)
                or any(intersects(detection.box, box) for box in caption_boxes)):
            continue
        corridor = (x1, min(y2, bounds[3]), x2, max(y1, bounds[1]))
        if any(box != bounds and intersects(corridor, box)
               and caption_distance(detection.box, box) < gap for box in caption_boxes):
            continue
        score = max(AUTO_CONFIDENCE, detection.score) if detection.confirmed_boundary else detection.score
        left_offset = min(8, abs(x1 - bounds[0]) * .05)
        candidates.append((gap + left_offset + 24 * (1 - score), detection))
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
    # A small margin prevents the detector's rounding from cutting the original artwork.
    x1, y1, x2, y2 = best.box
    box = (max(0, x1 - 2), max(0, y1 - 2), min(geometry["width_pt"], x2 + 2),
           min(geometry["height_pt"], y2 + 2))
    if any(intersects(box, caption_box) for caption_box in caption_boxes):
        box = best.box
    return Detection(box, best.score, best.sources)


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


def crosses_text(box, spans):
    x1, y1, x2, y2 = box
    inner = (x1 + 1, y1 + 1, x2 - 1, y2 - 1)
    return any(intersects(inner, span) and (
        span[0] < x1 - 1 or span[1] < y1 - 1 or span[2] > x2 + 1 or span[3] > y2 + 1
    ) for span in spans)


def caption_description(label, caption):
    match = CAPTION_PREFIX.match(caption["text"])
    content = caption.get("caption_text", caption["text"])[match.end():].strip() if match else ""
    return (content or f"Illustration for {label}.")[:1000]


def unlabelled_crops(prepared, page, candidates, caption_boxes, spans, bands):
    regions = prepared.regions.get(page, [])
    used_labels = {region.caption for region in regions}
    results = []
    for index, candidate in enumerate(candidates, 1):
        box = candidate["bbox_pt"]
        sources = set(candidate["sources"])
        label = f"Illustration without a caption ({index})"
        if ("pdf_image" not in sources or not sources.intersection({"pdf_drawing", "layout_model"})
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


def add_automatic_crops(prepared, detector, progress):
    report = prepared.report
    layouts = [layout for layout in report["layout"]["pages"] if layout["page"] != 1]
    progress("Reading PDF image and drawing geometry", 7)
    native_errors = []
    try:
        native, native_errors = document_geometry(
            prepared.source, [(layout["page"], report["pages"][layout["page"] - 1]) for layout in layouts],
        )
    except (ImportError, OSError, ValueError, RuntimeError) as failure:
        native = {}
        native_errors = [{"message": str(failure)[:1000]}]
        LOGGER.warning("Figure discovery is using visual evidence only: %s", failure)

    targets = []
    for layout in layouts:
        number = layout["page"]
        saved = {normalized_heading(region.caption) for region in prepared.regions.get(number, ())}
        captions = [(label, entry) for label, entry in figure_captions(layout) if normalized_heading(label) not in saved]
        geometry = report["pages"][number - 1]
        images, drawings, raster_page = native.get(number, ([], [], False))
        signals = []
        if captions:
            signals.append("figure_caption")
        if images:
            signals.append("pdf_image")
        if drawings:
            signals.append("pdf_drawing")
        if raster_page or not geometry.get("text_span_count", 1):
            signals.append("scan_or_graphic_page")
        if not signals and number not in native:
            signals.append("native_geometry_unavailable")
        if signals:
            targets.append((layout, captions, geometry, images, drawings, signals))
    outcomes = []
    discovered = []
    error = None
    model_pages = 0
    for index, (layout, captions, geometry, images, drawings, signals) in enumerate(targets, 1):
        page = layout["page"]
        progress(f"Finding figures ({index}/{len(targets)})", 8 + index * 6 // len(targets))
        detections = []
        if error is None:
            try:
                detections = detector.detect(prepared.source, page, geometry, prepared.poppler_bin)
                model_pages += 1
            except (OSError, ValueError) as failure:
                error = str(failure)[:1000]
                LOGGER.warning("Visual figure detection stopped: %s", error)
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
        spans = [span.evidence()["bbox_pt"] for span in read_spans(prepared.pages[page - 1], prepared.fonts)]
        bands = prepared.profile.reading_order.get(page, ())
        excluded = [*caption_boxes, *(region.box for region in prepared.regions.get(page, ()))]
        boundaries = boundary_candidates(detections, page_candidates, excluded, spans)
        assignments = assign_crops(boundaries, captions, geometry, caption_boxes, bands)
        proposals = [(label, entry, *assignments[label]) for label, entry in captions]
        for label, caption, match, reason in proposals:
            result = {"page": page, "caption": label, "status": "needs_review"}
            if error:
                reason = "model_unavailable"
            if match:
                box = match.box
                description = caption_description(label, caption)
                result.update(bbox_pt=box, confidence=round(match.score, 3) if match.score else None,
                              description=description)
                if match.sources:
                    result["boundary_sources"] = match.sources
                if match.score < AUTO_CONFIDENCE and not match.confirmed_boundary:
                    reason = "low_confidence"
                elif any(other is not None and intersects(box, other.box)
                         for other_label, _, other, _ in proposals if other_label != label):
                    reason = "shared_detection"
                elif any(intersects(box, region.box) for region in prepared.regions.get(page, ())):
                    reason = "overlaps_existing_crop"
                elif crosses_text(box, spans):
                    reason = "crosses_extracted_text"
                else:
                    prepared.regions.setdefault(page, []).append(Region(box, label, description))
                    result["status"] = "applied"
            if reason:
                result["reason"] = reason
            outcomes.append(result)
        if "scan_or_graphic_page" not in signals:
            margins = {tuple(entry["bbox_pt"]) for entry in layout.get("margin_candidates", [])}
            body = [box for box in spans if tuple(box) not in margins]
            outcomes.extend(unlabelled_crops(prepared, page, page_candidates, caption_boxes, body, bands))
    report["automatic_crops"] = {
        "model": MODEL_NAME, "items": outcomes, "target_pages": len(targets),
        "discovery": {
            "pages_examined": len(layouts), "model_pages": model_pages, "pages": discovered,
        },
    }
    if native_errors:
        report["automatic_crops"]["discovery"]["native_errors"] = native_errors
    if error:
        report["automatic_crops"]["error"] = error
