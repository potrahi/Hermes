"use strict";

const reviewPanel = byId("figure-review");
const reviewForm = byId("review-form");
const reviewSelect = byId("review-item");
const reviewSource = byId("review-source");
const reviewRendered = byId("review-rendered");
const overlay = byId("crop-overlay");
const cropDescription = byId("crop-description");
const suggestCrop = byId("suggest-crop");
const cropInputs = ["left", "top", "right", "bottom"].map((edge) => byId(`crop-${edge}`));
const saveRevision = byId("save-revision");
const pointer = { start: null };
let reviewJob = null;
let items = [];
let geometry = null;
let loading = 0;
let saving = false;
let modelAvailable = false;

function closeReview() {
  reviewPanel.hidden = true;
  reviewJob = null;
  ++loading;
}

function cropValues() {
  return cropInputs.map((input) => input.valueAsNumber);
}

function validCrop(box) {
  return geometry && box.every(Number.isFinite)
    && 0 <= box[0] && box[0] < box[2] && box[2] <= geometry.width_pt
    && 0 <= box[1] && box[1] < box[3] && box[3] <= geometry.height_pt;
}

function drawCrop() {
  const context = overlay.getContext("2d");
  context.clearRect(0, 0, overlay.width, overlay.height);
  const box = cropValues();
  const valid = validCrop(box);
  saveRevision.disabled = !valid || !cropDescription.value.trim() || saving;
  if (!valid) return;
  const [left, top, right, bottom] = box;
  context.lineWidth = Math.max(2, overlay.width / 260);
  context.fillStyle = "rgba(87, 45, 85, .12)";
  context.strokeStyle = "#572d55";
  context.fillRect(left, top, right - left, bottom - top);
  context.strokeRect(left, top, right - left, bottom - top);
}

function setCrop(box) {
  cropInputs.forEach((input, index) => {
    input.value = box ? Math.round(box[index] * 100) / 100 : "";
  });
  drawCrop();
}

async function loadFigure() {
  const item = items[Number(reviewSelect.value)];
  if (!item || !reviewJob) return;
  const requestId = ++loading;
  const base = `/api/jobs/${reviewJob}/review`;
  geometry = null;
  pointer.start = null;
  saveRevision.disabled = true;
  suggestCrop.hidden = true;
  byId("review-comparison").hidden = true;
  showMessage("review-error", "");
  showMessage("review-message", `Loading PDF page ${item.page}…`);
  try {
    const page = await request(`${base}/page/${item.page}`);
    if (requestId !== loading) return;
    geometry = page;
    overlay.width = Math.ceil(page.width_pt);
    overlay.height = Math.ceil(page.height_pt);
    reviewSource.src = `${base}/source/${item.page}`;
    reviewSource.alt = `Original PDF page ${item.page}`;
    byId("source-figure-caption").textContent = `Source PDF · page ${item.page}`;
    const equation = item.kind === "equation";
    byId("converted-crop-caption").textContent = equation && item.asset ? "Equation crop in EPUB" : "Current EPUB";
    if (item.asset) {
      reviewRendered.src = `${base}/crop/${item.asset}`;
      reviewRendered.alt = item.description;
    } else {
      reviewRendered.removeAttribute("src");
    }
    reviewRendered.hidden = !item.asset;
    const text = byId("review-text");
    text.textContent = page.converted_text || "No reconstructed text on this page.";
    text.hidden = Boolean(item.asset);
    cropDescription.value = item.description;
    byId("review-comparison").hidden = false;
    setCrop(item.bbox_pt);
    suggestCrop.hidden = !modelAvailable || item.kind !== "figure" || item.unlabelled;
    suggestCrop.disabled = false;
    showMessage("review-message", equation ? "Edit MathML in the book profile." :
      item.automatic ? "Automatically cropped. Compare the edges with the source page." :
        item.asset ? "" : "Draw a crop to add this image to the next EPUB.");
  } catch (error) {
    if (requestId === loading) showMessage("review-error", error.message);
  }
}

byId("open-review").addEventListener("click", async () => {
  if (!selectedJob) return;
  reviewJob = selectedJob;
  const requestId = ++loading;
  reviewPanel.hidden = false;
  reviewForm.hidden = true;
  showMessage("review-error", "");
  showMessage("review-message", "Loading review items…");
  byId("figure-review-heading").focus();
  try {
    const response = await request(`/api/jobs/${reviewJob}/review`);
    if (requestId !== loading) return;
    items = response.items;
    modelAvailable = response.can_suggest_crop;
    reviewSelect.replaceChildren(...items.map((item, index) => new Option(
      `${item.caption} · page ${item.page}${item.bbox_pt ? "" : " · needs crop"}`, index,
    )));
    reviewForm.hidden = !items.length;
    if (items.length) await loadFigure();
    else showMessage("review-message", "This conversion has no crops or detected captions to review.");
  } catch (error) {
    if (requestId === loading) showMessage("review-message", error.message);
  }
});

byId("close-review").addEventListener("click", () => {
  closeReview();
  byId("open-review").focus();
});
suggestCrop.addEventListener("click", async () => {
  const item = items[Number(reviewSelect.value)];
  if (!reviewJob || !item || !geometry || saving) return;
  const requestId = loading;
  const draft = JSON.stringify(cropValues());
  suggestCrop.disabled = true;
  showMessage("review-error", "");
  showMessage("review-message", "Finding the figure locally…");
  try {
    const {suggestion} = await request(`/api/jobs/${reviewJob}/review/suggestion`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ page: item.page, caption: item.caption }),
    });
    if (requestId !== loading || saving) return;
    if (JSON.stringify(cropValues()) !== draft) {
      showMessage("review-message", "Your crop was kept.");
    } else if (suggestion) {
      if (!cropDescription.value.trim()) cropDescription.value = suggestion.description;
      setCrop(suggestion.bbox_pt);
      showMessage("review-message", "Check the suggested edges against the original page before saving.");
    } else {
      showMessage("review-message", "No clear match for this caption. Draw the crop on the source page.");
    }
  } catch (error) {
    if (requestId === loading) {
      showMessage("review-message", "");
      showMessage("review-error", error.message);
    }
  } finally {
    if (requestId === loading) suggestCrop.disabled = false;
  }
});
document.addEventListener("hermes:selection", (event) => {
  if (reviewJob && reviewJob !== event.detail) closeReview();
});
reviewSelect.addEventListener("change", loadFigure);
for (const input of [...cropInputs, cropDescription]) input.addEventListener("input", drawCrop);

function locationOnPage(event) {
  const frame = overlay.getBoundingClientRect();
  const x = Math.max(0, Math.min(1, (event.clientX - frame.left) / frame.width));
  const y = Math.max(0, Math.min(1, (event.clientY - frame.top) / frame.height));
  return [x * geometry.width_pt, y * geometry.height_pt];
}

overlay.addEventListener("pointerdown", (event) => {
  if (!geometry || saving || (event.pointerType === "mouse" && event.button !== 0)) return;
  pointer.start = locationOnPage(event);
  overlay.setPointerCapture(event.pointerId);
});
overlay.addEventListener("pointermove", (event) => {
  if (!pointer.start || !geometry) return;
  const [x1, y1] = pointer.start;
  const [x2, y2] = locationOnPage(event);
  setCrop([Math.min(x1, x2), Math.min(y1, y2), Math.max(x1, x2), Math.max(y1, y2)]);
});
for (const name of ["pointerup", "pointercancel", "lostpointercapture"]) {
  overlay.addEventListener(name, () => { pointer.start = null; });
}

reviewForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const item = items[Number(reviewSelect.value)];
  const box = cropValues();
  if (!reviewJob || !item || !validCrop(box) || saving) return;
  const job = reviewJob;
  saving = true;
  drawCrop();
  showMessage("review-error", "");
  try {
    const revised = await request(`/api/jobs/${job}/revisions`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ page: item.page, caption: item.caption, bbox_pt: box, description: cropDescription.value }),
    });
    closeReview();
    trackJob(revised);
    byId("result-heading").scrollIntoView({ block: "nearest" });
    await refresh();
  } catch (error) {
    if (reviewJob === job) showMessage("review-error", error.message);
  } finally {
    saving = false;
    drawCrop();
  }
});
