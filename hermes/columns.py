from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass

from .regions import coordinates


@dataclass(frozen=True)
class ColumnBand:
    top: float
    bottom: float
    gutter: tuple[float, ...]
    right_to_left: bool


def load_columns(items, report):
    if not isinstance(items, list):
        raise ValueError("Profile reading_order must be a list.")
    pages = defaultdict(list)
    for item in items:
        if not isinstance(item, dict) or item.keys() - {"page", "band_pt", "gutter_pt", "direction"}:
            raise ValueError("A reading order entry needs a page, band and gutter.")
        page = item.get("page")
        if type(page) is not int or not 1 <= page <= report["page_count"]:
            raise ValueError("A reading order entry has an invalid PDF page.")
        geometry = report["pages"][page - 1]
        vertical = coordinates(item.get("band_pt"))
        gutter = coordinates(item.get("gutter_pt"))
        direction = item.get("direction", "ltr")
        if (len(vertical) != 2 or not 0 <= vertical[0] < vertical[1] <= geometry["height_pt"]
                or len(gutter) != 2 or not 0 < gutter[0] < gutter[1] < geometry["width_pt"]
                or direction not in ("ltr", "rtl")):
            raise ValueError(f"Invalid column band or gutter on PDF page {page}.")
        top, bottom = vertical
        if any(top < band.bottom and bottom > band.top for band in pages[page]):
            raise ValueError(f"Column bands overlap on PDF page {page}.")
        pages[page].append(ColumnBand(top, bottom, gutter, direction == "rtl"))
    return {page: sorted(bands, key=lambda band: band.top) for page, bands in pages.items()}


class ColumnFlow:
    def __init__(self, bands):
        self.bands = bands
        self.edges = [value for band in bands for value in (band.top, band.bottom)]
        self.conflicts = []

    def position(self, box):
        left, top, right, bottom = box
        section = bisect_right(self.edges, (top + bottom) / 2)
        if any(top < edge < bottom for edge in self.edges):
            self.conflicts.append(box)
        if section % 2 == 0:
            return section, 0
        band = self.bands[section // 2]
        low, high = band.gutter
        if left < high and right > low:
            self.conflicts.append(box)
        right_column = (left + right) / 2 > (low + high) / 2
        return section, int(right_column != band.right_to_left)
