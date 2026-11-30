import base64
import os
import tempfile
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from .contents import contents_title
from .preview import CALLOUT_CSS, render_blocks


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
.equation { overflow-x: auto }
figcaption, caption, .caption { font-size: .9em; text-align: left; font-style: italic }
.table-scroll { overflow-x: auto; margin: 1.25em 0 }
table { border-collapse: collapse; line-height: 1.35 }
th, td { border: 1px solid currentColor; padding: .3em .5em; text-align: left; vertical-align: top }
pre { white-space: pre-wrap; overflow-wrap: anywhere; font-size: .85em }
.technical-review { border-inline-start: 2px solid GrayText; padding-inline-start: .65em; margin: 1em 0 }
.technical-review > p { font-size: .85em; margin-bottom: .3em }
.source-page { font-size: .85em }
.book-contents ol { list-style: none; padding-inline-start: 1em }
.book-contents li { margin: .45em 0 }
""" + CALLOUT_CSS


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
        for block in preview["blocks"] if block["kind"] in ("figure", "equation")
    }
    blocks = render_blocks(preview["blocks"], image_sources={block: path for block, (path, _) in images.items()})
    content = xhtml_document(chapter_title, language, f"<main>\n{blocks}\n</main>")
    toc = render_toc(preview["blocks"], chapter, chapter_title)
    navigation = xhtml_document(
        "Contents", language, f'<nav epub:type="toc" id="toc"><h1>Contents</h1>{toc}</nav>'
    )

    start, end = preview["page_range"]
    identifier = epub_identifier(preview["source"]["sha256"], f"{start}:{end}")
    mathml = {chapter} if any("mathml" in block.get("asset", {}) for block in preview["blocks"]) else set()
    package = render_package(
        title, language, identifier, metadata, [chapter], [path for path, _ in images.values()], mathml=mathml,
    )
    resources = {"nav.xhtml": navigation, chapter: content}
    resources.update(path_and_data for path_and_data in images.values())
    write_archive(destination, package, resources)


def epub_identifier(fingerprint, edition):
    return f"urn:uuid:{uuid5(NAMESPACE_URL, f'urn:hermes:{fingerprint}:{edition}')}"


def write_archive(destination, package, resources):
    if destination.suffix.lower() != ".epub":
        raise ValueError("The output filename must end in .epub.")
    ET.fromstring(package)
    for path, content in resources.items():
        if path.endswith(".xhtml"):
            ET.fromstring(content)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination.parent, suffix=".tmp", delete=False) as temporary:
        draft = Path(temporary.name)
    try:
        with ZipFile(draft, "w", compression=ZIP_DEFLATED) as archive:
            archive.writestr("mimetype", b"application/epub+zip", compress_type=ZIP_STORED)
            archive.writestr("META-INF/container.xml", CONTAINER)
            archive.writestr("EPUB/package.opf", package)
            archive.writestr("EPUB/book.css", STYLES)
            for path, content in resources.items():
                archive.writestr(f"EPUB/{path}", content)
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
    items = [
        (block["level"], "".join(run.text for run in block["runs"]), f'{chapter}#{block["id"]}')
        for block in blocks if block["kind"] == "heading"
    ]
    return ordered_list(nested_entries(items) or [(fallback_title, chapter, [])])


def nested_entries(items):
    entries = []
    stack = []
    for level, label, target in items:
        while stack and stack[-1][0] >= level:
            stack.pop()
        children = []
        entry = (label, target, children)
        siblings = stack[-1][1] if stack else entries
        siblings.append(entry)
        stack.append((level, children))
    return entries


def ordered_list(items):
    links = []
    for label, target, descendants in items:
        children = ordered_list(descendants) if descendants else ""
        links.append(f'<li><a href="{escape(target, quote=True)}">{escape(label)}</a>{children}</li>')
    return "<ol>" + "".join(links) + "</ol>"


def render_package(title, language, identifier, metadata, chapters, image_paths, *, cover=None, supplements=(), mathml=()):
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
    ET.SubElement(manifest, "item", {"id": "styles", "href": "book.css", "media-type": "text/css"})
    for number, path in enumerate(image_paths, 1):
        item = {"id": f"figure-{number}", "href": path, "media-type": "image/png"}
        if path == cover:
            item["properties"] = "cover-image"
        ET.SubElement(manifest, "item", item)
    spine = ET.SubElement(package, "spine")
    for path in [*chapters, *supplements]:
        item_id = Path(path).stem
        item = {"id": item_id, "href": path, "media-type": "application/xhtml+xml"}
        if path in mathml:
            item["properties"] = "mathml"
        ET.SubElement(manifest, "item", item)
        itemref = {"idref": item_id}
        if path in supplements:
            itemref["linear"] = "no"
        ET.SubElement(spine, "itemref", itemref)
    return ET.tostring(package, encoding="utf-8", xml_declaration=True)


def section_paths(sections):
    return [(f"section-{index:03}.xhtml", section) for index, section in enumerate(sections, 1)]


def anchor_paths(sections):
    anchors = {"pdf-page-1": "cover.xhtml"}
    for path, section in sections:
        for item in section["blocks"]:
            blocks = [item, item["caption"]] if "caption" in item else [item]
            for block in blocks:
                anchors[block["id"]] = path
                for run in block.get("runs", ()):
                    if run.anchor:
                        anchors[run.anchor] = path
    return anchors


def book_link(value, current, anchors):
    if not value.startswith("#"):
        return value
    path = anchors.get(value[1:])
    if path is None:
        raise ValueError(f"The book contains an unresolved EPUB anchor {value}.")
    return value if path == current else f"{path}{value}"


def write_book_epub(book, destination):
    if destination.suffix.lower() != ".epub":
        raise ValueError("The output filename must end in .epub.")
    language = book["metadata"].get("language", "en")
    title = book["title"]
    cover = "images/source-0001.png"
    sections = section_paths(book["sections"])
    anchors = anchor_paths(sections)
    resources = {
        "cover.xhtml": xhtml_document(
            "Cover", language,
            '<section epub:type="cover"><span id="pdf-page-1" epub:type="pagebreak"'
            ' role="doc-pagebreak" aria-label="1"></span>'
            f'<figure><img src="{cover}" alt="{escape(f"Cover of {title}", quote=True)}" /></figure></section>',
        ),
    }
    images = {f"images/source-{page:04}.png": contents for page, contents in book["snapshots"].items()}
    toc = [(0, "Cover", "cover.xhtml")]
    chapter_entries = [
        (section["depth"], section["title"], f'{path}#pdf-page-{section["pages"][0]}')
        for path, section in sections if not contents_title(section["title"])
        and section["title"].casefold() not in ("front matter", "copyright", "title page")
    ]
    printed_pages = [number for number, entry in book["inventory"].items()
                     if entry.get("fallback_reason") == "printed_contents"]
    original = (f'<p class="source-page"><a href="source-{printed_pages[0]:04}.xhtml">Original PDF contents</a></p>'
                if printed_pages else "")
    in_book_contents = (
        '<nav class="book-contents" id="book-contents" epub:type="toc"><h1>Contents</h1>'
        + ordered_list(nested_entries(chapter_entries)) + original + "</nav>"
    )
    mathml = set()
    for path, section in sections:
        figures = {}
        depth = section["depth"]
        page = section["pages"][0]
        toc.append((depth, section["title"], f"{path}#pdf-page-{page}"))
        for block in section["blocks"]:
            if block["kind"] in ("figure", "equation"):
                filename = f'images/{block["id"]}.png'
                figures[block["id"]] = filename
                images[filename] = base64.b64decode(block["asset"]["image_base64"], validate=True)
                if "mathml" in block["asset"]:
                    mathml.add(path)
            if block["kind"] == "heading" and block["level"] > 1:
                text = "".join(run.text for run in block["runs"])
                toc.append((depth + block["level"] - 1, text, f'{path}#{block["id"]}'))
        body = render_blocks(
            section["blocks"], image_sources=figures, link_target=lambda value: book_link(value, path, anchors),
            contents=in_book_contents,
        )
        resources[path] = xhtml_document(section["title"], language, f"<main>\n{body}\n</main>")

    supplements = []
    page_list = []
    for number, page in book["inventory"].items():
        anchor = f"pdf-page-{number}"
        location = f"{anchors[anchor]}#{anchor}"
        page_list.append((str(number), location, []))
        if page["status"] == "reflowed_with_source_image":
            path = f"source-{number:04}.xhtml"
            label = f"Original PDF page {number}"
            supplements.append(path)
            next_contents = ""
            if number in printed_pages and number + 1 in printed_pages:
                next_contents = f'<p><a href="source-{number + 1:04}.xhtml">Next original contents page</a></p>'
            resources[path] = xhtml_document(
                label, language, f'<main><h1>{label}</h1><figure><img src="images/source-{number:04}.png"'
                f' alt="{label}" /></figure>{next_contents}<p><a href="{location}">Return to the book</a></p></main>',
            )

    contents = f'<nav epub:type="toc" id="toc"><h1>Contents</h1>{ordered_list(nested_entries(toc))}</nav>'
    source_pages = f'<nav epub:type="page-list" hidden="hidden"><h2>Source PDF pages</h2>{ordered_list(page_list)}</nav>'
    resources["nav.xhtml"] = xhtml_document("Contents", language, contents + source_pages)
    resources.update(images)
    identifier = epub_identifier(book["source"]["sha256"], "complete")
    chapter_paths = ["cover.xhtml", *(path for path, _ in sections)]
    package = render_package(
        title, language, identifier, book["metadata"], chapter_paths, list(images),
        cover=cover, supplements=supplements, mathml=mathml,
    )
    write_archive(destination, package, resources)
