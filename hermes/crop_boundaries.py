import io
import math

from .inspection import render_pdf_page


def local_ink_bounds(data, window, scale):
    """Return visible bounds in PDF points if the rendered window has a blank border."""
    import numpy as np
    from PIL import Image

    with Image.open(io.BytesIO(data)) as image:
        ink = np.asarray(image.convert("RGB")).min(axis=2) < 225
    rows = np.flatnonzero(ink.sum(axis=1) >= 2)
    columns = np.flatnonzero(ink.sum(axis=0) >= 2)
    if not len(rows) or not len(columns):
        return None
    left, top = (math.floor(edge * scale) for edge in window[:2])
    cutoff = round(1.5 * scale)
    if (rows[0] < cutoff or columns[0] < cutoff or rows[-1] >= ink.shape[0] - cutoff
            or columns[-1] >= ink.shape[1] - cutoff):
        return None
    return tuple(round(float(value) / scale, 2) for value in (
        left + columns[0], top + rows[0], left + columns[-1] + 1, top + rows[-1] + 1,
    ))


def extend_edge(projection, edge, direction, limit, step):
    blank = 0
    for distance in range(1, limit + 1):
        index = edge + direction * distance
        if not 0 <= index < len(projection):
            return index - direction * (blank + 1)
        if projection[index]:
            blank = 0
        else:
            blank += 1
            if blank == step:
                return index - direction * blank
    return edge


def raster_boundary(ink, box, geometry):
    """Find a continuous panel surrounding the seed, stopping at a blank gutter."""
    height, width = ink.shape
    x_scale = width / geometry["width_pt"]
    y_scale = height / geometry["height_pt"]
    x1, y1, x2, y2 = [round(value * scale) for value, scale in zip(box, (x_scale, y_scale) * 2)]
    if not (0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height):
        return box
    rows = ink[:, x1:x2].mean(axis=1) >= .18
    top = extend_edge(rows, y1, -1, math.ceil(60 * y_scale), max(2, math.ceil(3 * y_scale)))
    bottom = extend_edge(rows, y2 - 1, 1, math.ceil(60 * y_scale), max(2, math.ceil(3 * y_scale))) + 1
    cols = ink[top:bottom, :].mean(axis=0) >= .18
    left = extend_edge(cols, x1, -1, math.ceil(32 * x_scale), max(2, math.ceil(3 * x_scale)))
    right = extend_edge(cols, x2 - 1, 1, math.ceil(32 * x_scale), max(2, math.ceil(3 * x_scale))) + 1
    extent = (min(left, x1), min(top, y1), max(right, x2), max(bottom, y2))
    if (extent[2] - extent[0]) * (extent[3] - extent[1]) >= width * height * .75:
        return box
    return tuple(round(value / scale, 2) for value, scale in zip(extent, (x_scale, y_scale) * 2))


def refine_scan_candidates(source, page, geometry, poppler_bin, candidates):
    import numpy as np
    from PIL import Image

    data = render_pdf_page(source, page, poppler_bin, scale=2000)
    with Image.open(io.BytesIO(data)) as image:
        ink = np.asarray(image.convert("RGB")).min(axis=2) < 248
    for candidate in candidates:
        if candidate["sources"] != ["layout_model"]:
            continue
        bounds = raster_boundary(ink, candidate["bbox_pt"], geometry)
        if any(abs(refined - original) >= 1 for refined, original in zip(bounds, candidate["bbox_pt"])):
            candidate["bbox_pt"] = bounds
            candidate["sources"].append("raster_edges")
