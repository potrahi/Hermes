import math
from collections import defaultdict
from hashlib import sha256


def area(box):
    return (box[2] - box[0]) * (box[3] - box[1])


def envelope(a, b):
    return min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])


def near(a, b, margin):
    return (a[0] <= b[2] + margin and b[0] <= a[2] + margin
            and a[1] <= b[3] + margin and b[1] <= a[3] + margin)


def page_decoration(box, width, height):
    left, top, right, bottom = box
    return (bottom <= height * 0.08 or top >= height * 0.92
            or right <= width * 0.06 or left >= width * 0.94
            or (top < height * 0.085 and (left <= width * 0.035 or right >= width * 0.965)))


def plausible_figure(box, width, height):
    left, top, right, bottom = box
    return (right - left >= 30 and bottom - top >= 22
            and max(1100, width * height * 0.004) <= area(box) < width * height * 0.82
            and not page_decoration(box, width, height))


def drawing_groups(parts, *, margin=6, cell=54):
    """Join neighbouring drawing objects without grouping across text-sized gaps."""
    cells = defaultdict(list)
    parents = list(range(len(parts)))

    def root(index):
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    for index, box in enumerate(parts):
        x1, y1, x2, y2 = (math.floor(value / cell) for value in
                          (box[0] - margin, box[1] - margin, box[2] + margin, box[3] + margin))
        for x in range(x1, x2 + 1):
            for y in range(y1, y2 + 1):
                bucket = cells[x, y]
                for other in bucket:
                    if near(box, parts[other], margin):
                        parents[root(other)] = root(index)
                bucket.append(index)

    groups = {}
    for index, box in enumerate(parts):
        key = root(index)
        bounds, count = groups.get(key, (box, 0))
        groups[key] = envelope(bounds, box), count + 1
    return groups.values()


def page_frame(page, geometry):
    width, height = geometry["width_pt"], geometry["height_pt"]
    rotation = page.get_rotation()
    # Poppler usually describes the media box, while PDFium's page size uses the crop box.
    for frame in (page.get_mediabox(), page.get_bbox()):
        left, bottom, right, top = frame
        size = right - left, top - bottom
        if rotation in (90, 270):
            size = size[::-1]
        if abs(size[0] - width) <= 1.1 and abs(size[1] - height) <= 1.1:
            return frame, rotation
    raise ValueError("PDFium and Poppler page dimensions differ.")


def pdf_box(obj, frame, rotation, geometry):
    bounds = obj.get_bounds()
    container = obj.container
    while container is not None:
        bounds = container.get_matrix().on_rect(*bounds)
        container = container.container
    width, height = geometry["width_pt"], geometry["height_pt"]
    media_left, media_bottom, media_right, media_top = frame
    left, bottom, right, top = bounds
    if rotation == 0:
        x1, y1, x2, y2 = left - media_left, media_top - top, right - media_left, media_top - bottom
    elif rotation == 90:
        x1, y1, x2, y2 = bottom - media_bottom, left - media_left, top - media_bottom, right - media_left
    elif rotation == 180:
        x1, y1, x2, y2 = media_right - right, bottom - media_bottom, media_right - left, top - media_bottom
    else:
        x1, y1, x2, y2 = media_top - top, media_right - right, media_top - bottom, media_right - left
    return tuple(round(value, 2) for value in (max(0, x1), max(0, y1), min(width, x2), min(height, y2)))


def page_geometry(page, geometry, api, icons=None):
    width, height = geometry["width_pt"], geometry["height_pt"]
    frame, rotation = page_frame(page, geometry)
    images, paths = [], []
    raster_page = False
    for obj in page.get_objects(filter=[api.FPDF_PAGEOBJ_IMAGE, api.FPDF_PAGEOBJ_PATH], max_depth=8):
        box = pdf_box(obj, frame, rotation, geometry)
        if box[0] > box[2] or box[1] > box[3]:
            continue
        if obj.type == api.FPDF_PAGEOBJ_IMAGE:
            page_sized = area(box) >= width * height * 0.70
            if page_sized or not geometry["text_span_count"]:
                raster_page = True
            if not page_sized and plausible_figure(box, width, height):
                images.append(box)
            if (icons is not None and not page_sized and 18 <= box[2] - box[0] <= 80
                    and 18 <= box[3] - box[1] <= 80 and not page_decoration(box, width, height)):
                data = obj.get_data(decode_simple=True)
                if len(data):
                    icons.append((sha256(data).digest(), box))
        elif (max(box[2] - box[0], box[3] - box[1]) >= 4 and area(box) < width * height * 0.55
              and not page_decoration(box, width, height)):
            paths.append(box)
    drawings = [box for box, count in drawing_groups(paths)
                if count >= 4 and plausible_figure(box, width, height)]
    return images, drawings, raster_page, tuple(dict.fromkeys(paths))


def document_geometry(source, pages, *, icons_by_page=None):
    import pypdfium2
    from pypdfium2 import raw

    results = {}
    errors = []
    with pypdfium2.PdfDocument(source) as document:
        for page_number, geometry in pages:
            try:
                page = document[page_number - 1]
                try:
                    icons = [] if icons_by_page is not None else None
                    results[page_number] = page_geometry(page, geometry, raw, icons)
                    if icons:
                        icons_by_page[page_number] = icons
                finally:
                    page.close()
            except (pypdfium2.PdfiumError, ValueError) as error:
                errors.append({"page": page_number, "message": str(error)})
    return results, errors


def same_region(a, b, native_boundary):
    intersection = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))
    smaller, larger = sorted((area(a), area(b)))
    return (
        intersection >= 0.83 * smaller and smaller >= 0.48 * larger
        or native_boundary and intersection >= 0.93 * smaller and smaller >= 0.20 * larger
    )


def figure_candidates(images, drawings, detections, geometry):
    width, height = geometry["width_pt"], geometry["height_pt"]
    hints = [(box, "pdf_image", None) for box in images]
    hints += [(box, "pdf_drawing", None) for box in drawings]
    hints += [(entry.box, "layout_model", entry.score) for entry in detections]
    combined = []
    for box, source, score in hints:
        if not plausible_figure(box, width, height):
            continue
        duplicates = [
            item for item in combined
            if same_region(box, item["bbox_pt"], source != "layout_model" or
                           any(kind != "layout_model" for kind in item["sources"]))
        ]
        if duplicates:
            item = duplicates[0]
            item["bbox_pt"] = envelope(item["bbox_pt"], box)
            if source not in item["sources"]:
                item["sources"].append(source)
        else:
            item = {"bbox_pt": box, "sources": [source]}
            combined.append(item)
        if score is not None:
            item["model_confidence"] = round(max(score, item.get("model_confidence", 0)), 3)
    return sorted(combined, key=lambda item: (item["bbox_pt"][1], item["bbox_pt"][0]))
