# Additional PDF benchmarks

## OCR, book layout, and queue coverage

Generate the fixtures with `python -m benchmarks.book_fixtures tmp/pdfs/hermes-book-fixtures`. The generator requires ReportLab, Pillow, and Poppler. With Hermes running and English and German OCR data installed, use `python -m benchmarks.book_quality tmp/pdfs/hermes-book-fixtures --url http://127.0.0.1:8765` to upload the files and verify the resulting books.

The corpus checks native prose with chapters, dialogue, and italics, an English scan, mixed content with a blank page, a full-page illustration, a sideways scan, and a scan whose only native text is a folio, a German scan, and a wide introduction followed by two columns. The English scan's first page had a 1.02% character error rate in the AMD64 container. The five packages passed EPUBCheck 5.3.0. The technical regression suite still passed all 24 reference figures, both with and without book profiles. These small fixtures cover specific layouts. No physical Apple Books checks have been recorded for them.

One Windows queue run used a three-page text PDF, a two-page scan with Tesseract, and a 12-page Fundamentals of Data Engineering extract with PP-DocLayout-S. Memory is the sampled peak of summed process-tree RSS, which can count shared pages more than once. CPU time is sampled across the process tree and can undercount short-lived processes.

| Workers | Batch time | Text PDF | Scan | Technical extract | Peak RSS | Sampled CPU time |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 12.39 s | 0.55 s | 5.89 s | 5.81 s | 442 MiB | 12.19 s |
| 2 | 6.58 s | 0.50 s | 5.90 s | 5.94 s | 785 MiB | 12.47 s |

Two workers shortened this batch and used more memory. It remains optional, with one worker as the default. The concurrent queue test also exercises a failed conversion alongside two successful jobs and verifies that the third job waits for a slot.

On Docker AMD64, all five jobs remained downloadable after container recreation and after restoring a backup to a separate volume. The host published the loopback port and rejected unexpected Host and Origin values. The ARM64 image started under emulation and converted the mixed PDF through the same HTTP API. The expected pages were recovered, and the blank and illustration pages kept their expected roles. Compare conversion times, peak memory, and disk usage on a physical Pi before sizing a deployment.

## Historical technical-book baselines

These baselines were generated with Hermes at commit `33ba643`, before adding code and link reconstruction. The PDFs and generated reports are local files. Page numbers are 1-based PDF positions.

| Book | Pages | Pages with extractable text | Outline entries | Sample |
| --- | ---: | ---: | ---: | --- |
| Fundamentals of Data Engineering | 445 | 436 | 373 | Chapter 2, pages 58–95 |
| Building the Data Warehouse | 435 | 424 | 0 | Chapter 1, pages 24–53 |

Both PDFs are untagged. Pages without extracted text need visual classification before making an OCR decision.

## Fundamentals of Data Engineering

The PDF uses Antenna House and Minion Pro, similar to DDIA. The baseline recognized the chapter opener on page 58, section headings, and captions on page 60. Its prose and heading rules carried over from the original two benchmarks. The bullet list on page 58 exposes a gap: some bullet glyphs are emitted on either side of the list text in the reconstructed preview. Diagrams on page 60 remain candidates for figure extraction.

Generated files live under `output/fundamentals-baseline-*`. Use page 58 for the five-item list, page 60 for a prose reference to a caption below it, and the image and caption on pages 59–60 for the figure milestone.

## Building the Data Warehouse

The PDF has a usable native text layer and a printed contents section. It has zero PDF outline entries, and Poppler reports bad annotation destinations when extracting its text. The baseline recovers ordinary prose and visual section headings such as the one on page 32. On page 24 it emits two separate heading blocks for the chapter title and places the drop cap inside the first sentence. The caption convention `Figure 1.1` on page 25 is also a useful benchmark for captions and cross-references.

Generated files live under `output/inmon-baseline-*`. Use this sample to track bookmark-independent navigation, multi-line headings, accurate drop caps, and support for a second caption convention.

## Follow-up after code and link reconstruction

- Fundamentals page 58 now reconstructs a five-item list with one marker per item. The preview resolves the annotated section link on page 68 to its heading on page 64.
- Inmon page 24 now has a single chapter heading and its drop cap is joined to the opening paragraph. The sample still has no PDF link targets that Hermes can resolve. Its printed contents and dot-numbered captions remain inputs for broader navigation and figure recovery.
- Courier text inside Inmon diagrams exposed a code false positive. Monospace rows require code-like syntax before the preview promotes them to copyable code. Other monospace content stays available for review.

## PP-DocLayout-S figure crop pilot

The Windows CPU pilot used 16 captioned figures. Compare 1-based PDF pages 139, 140, 141, and 145 in DDIA, pages 121, 131 (two figures), and 152 in Toolkit, pages 59, 60 (two figures), and 61 in Fundamentals, and pages 26, 30, 39, and 47 in Inmon.

The detector proposed 13 rectangles. Five met the initial automatic confidence and geometry checks when assessed without profile overrides. The other eight proposals and three captions without a unique match require inspection. These counts describe the pilot sample, which also informed the initial confidence cutoff of 0.75.

The two proposed crops with reviewed reference rectangles had intersection-over-union scores of 0.931 for DDIA Figure 4-1 and 0.961 for Toolkit Figure 3-12. The detector did not match Toolkit Figure 3-13, a pair of tabular reports. A DDIA proposal omitted a title above a diagram, and an Inmon proposal crossed adjacent text despite a high model score. Hermes keeps the original page accessible and respects existing reviewed regions.

A full export of the 445-page Fundamentals PDF applied 32 crops and reported 78 captions for review. The complete file and the four-page browser sample both passed EPUBCheck 5.3.0 without errors or warnings.

## Automatic crop reference set

The [reference annotations](benchmarks/figures/reference.json) cover 33 pages and 24 expected illustrations. Twelve pages have no expected crop, including the decorative chapter photograph on Inmon page 24. Fundamentals page 312 tests a visible caption that native extraction missed. The original synthetic captionless control contains a raster illustration between two paragraphs. PDF source fingerprints pin the four book editions. Page numbers are 1-based. Rectangles use PDF points from the top left. Where a nearby text anchor is listed, it gives the required reading order relative to the illustration. Multiple figures appear in their expected order within the page.

Use the 17 development pages with 13 expected illustrations for tuning. Keep the 16 holdout pages with 11 expected illustrations for validation. The holdout groups are distinct from the pages used to tune the pilot.

```powershell
.venv/Scripts/python.exe -m benchmarks.figure_crops --split development --crop-model models/PP-DocLayout-S --poppler-bin "C:\Program Files\Calibre2\app\bin"
```

The runner uses the production crop selection and page reconstruction on the selected pages. It scores both runs, with and without saved profiles. A crop passes if its intersection-over-union is at least 0.80, it covers at least 95% of the reference rectangle, and its caption and annotated reading position match. Missing crops and extra crops are counted separately. The geometry check measures reference coverage. Visual inspection is still needed to confirm fine details and final EPUB rendering.

| Pilot settings | Development passes | Holdout passes | Missing | Extra |
| --- | ---: | ---: | ---: | ---: |
| Without saved profiles | 3 / 13 | 2 / 11 | 19 | 0 |
| With saved profiles | 5 / 13 | 2 / 11 | 17 | 0 |

The initial unprofiled run missed 12 crops below the confidence threshold. Four had no unique match, one crossed extracted text, and the captionless control and Fundamentals page 312 never entered the caption-driven crop pass. The pilot only targeted pages with detected figure captions, which limited the opportunity for false positives.

### Candidate discovery after 15b

The discovery pass counts a candidate when its intersection-over-union with a reference is at least 0.40 and it covers at least 60% of that reference. Each candidate can match one illustration. This measures discovery before the stricter crop and reading-order checks.

| Split | Matched candidates | Missing | Extra | Inserted crops passing the strict check without profiles |
| --- | ---: | ---: | ---: | ---: |
| Development | 12 / 13 | 1 | 0 | 3 / 13 |
| Holdout | 11 / 11 | 0 | 0 | 2 / 11 |

The counts for discovery are the same with saved profiles. Hermes found the native raster without a caption and the artwork on Fundamentals page 312. The decorative chapter photograph on Inmon page 24 remained excluded. The paired reports under Toolkit Figure 3-13 remained unmatched. On a controlled full-page raster, the model found the center of the illustration but excluded its title and footer. The conversion kept the entire scanned page, and the web upload test preserved the original page for an unmatched native illustration. EPUBCheck passed both exports.

### Boundary refinement after 15c

| Settings | Development passes | Holdout passes | Missing | Inserted crops needing review | Extra |
| --- | ---: | ---: | ---: | ---: | ---: |
| Without saved profiles | 8 / 13 | 4 / 11 | 9 | 3 | 0 |
| With saved profiles | 9 / 13 | 4 / 11 | 8 | 3 | 0 |

On DDIA page 140, the native artwork bounds recovered the Thrift BinaryProtocol title and outer frame. On the full-page raster control, the candidate grew from the central flowchart to the full panel, including its title and lower text, while excluding adjacent prose. Low-confidence drawing groups without supporting image bounds retain the standard confidence gate. Three inserted crops still need review. Two lack a unique reading-order anchor and one falls below the reference coverage threshold.

### Caption assignment and placement after 15d

Corrected two reading anchors in Fundamentals on pages 60 and 120 against the original text. The reference rectangles and split assignments stayed the same. Both versions below were run against those corrected anchors.

| Version | Settings | Development passes | Holdout passes | Missing | Inserted crops needing review | Extra |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 15c | Without saved profiles | 9 / 13 | 4 / 11 | 9 | 2 | 0 |
| 15d | Without saved profiles | 11 / 13 | 4 / 11 | 7 | 2 | 0 |
| 15c | With saved profiles | 10 / 13 | 4 / 11 | 8 | 2 | 0 |
| 15d | With saved profiles | 12 / 13 | 4 / 11 | 6 | 2 | 0 |

The uncaptioned control now appears between the two source paragraphs. On Fundamentals page 312, Figure 8-11 now attaches to its two-line printed caption while the footnote that mentions the same number stays separate. The slice export preserved both illustrations on page 60 and their distinct captions in reading order. EPUBCheck passed both the captionless and Fundamentals slice exports. On the holdout, five figures remain missing and two inserted crops still fall short of the reference coverage threshold.

### Validation and focused retries after 15e

| Settings | Development passes | Holdout passes | Missing | Inserted crops needing review | Extra |
| --- | ---: | ---: | ---: | ---: | ---: |
| Without saved profiles | 11 / 13 | 6 / 11 | 7 | 0 | 0 |
| With saved profiles | 12 / 13 | 6 / 11 | 6 | 0 | 0 |

Keeping the safe margins on each edge independently brought both Fundamentals figures on pages 120 and 121 above the coverage threshold. The focused retry recovered a weak match in a controlled test. In the book sample, every retried reference figure remained unresolved because of low confidence, overlapping text, or no matching detection in the focused window. The Toolkit slice kept a source-page link for its unresolved Figure 3-13, and the review report recorded both attempts. EPUBCheck passed the Fundamentals and Toolkit slice exports with no errors or warnings.

### Upload and CLI integration after 15f

Converted a two-page Toolkit extract containing the retail sales schema and paired weekly sales reports. Used a fingerprinted profile containing only the previously reviewed Figure 3-13 crop. The browser upload API automatically loaded the profile, and the CLI used the same profile with `--profile`. Both paths picked up the installed model by default and applied Figure 3-12 automatically. The upload API exposed the EPUB and review report on its first attempt, with no crop edits or rebuilds.

Repeating both conversions with an explicit missing model directory preserved the Figure 3-13 correction and linked the original page for Figure 3-12. The review report recorded `model_unavailable`, and the finished browser job exposed the downloadable diagnostic log. All four EPUBs passed EPUBCheck 5.3.0 with no errors or warnings.

The browser follow-up repeated both uploads using **Choose a PDF**, **Convert to EPUB**, and **Download EPUB**. Both jobs reached **Ready to download** on the first attempt. The missing-model job displayed the warning and its diagnostic log downloaded successfully. Both browser downloads matched the corresponding worker files byte for byte, and both passed EPUBCheck 5.3.0 without errors or warnings.

### Complete-book figures after 15g

Exported all four books with PP-DocLayout-S and no saved profiles. The full EPUB audit verifies the figure PNG, the attached caption, and reading order in the chapter XHTML. It uses the review JSON for crop coordinates and checks that an unresolved figure's source page is reachable in the package. Crop geometry uses the same thresholds as the reference test. The synthetic captionless control is excluded from this four-book run.

| Book | PDF pages | Figure images in EPUB | Reference passes | Reference figures with source-page fallback | Extra crops on reference pages |
| --- | ---: | ---: | ---: | ---: | ---: |
| Designing Data-Intensive Applications | 613 | 104 | 6 / 6 | 0 | 0 |
| The Data Warehouse Toolkit | 601 | 56 | 1 / 4 | 3 | 0 |
| Fundamentals of Data Engineering | 445 | 120 | 7 / 7 | 0 | 0 |
| Building the Data Warehouse | 435 | 113 | 2 / 6 | 4 | 0 |
| **Total** | **2,094** | **393** | **16 / 23** | **7** | **0** |

Development passed 10 of 12 and holdout passed 6 of 11. Every crop marked applied had a corresponding EPUB figure. Extra crops and placement correctness were checked on the annotated pages. The full-book image counts give the number of exported assets across the four books.

The complete Toolkit upload used the same HTTP endpoints as the browser and returned the EPUB and report on its first attempt without a saved profile or crop edits. Crop decisions and page inventory matched the CLI run. The packaged files matched apart from the `dcterms:modified` timestamp. EPUBCheck 5.3.0 passed the four CLI exports and the Toolkit upload with zero errors and warnings. Visual spot checks of the DDIA Thrift diagram and the Toolkit retail schema confirmed that the exported crops included their frames and labels. Apple Books device checks are still pending.

Save the unprofiled CLI EPUBs and their `--review-output` files under the four book IDs defined in `benchmarks/figures/reference.json`, then audit the packaged EPUBs with the following command.

```powershell
.venv/Scripts/python.exe -m benchmarks.epub_figures output/step-15g
```

### Diagnosing unresolved crop boundaries

On Toolkit PDF page 131, PP-DocLayout-S detects the paired Figure 3-13 reports together as `table` with confidence 0.637, IoU 0.930, and reference coverage 94.8% on the production full-page render. Its focused-pass `image` prediction has confidence 0.549 and overlaps the full-page table candidate at IoU 0.930. In a diagnostic run, applying the standard two-point margins to the table rectangle raised reference coverage to 97.0% at IoU 0.939 and passed the geometry and text checks. The production confidence gate still rejects this rectangle. Start with caption-constrained `table` evidence and test the acceptance rule on additional pages before enabling it.

On Inmon page 93, the first proposed crop for Figure 2.27 selects only the lower panel and crosses its internal `company B` label. The proposed Figure 2.28 crop cuts the internal `transaction` label. The page 26 crop crosses a line of text inside the multi-stage diagram. On Toolkit page 241, the proposed crop cuts `Company Name` inside a schema box. These cases call for grouping panels that share a printed caption and using artwork geometry to distinguish internal labels from adjoining prose. The visible original pages were checked for all four cases before proposing these changes. The existing crop decisions are unchanged for this baseline.

The rejected Toolkit page 239 and Inmon page 92 proposals each had IoU above 0.95 and covered 98.7% and 96.0% of the respective references. Both were rejected for low model confidence. Compare the detector with independently derived vector bounds and use agreement as acceptance evidence. These inspected holdout pages should become diagnostic cases once tuning uses them. Reserve fresh pages for the next held-out evaluation.

### Recovery of table-shaped figures

The first recovery rule requires a nearby printed figure caption and agreement between a full-page `table` detection and a focused image detection. The rule rejects closer table captions, intervening body prose, and ambiguous figure matches. It keeps the usual crop validation checks and records both sources in the review report.

Without saved profiles, the reference results improved from 17 to 18 passes out of 24, with zero extra crops. The development split improved from 11 to 12 passes out of 13. The original holdout remained at 6 out of 11. With saved profiles, 18 of 24 passed as before. Toolkit Figure 3-13 met the crop check at 97.0% reference coverage and 0.939 IoU, with its caption attached in the expected reading position. The exported PNG includes both reports and their data. The two-page EPUB passed EPUBCheck 5.3.0.

Additional ordinary-table controls in Fundamentals used PDF pages 188, 194, 317, and 323, outside the original figure reference set. Pages 188 and 323 contain both a table and a figure. Their original figure crops kept the same bounds. Pages 194 and 317 produced no figure crops. The printed table captions and source contents were confirmed by rendering those pages.

The complete 601-page Toolkit export grew from 56 to 76 embedded figure crops. The 20 changed decisions went from unresolved to applied, and all correspond to printed figure captions. Source and crop comparisons showed the data and labels in the recovered crops. Some slanted header outlines or frame edges are clipped, including on pages 204, 208, and 334. The EPUB keeps the original pages for these crops. The full EPUB passed EPUBCheck. Its reference score grew from one to two passes out of four.

### Grouping panels under one caption

Inmon PDF page 93 has two distinct model detections for Figure 2.27 and PDF drawing bounds encompassing both. The accepted crop contains the company A and company B panels, covers 99.5% of the reference rectangle at 0.963 IoU, and keeps the shared caption. Figure 2.28 remains separate and accessible on the original page. The four-page Inmon extract contains the new crop and passed EPUBCheck without errors or warnings. The embedded crop was visually checked against the source panels.

The 24-figure reference regression run improved from 18 to 19 passes both with and without saved profiles, with zero extras. Inmon page 93 was examined while designing this change and its result is now diagnostic. Treat the original split as a regression comparison for this step. Additional separation controls outside that reference set include DDIA page 34, Fundamentals page 37, and Inmon page 118. Each still produced two distinct figures with the previous crop bounds and captions. Synthetic tests cover grouping with shared drawing evidence and preventing merges across prose, captions, and separate raster panels with their own captions. Scan grouping has controlled coverage. A real scanned book was not part of this run.

### Preserving internal labels and vector frames

The edge repair follows nearby PDF drawing paths for small extensions and requires corroborating drawing evidence before treating a cut text span as an internal label. It leaves longer prose, adjacent captions, separate text spans, and competing crops outside the extension. The repair recovered `transaction` in Inmon Figure 2.28 and `Company Name` in Toolkit Figure 7-2. Their reference coverage is 97.8% and 97.6%. The exported Toolkit crop keeps the caption and precedes the adjacent paragraph, which remains reflowable. The Toolkit page 241 reading anchor was corrected against the printed source. Its reference bounds and split are unchanged, and the prior export had no figure to score at that anchor.

On Toolkit pages 204, 208, and 334, the new crop includes the slanted frame visible on the source page. The exported PNGs were visually inspected. Three independent controls outside the reference set, DDIA page 57, Fundamentals page 48, and Inmon page 128, kept their prior crop decisions and bounds. Both extracts passed EPUBCheck without errors or warnings. This rule uses vector paths and applies to PDFs where that evidence is available.

The reference regression suite improved from 19 to 21 complete passes out of 24, both with and without saved profiles, with zero extras. The three remaining misses are Toolkit Figure 7-1 and Inmon Figures 1.1 and 2.26. Pages examined while designing the repairs remain diagnostic cases in this comparison.

### Complete-book recheck after crop recovery

Ran all four complete PDFs without saved profiles using the local PP-DocLayout-S model. `benchmarks.epub_figures` verified the packaged image, the attached caption label, the annotated reading order, and the original-page links. This comparison covers the same 23 real-book reference figures as the 15g baseline.

| Book | Reference passes, baseline → recheck | Figure images, baseline → recheck | Reference figures left on source pages |
| --- | ---: | ---: | ---: |
| Designing Data-Intensive Applications | 6 / 6 → 6 / 6 | 104 → 104 | 0 |
| The Data Warehouse Toolkit | 1 / 4 → 3 / 4 | 56 → 83 | 1 |
| Fundamentals of Data Engineering | 7 / 7 → 7 / 7 | 120 → 120 | 0 |
| Building the Data Warehouse | 2 / 6 → 4 / 6 | 113 → 128 | 2 |
| **Total** | **16 / 23 → 20 / 23** | **393 → 435** | **3** |

No extra crops appeared on the annotated pages, and none of the previously applied crops disappeared. All 42 additional crops had their printed figure label in the EPUB and a packaged image. Visual checks sampled newly recovered panels and labels. Toolkit Figures 4-11 and 15-8 still clipped slanted headers during the first full recheck. The audit repair uses a closely matching PDF drawing group to complete those outlines, and the final full Toolkit export includes both fixes. EPUBCheck 5.3.0 passed all four final EPUBs without errors or warnings.

The three unresolved figures are Toolkit Figure 7-1 and Inmon Figures 1.1 and 2.26. All three retain original-page access. The two low-confidence boxes already covered 98.7% and 96.0% of their references, so local drawing corroboration remains the next experiment before comparing a larger model. In the full Inmon EPUB, the last line of the Figure 2.28 caption is preserved in a separate technical block. Caption-label verification counts the placement as a pass. Merging wrapped captions into one readable caption remains a follow-up.

The same full Toolkit PDF took 220.33 seconds at baseline commit `4c262ff` and 222.62 seconds at `47d1c61`, measured sequentially with the same local model, Poppler binaries, and Python environment. Those single runs differ by about 1%. The final Toolkit re-export took 232.78 seconds while the Inmon export was also running. That measurement includes competing processing and provides no isolated estimate of the audit repair's cost. The observed full-export times for DDIA, Fundamentals, and Inmon were 137.86, 106.21, and 217.46 seconds. No comparable original CLI timing was recorded for those three.

To repeat the package audit, save each EPUB and its CLI `--review-output` JSON under the matching benchmark book ID and run `.venv/Scripts/python.exe -m benchmarks.epub_figures output/full-recheck`. Apple Books rendering at normal and enlarged text sizes remains pending on a physical device.

### Wrapped-caption recheck

Re-exported all four complete books without saved profiles. The package comparison found 116 captions whose continuation moved into the caption itself. Inmon accounted for 114, including Figure 2.28. Fundamentals and DDIA each accounted for one. Of these, 70 were attached to figure images and 46 were standalone. Every moved block's text was accounted for in its new caption, including words joined across line-end hyphens. The other prose blocks kept their text, and caption anchors kept their IDs. A three-line caption test also verifies that emphasis and an inline link survive, and a separate test covers nearby technical columns.

The four books retained all 435 previously embedded figure assets, with matching PNG contents and crop decisions. The EPUBs preserved all 951 chapter links to original pages. The full-book scores remained 20 of 23 with fallback access for the three missing figures and zero extras on the annotated pages. The separate 24-figure benchmark remained at 21 passes both with and without saved profiles. Two uploads through the browser API confirmed that the complete caption and original-page link survived with the model enabled and with missing model files. EPUBCheck passed all four full exports and both upload samples without warnings or errors. Apple Books device checks remain pending.

### Recovering weak detections with PDF drawing geometry

Poppler reports the Inmon PDF as untagged. The file still exposes individual vector paths and text positions. After the regular detection and focused retry, Hermes can accept a weak crop when it substantially agrees with a native drawing group and a single nearby printed caption. Caption, column, prose, and overlap checks apply to the recovered bounds. The review report records `caption_geometry` as additional evidence and retains the original retry outcome.

| Full book | Figure candidates | Applied before → after | Still unresolved |
| --- | ---: | ---: | ---: |
| Building the Data Warehouse | 230 | 128 → 159 | 71 |
| The Data Warehouse Toolkit | 203 | 83 → 152 | 51 |

The full EPUB comparison found no removed or resized previously applied crops. Each new crop had a matching printed figure label and an embedded PNG. Visual checks covered the three recovered reference figures and 12 further figures across the two books. Every unresolved caption kept a working link to an original page in the EPUB. The candidate totals reflect figures identified by Hermes and are not a manual inventory of the books.

The reference suite grew from 21 to 24 of 24 passes with and without saved profiles, with zero extras. Inmon Figures 1.1 and 2.26 covered 99.6% and 99.3% of their reference regions. Toolkit Figure 7-1 covered 99.6%. These are known diagnostic cases in the regression comparison. Both full EPUBs and both sample EPUBs passed EPUBCheck. The remaining book-wide misses include low-confidence matches, ambiguous alternatives, text conflicts, and absent visual detections. Caption-first discovery on a fresh set of examples remains open.

### Searching above the printed caption

The fallback searches for neighboring PDF objects above a detected caption. Prose, other captions, column boundaries, and existing crops limit the search region. It can join nearby drawing groups into a single figure. When no usable drawing groups or embedded images are present, a compact group of distinctly typeset text can supply the crop. Spot checks found both panels in Toolkit Figures 1-1 and 5-7 and all three panels in Figure 4-6. Inmon Figures 1.9 and 4.1 came from typeset regions with no usable drawing group.

| Full book | Figure candidates | Applied before → after | Still unresolved |
| --- | ---: | ---: | ---: |
| Building the Data Warehouse | 230 | 159 → 226 | 4 |
| The Data Warehouse Toolkit | 203 | 152 → 184 | 19 |

All previously embedded crops kept their bounds. Each of the 99 additions had a matching figure label and packaged PNG. No extra crops appeared on the annotated pages, and all 24 existing reference figures passed. The rendered comparisons above were sampled outside the original reference set. They test the new modes without counting the benchmark as a complete inventory of either book.
### Verifying crop bounds against the rendered page

Hermes confirms weak model matches and compact typeset figures by rendering the bounded region above the printed caption. The visible bounds must agree with the initial figure region, fit within a blank border, and clear adjacent captions, crops, and body text. Even a short final line of a paragraph sets the search boundary. Sparse marks can be added using the complete embedded text run when that run fits inside the same region.

Full exports without saved profiles recovered 4 additional Inmon figures and 19 Toolkit figures. Each of the 230 Inmon and 203 Toolkit figure captions detected in these books has an attached image. Previously applied crops kept their bounds. A separate text extraction confirmed that neither book had omitted any standalone labels in its predominant figure caption font.

Compared all 23 newly recovered images with their source pages. Inmon Figure 10.5 keeps its diagram, dotted line, and labels. Toolkit Figure 6-17 keeps both report panels, and Figure 19-3 spans nearly the full page width. Four Toolkit paragraph endings led to a stricter body-text boundary and a regression test. The full exports and a four-page upload through the local HTTP API passed EPUBCheck. The 24 reference figures passed with and without saved profiles, with zero extra crops on those pages. Apple Books rendering on a physical device remains pending.
### Distinguishing linked references from figure captions

An isolated figure label linked to a different PDF page is treated as an inline reference during crop discovery. Links on the same page and full caption text retain their usual classification. The four-book comparison changed six entries in Designing Data-Intensive Applications, each verified on the source page as a reference to an illustration elsewhere. The change preserved all detected figure captions in the other three books. The 24 reference figures still pass with and without saved profiles.

The rebuilt Designing Data-Intensive Applications EPUB retained all 104 crop decisions and image bytes, along with the figure links in the text. Its review report has no remaining crop requests. EPUBCheck reported no errors or warnings.
### Figure captions with flush-left wraps and multiple sentences

Caption reconstruction recognizes wraps aligned with either the figure label or the caption text. A close line in the caption typeface can follow a sentence that nearly fills the source line. Hanging bullet lists that belong to a figure caption retain a break before each item. The surrounding prose remains in the chapter flow.

Source comparisons found 15 repaired figure captions: 12 in The Data Warehouse Toolkit, two in Building the Data Warehouse, and one in Designing Data-Intensive Applications. Examples include Toolkit Figure 1-3, Inmon Figures 3.25 and 3.32, and DDIA Figure 2-3. Fundamentals of Data Engineering had no caption changes in the comparison. All 24 reference figures passed with and without saved profiles.

The three rebuilt EPUBs contain all 15 complete captions as `figcaption` elements, with the existing images byte-identical. EPUBCheck passed without errors or warnings.
### Captions above figures, callouts, and book contents

The controlled PDF with a caption above the artwork exercised the raster recovery path after a weak model match. The EPUB presents the caption before the complete figure and keeps the surrounding prose outside the crop. Complementary tests cover native drawing recovery below a caption and a nearby prose boundary.

The complete DDIA and Fundamentals exports recovered 18 and 10 icon callouts respectively. Repeated PDF image data and nearby text geometry identify the pairing. The icon and reflowable text appear side by side. The Fundamentals legend supplies accessible labels for the three symbols. A right-side icon was covered by a layout test. A narrow browser rendering confirmed the left-side icon and wrapping text.

The reader-facing contents in the four books now use verified chapter links. The printed contents for Inmon had no PDF bookmarks. All 12 links there were matched to actual chapter openers using the printed chapter number and source geometry. The original contents pages remain accessible in order from a link in each book. Running page labels are omitted from reflowed text when their text and placement identify them. Unresolved layout blocks remain in the book and the review report. Device rendering in Apple Books is pending.
### Reading order in indexes and glossaries

The four complete EPUB exports used automatic column detection on 82 pages. DDIA has 38 two-column pages across its glossary and index. Toolkit and Fundamentals have 22 and 16 two-column index pages. Inmon has six three-column index pages, and its glossary uses one column. Checked the order of the index entries in the packaged XHTML and the position of the full-width DDIA glossary introduction. All 23 full-book reference figures passed with zero extra crops on the annotated pages.
### Preserve the front matter of Fundamentals of Data Engineering

PDF page 2 is the original back cover. Its synopsis, endorsements, and publisher details use different columns and typefaces. Hermes recognizes the cover by its title, ISBN, and price and includes a source image in the reading flow. The 15 endorsements on PDF pages 3–6 are reflowable quotations with separate author credits. The right-aligned text uses line spacing and shared right edges to distinguish each quote and credit. The Jordan Tigani credit remains complete across two source lines.

The five-page sample and complete book passed EPUBCheck. All seven Fundamentals figure references passed, with identical crop decisions and index reading-order results compared with the previous full export.
### Remove reading artifacts from the complete EPUBs

Source geometry confirmed that the isolated Roman numerals and compact running titles appearing in review boxes were page furniture. The original PDF also confirmed one list marker on rows where text extraction emitted two coincident symbols or two copies inside one span. The EPUB now consumes the leading copies in its list markup and preserves symbols inside item text. A less-indented paragraph at the start of the next page begins outside the preceding list.

An applied crop or a body geometry shift alone no longer adds a link to the original page. A captionless artwork candidate already covered by an exported figure also needs no supplemental link. The control export with the model unavailable retained working links for three unresolved illustrations.

The four complete exports dropped 682 source-page links, removed duplicate markers from 1,125 list items, and cleared 14 Roman folio review boxes. The exported figure decisions and column layouts matched the prior books. All 23 reference figures passed, and EPUBCheck reported no errors or warnings for the four books or the missing-model control.
