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
const discardCrop = byId("discard-crop");
const pointer = { start: null };
const draftsByJob = new Map();
let reviewJob = null;
let items = [];
let geometry = null;
let loading = 0;
let saving = false;
let modelAvailable = false;

function cropKey(item) {
  return JSON.stringify([item.page, item.caption]);
}

function draftsFor(job) {
  if (!draftsByJob.has(job)) {
    let entries = [];
    try {
      entries = JSON.parse(localStorage.getItem(`hermes-crop-drafts:${job}`) || "[]");
      draftsByJob.set(job, new Map(entries));
    } catch {
      draftsByJob.set(job, new Map());
    }
  }
  return draftsByJob.get(job);
}

function persistDrafts(job) {
  try {
    localStorage.setItem(`hermes-crop-drafts:${job}`, JSON.stringify([...draftsFor(job)]));
  } catch {
    // Drafts still work while the page stays open.
  }
}

function updateDraftControls() {
  const drafts = reviewJob ? draftsFor(reviewJob) : new Map();
  items.forEach((item, index) => {
    if (!reviewSelect.options[index]) return;
    reviewSelect.options[index].textContent = `${item.caption} · page ${item.page}${drafts.has(cropKey(item)) ? " · draft" : ""}`;
  });
  const item = items[Number(reviewSelect.value)];
  byId("review-draft-count").textContent = `${drafts.size} of ${items.length} figures ready to rebuild.`;
  discardCrop.disabled = !item || !geometry || !drafts.has(cropKey(item)) || saving;
  saveRevision.disabled = !drafts.size || saving;
  reviewSelect.disabled = saving;
  for (const input of [...cropInputs, cropDescription]) input.disabled = saving;
}

function rememberCrop() {
  const item = items[Number(reviewSelect.value)];
  if (!reviewJob || !item || !geometry || saving) return;
  const drafts = draftsFor(reviewJob);
  const bbox = cropValues();
  const description = cropDescription.value.trim();
  if (validCrop(bbox) && description) {
    drafts.set(cropKey(item), {page: item.page, caption: item.caption, bbox_pt: bbox, description});
  } else {
    drafts.delete(cropKey(item));
  }
  persistDrafts(reviewJob);
  updateDraftControls();
  drawCrop();
}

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
  updateDraftControls();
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
    byId("converted-crop-caption").textContent = "Current EPUB";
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
    const draft = draftsFor(reviewJob).get(cropKey(item));
    cropDescription.value = draft ? draft.description : item.description;
    byId("review-comparison").hidden = false;
    setCrop(draft ? draft.bbox_pt : item.bbox_pt);
    updateDraftControls();
    suggestCrop.hidden = !modelAvailable || item.kind !== "figure" || item.unlabelled;
    suggestCrop.disabled = false;
    showMessage("review-message", "Draw a crop, then select another figure or rebuild when ready.");
  } catch (error) {
    if (requestId === loading) showMessage("review-error", error.message);
  }
}

byId("open-review").addEventListener("click", async () => {
  if (!selectedJob) return;
  closeLayoutReview();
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
    const currentKeys = new Set(items.map(cropKey));
    for (const key of draftsFor(reviewJob).keys()) {
      if (!currentKeys.has(key)) draftsFor(reviewJob).delete(key);
    }
    persistDrafts(reviewJob);
    reviewSelect.replaceChildren(...items.map((_, index) => new Option("", index)));
    updateDraftControls();
    reviewForm.hidden = !items.length;
    if (items.length) await loadFigure();
    else showMessage("review-message", "No detected figures need a crop check.");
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
      rememberCrop();
      showMessage("review-message", "Check the suggested draft against the original page before rebuilding.");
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
document.addEventListener("hermes:deleted", (event) => {
  draftsByJob.delete(event.detail);
  try {
    localStorage.removeItem(`hermes-crop-drafts:${event.detail}`);
  } catch {
    // The browser may have disabled persistent storage.
  }
});
reviewSelect.addEventListener("change", loadFigure);
for (const input of [...cropInputs, cropDescription]) input.addEventListener("input", rememberCrop);
discardCrop.addEventListener("click", () => {
  const item = items[Number(reviewSelect.value)];
  if (!reviewJob || !item || saving) return;
  draftsFor(reviewJob).delete(cropKey(item));
  persistDrafts(reviewJob);
  cropDescription.value = item.description;
  setCrop(item.bbox_pt);
  updateDraftControls();
});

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
function showDrag(event) {
  if (!pointer.start || !geometry) return;
  const [x1, y1] = pointer.start;
  const [x2, y2] = locationOnPage(event);
  setCrop([Math.min(x1, x2), Math.min(y1, y2), Math.max(x1, x2), Math.max(y1, y2)]);
}

overlay.addEventListener("pointermove", showDrag);
overlay.addEventListener("pointerup", (event) => {
  if (pointer.start) {
    showDrag(event);
    rememberCrop();
    pointer.start = null;
  }
});
for (const name of ["pointercancel", "lostpointercapture"]) {
  overlay.addEventListener(name, () => {
    const item = items[Number(reviewSelect.value)];
    if (pointer.start && reviewJob && item && geometry) {
      const draft = draftsFor(reviewJob).get(cropKey(item));
      setCrop(draft ? draft.bbox_pt : item.bbox_pt);
    }
    pointer.start = null;
  });
}

reviewForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!reviewJob || saving) return;
  const job = reviewJob;
  const changes = [...draftsFor(job).values()];
  if (!changes.length) return;
  saving = true;
  updateDraftControls();
  showMessage("review-error", "");
  try {
    const revised = await request(`/api/jobs/${job}/revisions`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({changes}),
    });
    draftsFor(job).clear();
    persistDrafts(job);
    if (reviewJob === job) closeReview();
    trackJob(revised);
    byId("result-heading").scrollIntoView({ block: "nearest" });
    await refresh();
  } catch (error) {
    if (reviewJob === job) showMessage("review-error", error.message);
  } finally {
    saving = false;
    updateDraftControls();
  }
});
