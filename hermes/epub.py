import base64
import os
import tempfile
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from .preview import render_blocks


CONTAINER = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="EPUB/package.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>
"""

STYLES = """
body { line-height: 1.45 }
h1, h2, h3, h4, h5, h6 { line-height: 1.2 }
figure { margin: 1.25em 0 }
figure img { display: block; max-width: 100%; height: auto }
figcaption, caption, .caption { font-size: .9em; text-align: left; font-style: italic }
.table-scroll { overflow-x: auto; margin: 1.25em 0 }
table { border-collapse: collapse; line-height: 1.35 }
th, td { border: 1px solid currentColor; padding: .3em .5em; text-align: left; vertical-align: top }
pre { white-space: pre-wrap; overflow-wrap: anywhere; font-size: .85em }
.technical-review { border: 1px solid currentColor; padding: .5em; margin: 1em 0 }
"""


def write_epub(preview, destination):
    if destination.suffix.lower() != ".epub":
        raise ValueError("The output filename must end in .epub.")

    metadata = preview["metadata"]
    chapter_title = preview["title"]
    book_title = metadata.get("title", chapter_title)
    title = chapter_title if chapter_title == book_title else f"{book_title} — {chapter_title}"
    language = metadata.get("language", "en")
    chapter = "chapter.xhtml"
    images = {
        block["id"]: (f'images/{block["id"]}.png', base64.b64decode(block["asset"]["image_base64"], validate=True))
        for block in preview["blocks"] if block["kind"] == "figure"
    }
    blocks = render_blocks(preview["blocks"], image_sources={block: path for block, (path, _) in images.items()})
    content = xhtml_document(chapter_title, language, f"<main>\n{blocks}\n</main>")
    toc = render_toc(preview["blocks"], chapter, chapter_title)
    navigation = xhtml_document(
        "Contents", language, f'<nav epub:type="toc" id="toc"><h1>Contents</h1>{toc}</nav>'
    )

    fingerprint = preview["source"]["sha256"]
    start, end = preview["page_range"]
    identifier = f"urn:uuid:{uuid5(NAMESPACE_URL, f'urn:hermes:{fingerprint}:{start}:{end}')}"
    package = render_package(title, language, identifier, metadata, chapter, [path for path, _ in images.values()])
    # Reject malformed XML before replacing an existing publication.
    for document in (navigation, content, package):
        ET.fromstring(document)

    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination.parent, suffix=".tmp", delete=False) as temporary:
        draft = Path(temporary.name)
    try:
        with ZipFile(draft, "w", compression=ZIP_DEFLATED) as archive:
            archive.writestr("mimetype", b"application/epub+zip", compress_type=ZIP_STORED)
            archive.writestr("META-INF/container.xml", CONTAINER)
            archive.writestr("EPUB/package.opf", package)
            archive.writestr("EPUB/nav.xhtml", navigation)
            archive.writestr(f"EPUB/{chapter}", content)
            archive.writestr("EPUB/book.css", STYLES)
            for path, png in images.values():
                archive.writestr(f"EPUB/{path}", png)
        os.replace(draft, destination)
    finally:
        draft.unlink(missing_ok=True)


def xhtml_document(title, language, body):
    lang = escape(language, quote=True)
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="{lang}" xml:lang="{lang}">
<head><title>{escape(title)}</title><link rel="stylesheet" type="text/css" href="book.css"/></head>
<body>
{body}
</body>
</html>
'''


def render_toc(blocks, chapter, fallback_title):
    entries = []
    stack = []
    for block in blocks:
        if block["kind"] != "heading":
            continue
        level = block["level"]
        while stack and stack[-1][0] >= level:
            stack.pop()
        label = "".join(run.text for run in block["runs"])
        children = []
        entry = (label, f'{chapter}#{block["id"]}', children)
        siblings = stack[-1][1] if stack else entries
        siblings.append(entry)
        stack.append((level, children))

    def ordered_list(items):
        links = []
        for label, target, descendants in items:
            children = ordered_list(descendants) if descendants else ""
            links.append(f'<li><a href="{escape(target, quote=True)}">{escape(label)}</a>{children}</li>')
        return "<ol>" + "".join(links) + "</ol>"

    return ordered_list(entries or [(fallback_title, chapter, [])])


def render_package(title, language, identifier, metadata, chapter, image_paths):
    package = ET.Element("package", {
        "xmlns": "http://www.idpf.org/2007/opf", "version": "3.0", "unique-identifier": "publication-id",
    })
    meta = ET.SubElement(package, "metadata", {"xmlns:dc": "http://purl.org/dc/elements/1.1/"})
    ET.SubElement(meta, "dc:identifier", {"id": "publication-id"}).text = identifier
    ET.SubElement(meta, "dc:title").text = title
    ET.SubElement(meta, "dc:language").text = language
    for key, element in (("author", "creator"), ("subject", "subject")):
        if metadata.get(key):
            ET.SubElement(meta, f"dc:{element}").text = metadata[key]
    ET.SubElement(meta, "meta", {"property": "dcterms:modified"}).text = datetime.now(timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    ET.SubElement(meta, "meta", {"property": "rendition:layout"}).text = "reflowable"
    manifest = ET.SubElement(package, "manifest")
    ET.SubElement(manifest, "item", {
        "id": "navigation", "href": "nav.xhtml", "media-type": "application/xhtml+xml", "properties": "nav",
    })
    ET.SubElement(manifest, "item", {"id": "chapter", "href": chapter, "media-type": "application/xhtml+xml"})
    ET.SubElement(manifest, "item", {"id": "styles", "href": "book.css", "media-type": "text/css"})
    for number, path in enumerate(image_paths, 1):
        ET.SubElement(manifest, "item", {"id": f"figure-{number}", "href": path, "media-type": "image/png"})
    ET.SubElement(ET.SubElement(package, "spine"), "itemref", {"idref": "chapter"})
    return ET.tostring(package, encoding="utf-8", xml_declaration=True)
