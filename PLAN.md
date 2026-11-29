# Hermes project roadmap

Hermes will turn technical PDFs into reflowable EPUB 3.3 books for Apple Books. Use the two local books as benchmarks. Keep the engine, documentation, and interface in English. Verify each small step and record it in a Git commit before starting the next one.

| Status | Step | Deliverable | Acceptance |
| --- | --- | --- | --- |
| Done | 01. Establish the project baseline | English roadmap, source-book assessment, Calibre comparison, Git history, and ignore rules | Git tracks project files while local source books and generated EPUBs stay outside history. |
| Done | 02. Inspect PDFs | Python CLI that reports metadata, PDF fingerprint, page geometry, text coverage, linked text, fonts, and nested bookmarks | Verified on both books. Page and bookmark counts agree with the earlier survey, and pages without text are identified by PDF page number. |
| Done | 03. Profile page layouts | Optional layout report with repeated margin text, likely chapter headings, font patterns, and layout changes | Verified chapter starts, margin text, and technical captions against representative pages from both books. Uncertain chapter matches and possible inline figure references are visible in the report. |
| Done | 04. Reconstruct prose | HTML previews and JSON blocks with stable IDs, PDF regions, headings, paragraphs, lists, and inline emphasis | Verified representative reading order, paragraph and list continuations, and broken words in both sample chapters. Ambiguous hyphens are flagged. |
| Done | 05. Preserve code and links | Copyable monospace examples, inline code, links to matched section and caption anchors, and footnote backlinks | Verified JSON and Thrift snippets character for character, section links in Fundamentals, and DDIA footnote targets and backlinks. |
| Done | 06. Preserve tables and diagrams | Semantic HTML tables from reviewed grids, plus captioned PDF crops for figures and uncertain tables | Compared the DDIA comparison table and Toolkit date table with the source. Verified the DDIA MessagePack figure, the Toolkit retail schema and paired reports, caption links, and the ambiguous-table image fallback. |
| Done | 07. Apply reusable book corrections | Editable, fingerprinted local profiles for heading overrides, metadata corrections, crop bounds, and explicit review decisions | Repeated runs reproduced the DDIA and Toolkit review reports. Verified heading and metadata changes, source regions, accepted and deferred issues, and fingerprint rejection. |
| Done | 08. Export sample EPUBs | Reflowable EPUB 3.3 for each sample chapter, with responsive styles and nested navigation | Both packages passed EPUBCheck 5.3.0 with zero errors or warnings. Verified navigation, code, table cells, images, and footnote links in the exported files. |
| Initial check passed | 09. Check Apple Books on iPhone | The user opened both sample EPUBs on a physical iPhone and approved their initial appearance | Opening and initial appearance confirmed by the user. Individual results for text size, themes, search, code copy, and zoom were not recorded. |
| Done | 10. Convert the complete books | Two reflowable EPUBs with cover, front and back matter, cross-section navigation, original-page supplements, and review reports | All 1,214 source pages are indexed. Both EPUBs passed EPUBCheck without warnings, and their representative chapters match the reviewed sample headings, code, tables, and captions. |
| Done | 11. Run local jobs from the browser | Local Python web service and a buildless HTML, CSS, and JavaScript interface | The Toolkit PDF completed through the local HTTP API, and an interrupted job completed after a server restart and retry. Browser automation could not complete the visual preview. |
| Done | 12. Review and revise in the browser | Figure editor with source and EPUB panes, fingerprinted crop corrections, and revision history | Changed a Toolkit crop through the review API and verified the updated PNG and caption in the rebuilt EPUB. The previous EPUB remained intact. |
| Done | 12a. Diagnose local failures | Windows startup instructions, actionable dependency and port errors, server log, and downloadable conversion diagnostics | Verify a missing Poppler directory, a busy port, and a failed conversion with a downloadable worker log. |
| Done | 13a. Control two-column reading order | Fingerprinted page bands, optional right-to-left column order, and reported layout conflicts | Verify column order on a mixed-layout PDF and compare complete conversions for both benchmark books. |
| Done | 13b. Recover text from scanned pages | Fingerprinted page selection, local Tesseract OCR, confidence data, and original-page fallback | Verified a scan-only PDF and a mixed PDF with real OCR. The browser conversion applied the profile and served the review report. Native text, unreadable scans, and scans with a missing language model were preserved. |
| Done | 13c. Preserve equations for review | Profile-defined display equations, PNG crops with descriptions, optional Presentation MathML, and browser crop revision | Compared grouping, indices, captions, and nearby prose with a source PDF. EPUBCheck passed full, sample, and first-page exports. A browser API revision preserved the MathML and refreshed the fallback image. |
| Next | 14. Verify the complete reading experience in Apple Books | Device checks for full-book navigation, text resizing, code copy, tables, source pages, and equations | Open representative EPUBs on an iPhone, record the results, and fix any rendering or navigation issues. |
| Done | 15. Automate illustration crops | Local PP-DocLayout-S, on-demand suggestions, and automatic figure crops for unambiguous caption matches | Compared 16 figures across the four local books. Verified a PDF upload, automatic crops, an on-demand suggestion, and a revision through the browser API. The downloaded sample passed EPUBCheck. |
| Planned | 16. Complete the PDF-to-EPUB workflow | Automatic page classification, OCR selection, and layout recovery, with the source preserved when a decision is uncertain | Convert representative PDFs without profiles and compare reading order, figures, formulas, and tables with reviewed reference pages. |

## Benchmark pages

Page numbers are 1-based PDF file positions.

- Designing Data-Intensive Applications, Chapter 4, pages 133–166. Part II starts on PDF page 167. Inspect the code and diagram on pages 138–139. Use page 113 as an additional test for the comparison table and footnote.
- The Data Warehouse Toolkit, 3rd Edition, Chapter 3, pages 105–146. Inspect the date table and retail schema on pages 117 and 131.

The [additional PDF benchmarks](BENCHMARKS.md) record the baseline on two new books and the pages to revisit as coverage expands.
