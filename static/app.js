"use strict";

const DAY = 86400000;
const MINUTE = 60000;
const STORAGE_BLOCKED = "Reload the other open SweetBot tabs to use the local library.";
const $ = (id) => document.getElementById(id);
const icons = {
  activity: '<path d="M2 12h4l3-7 4 14 3-7h6"/>',
  grid: '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
  file: '<path d="M13 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V10zm0 0v7h7M8 14h8m-8 4h6"/>',
  lock: '<rect x="5" y="10" width="14" height="11" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3m-4 4v3"/>',
  upload: '<path d="M12 16V3m-4 4 4-4 4 4M4 16v4h16v-4"/>',
  left: '<path d="m15 18-6-6 6-6"/>',
  right: '<path d="m9 18 6-6-6-6"/>',
  target: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  drop: '<path d="M12 3c2.5 3.8 7 8.2 7 12a7 7 0 0 1-14 0c0-3.8 4.5-8.2 7-12Z"/>',
  meal: '<path d="M4 3v5a3 3 0 0 0 6 0V3m-3 0v18m10 0V3c-2 1-4 4-4 8h4"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  scan: '<path d="M8 3H5a2 2 0 0 0-2 2v3m13-5h3a2 2 0 0 1 2 2v3M3 16v3a2 2 0 0 0 2 2h3m13-5v3a2 2 0 0 1-2 2h-3M7 12h10"/>',
  chat: '<path d="M20 11.5a7.5 7.5 0 0 1-7.5 7.5H5l1.7-3.1A7.5 7.5 0 1 1 20 11.5Z"/><path d="M9 11.5h7"/>',
  person: '<circle cx="12" cy="8" r="4"/><path d="M4 21v-2a5 5 0 0 1 5-5h6a5 5 0 0 1 5 5v2"/>',
};

function setIcons(container = document) {
  for (const node of container.querySelectorAll("[data-icon]")) {
    const path = icons[node.dataset.icon];
    if (path) node.innerHTML = `<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">${path}</svg>`;
  }
}

function make(tag, className, value) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (value !== undefined) node.textContent = value;
  return node;
}

const dateFormats = Object.fromEntries(["en-GB", "he-IL"].map((locale) => [locale, {
  day: new Intl.DateTimeFormat(locale, { day: "numeric", month: "short", timeZone: "UTC" }),
  full: new Intl.DateTimeFormat(locale, { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" }),
  clock: new Intl.DateTimeFormat(locale, { hour: "2-digit", minute: "2-digit", timeZone: "UTC" }),
}]));
const dateFormat = (kind, value) => dateFormats[activeLocale()][kind].format(value);
const dayKey = (time) => new Date(time).toISOString().slice(0, 10);
const stamp = (value) => Date.parse(value);
const reportStamp = (value) => stamp(value + "Z");
const period = (start, end) => start === end ? dateFormat("full", stamp(start)) : `${dateFormat("day", stamp(start))} – ${dateFormat("full", stamp(end))}`;
const pointTime = (time) => `${dateFormat("day", time)}, ${dateFormat("clock", time)}`;

function makeDemo() {
  const start = stamp("2026-10-02");
  const report = {
    id: "demo", name: "Illustrative report", start: dayKey(start), end: dayKey(start + 29 * DAY),
    unit: "mg/dL", days: {}, summaries: [], warnings: [],
    importedAt: 0,
  };
  let sum = 0;
  let inRange = 0;
  let count = 0;
  for (let index = 0; index < 30; index++) {
    const segments = [[], []];
    const meals = [475, 738, 1110].map((minute, offset) => minute + 20 * Math.sin(index + offset));
    for (let minute = 0; minute < 1440; minute += 10) {
      if (minute >= 305 && minute <= 360) continue;
      const peaks = meals.reduce((total, meal, mealIndex) => total +
        (34 + 24 * Math.sin(index * .93 + mealIndex) ** 2) * Math.exp(-0.5 * ((minute - meal - 70) / 96) ** 2), 0);
      const value = Math.round(112 + 8 * Math.sin(index * 1.7) + 13 * Math.sin(minute / 135 + index * .65) +
        5 * Math.sin(minute / 18 + index) + peaks);
      sum += value;
      count++;
      if (value >= 70 && value <= 180) inRange++;
      segments[minute < 305 ? 0 : 1].push([minute, value]);
    }
    report.days[dayKey(start + index * DAY)] = {
      source: "demo", segments,
      events: meals.flatMap((minute, mealIndex) => [
        [Math.round(minute), "carb", 16 + (index + mealIndex * 11) % 30, 1],
        [Math.round(minute - 5), "bolus", Number((2.1 + (index + mealIndex) % 7 / 4).toFixed(1)), 1],
      ]),
    };
  }
  report.summaries.push({
    start: report.start, end: report.end, average: Math.round(sum / count),
    inRange: Math.round(inRange / count * 100), wear: Math.round(count / (30 * 144) * 100), insulin: 31.2,
  });
  return report;
}

const demo = makeDemo();
const state = { reports: [], meals: [], range: 7, end: stamp(demo.end), view: "", graph: null, cursor: -1, chartWidth: 0 };
const photoUrls = [];
const nutritionKeys = ["carbs", "protein", "fat"];
let mealDraft;
let previewUrl;
let markerPhotoUrl;
let previewedMarker;
const visibleReports = () => state.reports.length ? state.reports : [demo];
const mealDay = (meal) => stamp(meal.at.slice(0, 10));
const mealBounds = () => state.reports.length ? state.meals.map(mealDay) : [];
const latestEnd = () => Math.max(...visibleReports().map((report) => stamp(report.end)), ...mealBounds());
const earliestStart = () => Math.min(...visibleReports().map((report) => stamp(report.start)), ...mealBounds());
const reportOrder = (a, b) => b.end.localeCompare(a.end) ||
  (b.generated || "").localeCompare(a.generated || "") || b.importedAt - a.importedAt;

function openLibrary() {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open("sweetbot", 3);
    request.onupgradeneeded = (event) => {
      if (event.oldVersion < 1) request.result.createObjectStore("reports", { keyPath: "id" });
      if (event.oldVersion < 2) request.result.createObjectStore("meals", { keyPath: "id" });
      if (event.oldVersion < 3) request.result.createObjectStore("profile", { keyPath: "id" });
    };
    request.onsuccess = () => {
      request.result.onversionchange = () => request.result.close();
      resolve(request.result);
    };
    request.onblocked = () => reject(new Error(STORAGE_BLOCKED));
    request.onerror = () => reject(request.error);
  });
}

async function library(operation, value, store = "reports") {
  const database = await openLibrary();
  try {
    return await new Promise((resolve, reject) => {
      const transaction = database.transaction(store, operation === "getAll" ? "readonly" : "readwrite");
      const request = operation === "getAll" ? transaction.objectStore(store).getAll()
        : transaction.objectStore(store)[operation](value);
      transaction.oncomplete = () => resolve(request.result);
      transaction.onabort = transaction.onerror = () => reject(transaction.error);
    });
  } finally {
    database.close();
  }
}

async function storedAttachment(blob, type = blob.type) {
  return { bytes: await blob.arrayBuffer(), type };
}

function attachmentBlob(attachment) {
  // Keep reading files saved by earlier versions. Use bytes for new records to avoid WebKit file-backed storage failures.
  if (!attachment || attachment instanceof Blob) return attachment;
  return new Blob([attachment.bytes], { type: attachment.type });
}

function notice(message, error = false, values) {
  setLocalized($("notice"), message, values);
  $("notice").hidden = !message;
  $("notice").classList.toggle("error", error);
}

function viewReport(report) {
  state.summaryReportId = report.id;
  state.focusMealId = null;
  state.end = stamp(report.end);
  navigateTo("overview");
}

async function importPdf(file) {
  if (!file) return;
  const button = $("import-button");
  button.disabled = true;
  notice("Reading {file}…", false, { file: file.name });
  try {
    const response = await fetch("/api/import", {
      method: "POST", headers: { "Content-Type": "application/pdf" }, body: file,
    });
    const report = await response.json();
    if (!response.ok) throw new Error(report.error || "The PDF could not be imported.");
    const saved = state.reports.find((entry) => entry.id === report.id);
    if (saved) {
      viewReport(saved);
      notice("This PDF is already in your report library.");
      return;
    }
    report.name = file.name;
    report.importedAt = Date.now();
    try {
      report.original = await storedAttachment(file, "application/pdf");
      await library("put", report);
    } catch {
      throw new Error("Browser storage is unavailable. SweetBot couldn’t save the report.");
    }
    state.reports.push(report);
    viewReport(report);
    const summary = glucoseSummary(report);
    const warnings = summary?.estimated
      ? report.warnings.filter((warning) => warning !== "No Assessment and Progress summary was found.")
      : report.warnings;
    notice(() => [
      t("Imported {count} pages.", { count: report.pages }),
      ...(summary?.estimated ? [t("Glucose statistics were estimated from the report charts.")] : []),
      ...warnings.map((warning) => t(warning)),
    ].join(" "));
  } catch (error) {
    notice(error.message, true);
  } finally {
    button.disabled = false;
    $("pdf-input").value = "";
  }
}

function showView() {
  const views = {
    overview: ["Glucose overview", "Explore your glucose patterns over time."],
    meals: ["Meal history", "See what you ate and explore the glucose readings around each meal."],
    reports: ["CareLink reports", "Review and manage your imported PDFs."],
    agent: ["Meal agent", "Identify foods and review an estimated carb count."],
    chat: ["Chat", "Talk with SweetBot about food and nutrition."],
    profile: ["My profile", "Keep your personal details and device settings in one place."],
  };
  const requested = location.hash.slice(1);
  state.view = Object.hasOwn(views, requested) ? requested : "overview";
  if (state.view !== "overview") hideMarkerPhoto();
  for (const view of Object.keys(views)) $(view).hidden = state.view !== view;
  $("import-button").hidden = state.view !== "overview" && state.view !== "reports";
  $("add-meal").hidden = state.view !== "meals";
  const [title, subtitle] = views[state.view];
  $("page-title").textContent = t(title);
  $("page-subtitle").textContent = t(subtitle);
  document.title = `SweetBot · ${t(title)}`;
  for (const button of document.querySelectorAll("[data-view]")) {
    if (button.dataset.view === state.view) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  }
  render();
}

function chartSummary(report, start, end) {
  if (report.unit !== "mg/dL") return null;
  let minutes = 0;
  let glucoseMinutes = 0;
  let inRangeMinutes = 0;
  for (const [day, { segments }] of Object.entries(report.days)) {
    if (day < start || day > end) continue;
    for (const segment of segments) {
      for (let index = 1; index < segment.length; index++) {
        const [start, first] = segment[index - 1];
        const [end, last] = segment[index];
        const duration = end - start;
        // CareLink plots samples five minutes apart. A six-minute step allows for coordinate rounding.
        if (duration <= 0 || duration > 6 || !Number.isFinite(first) || !Number.isFinite(last)) continue;
        minutes += duration;
        glucoseMinutes += duration * (first + last) / 2;
        const low = Math.min(first, last);
        const high = Math.max(first, last);
        const fractionInRange = low === high ? Number(low >= 70 && low <= 180)
          : Math.max(0, Math.min(180, high) - Math.max(70, low)) / (high - low);
        inRangeMinutes += duration * fractionInRange;
      }
    }
  }
  if (!minutes) return null;
  const periodMinutes = (stamp(end) - stamp(start) + DAY) / MINUTE;
  return {
    start, end, estimated: true,
    average: Math.round(glucoseMinutes / minutes),
    inRange: Math.round(100 * inRangeMinutes / minutes),
    coverage: Math.round(100 * minutes / periodMinutes),
  };
}

function glucoseSummary(report) {
  const printed = report.summaries[0];
  if (printed?.average != null && printed.inRange != null) return printed;
  const estimate = chartSummary(report, printed?.start ?? report.start, printed?.end ?? report.end);
  return estimate ? { ...estimate, insulin: printed?.insulin } : printed;
}

function reportSummaryLabel(summary) {
  const label = summary.estimated ? "Chart estimates · {period}" : "Report summary · {period}";
  return t(label, { period: period(summary.start, summary.end) });
}

function createMetrics(report, summary) {
  const estimated = summary?.estimated;
  const definitions = [
    ["Average glucose", "activity", "average", report.unit, estimated ? "Estimated sensor glucose" : "Sensor glucose"],
    ["Time in range", "target", "inRange", "%", estimated ? "Plotted time within 70–180 mg/dL" : report.unit === "mg/dL" ? "70–180 mg/dL" : "CareLink report range"],
    estimated ? ["Chart coverage", "clock", "coverage", "%", "Share of the report period with plotted data"]
      : ["Sensor wear", "clock", "wear", "%", "Reported sensor wear"],
    ["Daily insulin", "drop", "insulin", "U", "Average total per day"],
  ];
  $("metrics").replaceChildren(...definitions.map(([label, icon, key, unit, meta]) => {
    const card = make("article", "metric");
    const heading = make("div", "metric-label");
    const mark = make("span", "metric-icon");
    mark.dataset.icon = icon;
    heading.append(mark, document.createTextNode(t(label)));
    const display = make("div", "metric-value", summary?.[key] == null ? "—" : summary[key]);
    if (summary?.[key] != null) display.append(make("small", "", t(unit)));
    card.append(heading, display, make("div", "metric-meta", t(meta)));
    return card;
  }));
  setIcons($("metrics"));
}

function graphData(reports, start, end) {
  const segments = [];
  const events = [];
  const points = [];
  for (let date = Math.floor(start / DAY) * DAY; date < end; date += DAY) {
    const candidates = reports.map((report) => ({ report, day: report.days[dayKey(date)] })).filter(({ day }) => day);
    const selected = candidates.sort((a, b) => Number(Boolean(b.day.segments.length)) - Number(Boolean(a.day.segments.length)) ||
      (b.report.generated || "").localeCompare(a.report.generated || "") ||
      Number(b.day.source === "daily") - Number(a.day.source === "daily") ||
      b.report.importedAt - a.report.importedAt)[0];
    if (!selected) continue;
    const { day, report } = selected;
    for (const segment of day.segments) {
      const converted = segment.map(([minute, value]) => ({ time: date + minute * MINUTE, value, page: day.page }))
        .filter((point) => point.time >= start && point.time < end);
      if (!converted.length) continue;
      const tail = segments.at(-1)?.at(-1);
      if (tail && converted[0].time - tail.time <= 6 * MINUTE &&
        converted[0].time >= tail.time && dayKey(tail.time) !== dayKey(converted[0].time)) {
        segments.at(-1).push(...converted);
      } else {
        segments.push(converted);
      }
      points.push(...converted);
    }
    for (const [minute, kind, amount, count] of day.events) {
      const time = date + minute * MINUTE;
      if (time >= start && time < end) events.push({ time, kind, amount, count, page: day.page, reportId: report.id });
    }
  }
  events.sort((a, b) => a.time - b.time);
  return { start, end, segments, events, points };
}

function eventNutrition(event) {
  return event.kind === "carb" ? macroText(event.amount, "carbs") : t("{amount} U bolus", { amount: event.amount });
}

function pdfPage(page) {
  return t("PDF p. {page}", { page });
}

function createEvent(event) {
  const row = make("div", "event-row");
  const time = make("span", "", pointTime(event.time));
  const text = eventNutrition(event);
  const tag = make("strong", "event-tag");
  tag.append(make("i", `event-swatch ${event.kind}`), document.createTextNode(text));
  const detail = [event.count > 1 && t("{count} grouped entries", { count: event.count }), event.page && pdfPage(event.page)].filter(Boolean).join(" · ");
  row.append(time, tag, make("span", "", detail));
  return row;
}

function renderOverview() {
  const reports = [...visibleReports()].sort(reportOrder);
  const meal = state.meals.find(({ id }) => id === state.focusMealId);
  const mealTime = meal ? reportStamp(meal.at) : null;
  const windowEnd = meal ? mealTime + 120 * MINUTE : state.end + DAY;
  const windowStart = meal ? mealTime - 30 * MINUTE : Math.max(earliestStart(), windowEnd - state.range * DAY);
  const inWindow = reports.filter((item) => stamp(item.start) < windowEnd && stamp(item.end) + DAY > windowStart);
  const report = inWindow.find((item) => item.id === state.summaryReportId) || inWindow[0] || reports[0];
  const summary = glucoseSummary(report);
  const isDemo = report.id === "demo";
  const graphReports = meal ? state.reports : reports;
  $("meal-focus").hidden = !meal;
  $("meal-focus").replaceChildren();
  if (meal) {
    const summary = make("div");
    const name = make("h3", "", meal.name);
    name.dir = "auto";
    summary.append(name, make("p", "", `${pointTime(mealTime)} · ${t("30 min before to 2 hr after")}`));
    const back = make("button", "text-button", t("Back to overview"));
    back.onclick = () => { state.focusMealId = null; renderOverview(); };
    $("meal-focus").append(summary, back);
  }
  $("metrics").hidden = Boolean(meal);
  $("report-period").parentElement.parentElement.hidden = Boolean(meal);
  $("context-badge").replaceChildren(make("i"), document.createTextNode(t(isDemo ? "Demo data" : "Imported PDF")));
  $("report-period").textContent = summary ? reportSummaryLabel(summary) : t("Glucose summary unavailable for this report");
  createMetrics(report, summary);

  for (const button of document.querySelectorAll("[data-range]")) {
    button.setAttribute("aria-pressed", String(Number(button.dataset.range) === state.range));
  }
  $("range-controls").hidden = Boolean(meal);
  $("previous").hidden = $("next").hidden = Boolean(meal);
  $("previous").disabled = windowStart <= earliestStart();
  $("next").disabled = state.end >= latestEnd();
  $("chart-dates").textContent = meal ? `${pointTime(windowStart)} – ${pointTime(windowEnd)}` : period(dayKey(windowStart), dayKey(state.end));
  $("timeline-source").textContent = t(meal && !state.reports.length ? "Import a CareLink PDF covering this meal to view your glucose."
    : isDemo ? "Illustrative sensor glucose in mg/dL" : "Sensor glucose estimated from PDF charts · mg/dL");
  $("event-description").textContent = t(isDemo ? "Illustrative carb and bolus entries." : "Pump-entered carbs and boluses. Times are estimated from chart positions.");
  state.graph = graphData(graphReports, windowStart, windowEnd);
  state.graph.meals = isDemo && !meal ? [] : state.meals.filter((entry) => {
    const time = reportStamp(entry.at);
    return time >= windowStart && time < windowEnd;
  }).sort((a, b) => a.at.localeCompare(b.at));
  $("meal-legend").hidden = !state.graph.meals.length;
  $("timeline-meals").hidden = !state.graph.meals.length;
  $("timeline-meals").replaceChildren(...state.graph.meals.map((entry) => mealLink(entry, false)));
  $("latest-point").textContent = state.graph.points.length ? t("Latest in view · {time}", { time: pointTime(state.graph.points.at(-1).time) }) : "";
  $("chart-empty").hidden = state.graph.points.length > 0;
  $("event-list").replaceChildren(...state.graph.events.slice(-8).reverse().map(createEvent));
  if (!state.graph.events.length) $("event-list").append(make("p", "activity-empty", t("No plotted pump events in this window.")));
  if (state.graph.events.length > 8) {
    const details = make("details", "more-events");
    details.append(make("summary", "", t("Show {count} earlier events", { count: state.graph.events.length - 8 })));
    details.append(...state.graph.events.slice(0, -8).reverse().map(createEvent));
    $("event-list").append(details);
  }
  clearCursor();
  renderMealMarkers();
}

function openOriginal(report) {
  const url = URL.createObjectURL(attachmentBlob(report.original));
  window.open(url, "_blank", "noopener");
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}

function renderReports() {
  const cards = [...state.reports].sort(reportOrder).map((report) => {
    const card = make("article", "panel report-card");
    const header = make("div", "report-head");
    const name = make("h2", "", report.name);
    name.dir = "auto";
    header.append(name, make("span", "badge", t("{count} pages", { count: report.pages })));
    const generated = report.generated ? " · " + t("Generated {time}", { time: pointTime(reportStamp(report.generated)) }) : "";
    const available = Object.entries(report.days).filter(([, day]) => day.segments.length).sort();
    const last = available.at(-1);
    card.append(header, make("p", "", `${period(report.start, report.end)}${generated}`));
    if (last) {
      const latest = stamp(last[0]) + last[1].segments.at(-1).at(-1)[0] * MINUTE;
      card.append(make("p", "", `${t("Latest plotted glucose")} · ${pointTime(latest)} · ${pdfPage(last[1].page)}`));
    }
    for (const warning of report.warnings) card.append(make("p", "report-warning", t(warning)));
    const detail = make("details");
    detail.append(make("summary", "", t("Report sections and statistics")));
    const list = make("ul", "sections");
    for (const [section, pages] of Object.entries(report.sections)) {
      list.append(make("li", "", `${t(section)} · ${pdfPage(pages.join(", "))}`));
    }
    detail.append(list);
    const estimate = glucoseSummary(report);
    if (estimate?.estimated) {
      detail.append(make("p", "summary-detail", reportSummaryLabel(estimate)));
      detail.append(make("p", "summary-detail", t("Estimated from plotted data: {average} mg/dL average, {inRange}% in range, {coverage}% chart coverage.", estimate)));
    }
    for (const summary of report.summaries) {
      const metrics = [
        ["average", report.unit, "average sensor glucose"], ["inRange", "%", "in range"],
        ["wear", "%", "sensor wear"], ["insulin", " U", "average daily insulin"],
        ["carbs", " g", "average daily carbs"], ["meterAverage", report.unit, "average meter glucose"],
        ["gmi", "%", "GMI"], ["variation", "%", "glucose variation"],
      ].filter(([key]) => summary[key] != null)
        .map(([key, unit, label]) => `${summary[key]}${unit === "%" ? "" : " "}${t(unit.trim())} ${t(label)}`);
      detail.append(make("p", "summary-detail", `${period(summary.start, summary.end)} · ${metrics.join(" · ")}`));
    }
    card.append(detail);
    const actions = make("div", "report-actions");
    const view = make("button", "text-button", t("View dates"));
    view.onclick = () => viewReport(report);
    const original = make("button", "text-button", t("Open original PDF"));
    original.onclick = () => openOriginal(report);
    const remove = make("button", "text-button remove", t("Remove"));
    remove.onclick = async () => {
      if (!window.confirm(t("Remove this PDF and its imported data from SweetBot?"))) return;
      try {
        await library("delete", report.id);
        state.reports = state.reports.filter((item) => item.id !== report.id);
        state.end = Math.min(latestEnd(), Math.max(earliestStart(), state.end));
        notice("Report removed.");
        render();
      } catch {
        notice("The report could not be removed from browser storage.", true);
      }
    };
    actions.append(view, original, remove);
    card.append(actions);
    return card;
  });
  if (!cards.length) {
    const empty = make("article", "panel report-card");
    empty.append(make("h2", "", t("No reports imported")), make("p", "", t("Choose a CareLink PDF to start your own glucose history.")));
    cards.push(empty);
  }
  $("reports-list").replaceChildren(...cards);
}

function render() {
  if (state.view === "reports") renderReports();
  else if (state.view === "meals") renderMeals();
  else if (state.view === "overview") renderOverview();
}

function paintChart() {
  const canvas = $("chart");
  const graph = state.graph;
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  if (!width || !height || !graph) return;
  const ratio = Math.min(devicePixelRatio || 1, 2);
  if (canvas.width !== Math.round(width * ratio) || canvas.height !== Math.round(height * ratio)) {
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
  }
  const ctx = canvas.getContext("2d");
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  ctx.clearRect(0, 0, width, height);
  const left = 38;
  const right = width - 14;
  const top = 13;
  const bottom = height - 48;
  const maxValue = Math.max(240, ...graph.points.map(({ value }) => value));
  const upper = 60 * Math.ceil(maxValue / 60);
  const y = (value) => bottom - (value - 40) / (upper - 40) * (bottom - top);
  const x = (time) => left + (time - graph.start) / (graph.end - graph.start) * (right - left);
  state.chartWidth = width;
  state.chartCoordinates = { left, right, x, y, top, bottom };

  ctx.fillStyle = "#eaf6ef";
  ctx.fillRect(left, y(180), right - left, y(70) - y(180));
  ctx.font = '12px "Avenir Next", system-ui, sans-serif';
  ctx.textBaseline = "middle";
  ctx.textAlign = "right";
  for (const tick of [70, 120, 180, 240, 300, 360, 420].filter((value) => value <= upper)) {
    const level = y(tick);
    ctx.strokeStyle = tick === 70 || tick === 180 ? "#cde4d7" : "#e7eeea";
    ctx.beginPath();
    ctx.moveTo(left, level);
    ctx.lineTo(right, level);
    ctx.stroke();
    ctx.fillStyle = "#52675d";
    ctx.fillText(tick, left - 7, level);
  }
  ctx.textAlign = "center";
  const hours = (graph.end - graph.start) / MINUTE / 60;
  const step = hours < 4 ? .5 : hours <= 24 ? (width < 475 ? 6 : 4)
    : Math.max(24, 24 * Math.ceil(hours / 24 / (width < 475 ? 5 : 9)));
  for (let hour = 0; hour < hours; hour += step) {
    const time = graph.start + hour * 60 * MINUTE;
    const position = x(time);
    ctx.strokeStyle = "#e8eeeb";
    ctx.beginPath();
    ctx.moveTo(position, top);
    ctx.lineTo(position, bottom + 20);
    ctx.stroke();
    ctx.fillStyle = "#52675d";
    ctx.fillText(dateFormat(hours <= 24 ? "clock" : "day", time), position, height - 10);
  }

  ctx.save();
  ctx.beginPath();
  ctx.rect(left, top, right - left, bottom - top + 1);
  ctx.clip();
  ctx.lineWidth = hours < 48 ? 2 : 1.55;
  ctx.strokeStyle = "#087a5c";
  ctx.lineJoin = "round";
  ctx.lineCap = "round";
  for (const segment of graph.segments) {
    ctx.beginPath();
    ctx.moveTo(x(segment[0].time), y(segment[0].value));
    if (segment.length === 1) ctx.lineTo(x(segment[0].time) + .2, y(segment[0].value));
    for (const point of segment.slice(1)) ctx.lineTo(x(point.time), y(point.value));
    ctx.stroke();
  }
  ctx.restore();

  const pixels = new Set();
  for (const event of graph.events) {
    const position = x(event.time);
    const key = `${Math.round(position)}${event.kind}`;
    if (pixels.has(key)) continue;
    pixels.add(key);
    ctx.fillStyle = event.kind === "carb" ? "#ad5b1b" : "#6951a1";
    ctx.beginPath();
    ctx.arc(position, bottom + (event.kind === "carb" ? 8 : 17), hours > 168 ? 2 : 2.8, 0, Math.PI * 2);
    ctx.fill();
  }

  const active = graph.points[state.cursor];
  if (active) {
    const position = x(active.time);
    ctx.strokeStyle = "#82978d";
    ctx.setLineDash([3, 4]);
    ctx.beginPath();
    ctx.moveTo(position, top);
    ctx.lineTo(position, bottom + 19);
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = "#087a5c";
    ctx.strokeStyle = "white";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.arc(position, y(active.value), 5, 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();
  }
}

function clearCursor() {
  state.cursor = -1;
  $("chart-tooltip").hidden = true;
  paintChart();
}

function showPoint(index) {
  const graph = state.graph;
  if (!graph?.points.length) return;
  state.cursor = Math.min(graph.points.length - 1, Math.max(0, index));
  paintChart();
  const { x, y } = state.chartCoordinates;
  const point = graph.points[state.cursor];
  const tooltip = $("chart-tooltip");
  const nearby = graph.events.filter((event) => Math.abs(event.time - point.time) <= 5 * MINUTE).slice(0, 4);
  tooltip.textContent = [
    `${pointTime(point.time)} · ${point.page ? "≈" : ""}${point.value} ${t("mg/dL")}`,
    ...nearby.map(eventNutrition),
    point.page && pdfPage(point.page),
  ].filter(Boolean).join("\n");
  tooltip.hidden = false;
  tooltip.style.left = `${Math.max(2, Math.min(state.chartWidth - tooltip.offsetWidth - 4, x(point.time) + 10))}px`;
  tooltip.style.top = `${Math.max(2, y(point.value) - tooltip.offsetHeight - 9)}px`;
}

function inspectPointer(event) {
  const graph = state.graph;
  const { left, right } = state.chartCoordinates || {};
  const position = event.clientX - $("chart").getBoundingClientRect().left;
  if (!graph?.points.length || !right || position < left || position > right) {
    clearCursor();
    return;
  }
  const time = graph.start + (position - left) / (right - left) * (graph.end - graph.start);
  let low = 0;
  let high = graph.points.length - 1;
  while (low < high) {
    const middle = Math.floor((low + high) / 2);
    if (graph.points[middle].time < time) low = middle + 1;
    else high = middle;
  }
  if (low > 0 && Math.abs(graph.points[low - 1].time - time) < Math.abs(graph.points[low].time - time)) low--;
  const threshold = graph.end - graph.start > DAY ? 30 * MINUTE : 18 * MINUTE;
  if (Math.abs(graph.points[low].time - time) > threshold) clearCursor();
  else showPoint(low);
}

function navigateTo(view) {
  if (location.hash !== `#${view}`) location.hash = `#${view}`;
  else showView();
}

setIcons();
showView();
window.addEventListener("hashchange", showView);
for (const button of document.querySelectorAll("[data-view]")) button.onclick = () => navigateTo(button.dataset.view);
$("view-reports").onclick = () => navigateTo("reports");
$("previous").onclick = () => {
  state.end = Math.max(earliestStart(), state.end - state.range * DAY);
  renderOverview();
};
$("next").onclick = () => {
  state.end = Math.min(latestEnd(), state.end + state.range * DAY);
  renderOverview();
};
for (const button of document.querySelectorAll("[data-range]")) {
  button.onclick = () => { state.range = Number(button.dataset.range); renderOverview(); };
}
$("import-button").onclick = () => $("pdf-input").click();
$("pdf-input").onchange = () => importPdf($("pdf-input").files[0]);
$("chart").onpointermove = inspectPointer;
$("chart").onpointerdown = inspectPointer;
$("chart").onpointerleave = clearCursor;
$("chart").onblur = clearCursor;
$("chart").onfocus = () => { if (state.cursor < 0) showPoint(0); };
$("chart").onkeydown = (event) => {
  if (!["ArrowLeft", "ArrowRight", "Home", "End", "Escape"].includes(event.key)) return;
  event.preventDefault();
  if (event.key === "Escape") clearCursor();
  else if (event.key === "Home") showPoint(0);
  else if (event.key === "End") showPoint(state.graph.points.length - 1);
  else showPoint(state.cursor + (event.key === "ArrowRight" ? 1 : -1));
};
new ResizeObserver(() => {
  if (state.cursor >= 0 && $("chart").clientWidth) showPoint(state.cursor);
  else paintChart();
  renderMealMarkers();
}).observe($("plot"));

Promise.all([library("getAll"), library("getAll", undefined, "meals")]).then(([reports, meals]) => {
  state.reports = reports;
  state.meals = meals;
  state.end = latestEnd();
  render();
}).catch((error) => notice(error.message === STORAGE_BLOCKED ? STORAGE_BLOCKED : "The local library could not be opened.", true));

function localMinute() {
  const now = new Date();
  return new Date(now.getTime() - now.getTimezoneOffset() * MINUTE).toISOString().slice(0, 16);
}

function mealLink(meal, marker) {
  const button = make("button", marker ? "meal-marker" : "meal-chip", marker ? "" : meal.name);
  if (!marker) button.dir = "auto";
  const description = `${meal.name} · ${pointTime(reportStamp(meal.at))}`;
  button.type = "button";
  if (!marker || !meal.photo) button.title = description;
  if (marker) button.setAttribute("aria-label", description);
  button.onclick = () => {
    state.revealMealId = meal.id;
    navigateTo("meals");
  };
  return button;
}

function renderMealMarkers() {
  const layer = $("chart-meals");
  hideMarkerPhoto();
  layer.replaceChildren();
  if (!$("chart").clientWidth || !state.chartCoordinates) return;
  const { x, bottom } = state.chartCoordinates;
  let previous = -Infinity;
  for (const meal of state.graph.meals) {
    const position = x(reportStamp(meal.at));
    if (position - previous < 18) continue;
    const button = mealLink(meal, true);
    button.style.left = `${position}px`;
    button.style.top = `${bottom - 12}px`;
    if (meal.photo) {
      button.onpointerenter = (event) => {
        if (event.pointerType !== "touch") showMarkerPhoto(button, meal);
      };
      button.onpointerleave = () => {
        if (!button.matches(":focus-visible")) hideMarkerPhoto(button);
      };
      button.onfocus = () => {
        if (button.matches(":focus-visible")) showMarkerPhoto(button, meal);
      };
      button.onblur = () => {
        if (!button.matches(":hover")) hideMarkerPhoto(button);
      };
      button.onkeydown = (event) => {
        if (event.key === "Escape") hideMarkerPhoto(button);
      };
    }
    layer.append(button);
    previous = position;
  }
}

function showMarkerPhoto(button, meal) {
  if (previewedMarker === button) return;
  hideMarkerPhoto();
  clearCursor();
  const preview = $("marker-preview");
  const photo = $("marker-photo");
  previewedMarker = button;
  markerPhotoUrl = URL.createObjectURL(attachmentBlob(meal.photo));
  photo.src = markerPhotoUrl;
  $("marker-name").textContent = meal.name;
  preview.hidden = false;
  const left = Math.max(4, Math.min(button.offsetLeft - preview.offsetWidth / 2,
    $("plot").clientWidth - preview.offsetWidth - 4));
  preview.style.left = `${left}px`;
  preview.style.bottom = `${$("plot").clientHeight - button.offsetTop + 5}px`;
}

function hideMarkerPhoto(button) {
  if (!previewedMarker || (button && button !== previewedMarker)) return;
  $("marker-preview").hidden = true;
  $("marker-photo").removeAttribute("src");
  URL.revokeObjectURL(markerPhotoUrl);
  markerPhotoUrl = null;
  previewedMarker = null;
}

function renderMeals() {
  for (const url of photoUrls.splice(0)) URL.revokeObjectURL(url);
  const ordered = [...state.meals].sort((a, b) => b.at.localeCompare(a.at) || b.updatedAt - a.updatedAt);
  $("meals-list").replaceChildren();
  let currentDate;
  for (const meal of ordered) {
    const date = meal.at.slice(0, 10);
    if (currentDate !== date) {
      $("meals-list").append(make("h2", "meal-date", dateFormat("full", stamp(date))));
      currentDate = date;
    }
    const card = make("article", "panel meal-card");
    card.id = `meal-${meal.id}`;
    card.tabIndex = -1;
    if (meal.photo) {
      const photo = make("img", "meal-thumb");
      photo.src = URL.createObjectURL(attachmentBlob(meal.photo));
      photo.alt = meal.name;
      photo.loading = "lazy";
      photoUrls.push(photo.src);
      card.append(photo);
    }
    const content = make("div", "meal-content");
    const title = make("h3", "", meal.name);
    title.dir = "auto";
    const metadata = make("p", "meal-time", t("Ate at {time}", { time: dateFormat("clock", reportStamp(meal.at)) }));
    if (meal.capturedAt) metadata.textContent += " · " + t("Photo taken {time}", { time: pointTime(reportStamp(meal.capturedAt)) });
    content.append(title, metadata);
    if (meal.ingredients) {
      const ingredients = make("p", "meal-ingredients", meal.ingredients);
      ingredients.dir = "auto";
      content.append(ingredients);
    }
    const nutrition = make("div", "meal-nutrition");
    for (const key of nutritionKeys) {
      if (meal[key] != null) nutrition.append(make("span", "", macroText(meal[key], key)));
    }
    if (nutrition.childElementCount) content.append(nutrition);
    const actions = make("div", "meal-actions");
    const glucose = make("button", "text-button", t("View glucose"));
    glucose.onclick = () => { state.focusMealId = meal.id; navigateTo("overview"); };
    const edit = make("button", "text-button", t("Edit"));
    edit.onclick = () => openMealEditor(meal);
    const remove = make("button", "text-button remove", t("Remove"));
    remove.onclick = () => removeMeal(meal);
    actions.append(glucose, edit, remove);
    content.append(actions);
    card.append(content);
    $("meals-list").append(card);
  }
  if (!ordered.length) {
    const empty = make("div", "panel meals-empty");
    const icon = make("span", "metric-icon");
    icon.dataset.icon = "meal";
    empty.append(icon, make("h2", "", t("No meals logged yet")), make("p", "", t("Add a meal with its time and an optional photo.")));
    $("meals-list").append(empty);
    setIcons(empty);
  }
  const revealed = state.revealMealId && $(`meal-${state.revealMealId}`);
  state.revealMealId = null;
  if (revealed) {
    revealed.focus({ preventScroll: true });
    revealed.scrollIntoView({ block: "nearest" });
  }
}

async function removeMeal(meal) {
  if (!window.confirm(t("Remove “{meal}” and its photo from meal history?", { meal: meal.name }))) return;
  try {
    await library("delete", meal.id, "meals");
    state.meals = state.meals.filter(({ id }) => id !== meal.id);
    state.end = Math.min(latestEnd(), Math.max(earliestStart(), state.end));
    notice("Meal removed.");
    renderMeals();
  } catch {
    notice("The meal could not be removed from browser storage.", true);
  }
}

function renderPhoto() {
  if (previewUrl) URL.revokeObjectURL(previewUrl);
  previewUrl = mealDraft.photo ? URL.createObjectURL(mealDraft.photo) : null;
  $("meal-preview").hidden = !previewUrl;
  $("remove-photo").hidden = !previewUrl;
  if (previewUrl) $("meal-preview").src = previewUrl;
  else $("meal-preview").removeAttribute("src");
  const capturedAt = mealDraft.capturedAt;
  setLocalized($("meal-photo-meta"), capturedAt ? () => t("Photo taken {time}", { time: pointTime(reportStamp(capturedAt)) })
    : mealDraft.photo ? "Photo attached" : "Optional");
}

function openMealEditor(meal, suggested) {
  const form = $("meal-form");
  form.reset();
  const entry = meal ?? suggested;
  const at = entry?.at ?? localMinute();
  mealDraft = { id: meal?.id, photo: attachmentBlob(entry?.photo) ?? null, capturedAt: entry?.capturedAt ?? null, initialAt: at, atEdited: false };
  for (const key of ["name", "at", "ingredients", ...nutritionKeys]) form.elements[key].value = key === "at" ? at : entry?.[key] ?? "";
  setLocalized($("meal-editor-title"), meal ? "Edit meal" : "Add meal");
  $("meal-form-error").hidden = true;
  renderPhoto();
  $("meal-editor").showModal();
  form.elements.name.focus();
}

function showMealFormError(message) {
  setLocalized($("meal-form-error"), message);
  $("meal-form-error").hidden = false;
}

function exifDate(view, base, end) {
  if (base + 8 > end) return null;
  const order = view.getUint16(base);
  if (order !== 0x4949 && order !== 0x4d4d) return null;
  const little = order === 0x4949;
  const read16 = (offset) => view.getUint16(offset, little);
  const read32 = (offset) => view.getUint32(offset, little);
  if (read16(base + 2) !== 42) return null;
  function findTag(offset, tag) {
    if (offset < base || offset + 2 > end) return null;
    const count = read16(offset);
    if (offset + 2 + count * 12 > end) return null;
    for (let i = 0; i < count; i++) {
      const item = offset + 2 + i * 12;
      if (read16(item) === tag) return item;
    }
    return null;
  }
  const primary = base + read32(base + 4);
  const pointer = findTag(primary, 0x8769);
  if (pointer === null) return null;
  const time = findTag(base + read32(pointer + 8), 0x9003);
  if (time === null || read16(time + 2) !== 2 || read32(time + 4) < 19) return null;
  const text = base + read32(time + 8);
  if (text + 19 > end) return null;
  const value = new TextDecoder().decode(new Uint8Array(view.buffer, text, 19));
  const date = /^(\d{4}):(\d{2}):(\d{2}) (\d{2}:\d{2}):\d{2}$/.exec(value);
  if (!date) return null;
  const minute = `${date[1]}-${date[2]}-${date[3]}T${date[4]}`;
  const parsed = reportStamp(minute);
  return Number.isFinite(parsed) && new Date(parsed).toISOString().startsWith(minute) ? minute : null;
}

async function photoCaptureTime(file) {
  if (file.type !== "image/jpeg") return null;
  const bytes = await file.slice(0, 512 * 1024).arrayBuffer();
  const view = new DataView(bytes);
  if (view.byteLength < 2 || view.getUint16(0) !== 0xffd8) return null;
  let start = 2;
  while (start + 4 <= view.byteLength && view.getUint8(start) === 0xff) {
    const marker = view.getUint8(start + 1);
    if (marker === 0xda || marker === 0xd9) break;
    const size = view.getUint16(start + 2);
    const end = start + 2 + size;
    if (size < 2 || end > view.byteLength) break;
    if (marker === 0xe1 && size >= 8 && view.getUint32(start + 4) === 0x45786966 && view.getUint16(start + 8) === 0) {
      return exifDate(view, start + 10, end);
    }
    start = end;
  }
  return null;
}

async function attachMealPhoto(input) {
  const file = input.files[0];
  input.value = "";
  if (!file) return;
  const draft = mealDraft;
  const pending = Symbol();
  draft.pending = pending;
  $("save-meal").disabled = true;
  $("meal-form-error").hidden = true;
  const url = URL.createObjectURL(file);
  try {
    if (!/^image\/(jpeg|png|webp|avif|heic|heif|gif)$/.test(file.type) || file.size > 20 * 1024 * 1024) {
      throw new Error("Choose a photo under 20 MB, such as a JPEG or PNG.");
    }
    const image = new Image();
    image.src = url;
    await image.decode().catch(() => { throw new Error("This browser couldn’t open the photo. Try a JPEG or PNG."); });
    const capturedAt = await photoCaptureTime(file);
    if (mealDraft !== draft || draft.pending !== pending) return;
    draft.photo = file;
    draft.capturedAt = capturedAt;
    if (capturedAt && !draft.id && !draft.atEdited) $("meal-form").elements.at.value = capturedAt;
    renderPhoto();
  } catch (error) {
    if (mealDraft === draft && draft.pending === pending) showMealFormError(error.message);
  } finally {
    URL.revokeObjectURL(url);
    if (mealDraft === draft && draft.pending === pending) {
      draft.pending = null;
      $("save-meal").disabled = false;
    }
  }
}

async function saveMeal(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const draft = mealDraft;
  if (draft.pending || draft.saving) return;
  const name = form.elements.name.value.trim();
  const at = form.elements.at.value;
  if (!name || !Number.isFinite(reportStamp(at))) {
    showMealFormError("Enter a meal name and a valid meal time.");
    return;
  }
  const meal = {
    id: draft.id || crypto.randomUUID(), name, at, ingredients: form.elements.ingredients.value.trim(),
    photo: null, capturedAt: draft.capturedAt, updatedAt: Date.now(),
  };
  for (const key of nutritionKeys) meal[key] = form.elements[key].value === "" ? null : Number(form.elements[key].value);
  draft.saving = true;
  $("save-meal").disabled = $("close-meal").disabled = true;
  try {
    if (draft.photo) meal.photo = await storedAttachment(draft.photo);
    await library("put", meal, "meals");
    state.meals = state.meals.filter(({ id }) => id !== meal.id).concat(meal);
    state.end = Math.min(latestEnd(), Math.max(earliestStart(), state.end));
    $("meal-editor").close();
    state.revealMealId = meal.id;
    renderMeals();
    notice(draft.id ? "Meal updated." : "Meal saved.");
  } catch {
    showMealFormError("SweetBot couldn’t save the meal in this browser. Try a smaller photo or check browser storage.");
  } finally {
    draft.saving = false;
    $("save-meal").disabled = $("close-meal").disabled = false;
  }
}

$("add-meal").onclick = () => openMealEditor();
$("close-meal").onclick = () => $("meal-editor").close();
$("meal-editor").oncancel = (event) => { if (mealDraft?.saving) event.preventDefault(); };
$("meal-editor").onclose = () => {
  mealDraft = null;
  if (previewUrl) URL.revokeObjectURL(previewUrl);
  previewUrl = null;
  $("meal-preview").removeAttribute("src");
  $("save-meal").disabled = false;
};
$("meal-form").onsubmit = saveMeal;
$("meal-form").elements.at.oninput = () => { mealDraft.atEdited = true; };
for (const id of ["meal-photo", "meal-camera"]) $(id).onchange = () => attachMealPhoto($(id));
$("remove-photo").onclick = () => {
  mealDraft.pending = null;
  $("save-meal").disabled = false;
  mealDraft.photo = mealDraft.capturedAt = null;
  if (!mealDraft.id && !mealDraft.atEdited) $("meal-form").elements.at.value = mealDraft.initialAt;
  renderPhoto();
};

const profileForm = $("profile-form");
const profileFields = [...profileForm.querySelectorAll("input, textarea")];
const editedProfileFields = new Set();
const saveProfileButton = $("save-profile");
const profileStatus = $("profile-status");
const retryProfileButton = $("retry-profile");

async function loadProfile() {
  saveProfileButton.disabled = true;
  retryProfileButton.hidden = true;
  setLocalized(profileStatus, "Opening browser storage…");
  try {
    const [saved] = await library("getAll", undefined, "profile");
    for (const input of profileFields) {
      if (!editedProfileFields.has(input.name)) input.value = saved?.[input.name] ?? "";
    }
    setLocalized(profileStatus, "");
    saveProfileButton.disabled = false;
  } catch (error) {
    setLocalized(profileStatus, error.message === STORAGE_BLOCKED
      ? STORAGE_BLOCKED : "SweetBot couldn’t open your local profile.");
    retryProfileButton.hidden = false;
  }
}

profileForm.addEventListener("input", (event) => {
  if (event.target.name) editedProfileFields.add(event.target.name);
});

profileForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (saveProfileButton.disabled) return;
  const profile = { id: "personal" };
  for (const input of profileFields) {
    profile[input.name] = input.type === "number"
      ? (input.value === "" ? null : input.valueAsNumber) : input.value.trim();
  }
  saveProfileButton.disabled = true;
  setLocalized(profileStatus, "Saving profile…");
  try {
    await library("put", profile, "profile");
    setLocalized(profileStatus, "Profile saved on this device.");
  } catch (error) {
    setLocalized(profileStatus, error.message === STORAGE_BLOCKED
      ? STORAGE_BLOCKED : "SweetBot couldn’t save this profile. Your entries are still here.");
  } finally {
    saveProfileButton.disabled = false;
  }
});

retryProfileButton.onclick = loadProfile;
loadProfile();
document.addEventListener("sweetbot-language-change", showView);
