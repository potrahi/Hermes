# Hermes

Hermes is a planned local application for converting technical PDFs into reflowable EPUB 3.3 for Apple Books on iPhone. The EPUB should retain the original reading order, chapter navigation, copyable code, usable tables, and legible diagrams as readers change the text size. The application, documentation, and code will use English. [Apple Books format support](https://help.apple.com/itc/booksassetguide/en.lproj/itcff6dc14a2.html) · [EPUB 3.3 specification](https://www.w3.org/TR/epub-33/)

## Findings from the two source books

Page numbers below are 1-based PDF file positions. Printed page numbers sometimes differ. The text counts measure pages on which Poppler extracted any text. The outline counts include nested bookmarks. Five source pages were rendered and inspected to check how their technical content is laid out.

| Source PDF | Text and navigation | Representative test material |
| --- | --- | --- |
| Designing Data-Intensive Applications | 613 pages, extractable text on 591, 210 outline entries, untagged | Chapter 4 starts at PDF page 133. Page 138 has an indented JSON example, and page 139 has a MessagePack diagram with labels and a Thrift snippet. Chapter 3, page 113 (printed 91), has a three-column comparison table and a footnote. |
| The Data Warehouse Toolkit, 3rd Edition | 601 pages, extractable text on 587, 548 outline entries, untagged | Chapter 3 starts at PDF page 105. Page 117 (printed 81) has a ten-column date table and a note. Page 131 (printed 95) has a schema diagram and two tabular results. These pages have running heads and visible print marks. Extracted prose in this chapter contains ligatures such as `ﬁ` and `ﬂ`. |

Both PDFs are good inputs for a native-text prototype. Pages without extracted text still need classification as blank, artwork, or needing OCR. The useful bookmarks make chapter boundaries available, but their hierarchy and link destinations need checking against headings. PDF metadata can also require correction. The Toolkit PDF, for example, lists a website in its Author field.

### Calibre baseline

Default `ebook-convert` in Calibre 9.9.0 produced EPUB 2 files with 210 and 548 navigation entries, respectively. Neither file contained semantic code blocks or tables. In Designing Data-Intensive Applications, the JSON example and the comparison table became ordinary paragraphs. In the Toolkit, the retail schema labels survived as text, while their visual relationships were lost. Calibre also attempted to split at body text that looked like a chapter heading. Compare Hermes against this baseline for structure and fidelity. The baseline was inspected in the EPUB markup. Device rendering remains a separate check. [Calibre PDF conversion documentation](https://manual.calibre-ebook.com/conversion.html#convert-pdf-documents)

## Run the PDF inspector

Hermes needs Python 3.11 or later and three Poppler utilities. `pdfinfo` reads metadata, `pdftohtml` extracts text and layout, and `pdftoppm` renders pages and crops. The Calibre application is optional.

On Windows, unpack the [portable Poppler distribution](https://github.com/oschwartz10612/poppler-windows/releases) so the executables are under `tools/poppler/Library/bin` and its `share` directory also sits under `tools/poppler`. Hermes detects this setup automatically. You can also put Poppler on PATH or override the location with `--poppler-bin`.

```powershell
New-Item -ItemType Directory -Force output | Out-Null
python -m hermes inspect "books/Designing Data Intensive Applications.pdf" > output/ddia-inspection.json
```

The JSON report includes the source fingerprint, PDF metadata, page sizes, text coverage, text spans containing links, fonts, and bookmarks with their nesting depth. Page numbers are 1-based PDF file positions. A page without extracted text is a candidate for visual review. Page geometry and font sizes reflect the values reported by Poppler. Store local reports under `output/`.

Add `--layout` to include a page layout profile. It lists font usage by page, repeating headers and footers, headings matched to bookmarks, and possible captions. Coordinates use PDF points in Poppler's page coordinate space, with the origin at the top left. A text box is given as `[left, top, right, bottom]`.

The layout profile compares margin text and page-number sequences across multiple pages. It measures body-text shifts against pages of the same size and parity to account for alternating margins. Treat each result as evidence for review. Headings that do not match a single extracted span can require manual review, caption labels can also occur in prose, and graphical crop marks do not appear in this text-based profile.

## Preview a chapter

```powershell
python -m hermes preview "books/Designing Data Intensive Applications.pdf" --pages 133 166 > output/ddia-chapter-4.html
python -m hermes preview "books/The Data Warehouse Toolkit, 3rd Edition.pdf" --pages 105 146 > output/toolkit-chapter-3.html
```

Both ends of the page range are inclusive. Open the HTML in a browser. Use `--format json` to get the same blocks and their PDF coordinates, including both source regions when a paragraph crosses a page break. The preview retains headings, lists, emphasis, inline superscripts, and recognized monospace code. It collapses unresolved diagrams, tables, and other technical material in the HTML and flags uncertain line-end hyphens in the JSON.

Links to sections and captions require a matching PDF destination and a recoverable target within the preview range. Footnotes are identified from small type near the bottom of the page, supported by matching superscript markers or PDF separator rules when PDFium is installed. Wrapped lines stay with their note, and matched markers and notes link to each other. Running page labels, including Roman numerals beside a section title, are removed from the reflowed text. The JSON keeps the source target and reports unresolved linked text fragments, including destinations outside the range. Code indentation is recovered from glyph spacing and can vary with the PDF's font and encoding.

### Preview tables and figures

Pass `--regions` to reconstruct tables and render figures from reviewed PDF coordinates. The [benchmark region files](benchmarks/regions/) identify regions by PDF fingerprint and 1-based page number. A table specifies increasing row and column boundaries in PDF points. A figure specifies `bbox_pt` as `[left, top, right, bottom]`. Each entry supplies the source caption label and a short description used for image alternative text. Figures require `pdftoppm` alongside the other Poppler tools.

```powershell
python -m hermes preview "books/The Data Warehouse Toolkit, 3rd Edition.pdf" --pages 105 146 --regions benchmarks/regions/toolkit.json > output/toolkit-chapter-3.html
```

Hermes preserves the source caption and its link target. A table with unreadable cells or text that crosses a grid boundary is preserved as a PNG crop and flagged in the JSON report. The HTML embeds crops so the preview can be opened as a single file. Regions for a new PDF edition must be checked against that edition's fingerprint and coordinates.

### Reuse book corrections

Pass `--profile` to apply a version 1 JSON book profile for a specific PDF fingerprint. The [Toolkit profile](benchmarks/profiles/toolkit.json) shows all four parts. `metadata` overrides book fields. `headings` targets a block ID from the JSON preview and can change the heading text, level, or both. Add `expected_text` to catch a heading that has changed since review. Define crop bounds inline in `regions` or reference a standalone `regions_file` relative to the profile. `reviews` records a decision for a particular block ID and review flag.

```powershell
python -m hermes preview "books/The Data Warehouse Toolkit, 3rd Edition.pdf" --pages 105 146 --profile benchmarks/profiles/toolkit.json --format review > output/toolkit-review.json
```

A review decision uses `accept` to record a verified result or `defer` to keep an issue open with a reason. The compact review output includes source page numbers and bounding boxes, accepted decisions, unresolved links, and corrections that could not be applied. Corrections for pages outside the selected range are skipped. The heading's original label remains available for resolving links after a rename.

### Export a sample EPUB

`export` uses the same PDF range and corrections as the preview. Each sample contains one chapter with a nested table of contents, responsive styles, copyable code, links, notes, tables, and any reviewed figures from that chapter. Figure PNGs are packaged as separate EPUB resources. Unresolved technical text remains visible in the chapter, and the review report is available separately through `preview --format review`.

```powershell
python -m hermes export "books/Designing Data Intensive Applications.pdf" --pages 133 166 --profile benchmarks/profiles/ddia.json --output output/ddia-chapter-4.epub
python -m hermes export "books/The Data Warehouse Toolkit, 3rd Edition.pdf" --pages 105 146 --profile benchmarks/profiles/toolkit.json --output output/toolkit-chapter-3.epub
java -jar "tmp/epubcheck/epubcheck-5.3.0/epubcheck.jar" "output/ddia-chapter-4.epub" --failonwarnings
java -jar "tmp/epubcheck/epubcheck-5.3.0/epubcheck.jar" "output/toolkit-chapter-3.epub" --failonwarnings
```

The validation commands assume an extracted EPUBCheck 5.3.0 release under `tmp/epubcheck/` and a working Java executable. EPUBCheck verifies the publication format. Device rendering and source fidelity are checked separately. [EPUBCheck releases](https://w3c.github.io/epubcheck/releases/)

### Export a complete EPUB

Use `--full` in place of `--pages` to build a complete book. Hermes uses PDF page 1 for the cover and uses outline entries to split major sections and chapters. It links headings and captions across sections and adds an EPUB page list keyed to 1-based PDF file positions. Pages with unresolved technical material can include a link to an embedded image of the original page. The image opens as supplemental content in readers that support non-linear EPUB sections. [Apple Books Asset Guide](https://help.apple.com/itc/booksassetguide/en.lproj/static.html)

```powershell
python -m hermes export "books/Designing Data Intensive Applications.pdf" --full --profile benchmarks/profiles/ddia.json --output output/ddia-full.epub --review-output output/ddia-full-review.json
python -m hermes export "books/The Data Warehouse Toolkit, 3rd Edition.pdf" --full --profile benchmarks/profiles/toolkit.json --output output/toolkit-full.epub --review-output output/toolkit-full-review.json
```

The full-book report inventories every PDF page and records blank pages, image-only pages, and pages with supplemental source images. It also records open block issues and unresolved PDF links. The two full editions are working conversions that still have unreviewed technical content. Use EPUBCheck on the `-full.epub` outputs as well as the samples.

### Run the local browser interface

```powershell
Set-Location 'E:\Projects\Hermes'  # Replace with your project directory if needed.
python --version
.venv/Scripts/python.exe -m hermes serve
```

Open `http://127.0.0.1:8765/` in a browser on the same computer. Choose or drop a PDF, then select **Convert to EPUB**. The app shows the progress of each job and provides the EPUB, PDF analysis, and review report when it completes. The browser uses plain HTML, CSS, and JavaScript. The server uses the Python standard library and the same Poppler tools as the CLI.

Keep PowerShell open while using Hermes. The server prints its address and log path when ready. Press Ctrl+C in that terminal to stop it.

| Symptom | What to check |
| --- | --- |
| `No module named hermes` | Run the command from the directory containing `README.md` and the `hermes` folder. |
| `python` is unavailable or an older version | Hermes needs Python 3.11 or later. On Windows, try `py -3 --version` and use `py -3 -m hermes serve` with the same arguments if that command selects a compatible version. |
| A Poppler executable is missing | Use the directory that contains `pdfinfo`, `pdftohtml`, and `pdftoppm` as `--poppler-bin`. Omit the flag if Poppler is under `tools/poppler/Library/bin` or on PATH. |
| The port is already in use | Open the reported port if Hermes is already running. If another application uses it, add `--port 8766`. For a second Hermes instance, also set a different `--jobs-dir`. |

Startup and server errors are recorded in `output/web-jobs/server.log` by default. The startup command also prints errors to PowerShell, including cases where the log directory cannot be written. Failed conversions show a short error and a **Download diagnostic log** link when the worker log is available. Each attempt retains its own `worker.log` under `output/web-jobs/<job-id>/attempt-<number>/`.

Hermes saves uploads and job history in `output/web-jobs/` by default. After a server restart, use **Retry conversion** to restart an interrupted job from its saved PDF. A PDF that matches a profile fingerprint uses that profile automatically. The server looks for profile JSON files in `benchmarks/profiles/` by default. Set `--jobs-dir`, `--profiles-dir`, or `--port` to use other local settings.

### Review crops in the browser

Open a completed conversion and select **Review crops**. The list contains figures with missing crops or unresolved crop checks. Draw a rectangle on the source page or enter its bounds in PDF points. Add or edit the description, then select the next figure. The browser keeps each valid draft for that conversion, including after a reload. Choose **Apply drafts and rebuild EPUB** to apply all saved drafts in one revision.

Select **Review layout** to compare flagged technical material, code, uncertain hyphens, and other flagged blocks with the source PDF. The original region is highlighted beside the corresponding EPUB excerpt. If the excerpt looks right, choose **Mark reviewed**. Hermes saves the decision in the book's local profile and moves on without rebuilding. Review reports downloaded from an earlier conversion reflect the decisions at the time of that conversion.

Hermes saves an editable, fingerprinted profile in `output/web-jobs/book-profiles/` and starts a revision from the original upload. The previous conversion remains in the history with its downloads. Matching uploads use the saved profile automatically. Use the profile JSON to edit structured table grids or equation regions.

### Preserve reading order on multicolumn pages

Hermes detects stable gutters on densely typeset pages and in indexes and glossaries. It completes each column before continuing to the next one and leaves full-width introductions outside the column group. Index rows retain their order and indentation. A book profile can override the detected order.

Add a `reading_order` list to a fingerprinted book profile. Each entry applies to a vertical band on one 1-based PDF page. The coordinates are PDF points from the top left. Leave full-width titles, tables, and notes outside the two-column bands.

```json
"reading_order": [
  {"page": 42, "band_pt": [92, 690], "gutter_pt": [288, 320]}
]
```

`band_pt` is `[top, bottom]` and `gutter_pt` is `[left, right]` across the space between columns. Hermes reads the left column before the right by default. Set `"direction": "rtl"` to read the right column first. Use separate, non-overlapping bands if full-width text separates two stretches of columns. On unlisted pages Hermes uses detected columns when their geometry is consistent.

Preview the page with `--profile` and `--format json` to check block order, or with `--format review` to check the reported result. Browser conversions use matching profiles from the profiles directories described above. If extracted text or a reviewed crop crosses a band edge or occupies the gutter, Hermes reports `needs_review` with the conflicting boxes, uses its default reading order for that page, and links to the original page in a full EPUB.

### Recover text from scanned pages

Install Tesseract 5 and the language data for the scan. Hermes looks for `tesseract` on PATH and also checks the standard `Tesseract-OCR` directory under Program Files on Windows. Run `tesseract --list-langs` (using the full executable path if needed) to check which language models are installed. [Tesseract installation guide](https://tesseract-ocr.github.io/tessdoc/Installation.html)

Add an `ocr` field to the book's fingerprinted profile. Use 1-based PDF page numbers from `pages_without_text` in the inspection report. The language defaults to `eng`. Use `eng+deu` for a page that mixes English and German when both models are installed.

```json
{
  "schema_version": 1,
  "sha256": "replace-with-the-value-of-source.sha256-from-the-inspection-report",
  "ocr": {
    "pages": [8, 9, 37],
    "language": "eng"
  }
}
```

Use the profile with `--profile` for CLI preview or export. For browser conversions, put the profile in the server's `--profiles-dir` before uploading, or edit the saved fingerprinted profile for that PDF in `output/web-jobs/book-profiles/` if one already exists. Start a new conversion to apply the change.

Hermes reads the selected pages locally and skips pages with native text or reviewed crops. Recovered paragraphs are searchable and reflow with the book. They are flagged for review and linked to the original page in a full EPUB. When OCR yields no usable text, the engine is missing, or a language model fails to load, Hermes retains the page image. The review JSON reports a result per selected page, source bounds for recovered paragraphs, and OCR confidence where available. Confidence measures the recognizer's estimate. Verify technical notation and formatting against the original.

### Preserve displayed equations

Add a region with `"kind": "equation"` to the book's fingerprinted profile. Use the source's 1-based PDF page number and a rectangle in PDF points from the top left. Use a short, unique caption on that page and describe the expression, including its grouping and indices. The caption appears below the equation. Leave any duplicate printed label outside the crop when possible.

```json
{
  "kind": "equation",
  "page": 42,
  "bbox_pt": [110, 240, 320, 294],
  "caption": "Equation 3.1",
  "description": "x sub i squared divided by two",
  "mathml": "<math><mfrac><msubsup><mi>x</mi><mi>i</mi><mn>2</mn></msubsup><mn>2</mn></mfrac></math>"
}
```

Omit `mathml` to preserve the equation as a PNG with the description as alternate text. Include it only after checking the symbols and their order against the PDF. Hermes supports a subset of Presentation MathML that covers ordinary tokens, grouped expressions, fractions, indices, roots, under and over scripts, and matrices. It embeds the crop and description as MathML fallbacks and marks the corresponding chapter in the EPUB manifest. [EPUB 3.3](https://www.w3.org/TR/epub-33/#sec-xhtml-mathml) · [Apple Books accessibility guidance](https://help.apple.com/itc/booksassetguide/en.lproj/itcc20886c20.html)

Use this method for equations on their own line. Select the entire expression. A crop that cuts through an extracted text span produces an error so you can adjust it before export. Formula recognition and conversion of inline expressions are outside this workflow. The review report lists the source boxes, descriptions, and export format. Edit the rectangle, description, or MathML in the book profile.

### Suggest and apply figure crops locally

On Windows, run `./scripts/install-crop-model.ps1` once from PowerShell in the project directory. The setup installs the CPU runtime into `.venv` and downloads the pinned PP-DocLayout-S model into `models/PP-DocLayout-S/`. Browser conversions and full CLI exports use this local model automatically after setup. Use `--crop-model` to select a different local model directory. [PP-DocLayout-S model card](https://huggingface.co/PaddlePaddle/PP-DocLayout-S)

```powershell
.venv/Scripts/python.exe -m hermes serve
```

Upload a PDF as usual. Hermes inspects PDF image objects and groups nearby drawing paths, then runs PP-DocLayout-S on pages with likely artwork, a figure caption, or scan content. It combines near-duplicate candidates and filters outer-margin decorations. The **Review report** records these candidates under `automatic_crops.discovery`, with source coordinates and the evidence that produced each one. The source PDF and the page images stay on the computer.

Hermes applies a crop when it can safely match a detected caption to a nearby illustration. It uses supporting image and drawing bounds to recover details omitted by the detector, while checking against captions and extracted text. On scan pages it also looks for continuous artwork boundaries in a higher-resolution render. Reviewed profile regions take priority. Original-page links accompany unresolved figures, unmatched illustrations with credible image evidence, and other content that needs review. Full scan pages without reflowed text retain their page image. The engine can finish conversion with source-page fallback if the detector fails.

Hermes assigns images to captions one-to-one on each page, using distance, horizontal alignment, and any configured column bands. It keeps the printed caption as text, including wrapped lines, and preserves whether it appeared above or below the illustration. Hermes can also insert an uncaptioned native image at its source position when image or drawing evidence supports it and the rectangle is clear of nearby prose. Uncaptioned images receive alternate text referencing the source page.

Before inserting a captioned figure, Hermes checks for clipping against embedded image bounds, overlapping prose, and duplicate crops. If the first match cannot be confirmed, Hermes reruns the detector once on a higher-resolution window around the figure or caption. It adds the crop only if the new match passes the same checks. For unresolved captions, the EPUB links to the original PDF page and the review report records both attempts under `automatic_crops.items`.

A full-page detection classified as a table can support a figure crop when the focused pass detects an image at the same bounds and a nearby printed figure caption matches. Hermes checks for a closer table caption, competing figure matches, and intervening body prose before applying this fallback.

For a weak or partially clipped figure detection, Hermes can use a closely matching group of vector graphics from the PDF. A nearby unambiguous caption and agreement between the visual and vector bounds are required. Hermes checks the result for prose, neighboring captions, and other crops before inserting it.

When separate detections represent panels of one figure, Hermes can combine them under the printed caption. The combined region needs supporting PDF geometry or refined raster edges. Nearby captions, column boundaries, and body prose can prevent the merge.

Wrapped captions keep their continuation lines when the font, indentation, and spacing match the printed caption. The continuation retains inline formatting and links, whether the caption accompanies a crop or remains in the reflowed text.

Hermes can extend a crop slightly to include a cut internal label or vector frame when nearby PDF drawing paths support the extension. After restoring a label, Hermes can also use a matching drawing group to include a clipped header or frame. Expansions that reach neighboring prose, captions, or another crop are rejected. The review report records the edge evidence used.

When the configured model cannot load or process a page, Hermes finishes preparing the EPUB with saved corrections and source-page links for illustrations it cannot crop safely. The browser keeps the download available and shows the model warning and diagnostic log. Full CLI exports print the warning to standard error. Use `--review-output` to save the figure decisions and the model error with a CLI export.

Open a conversion and select **Review crops → Suggest crop** to preview a proposed rectangle for a figure with a detected caption. Adjust the suggested draft and continue to any other figure that needs attention. Apply the drafts together when ready.

## Conversion workflow

1. **Analyze the PDF.** Inventory page geometry, text coverage, font families and sizes, bookmarks, links, recurring header and footer positions, and candidate layout changes. Flag pages that need review and show the underlying evidence. Detect chapter boundaries from bookmarks and visible headings, then confirm where front matter, body, and back matter begin.
2. **Reconstruct the book.** Store a typed representation of chapters, paragraphs, headings, lists, code, figures, tables, notes, and links. Give each block a stable ID and retain source page and bounding box references. Join split paragraphs and remove line-end hyphenation only when justified by the source. Apply verified prose ligature normalization to text blocks and preserve code whitespace and characters.
3. **Review uncertain content.** Compare the source PDF with reconstructed content. Save book-specific overrides for metadata, reading order, page ornaments, table boundaries, or figure crops in a separate project file tied to the PDF fingerprint. Reuse common rules between titles. Keep unresolved blocks visible in the report with their source locations.
4. **Export and validate.** Write a reflowable EPUB with a navigable table of contents, ordered chapters, relative typography, internal links, and responsive figures. Add meaningful alternative text and keep captions connected to their figures. Preserve printed-page anchors where the mapping is reliable. Run EPUBCheck and report any issues with the exported file. [Apple Books Asset Guide](https://help.apple.com/itc/booksassetguide/en.lproj/static.html) · [EPUB Accessibility 1.1](https://www.w3.org/TR/epub-a11y/) · [EPUBCheck](https://w3c.github.io/epubcheck/releases/)

### Handling technical content

| Content | Export approach | Fidelity check |
| --- | --- | --- |
| Code and command lines | Use native `<pre><code>`, preserve syntax and indentation, and test the presentation of long lines in Apple Books. | Copy examples back out and compare characters and leading spaces with the source. |
| Tables | Rebuild verified cells as HTML tables with headers. For unresolved layouts, retain a legible crop and flag it for review. | Check the caption, row and column relationships, values, and usability on a narrow screen. |
| Figures and diagrams | Use a good-quality original image where available, or render a region of the PDF with the labels and lines intact. | Compare labels, arrows, and captions to the original, including when enlarged. |
| Equations | Use MathML for verified expressions and a crop with a reviewed description where reconstruction is uncertain. | Check symbols, grouping, indices, and reading order. |
| Headings and notes | Map PDF destinations to chapter and section anchors. Keep footnote links and return links where the source relationship is clear. | Follow the table of contents and a sample of links in Apple Books. |

## Implementation plan

The [project roadmap](PLAN.md) breaks these milestones into deliverables with acceptance criteria and tracks their status.

1. **Build the inspector and one-chapter exports.** Prototype the pipeline as a Python command-line tool so the same inputs and settings can be rerun. The current inspector uses Poppler for text geometry. Evaluate `pdfplumber` for table candidates and `pypdfium2` for page and region rendering. Produce an analysis report and an EPUB for Chapter 4 of Designing Data-Intensive Applications (PDF pages 133–166) and Chapter 3 of The Data Warehouse Toolkit (PDF pages 105–146). Add page 113 of the first book as a standalone table and footnote test. [pdfplumber](https://github.com/jsvine/pdfplumber) · [pypdfium2](https://pypdfium2.readthedocs.io/en/stable/readme.html)
2. **Convert both complete books.** Verify chapter and front/back matter boundaries, cover, complete navigation, recurring page ornaments, and each flagged region. Save reusable book profiles and compare the full conversions against the reviewed chapter samples. Measure whether every source page is accounted for and inspect the EPUB on an iPhone.
3. **Build the local browser interface.** Use the same Python engine behind a local FastAPI service. The interface should open a PDF, show analysis and progress, let the reader compare flagged PDF regions with the reconstructed chapter, accept corrections and reruns, and export the EPUB with its validation report. Keep long-running conversions in a separate local process and persist their status for recovery. [FastAPI background task guidance](https://fastapi.tiangolo.com/tutorial/background-tasks/#caveat)
4. **Extend coverage after the two-book benchmark.** Add page-selective OCR for missing or unusable text layers, then test multi-column layouts, more complex tables, and equations against additional books.

## Acceptance for the first prototype

- Both sample EPUBs pass EPUBCheck for EPUB 3.3. Review and record any warnings.
- Each sample chapter has the expected section order, working navigation, and selectable prose. All reviewed code, table cells, and figure labels agree with the source. The report identifies unresolved blocks by PDF page and region.
- On a physical iPhone, Apple Books opens the sample EPUBs. Check navigation, search, large text, light and dark themes, code copy and paste, wide tables, and figure zoom. Record the iOS version and any rendering differences so they can be reproduced.
