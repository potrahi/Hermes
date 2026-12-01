"""Generate reproducible native, scanned, and mixed books for Hermes checks."""

import argparse
import io
from pathlib import Path

from PIL import Image, ImageDraw
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from hermes.inspection import render_pdf_page


PAGE_SIZE = (432, 576)
FIRST = (
    "Mara opened the window before breakfast.",
    "The wind carried the smell of rain into the kitchen.",
    "She folded the map and put it beside the blue cup.",
)
SECOND = (
    "The ferry left just after sunrise.",
    "Two passengers watched the old lighthouse disappear.",
    "They would meet again when the tide changed.",
)
GERMAN = (
    "Mara öffnete vor dem Frühstück das Fenster.",
    "Der Wind trug den Geruch von Regen in die Küche.",
    "Sie faltete die Karte und legte sie neben die Tasse.",
)


def prose(pdf, title, lines, *, bookmark=None, left=48, top=480):
    if bookmark:
        pdf.bookmarkPage(bookmark)
        pdf.addOutlineEntry(title, bookmark)
    pdf.setFont("Times-Bold", 18)
    pdf.drawString(left, top, title)
    text = pdf.beginText(left, top - 42)
    text.setFont("Times-Roman", 13)
    text.setLeading(19)
    for line in lines:
        text.textLine(line)
    pdf.drawText(text)


def artwork(pdf):
    with Image.new("RGB", (352, 260), (46, 107, 166)) as illustration:
        ImageDraw.Draw(illustration).ellipse((90, 44, 262, 216), fill=(250, 212, 102))
        pdf.drawImage(ImageReader(illustration), 40, 70, 352, 260)


def column_book(output):
    pdf = canvas.Canvas(str(output / "columns.pdf"), pagesize=PAGE_SIZE, invariant=True)
    pdf.setTitle("Notes from the Harbor")
    prose(pdf, "Notes from the Harbor", ("An account of two walks around the bay.",))
    pdf.showPage()
    prose(pdf, "Chapter 1", FIRST, bookmark="first")
    pdf.showPage()
    pdf.bookmarkPage("second")
    pdf.addOutlineEntry("Chapter 2", "second")
    pdf.setFont("Times-Bold", 18)
    pdf.drawString(40, 500, "Chapter 2")
    pdf.setFont("Times-Roman", 11)
    pdf.drawString(40, 472, "The journal describes a morning on the west shore and an evening on the east.")
    for left, side in ((40, "West"), (232, "East")):
        text = pdf.beginText(left, 443)
        text.setFont("Times-Roman", 11)
        text.setLeading(18)
        for index in range(1, 21):
            text.textLine(f"{side} shore observation {index:02d}.")
        pdf.drawText(text)
    pdf.showPage()
    pdf.save()


def raster(pdf, data, rotation=0, folio=None):
    with Image.open(io.BytesIO(data)) as original:
        image = original.rotate(rotation, expand=True) if rotation else original
        width, height = image.size
        scale = min(PAGE_SIZE[0] / width, PAGE_SIZE[1] / height)
        pdf.drawImage(ImageReader(image), (PAGE_SIZE[0] - width * scale) / 2,
                      (PAGE_SIZE[1] - height * scale) / 2, width * scale, height * scale)
    if folio:
        pdf.setFont("Times-Roman", 10)
        pdf.drawCentredString(PAGE_SIZE[0] / 2, 20, folio)
    pdf.showPage()


def generate(output):
    output.mkdir(parents=True, exist_ok=True)
    column_book(output)
    native = output / "native.pdf"
    pdf = canvas.Canvas(str(native), pagesize=PAGE_SIZE, invariant=True)
    pdf.setTitle("The Blue Cup")
    pdf.setFont("Times-Bold", 30)
    pdf.drawCentredString(PAGE_SIZE[0] / 2, 370, "The Blue Cup")
    pdf.showPage()
    prose(pdf, "Chapter 1", FIRST, bookmark="first")
    pdf.setFont("Times-Italic", 13)
    pdf.drawString(48, 340, "Remember the morning.")
    pdf.drawString(48, 310, "“I will,” she said.")
    pdf.showPage()
    prose(pdf, "Chapter 2", SECOND, bookmark="second")
    pdf.showPage()
    pdf.save()

    scans = [render_pdf_page(native, page, None, scale=1650) for page in (2, 3)]
    pdf = canvas.Canvas(str(output / "scan.pdf"), pagesize=PAGE_SIZE, invariant=True)
    raster(pdf, scans[0])
    raster(pdf, scans[1])
    pdf.save()

    pdf = canvas.Canvas(str(output / "mixed.pdf"), pagesize=PAGE_SIZE, invariant=True)
    prose(pdf, "The Blue Cup", FIRST)
    pdf.showPage()
    prose(pdf, "Chapter 2", SECOND, bookmark="second")
    artwork(pdf)
    pdf.showPage()
    raster(pdf, scans[0])
    pdf.showPage()
    artwork(pdf)
    pdf.showPage()
    raster(pdf, scans[1], 90)
    raster(pdf, scans[0], folio="117")
    pdf.save()

    german = output / "german-native.pdf"
    pdf = canvas.Canvas(str(german), pagesize=PAGE_SIZE, invariant=True)
    prose(pdf, "Ein Morgen", GERMAN)
    pdf.showPage()
    pdf.save()
    pdf = canvas.Canvas(str(output / "german-scan.pdf"), pagesize=PAGE_SIZE, invariant=True)
    raster(pdf, render_pdf_page(german, 1, None, scale=1650))
    pdf.save()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    generate(parser.parse_args().output)
