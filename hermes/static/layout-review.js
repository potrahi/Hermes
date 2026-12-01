"use strict";

const layoutPanel = byId("layout-review");
const layoutControls = byId("layout-review-controls");
const layoutSelect = byId("layout-review-item");
const layoutPage = byId("layout-page");
const layoutSource = byId("layout-source");
const layoutRegion = byId("layout-region");
const layoutAccept = byId("accept-layout-review");
const layoutLabels = {
  technical_content_pending: "Technical material",
  monospace_content_needs_review: "Code formatting",
  ambiguous_line_end_hyphen: "Word split at a line break",
  ocr_text_needs_review: "Text recovered by OCR",
  equation_preserved_as_image: "Equation preserved as an image",
};

let layoutJob = null;
let layoutItems = [];
let layoutRequest = 0;
let layoutSaving = false;
let layoutExcerptReady = false;

function closeLayoutReview() {
  layoutPanel.hidden = true;
  layoutJob = null;
  ++layoutRequest;
}

function layoutEndpoint() {
  return `/api/jobs/${layoutJob}/review`;
}

function showLayoutPage() {
  const item = layoutItems[layoutSelect.selectedIndex];
  const region = item?.source_regions[layoutPage.selectedIndex];
  if (!region) return;
  const { page, bbox_pt: box, width_pt: width, height_pt: height } = region;
  byId("layout-source-caption").textContent = `Source PDF · page ${page}`;
  layoutSource.alt = `Original PDF page ${page}`;
  showMessage("layout-source-error", "");
  layoutSource.src = `${layoutEndpoint()}/source/${page}`;
  layoutRegion.hidden = !box;
  if (box) {
    const [left, top, right, bottom] = box;
    layoutRegion.style.left = `${100 * left / width}%`;
    layoutRegion.style.top = `${100 * top / height}%`;
    layoutRegion.style.width = `${100 * (right - left) / width}%`;
    layoutRegion.style.height = `${100 * (bottom - top) / height}%`;
  }
}

async function showLayoutItem() {
  const item = layoutItems[layoutSelect.selectedIndex];
  if (!item) return;
  const current = ++layoutRequest;
  layoutExcerptReady = false;
  layoutAccept.disabled = true;
  byId("layout-comparison").hidden = true;
  showMessage("layout-review-error", "");
  layoutPage.replaceChildren(...item.source_regions.map(({ page }) => new Option(String(page), page)));
  byId("layout-page-choice").hidden = item.source_regions.length < 2;
  showLayoutPage();
  try {
    const { text, has_image: hasImage, preformatted } = await request(`${layoutEndpoint()}/layout/${item.block_id}`);
    if (current !== layoutRequest) return;
    const image = byId("layout-rendered");
    image.hidden = !hasImage;
    if (hasImage) image.src = `${layoutEndpoint()}/crop/${item.block_id}`;
    else image.removeAttribute("src");
    const excerpt = byId("layout-text");
    excerpt.classList.toggle("code-excerpt", Boolean(preformatted));
    excerpt.textContent = text || (hasImage ? "" : "No EPUB excerpt was found for this block.");
    byId("layout-comparison").hidden = false;
    layoutExcerptReady = true;
    layoutAccept.disabled = layoutSaving;
  } catch (error) {
    if (current === layoutRequest) showMessage("layout-review-error", error.message);
  }
}

function showLayoutQueue(index = 0) {
  const occurrences = new Map();
  layoutSelect.replaceChildren(...layoutItems.map((item) => {
    const page = item.source_regions[0]?.page;
    const label = layoutLabels[item.flag] || item.flag.replaceAll("_", " ");
    const title = `Page ${page} · ${label}`;
    const occurrence = (occurrences.get(title) || 0) + 1;
    occurrences.set(title, occurrence);
    return new Option(occurrence === 1 ? title : `${title} (${occurrence})`);
  }));
  layoutControls.hidden = layoutItems.length === 0;
  if (!layoutItems.length) {
    showMessage("layout-review-message", "No layout issues need a check.");
    byId("layout-review-heading").focus();
    return;
  }
  const count = layoutItems.length;
  showMessage("layout-review-message", `${count} ${count === 1 ? "issue" : "issues"} to check. Mark an issue reviewed if the EPUB excerpt looks right.`);
  layoutSelect.selectedIndex = Math.min(index, count - 1);
  return showLayoutItem();
}

byId("open-layout-review").addEventListener("click", async () => {
  if (!selectedJob) return;
  closeReview();
  layoutJob = selectedJob;
  const current = ++layoutRequest;
  layoutPanel.hidden = false;
  layoutControls.hidden = true;
  showMessage("layout-review-message", "Loading layout issues…");
  byId("layout-review-heading").focus();
  try {
    const { items } = await request(`${layoutEndpoint()}/layout`);
    if (current !== layoutRequest) return;
    layoutItems = items;
    await showLayoutQueue();
  } catch (error) {
    if (current === layoutRequest) showMessage("layout-review-message", error.message);
  }
});

byId("close-layout-review").addEventListener("click", () => {
  closeLayoutReview();
  byId("open-layout-review").focus();
});
document.addEventListener("hermes:selection", (event) => {
  if (layoutJob && layoutJob !== event.detail) closeLayoutReview();
});
layoutSelect.addEventListener("change", showLayoutItem);
layoutPage.addEventListener("change", showLayoutPage);
layoutSource.addEventListener("error", () => {
  showMessage("layout-source-error", "The source PDF page could not be displayed.");
});
layoutAccept.addEventListener("click", async () => {
  const index = layoutSelect.selectedIndex;
  const item = layoutItems[index];
  if (!layoutJob || !item || layoutSaving || !layoutExcerptReady) return;
  const current = layoutRequest;
  const job = layoutJob;
  layoutSaving = true;
  layoutSelect.disabled = true;
  layoutAccept.disabled = true;
  showMessage("layout-review-error", "");
  try {
    await request(`${layoutEndpoint()}/layout`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ block_id: item.block_id, flag: item.flag }),
    });
    if (current !== layoutRequest) return;
    layoutItems.splice(index, 1);
    await showLayoutQueue(index);
    if (layoutJob === job && layoutItems.length) layoutSelect.focus();
  } catch (error) {
    if (current === layoutRequest) showMessage("layout-review-error", error.message);
  } finally {
    layoutSaving = false;
    layoutSelect.disabled = false;
    layoutAccept.disabled = !layoutExcerptReady;
  }
});
