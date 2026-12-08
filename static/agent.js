"use strict";

const agent = { photo: null, photoUrl: null, jpeg: null, capture: null, configured: false, request: null };

function setAgentStatus(message, error = false) {
  setLocalized($("agent-status"), message);
  $("agent-status").classList.toggle("form-error", error);
}

const diagnosticClocks = Object.fromEntries(["en-GB", "he-IL"].map(locale => [locale, new Intl.DateTimeFormat(locale, { timeStyle: "medium" })]));
const estimateEvents = [];

function agentLog(message) {
  estimateEvents.push({ time: Date.now(), message });
  if (estimateEvents.length > 20) estimateEvents.shift();
  renderAgentLog();
}

function renderAgentLog() {
  const list = $("agent-log");
  list.replaceChildren(...estimateEvents.map(({ time, message }) => {
    const text = typeof message === "function" ? message() : t(message);
    return make("li", "", `${diagnosticClocks[activeLocale()].format(time)} · ${text}`);
  }));
}

async function stripJpegMetadata(jpeg) {
  // WebKit can add EXIF during canvas export. Remove auxiliary headers before uploading.
  const bytes = new Uint8Array(await jpeg.arrayBuffer());
  const invalidPhoto = "SweetBot couldn’t prepare this photo.";
  if (bytes[0] !== 0xff || bytes[1] !== 0xd8) throw new Error(invalidPhoto);
  const parts = [bytes.subarray(0, 2)];
  for (let start = 2; start + 1 < bytes.length;) {
    if (bytes[start] !== 0xff) throw new Error(invalidPhoto);
    let markerIndex = start + 1;
    while (bytes[markerIndex] === 0xff) markerIndex++;
    const marker = bytes[markerIndex];
    if (marker === 0xda) {
      parts.push(bytes.subarray(start));
      return new Blob(parts, { type: "image/jpeg" });
    }
    const size = (bytes[markerIndex + 1] << 8) | bytes[markerIndex + 2];
    const end = markerIndex + 1 + size;
    if (size < 2 || end > bytes.length) throw new Error(invalidPhoto);
    if (!(marker >= 0xe0 && marker <= 0xef) && marker !== 0xfe) parts.push(bytes.subarray(start, end));
    start = end;
  }
  throw new Error(invalidPhoto);
}

async function prepareAgentPhoto(file, url) {
  if (!file.type.startsWith("image/") || file.type === "image/svg+xml" || file.size > 20 * 1024 * 1024) {
    throw new Error("Choose a meal photo under 20 MB.");
  }
  const image = new Image();
  image.src = url;
  await image.decode().catch(() => { throw new Error("This browser couldn’t open the photo. Try a JPEG or PNG."); });
  const scale = Math.min(1, 1200 / Math.max(image.naturalWidth, image.naturalHeight));
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(image.naturalWidth * scale));
  canvas.height = Math.max(1, Math.round(image.naturalHeight * scale));
  const context = canvas.getContext("2d");
  context.fillStyle = "#fff";
  context.fillRect(0, 0, canvas.width, canvas.height);
  context.drawImage(image, 0, 0, canvas.width, canvas.height);
  const jpeg = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", .88));
  if (!jpeg) throw new Error("SweetBot couldn’t prepare this photo.");
  return { upload: await stripJpegMetadata(jpeg), capturedAt: await photoCaptureTime(file) };
}

async function selectAgentPhoto(input) {
  const file = input.files[0];
  input.value = "";
  if (!file) return;
  if (agent.request) {
    agent.request.abort();
    agentLog("Stopped waiting for the previous estimate after a new photo was selected.");
  }
  agent.request = null;
  if (agent.photoUrl) URL.revokeObjectURL(agent.photoUrl);
  agent.photo = file;
  agent.jpeg = null;
  agent.capture = null;
  const url = URL.createObjectURL(file);
  agent.photoUrl = url;
  const preview = $("agent-photo-preview");
  preview.hidden = true;
  $("estimate-meal").disabled = true;
  $("agent-results").hidden = true;
  setAgentStatus("Opening photo…");
  agentLog("Preparing photo in the browser.");
  try {
    const { upload, capturedAt } = await prepareAgentPhoto(file, url);
    if (agent.photoUrl !== url) return;
    agent.jpeg = upload;
    agent.capture = capturedAt;
    preview.src = url;
    preview.hidden = false;
    agentLog("Photo ready. Image metadata removed from the upload copy.");
    updateAgentAvailability();
  } catch (error) {
    if (agent.photoUrl !== url) return;
    URL.revokeObjectURL(url);
    agent.photoUrl = null;
    agent.photo = null;
    setAgentStatus(error.message, true);
    agentLog("Photo preparation failed.");
  }
}

function updateAgentAvailability() {
  $("estimate-meal").disabled = !agent.configured || !agent.jpeg || Boolean(agent.request);
  if (!agent.configured) setAgentStatus("Add OPENAI_API_KEY to the SweetBot .env file and restart SweetBot to enable estimates.");
  else if (agent.jpeg) setAgentStatus("Photo ready to estimate.");
  else setAgentStatus("Choose a meal photo to begin.");
}

async function checkAgentStatus() {
  try {
    const response = await fetch("/api/agent/status");
    if (!response.ok) throw new Error();
    agent.configured = (await response.json()).configured;
    agentLog(agent.configured ? "The local server has an API key configured." : "The local server has no API key configured.");
    updateAgentAvailability();
  } catch {
    setAgentStatus("Restart SweetBot to load the meal agent service.", true);
    agentLog("Could not check the local server’s configuration.");
  }
}

function foodField(label, key, value, numeric = false) {
  const wrap = make("label");
  const caption = make("span", "", t(label));
  caption.dataset.foodLabel = label;
  const input = make("input");
  input.name = key;
  input.value = value ?? "";
  if (numeric) {
    input.type = "number";
    input.min = "0";
    input.max = "9999";
    input.step = "any";
    input.inputMode = "decimal";
  } else {
    input.dir = "auto";
    input.maxLength = 100;
    input.required = key === "name";
  }
  wrap.append(caption, input);
  return wrap;
}

function displayEstimate(items) {
  const list = $("estimated-foods");
  list.replaceChildren();
  for (const item of items) {
    const row = make("fieldset", "food-row");
    const name = make("legend", "", item.name);
    name.dir = "auto";
    row.append(name);
    row.append(foodField("Food", "name", item.name), foodField("Portion", "portion", item.portion));
    const nutrition = make("div", "nutrition-fields");
    const labels = ["Carbs (g)", "Protein (g)", "Fat (g)"];
    nutrition.append(...nutritionKeys.map((key, index) => foodField(labels[index], key, item[key], true)));
    row.append(nutrition);
    list.append(row);
  }
  $("agent-results").hidden = false;
  renderEstimateTotals();
}

function readEstimate() {
  const items = [];
  for (const row of $("estimated-foods").querySelectorAll("fieldset")) {
    const item = {};
    for (const input of row.querySelectorAll("input")) {
      item[input.name] = input.type === "number" ? (input.value === "" ? null : input.valueAsNumber) : input.value.trim();
    }
    items.push(item);
  }
  return items;
}

function nutritionTotals(items) {
  return Object.fromEntries(nutritionKeys.map((key) => {
    if (!items.length || items.some((item) => !Number.isFinite(item[key]))) return [key, null];
    return [key, Math.round(items.reduce((sum, item) => sum + item[key], 0) * 10) / 10];
  }));
}

function renderEstimateTotals() {
  const totals = nutritionTotals(readEstimate());
  $("estimate-totals").replaceChildren(...nutritionKeys.map((key) =>
    make("span", "", totals[key] === null ? t("{nutrient}: incomplete", { nutrient: t(key) }) : macroText(totals[key], key))));
}

$("agent-upload").onsubmit = async (event) => {
  event.preventDefault();
  if (!agent.jpeg || !agent.configured || agent.request) return;
  const request = new AbortController();
  agent.request = request;
  const button = $("estimate-meal");
  button.disabled = true;
  setLocalized(button, "Estimating…");
  $("agent-results").hidden = true;
  $("agent-diagnostics").open = true;
  setAgentStatus("Sending photo to the local SweetBot server…");
  agentLog("Estimate requested. Waiting for the server.");
  const started = performance.now();
  const slow = setTimeout(() => {
    if (agent.request !== request) return;
    setAgentStatus("Still waiting for the estimate…");
    agentLog("The estimate is still pending.");
  }, 8000);
  const timeout = setTimeout(() => request.abort(), 55000);
  try {
    const response = await fetch("/api/agent/estimate", {
      method: "POST", headers: { "Content-Type": "image/jpeg", "X-SweetBot-Language": activeLanguage() },
      body: agent.jpeg, signal: request.signal,
    });
    const result = await response.json().catch(() => null);
    if (agent.request !== request) return;
    const details = [
      `HTTP ${response.status}`,
      Number.isInteger(result?.providerStatus) && `OpenAI HTTP ${result.providerStatus}`,
      /^[a-z_]{1,40}$/.test(result?.reason ?? "") && result.reason,
    ].filter(Boolean);
    const seconds = ((performance.now() - started) / 1000).toFixed(1);
    const requestId = /^[0-9a-f]{12}$/.test(result?.requestId ?? "") ? result.requestId : "";
    agentLog(() => t("Server responded in {seconds}s · {details}.", {
      seconds, details: [...details, requestId && t("request {id}", { id: requestId })].filter(Boolean).join(" · "),
    }));
    if (!response.ok) {
      setAgentStatus(result?.error || "The local server couldn’t complete the estimate. Check the server terminal.", true);
      return;
    }
    if (!Array.isArray(result?.items)) {
      setAgentStatus("The local server returned an unreadable estimate.", true);
      agentLog("Estimate response could not be read.");
      return;
    }
    if (result.items.length) {
      displayEstimate(result.items);
      setAgentStatus("Estimate ready to review.");
      agentLog("Estimate ready to review.");
    } else {
      setAgentStatus("No food was identified. Try another photo or enter the meal manually.");
      agentLog("The response contained no identified food.");
    }
  } catch (error) {
    if (agent.request === request) {
      const message = request.signal.aborted ? "The browser stopped waiting for the estimate."
        : "SweetBot couldn’t complete the request. Check the local server terminal.";
      setAgentStatus(message, true);
      agentLog(error.name === "AbortError" ? "Estimate timed out in the browser." : "Estimate failed in the browser.");
    }
  } finally {
    clearTimeout(slow);
    clearTimeout(timeout);
    if (agent.request === request) {
      agent.request = null;
      button.disabled = !agent.configured || !agent.jpeg;
    }
    if (!agent.request) setLocalized(button, "Estimate nutrition");
  }
};

$("estimate-form").oninput = renderEstimateTotals;
$("estimate-form").onsubmit = (event) => {
  event.preventDefault();
  if ($("agent-results").hidden || !agent.photo) return;
  const items = readEstimate();
  if (items.some((item) => !item.name)) return;
  openSuggestedMeal(agent.photo, agent.capture, items);
};

function openSuggestedMeal(photo, capturedAt, items = []) {
  const ingredients = items.map((item) => [item.name, item.portion].filter(Boolean).join(" · ")).join("\n");
  navigateTo("meals");
  openMealEditor(null, {
    name: items.map((item) => item.name).join(", ").slice(0, 100),
    ingredients, photo, at: capturedAt, capturedAt, ...nutritionTotals(items),
  });
}

for (const id of ["agent-photo", "agent-camera"]) $(id).onchange = () => selectAgentPhoto($(id));
document.addEventListener("sweetbot-language-change", () => {
  renderAgentLog();
  for (const caption of document.querySelectorAll("[data-food-label]")) caption.textContent = t(caption.dataset.foodLabel);
  if (!$("agent-results").hidden) renderEstimateTotals();
});
checkAgentStatus();
