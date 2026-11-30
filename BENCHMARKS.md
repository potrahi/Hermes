# Additional PDF benchmarks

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
