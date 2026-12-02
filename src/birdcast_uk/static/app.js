const FALLBACK_BOUNDS = {west: -11.5, east: 4.5, south: 46.5, north: 61.5};
const PALETTE = ["#101817", "#16484a", "#43887a", "#9fc57a", "#e5d17c", "#f2b863", "#e47b52", "#b94135"];
const PALETTE_POSITIONS = [0, .18, .38, .58, .75, .90, .95, 1];
const COLOUR_SCHEMES = {
  robin: {label: "Robin passage", palette: PALETTE, positions: PALETTE_POSITIONS},
  night: {label: "Night-flight", palette: ["#070917", "#151d41", "#294f7a", "#4b82a8", "#76aec6", "#b7d6d4", "#edf0ce"], positions: [0, .16, .34, .52, .70, .86, 1]},
  atlantic: {label: "Atlantic blue", palette: ["#061824", "#0a3856", "#11658a", "#1e91ad", "#50b9c6", "#9bd9d5", "#e4f2df"], positions: [0, .16, .34, .52, .70, .86, 1]},
  thermal: {label: "Thermal migration", palette: ["#1a1110", "#593126", "#9d4830", "#d46d3b", "#eea851", "#f4d98a", "#fff6d4"], positions: [0, .16, .34, .52, .70, .86, 1]},
  scientific: {label: "Viridis", palette: ["#440154", "#482878", "#3e4989", "#31688e", "#26828e", "#1f9e89", "#35b779", "#6ece58", "#b5de2b", "#fde725"], positions: [0, .11, .22, .33, .44, .56, .67, .78, .89, 1]},
};

const state = {
  base: "../",
  dataset: "original",
  datasets: {},
  historical: null,
  model: null,
  europe: null,
  europePageUrl: "/europe-bird-maps/",
  boundary: null,
  yearPayload: null,
  modelDayPayload: null,
  modelDayKey: null,
  view: "observed",
  dates: {observed: null, modelled: null},
  date: null,
  hour: 0,
  pulse: "lp",
  metric: "vid",
  modelMetric: "mtr_birds_km_h",
  colourScheme: "robin",
  showArrows: true,
  showSupport: false,
  visibleRows: [],
  statusRows: [],
  modelFrame: null,
  points: [],
  animation: null,
  animationGeneration: 0,
  mapView: {zoom: 1, panX: 0, panY: 0},
  mapDrag: null,
  mapWasDragged: false,
  selectedRadar: null,
  vptsObjectUrlTemplate: "",
  archiveComparisonIndex: null,
  loadGeneration: 0,
};

const MTR_CUTOFF_BIRDS_KM_H = 10;

(async function initialise() {
  // This independent report measures data dates, not the hourly web build time.
  (async function monitorPublicationFreshness() {
    await refreshPublicationFreshness();
    window.setTimeout(monitorPublicationFreshness, 5 * 60 * 1000);
  })();
  const config = await fetchJson("config.json", {data_base_url: "../"});
  state.base = (config.data_base_url || "../").replace(/\/$/, "");
  state.vptsObjectUrlTemplate = config.vpts_object_url_template || "https://ncas-radar-o.s3-ext.jc.rl.ac.uk/uk-wsr-visualizer-public/ukmo-nimrod/vpts/current_ci_le4_range5_35km/{radar}/{yyyy}/{yyyymmdd}_{pulse}_vpts.csv";
  state.europePageUrl = config.europe_page_url || "/europe-bird-maps/";
  const comparisonIndexUrl = config.archive_comparison_index_url || "";
  const [historical, model, europe, archiveComparisonIndex, mixtureHistorical, mixtureModel] = await Promise.all([
    fetchJson(`${state.base}/latest/historical.json`, null),
    fetchJson(`${state.base}/latest/gam-era5.json`, null),
    fetchJson(config.europe_manifest_url || "", null),
    fetchJson(comparisonIndexUrl, null),
    fetchJson(`${state.base}/latest/historical-mixture.json`, null),
    fetchJson(`${state.base}/latest/gam-era5-mixture.json`, null),
  ]);
  state.historical = historical && historical.data_available ? historical : null;
  state.model = model && model.data_available ? model : null;
  state.datasets = {original: {historical: state.historical, model: state.model},
    "mixture-default": {historical: mixtureHistorical?.data_available ? mixtureHistorical : null,
      model: mixtureModel?.data_available ? mixtureModel : null}};
  const query = new URLSearchParams(window.location.search);
  state.dataset = query.get("dataset") === "mixture-default" ? "mixture-default" : "original";
  Object.assign(state, state.datasets[state.dataset]);
  refreshPublicationFreshness();
  if (query.get("date")?.match(/^\d{4}-\d{2}-\d{2}$/)) state.dates.observed = query.get("date");
  state.europe = europe && europe.data_available && ["published", "published-relative-research-product"].includes(europe.release_status) ? europe : null;
  state.archiveComparisonIndex = archiveComparisonIndex;
  if (!Object.values(state.datasets).some(item => item.historical || item.model) && !state.europe) {
    showUnavailable();
    setViewAvailability();
    setDataControlsDisabled(true);
    return;
  }
  if (!state.historical && state.dataset === "original") state.view = state.model ? "modelled" : "europe";
  const boundaryPath = (state.historical && state.historical.assets && state.historical.assets.boundary)
    || (state.model && state.model.assets && state.model.assets.boundary);
  state.boundary = await fetchJson("regional-boundaries.geojson", null)
    || await fetchJson(assetUrl(boundaryPath), null);
  state.pulse = (state.historical && state.historical.default_pulse) || "lp";
  configureControls();
  setViewAvailability();
  if (state.view !== "europe") {
    setRangeForView();
    await loadCurrentData();
  }
  render();
  window.addEventListener("resize", drawMap);
  const canvas = document.getElementById("mapCanvas");
  canvas.addEventListener("pointerdown", beginMapDrag);
  canvas.addEventListener("pointermove", handleMapPointerMove);
  canvas.addEventListener("pointerup", endMapDrag);
  canvas.addEventListener("pointercancel", endMapDrag);
  canvas.addEventListener("wheel", zoomMapWithWheel, {passive: false});
  canvas.addEventListener("pointerleave", hideRadarTooltip);
  canvas.addEventListener("click", (event) => {
    if (!state.mapWasDragged) selectRadarAtPoint(event);
    state.mapWasDragged = false;
  });
  document.getElementById("zoomInButton").addEventListener("click", () => zoomMap(1.35));
  document.getElementById("zoomOutButton").addEventListener("click", () => zoomMap(1 / 1.35));
  document.getElementById("resetMapButton").addEventListener("click", resetMapView);
})();

async function fetchJson(url, fallback) {
  if (!url) return fallback;
  try {
    const response = await fetch(url, {cache: "no-store"});
    if (!response.ok) throw new Error(`${response.status} ${response.statusText}`);
    return await response.json();
  } catch (_) {
    return fallback;
  }
}

async function refreshPublicationFreshness() {
  const node = document.getElementById("publicationFreshness");
  if (!node) return;
  if (state.dataset === "mixture-default") {
    node.dataset.state = "warning";
    node.textContent = `Mixture observations through ${state.historical?.latest_date || "not published"}; modelled migration through ${state.model?.latest_time_utc?.slice(0, 10) || "not published"}. Research preview; retrospective data, not a live forecast.`;
    return;
  }
  const report = await fetchJson("freshness.json", null);
  if (state.dataset !== "original") return;
  const checked = report && Date.parse(report.checked_at_utc);
  const age = Date.now() - checked;
  if (!report || !Number.isFinite(checked) || age > 3 * 60 * 60 * 1000 || age < -300000) {
    node.dataset.state = "warning";
    node.textContent = "Published-data freshness is unverified: the monitoring report is missing or overdue.";
    return;
  }
  const gaps = report.observation_source_gaps || [];
  const missingRadarDays = new Set(gaps.map(row => `${row.radar}/${row.date}`)).size;
  node.dataset.state = report.ok && !missingRadarDays ? "ok" : "warning";
  const dates = report.published_through
    ? `Observations through ${report.published_through}; modelled migration through ${String(report.model_through || "unverified").slice(0, 10)}. `
    : "";
  node.textContent = dates + (report.ok
    ? "Hourly retrospective updates checked; source data arrive several days later. Not a live forecast."
    : `Publication needs attention: ${(report.alerts || ["verification failed"]).join(" ")}`)
    + (missingRadarDays ? ` Known source gaps: ${missingRadarDays} radar-days in the recent source window; missing measurements are not zeros.` : "")
    + (report.waiting_for_weather ? " Waiting for the next complete weather day." : "");
}

function assetUrl(path) {
  if (!path) return "";
  return path.startsWith("http") ? path : `${state.base}/${path.replace(/^\//, "")}`;
}

function finiteNumber(value) {
  if (value === null || value === undefined) return null;
  if (typeof value === "string" && !value.trim()) return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function activeManifest() {
  return state.view === "modelled" ? state.model : state.historical;
}

function setViewAvailability() {
  document.querySelectorAll(".view-tabs button").forEach((button) => {
    const available = button.dataset.view === "modelled"
      ? Boolean(state.model)
      : button.dataset.view === "europe"
        ? Boolean(state.europe)
        : Boolean(state.historical);
    button.disabled = !available;
    button.title = available ? "" : `${button.textContent.trim()} are not published`;
    button.setAttribute("aria-disabled", String(!available));
  });
}

function setDataControlsDisabled(disabled) {
  document.querySelectorAll(".control-bar input, .control-bar select, .control-bar button, .timeline input, .timeline button, .map-controls button")
    .forEach((control) => { control.disabled = disabled; });
}

function setRangeForView() {
  const manifest = activeManifest();
  if (!manifest) return;
  const first = state.view === "modelled" ? manifest.first_time_utc.slice(0, 10) : manifest.first_date;
  const latest = state.view === "modelled" ? manifest.latest_time_utc.slice(0, 10) : manifest.latest_date;
  const saved = state.dates[state.view];
  state.date = saved || latest;
  state.dates[state.view] = state.date;
  const input = document.getElementById("dateInput");
  input.min = first;
  input.max = latest;
  input.value = state.date;
}

async function fetchYearPayload(year) {
  const dailyByYear = state.historical && state.historical.assets && state.historical.assets.daily_by_year;
  const path = dailyByYear && dailyByYear[String(year)];
  return path ? await fetchJson(assetUrl(path), {year, rows: []}) : {year, rows: []};
}

async function fetchModelDayPayload(date, pulse) {
  const assets = state.model && state.model.assets && state.model.assets[pulse];
  const path = assets && assets[date];
  return path ? await fetchJson(assetUrl(path), {frames: []}) : {frames: []};
}

async function fetchHistoricalPayloadForDate(date) {
  const inHistoricalRange = state.historical
    && state.historical.first_date <= date
    && date <= state.historical.latest_date;
  return inHistoricalRange ? await fetchYearPayload(Number(date.slice(0, 4))) : {rows: []};
}

function modelDayKey(date = state.date, pulse = state.pulse) {
  return `${state.dataset}|${date || ""}|${pulse || ""}`;
}

function currentModelDayPayload() {
  return state.modelDayKey === modelDayKey() ? state.modelDayPayload : null;
}

function loadRequest() {
  return {
    generation: ++state.loadGeneration,
    dataset: state.dataset,
    view: state.view,
    date: state.date,
    pulse: state.pulse,
  };
}

function loadIsCurrent(request) {
  return request.dataset === state.dataset
    && request.generation === state.loadGeneration
    && request.view === state.view
    && request.date === state.date
    && request.pulse === state.pulse;
}

function invalidateLoads() {
  state.loadGeneration += 1;
}

async function loadCurrentData() {
  if (state.view === "europe" || !state.date) return false;
  const request = loadRequest();
  if (request.view === "modelled") {
    state.modelFrame = null;
    state.modelDayKey = null;
    const [modelDayPayload, yearPayload] = await Promise.all([
      fetchModelDayPayload(request.date, request.pulse),
      fetchHistoricalPayloadForDate(request.date),
    ]);
    if (!loadIsCurrent(request)) return false;
    state.modelDayPayload = modelDayPayload;
    state.modelDayKey = modelDayKey(request.date, request.pulse);
    state.yearPayload = yearPayload;
    const available = availableHours();
    state.hour = available.includes(state.hour) ? state.hour : (available[0] ?? 0);
    return true;
  }
  const yearPayload = await fetchYearPayload(Number(request.date.slice(0, 4)));
  if (!loadIsCurrent(request)) return false;
  state.yearPayload = yearPayload;
  return true;
}

function configureControls() {
  document.getElementById("datasetSelect").value = state.dataset;
  document.getElementById("datasetSelect").addEventListener("change", async (event) => {
    invalidateLoads();
    state.dataset = event.target.value;
    Object.assign(state, state.datasets[state.dataset]);
    state.yearPayload = null; state.modelDayPayload = null; state.modelDayKey = null;
    state.visibleRows = []; state.statusRows = []; state.modelFrame = null;
    state.dates[state.view] = state.date;
    setRangeForView(); setViewAvailability();
    updateDatasetUrl();
    refreshPublicationFreshness();
    await loadCurrentData(); render();
  });
  document.getElementById("latestDatasetDate").addEventListener("click", async () => {
    const manifest = activeManifest();
    if (!manifest) return;
    state.date = state.view === "modelled" ? manifest.latest_time_utc.slice(0, 10) : manifest.latest_date;
    state.dates[state.view] = state.date;
    setRangeForView(); await loadCurrentData(); render();
  });
  document.querySelectorAll(".view-tabs button").forEach((button) => {
    button.addEventListener("click", async () => {
      const next = button.dataset.view;
      if (next === state.view || button.disabled) return;
      state.dates[state.view] = state.date;
      state.view = next;
      stopAnimation();
      if (state.view === "europe") {
        invalidateLoads();
        render();
        return;
      }
      setRangeForView();
      if (await loadCurrentData()) render();
    });
  });
  const dateInput = document.getElementById("dateInput");
  dateInput.addEventListener("change", async () => {
    if (!dateInput.value) return;
    stopAnimation();
    state.date = dateInput.value;
    state.dates[state.view] = state.date;
    if (await loadCurrentData()) render();
  });
  bindSegment("pulseControl", "pulse", async () => {
    stopAnimation();
    return await loadCurrentData();
  });
  bindSegment("modelMetricControl", "modelMetric");
  document.getElementById("metricSelect").addEventListener("change", (event) => {
    state.metric = event.target.value;
    render();
  });
  document.getElementById("colourSchemeSelect").addEventListener("change", (event) => {
    state.colourScheme = event.target.value;
    render();
  });
  document.getElementById("hourInput").addEventListener("input", (event) => {
    state.hour = Number(event.target.value);
    render();
  });
  document.getElementById("arrowsToggle").addEventListener("change", (event) => {
    state.showArrows = event.target.checked;
    drawMap();
  });
  document.getElementById("supportToggle").addEventListener("change", (event) => {
    state.showSupport = event.target.checked;
    drawMap();
  });
  document.getElementById("playButton").addEventListener("click", toggleAnimation);
  document.getElementById("previousButton").addEventListener("click", async () => { await stepHour(-1); });
  document.getElementById("nextButton").addEventListener("click", async () => { await stepHour(1); });
  document.getElementById("resetButton").addEventListener("click", async () => {
    stopAnimation();
    const hours = availableHours();
    if (!hours.length) {
      await selectPublishedModelDate(availableModelDates(), 1);
      return;
    }
    state.hour = hours[0] ?? 0;
    render();
  });
}

function bindSegment(id, key, beforeRender) {
  document.getElementById(id).querySelectorAll("button").forEach((button) => {
    button.addEventListener("click", async () => {
      state[key] = button.dataset.value;
      const loaded = beforeRender ? await beforeRender() : true;
      if (loaded !== false) render();
    });
  });
}

function updateDatasetUrl() {
  const url = new URL(window.location.href);
  url.searchParams.set("dataset", state.dataset);
  if (state.date) url.searchParams.set("date", state.date);
  window.history.replaceState(null, "", url);
}

function renderDatasetStatus() {
  const node = document.getElementById("datasetStatus");
  const manifest = activeManifest();
  const validation = document.getElementById("mixtureValidationLink");
  if (validation) {
    validation.hidden = state.dataset !== "mixture-default" || state.view !== "modelled" || !manifest?.comparison;
    validation.href = assetUrl(manifest?.comparison);
  }
  if (!node) return;
  if (state.dataset === "original" || state.view === "europe") {
    node.textContent = "";
    document.getElementById("latestDatasetDate").hidden = true;
    return;
  }
  const label = state.view === "modelled" ? "Mixture-based model — research preview" : "Mixture-cleaned — bioRad defaults";
  if (!manifest) {
    node.textContent = `${label}: not yet published. Original remains available in the dataset selector.`;
    document.getElementById("latestDatasetDate").hidden = true;
    return;
  }
  const first = state.view === "modelled" ? manifest.first_time_utc.slice(0, 10) : manifest.first_date;
  const latest = state.view === "modelled" ? manifest.latest_time_utc.slice(0, 10) : manifest.latest_date;
  const outside = state.date < first || state.date > latest;
  document.getElementById("latestDatasetDate").hidden = !outside;
  node.textContent = `${label}. Published through ${latest}. ` +
    (outside ? "The selected date is unavailable. " : "") +
    (state.view === "modelled" ? "Experimental predictions; ERA5 is used in both the cleaned targets and the predictors. " + (manifest.limitations || []).join(" ") :
      "Defaults retain density where correction cannot be calculated. " + mixtureCoverageText(state.visibleRows));
}

function mixtureCoverageText(rows) {
  let corrected = 0, retained = 0, missing = 0;
  for (const row of rows) {
    corrected += finiteNumber(row.mixture_corrected) || 0;
    retained += finiteNumber(row.mixture_retained_uncorrected) || 0;
    missing += finiteNumber(row.mixture_missing) || 0;
  }
  const total = corrected + retained;
  return total ? `Correction calculated for ${(100 * corrected / total).toFixed(1)}% of contributing layers; ${formatInteger(retained)} retained without correction, ${formatInteger(missing)} missing.` : "No contributing layers on this date.";
}

function render() {
  const isEurope = state.view === "europe";
  const explorer = document.querySelector(".explorer");
  const europePanel = document.getElementById("europePanel");
  explorer.classList.toggle("europe-active", isEurope);
  europePanel.hidden = !isEurope;
  document.querySelectorAll(".map-stage, .timeline, .details, .crow-detail").forEach((element) => { element.hidden = isEurope; });
  updatePressedButtons(".view-tabs button", state.view);
  document.querySelectorAll(".model-control").forEach((element) => { element.hidden = state.view !== "modelled"; });
  document.querySelectorAll(".observed-control").forEach((element) => { element.hidden = state.view !== "observed"; });
  if (isEurope) {
    const frame = document.getElementById("europeFrame");
    if (!frame.getAttribute("src")) frame.src = state.europePageUrl;
    const relative = state.europe && state.europe.release_status === "published-relative-research-product";
    const badge = document.getElementById("statusBadge");
    badge.textContent = relative ? "European relative activity research product" : "European historical analysis";
    badge.className = "badge ok";
    document.getElementById("mapTitle").textContent = relative ? "European relative bird activity and observed flow" : "European historical bird migration analysis";
    document.getElementById("mapSummary").textContent = relative
      ? "European historical relative activity and observed flow are shown in the embedded analysis. Values are not an absolute cross-radar migration scale."
      : "European historical bird migration analysis is shown in the embedded panel.";
    document.getElementById("plotsSection").hidden = true;
    return;
  }
  if (!activeManifest()) {
    showUnavailable();
    document.getElementById("mapSubtitle").textContent = "The selected dataset has not been published.";
    document.getElementById("mapSummary").textContent = "The selected dataset is unavailable. Use the dataset selector to return to Original.";
    state.visibleRows = []; state.modelFrame = null; state.points = [];
    const canvas = document.getElementById("mapCanvas");
    canvas.getContext("2d").clearRect(0, 0, canvas.width, canvas.height);
    document.getElementById("networkValue").textContent = "Unavailable";
    document.getElementById("networkUnit").textContent = "Selected dataset has no published product";
    renderDatasetStatus(); updateDatasetUrl();
    return;
  }
  updatePressedButtons("#pulseControl button", state.pulse);
  updatePressedButtons("#modelMetricControl button", state.modelMetric);
  document.getElementById("colourSchemeSelect").value = state.colourScheme;
  document.getElementById("dateInput").value = state.date;
  document.getElementById("hourInput").value = state.hour;
  document.getElementById("hourValue").textContent = `${String(state.hour).padStart(2, "0")}:00`;
  const vectorsValidated = state.view !== "modelled" || state.pulse === "sp" || state.dataset === "mixture-default";
  const arrowsToggle = document.getElementById("arrowsToggle");
  arrowsToggle.disabled = !vectorsValidated;
  arrowsToggle.setAttribute("aria-disabled", String(!vectorsValidated));
  arrowsToggle.title = vectorsValidated ? "" : "LP vector transfer is not validated away from reporting radars";
  document.getElementById("arrowsLabel").textContent = state.dataset === "mixture-default" ? "Bird vectors (experimental)" : vectorsValidated ? "Bird vectors" : "Bird vectors (SP only)";
  document.getElementById("plotsSection").hidden = state.view === "modelled";
  if (state.view === "modelled") renderModelled(); else renderObserved();
  renderDatasetStatus(); updateDatasetUrl();
}

function updatePressedButtons(selector, activeValue) {
  document.querySelectorAll(selector).forEach((button) => {
    const value = button.dataset.view || button.dataset.value;
    const active = value === activeValue;
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", String(active));
  });
}

function renderObserved() {
  const rows = state.yearPayload && state.yearPayload.rows || [];
  state.visibleRows = aggregateObservedRows(rows.filter((row) => row.date === state.date && row.pulse === state.pulse));
  state.statusRows = state.visibleRows;
  state.modelFrame = null;
  const metric = observedMetric();
  const values = state.visibleRows.map((row) => finiteNumber(row[state.metric])).filter((value) => value !== null);
  const mean = values.length ? values.reduce((sum, value) => sum + value, 0) / values.length : null;
  document.getElementById("mapTitle").textContent = "Radar observations";
  document.getElementById("mapSubtitle").textContent = `${state.pulse.toUpperCase()} · all available hours · ${state.visibleRows.length} reporting radars`;
  document.getElementById("mapTimestamp").textContent = `${formatDate(state.date)} · local solar day`;
  document.getElementById("networkValue").textContent = mean === null ? "No observations" : metric.format(mean);
  document.getElementById("networkUnit").textContent = mean === null ? "Choose another date or pulse" : `${metric.meanLabel} across ${values.length} radar${values.length === 1 ? "" : "s"} with data`;
  document.getElementById("radarHeading").textContent = "Reporting radars";
  document.getElementById("mapResolution").textContent = "Radar-site aggregation · local solar day";
  document.getElementById("mapSummary").textContent = mean === null
    ? `${state.pulse.toUpperCase()} radar observations for ${formatDate(state.date)} have no value for ${metric.label}.`
    : `${state.pulse.toUpperCase()} radar observations for ${formatDate(state.date)}: ${metric.meanLabel.toLowerCase()} ${metric.format(mean)} across ${values.length} radar${values.length === 1 ? "" : "s"} with data.`;
  renderStatus();
  renderRadarList(metric);
  renderPlots((state.historical.assets && state.historical.assets.plots) || []);
  setLegend(activeScale(values), metric);
  drawMap();
  syncCrowRadarDetail();
}

function aggregateObservedRows(rows) {
  const byRadar = new Map();
  for (const row of rows) {
    const current = byRadar.get(row.radar) || {
      ...row,
      profiles: 0,
      _vidTotal: 0,
      _vidCount: 0,
      _heightTotal: 0,
      _heightProfiles: 0,
      _speedTotal: 0,
      _speedProfiles: 0,
      mixture_corrected: 0, mixture_retained_uncorrected: 0, mixture_missing: 0,
    };
    const parsedProfiles = finiteNumber(row.profiles);
    const profiles = parsedProfiles !== null && parsedProfiles > 0 ? parsedProfiles : 0;
    const vid = finiteNumber(row.vid);
    if (vid !== null) {
      current._vidTotal += vid;
      current._vidCount += 1;
    }
    current.profiles += profiles;
    for (const key of ["mixture_corrected", "mixture_retained_uncorrected", "mixture_missing"]) current[key] += finiteNumber(row[key]) || 0;
    for (const [metric, total, denominator] of [
      ["height_m", "_heightTotal", "_heightProfiles"],
      ["speed_ms", "_speedTotal", "_speedProfiles"],
    ]) {
      const value = finiteNumber(row[metric]);
      if (value !== null && profiles > 0) {
        current[total] += value * profiles;
        current[denominator] += profiles;
      }
    }
    byRadar.set(row.radar, current);
  }
  return [...byRadar.values()].map((row) => {
    const result = {
      ...row,
      vid: row._vidCount ? row._vidTotal : null,
      height_m: row._heightProfiles ? row._heightTotal / row._heightProfiles : null,
      speed_ms: row._speedProfiles ? row._speedTotal / row._speedProfiles : null,
    };
    for (const key of ["_vidTotal", "_vidCount", "_heightTotal", "_heightProfiles", "_speedTotal", "_speedProfiles"]) delete result[key];
    return result;
  });
}

function renderModelled() {
  const payload = currentModelDayPayload();
  const frames = payload && payload.frames || [];
  state.modelFrame = frames.find((frame) => new Date(frame.time_utc).getUTCHours() === state.hour) || null;
  const historicalRows = state.yearPayload && state.yearPayload.rows || [];
  state.statusRows = aggregateObservedRows(historicalRows.filter((row) => row.date === state.date && row.pulse === state.pulse));
  state.visibleRows = [];
  const metric = modelMetric();
  const cells = visibleModelCells(state.modelFrame && state.modelFrame.cells || []);
  const values = cells.map((cell) => finiteNumber(cell[state.modelMetric])).filter((value) => value !== null);
  const mean = values.length ? values.reduce((sum, value) => sum + value, 0) / values.length : null;
  document.getElementById("mapTitle").textContent = "Modelled migration";
  document.getElementById("mapSubtitle").textContent = state.modelFrame
    ? `Retrospective ERA5/ERA5T · ${state.pulse.toUpperCase()} · ${state.model.model_family.toUpperCase()}${state.model.rolling_update && state.date > state.model.rolling_update.evidence_window[1] ? " · frozen-model extension" : ""}`
    : `No historical frame published for ${String(state.hour).padStart(2, "0")}:00 UTC`;
  document.getElementById("mapTimestamp").textContent = `${formatDate(state.date)} · ${String(state.hour).padStart(2, "0")} UTC`;
  document.getElementById("networkValue").textContent = mean === null ? "No modelled frame" : metric.format(mean);
  document.getElementById("networkUnit").textContent = "Spatial mean across in-range ERA5 cells";
  document.getElementById("radarHeading").textContent = "Radar status";
  document.getElementById("mapResolution").textContent = (state.model.grid && state.model.grid.resolution) || "ERA5 native 0.25° · UTC";
  document.getElementById("mapSummary").textContent = mean === null
    ? `No ${state.pulse.toUpperCase()} modelled ${metric.label.toLowerCase()} frame is available for ${formatDate(state.date)} at ${String(state.hour).padStart(2, "0")}:00 UTC.`
    : `${state.pulse.toUpperCase()} modelled migration for ${formatDate(state.date)} at ${String(state.hour).padStart(2, "0")}:00 UTC: spatial mean ${metric.format(mean)} across in-range cells.`;
  renderStatus();
  renderRadarListForStatus();
  setLegend(activeScale(values), metric);
  drawMap();
  document.getElementById("crowDetailSection").hidden = true;
}

function visibleModelCells(cells) {
  return cells.filter((cell) => {
    const mtr = finiteNumber(cell.mtr_birds_km_h);
    return mtr !== null && mtr >= MTR_CUTOFF_BIRDS_KM_H;
  });
}

function observedMetric() {
  return {
    vid: {title: "Vertically integrated density", label: "VID passage index", units: "birds km⁻²", meanLabel: "Mean VID", format: (value) => `${value.toFixed(1)} birds km⁻²`},
    height_m: {title: "Mean flight height", label: "Mean flight height", units: "m", meanLabel: "Mean flight height", format: (value) => `${Math.round(value)} m`},
    speed_ms: {title: "Mean ground speed", label: "Mean ground speed", units: "m s⁻¹", meanLabel: "Mean ground speed", format: (value) => `${value.toFixed(1)} m s⁻¹`},
  }[state.metric];
}

function modelMetric() {
  return {
    mtr_birds_km_h: {title: "Migration traffic rate", label: "Migration traffic rate", units: "birds km⁻¹ h⁻¹", format: (value) => `${value.toFixed(1)} birds km⁻¹ h⁻¹`},
    vid_birds_per_km2: {title: "Vertically integrated density", label: "Vertically integrated density", units: "birds km⁻²", format: (value) => `${value.toFixed(1)} birds km⁻²`},
  }[state.modelMetric];
}

function activeScale(values) {
  const manifest = activeManifest();
  const key = state.view === "modelled" ? state.modelMetric : state.metric;
  const published = manifest && manifest.colour_scales && manifest.colour_scales[key];
  const scale = applyColourScheme(published || fallbackScale(values, ["vid", "mtr_birds_km_h", "vid_birds_per_km2"].includes(key) ? "log10" : "linear"));
  if (state.view !== "modelled" || key !== "mtr_birds_km_h") return scale;
  const minimum = Math.max(MTR_CUTOFF_BIRDS_KM_H, Number(scale.minimum));
  const maximum = Math.max(minimum * 10, Number(scale.maximum));
  return {...scale, minimum, maximum, ticks: logTicks(minimum, maximum)};
}

function applyColourScheme(scale) {
  const scheme = COLOUR_SCHEMES[state.colourScheme] || COLOUR_SCHEMES.robin;
  return {...scale, palette: [...scheme.palette], palette_positions: [...scheme.positions], zero_colour: scheme.palette[0]};
}

function fallbackScale(values, transform) {
  const finite = values.filter((value) => Number.isFinite(value)).sort((a, b) => a - b);
  if (transform === "log10") {
    const positive = finite.filter((value) => value > 0);
    const minimum = positive[Math.floor(positive.length * .01)] || 1;
    const maximum = positive[Math.min(positive.length - 1, Math.floor(positive.length * .99))] || 10;
    return {transform, minimum, maximum: Math.max(maximum, minimum * 10), ticks: logTicks(minimum, Math.max(maximum, minimum * 10)), palette: PALETTE, palette_positions: PALETTE_POSITIONS, zero_colour: PALETTE[0]};
  }
  const minimum = finite[Math.floor(finite.length * .05)] || 0;
  const maximum = finite[Math.min(finite.length - 1, Math.floor(finite.length * .95))] || minimum + 1;
  return {transform, minimum, maximum, ticks: [minimum, (minimum + maximum) / 2, maximum], palette: PALETTE, palette_positions: PALETTE_POSITIONS};
}

function setLegend(scale, metric) {
  document.getElementById("legendTitle").textContent = metric.title;
  document.getElementById("legendUnit").textContent = `${metric.units} · ${scale.transform === "log10" ? "log scale" : "linear scale"}`;
  const palette = scale.palette || PALETTE;
  const positions = scale.palette_positions || PALETTE_POSITIONS;
  document.getElementById("legendRamp").style.background = `linear-gradient(to top, ${palette.map((colour, index) => `${colour} ${(Number(positions[index]) * 100).toFixed(1)}%`).join(", ")})`;
  const ticks = (scale.ticks || [scale.minimum, scale.maximum]).filter((value) => Number(value) >= Number(scale.minimum) && Number(value) <= Number(scale.maximum));
  document.getElementById("legendTicks").innerHTML = ticks.map((value) => {
    const position = scalePosition(Number(value), scale) * 100;
    return `<span style="bottom:${position.toFixed(3)}%">${escapeHtml(formatTick(Number(value)))}</span>`;
  }).join("");
}

function renderStatus() {
  const badge = document.getElementById("statusBadge");
  const manifest = activeManifest();
  badge.textContent = state.view === "modelled" ? "Historical ERA5 reanalysis" : "Historical radar archive";
  badge.className = "badge ok";
  const rows = state.view === "modelled"
    ? [["Coverage", `${formatDate(manifest.first_time_utc.slice(0, 10))} to ${formatDate(manifest.latest_time_utc.slice(0, 10))}`], ["Model", manifest.model_family.toUpperCase()], ["Cadence", "Hourly UTC"], ["Grid", manifest.grid.resolution || "ERA5 native 0.25°"], ["Domain", "Physical radar range; land and water"]]
    : [["Coverage", `${formatDate(manifest.first_date)} to ${formatDate(manifest.latest_date)}`], ["Radars", manifest.radars.length], ["VPTS files", formatInteger(manifest.source.files_seen)], ["Profiles", formatInteger(manifest.source.profiles_seen)], ["Altitude", `${manifest.metric.altitude_min_m}–${manifest.metric.altitude_max_m} m`]];
  document.getElementById("statusList").innerHTML = rows.map(([key, value]) => `<dt>${escapeHtml(key)}</dt><dd>${escapeHtml(value)}</dd>`).join("");
}

function renderRadarList(metric) {
  const bySlug = new Map(state.visibleRows.map((row) => [row.radar, row]));
  document.getElementById("radarList").innerHTML = state.historical.radars.map((radar) => {
    const row = bySlug.get(radar.slug);
    const value = row ? finiteNumber(row[state.metric]) : null;
    const selected = Boolean(state.selectedRadar && state.selectedRadar.slug === radar.slug);
    return `<button type="button" data-radar="${escapeHtml(radar.slug)}" class="${selected ? "selected" : ""}" aria-pressed="${selected}"><span>${escapeHtml(radar.label)}</span><strong>${value !== null ? escapeHtml(metric.format(value)) : "Unavailable"}</strong></button>`;
  }).join("");
  bindRadarList();
}

function renderRadarListForStatus() {
  const bySlug = new Map(state.statusRows.map((row) => [row.radar, row]));
  const radars = (state.historical && state.historical.radars) || [];
  document.getElementById("radarList").innerHTML = radars.length
    ? radars.map((radar) => `<div class="radar-status-item"><span>${escapeHtml(radar.label)}</span><strong>${bySlug.has(radar.slug) ? "Available" : "Unavailable"}</strong></div>`).join("")
    : '<p class="empty-state">Radar-status observations are unavailable for this model date.</p>';
}

function bindRadarList() {
  document.querySelectorAll("#radarList button").forEach((button) => button.addEventListener("click", () => {
    const point = state.points.find((item) => item.radar.slug === button.dataset.radar);
    if (point) highlightRadar(point);
  }));
}

function renderPlots(paths) {
  const labels = [["Annual nocturnal passage", "Network change through time"], ["Activity by solar period", "Day, twilight, and night"], ["Nocturnal phenology", "Median migration timing"], ["Radar archive coverage", "Availability by site and year"]];
  document.getElementById("plotGrid").innerHTML = paths.map((path, index) => `<figure><figcaption><strong>${escapeHtml(labels[index][0])}</strong><span>${escapeHtml(labels[index][1])}</span></figcaption><img src="${escapeHtml(assetUrl(path))}" alt="${escapeHtml(labels[index][0])}"></figure>`).join("");
}

function drawMap() {
  const canvas = document.getElementById("mapCanvas");
  const rect = canvas.getBoundingClientRect();
  if (!rect.width || !rect.height) return;
  const ratio = Math.min(3, window.devicePixelRatio || 1);
  canvas.width = Math.round(rect.width * ratio);
  canvas.height = Math.round(rect.height * ratio);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  ctx.fillStyle = "#000";
  ctx.fillRect(0, 0, rect.width, rect.height);
  drawGraticule(ctx, rect.width, rect.height);
  if (state.view === "modelled") drawModelledField(ctx, rect.width, rect.height);
  else drawRadarValues(ctx, rect.width, rect.height);
  drawBoundary(ctx, rect.width, rect.height);
  drawRadarMarkers(ctx, rect.width, rect.height);
}

function currentBounds() {
  const bounds = state.model && state.model.grid && state.model.grid.bounds;
  if (bounds) {
    const parsed = Object.fromEntries(["west", "east", "south", "north"].map((key) => [key, finiteNumber(bounds[key])]));
    if (Object.values(parsed).every((value) => value !== null) && parsed.west < parsed.east && parsed.south < parsed.north) return parsed;
  }
  const radars = state.historical && state.historical.radars || [];
  const locatedRadars = radars.map((radar) => ({
    latitude: finiteNumber(radar.latitude),
    longitude: finiteNumber(radar.longitude),
    maxRangeMetres: finiteNumber(radar.max_range_m),
  })).filter((radar) => radar.latitude !== null && radar.longitude !== null && radar.maxRangeMetres !== null && radar.maxRangeMetres > 0);
  if (locatedRadars.length) {
    let west = 180, east = -180, south = 90, north = -90;
    for (const radar of locatedRadars) {
      const rangeKm = radar.maxRangeMetres / 1000;
      const latDelta = rangeKm / 111.195;
      const lonDelta = rangeKm / (111.195 * Math.max(Math.cos(radar.latitude * Math.PI / 180), .01));
      west = Math.min(west, radar.longitude - lonDelta);
      east = Math.max(east, radar.longitude + lonDelta);
      south = Math.min(south, radar.latitude - latDelta);
      north = Math.max(north, radar.latitude + latDelta);
    }
    return {west: west - .25, east: east + .25, south: south - .25, north: north + .25};
  }
  return FALLBACK_BOUNDS;
}

function drawGraticule(ctx, width, height) {
  ctx.strokeStyle = "rgba(210, 225, 217, .13)";
  ctx.lineWidth = 1;
  for (let lon = -180; lon <= 180; lon += 2) {
    const point = project(lon, 0, width, height);
    if (point.x < 0 || point.x > width) continue;
    ctx.beginPath(); ctx.moveTo(point.x, 0); ctx.lineTo(point.x, height); ctx.stroke();
  }
  for (let lat = -90; lat <= 90; lat += 2) {
    const point = project(0, lat, width, height);
    if (point.y < 0 || point.y > height) continue;
    ctx.beginPath(); ctx.moveTo(0, point.y); ctx.lineTo(width, point.y); ctx.stroke();
  }
}

function drawBoundary(ctx, width, height) {
  if (!state.boundary) return;
  const plot = mapPlotBounds(width, height);
  ctx.save();
  ctx.beginPath();
  ctx.rect(plot.left, plot.top, plot.right - plot.left, plot.bottom - plot.top);
  ctx.clip();
  for (const feature of state.boundary.features || []) {
    traceGeometry(ctx, feature.geometry, width, height);
    const code = feature.properties.ADM0_A3;
    const home = ["GBR", "JEY", "GGY", "IMN"].includes(code);
    ctx.strokeStyle = home ? "rgba(242, 245, 243, .9)" : "rgba(135, 146, 140, .72)";
    ctx.lineWidth = home ? 1.3 : .8;
    ctx.stroke();
  }
  ctx.restore();
}

function traceGeometry(ctx, geometry, width, height) {
  const polygons = geometry.type === "MultiPolygon" ? geometry.coordinates : [geometry.coordinates];
  ctx.beginPath();
  for (const polygon of polygons) for (const ring of polygon) {
    ring.forEach(([lon, lat], index) => {
      const point = project(lon, lat, width, height);
      if (index === 0) ctx.moveTo(point.x, point.y); else ctx.lineTo(point.x, point.y);
    });
    ctx.closePath();
  }
}

function drawModelledField(ctx, width, height) {
  const cells = visibleModelCells(state.modelFrame && state.modelFrame.cells || []);
  if (!cells.length) return;
  const scale = activeScale(cells.map((cell) => finiteNumber(cell[state.modelMetric])));
  const payload = currentModelDayPayload();
  const grid = payload && payload.grid || {};
  const parsedLonStep = finiteNumber(grid.longitude_step);
  const parsedLatStep = finiteNumber(grid.latitude_step);
  const lonStep = parsedLonStep !== null && parsedLonStep > 0 ? parsedLonStep : .25;
  const latStep = parsedLatStep !== null && parsedLatStep > 0 ? parsedLatStep : .25;
  for (const cell of cells) {
    const value = finiteNumber(cell[state.modelMetric]);
    const longitude = finiteNumber(cell.longitude);
    const latitude = finiteNumber(cell.latitude);
    if (value === null || longitude === null || latitude === null) continue;
    const northWest = project(longitude - lonStep / 2, latitude + latStep / 2, width, height);
    const southEast = project(longitude + lonStep / 2, latitude - latStep / 2, width, height);
    const support = finiteNumber(cell.support);
    ctx.globalAlpha = state.showSupport && support !== null ? .2 + .8 * Math.max(0, Math.min(1, support)) : .94;
    ctx.fillStyle = quantitativeColor(value, scale);
    ctx.fillRect(northWest.x, northWest.y, southEast.x - northWest.x + 1, southEast.y - northWest.y + 1);
    if (state.showSupport && support !== null && support < .5) {
      ctx.globalAlpha = .42;
      ctx.strokeStyle = "#dce4df";
      ctx.lineWidth = .45;
      ctx.beginPath(); ctx.moveTo(northWest.x, southEast.y); ctx.lineTo(southEast.x, northWest.y); ctx.stroke();
    }
  }
  ctx.globalAlpha = 1;
  const originalVectorsVisible = state.showArrows && state.pulse === "sp";
  const researchVectorsVisible = state.showArrows && state.dataset === "mixture-default";
  if (originalVectorsVisible || researchVectorsVisible) drawVectors(ctx, width, height, cells, scale);
}

function drawVectors(ctx, width, height, cells, scale) {
  const stride = width <= 650 ? 12 : 8;
  cells.forEach((cell, index) => {
    if (index % stride) return;
    const u = finiteNumber(cell.bird_u_ms), v = finiteNumber(cell.bird_v_ms), intensity = finiteNumber(cell.mtr_birds_km_h);
    const longitude = finiteNumber(cell.longitude), latitude = finiteNumber(cell.latitude);
    if (u === null || v === null || intensity === null || longitude === null || latitude === null || scalePosition(intensity, scale) < .08) return;
    const start = project(longitude, latitude, width, height);
    const magnitude = Math.hypot(u, v);
    const length = Math.min(22, 7 + magnitude * .8);
    const end = {x: start.x + u * length / Math.max(1, magnitude), y: start.y - v * length / Math.max(1, magnitude)};
    const angle = Math.atan2(end.y - start.y, end.x - start.x);
    ctx.strokeStyle = "#050806";
    ctx.lineWidth = 1.35;
    ctx.beginPath(); ctx.moveTo(start.x, start.y); ctx.lineTo(end.x, end.y); ctx.stroke();
    ctx.fillStyle = "#050806";
    ctx.beginPath(); ctx.moveTo(end.x, end.y); ctx.lineTo(end.x - 4.6 * Math.cos(angle - .5), end.y - 4.6 * Math.sin(angle - .5)); ctx.lineTo(end.x - 4.6 * Math.cos(angle + .5), end.y - 4.6 * Math.sin(angle + .5)); ctx.closePath(); ctx.fill();
  });
}

function drawRadarValues(ctx, width, height) {
  const rows = new Map(state.visibleRows.map((row) => [row.radar, row]));
  const scale = activeScale(state.visibleRows.map((row) => finiteNumber(row[state.metric])));
  const radars = state.historical && state.historical.radars || [];
  for (const radar of radars) {
    const row = rows.get(radar.slug);
    const value = row ? finiteNumber(row[state.metric]) : null;
    const longitude = finiteNumber(radar.longitude), latitude = finiteNumber(radar.latitude);
    if (value === null || longitude === null || latitude === null) continue;
    const point = project(longitude, latitude, width, height);
    const radius = radarRadiusPixels(radar, width, height, 50);
    const footprint = ctx.createRadialGradient(point.x, point.y, 0, point.x, point.y, radius);
    const colour = quantitativeColor(value, scale);
    footprint.addColorStop(0, colour);
    footprint.addColorStop(.82, colour);
    footprint.addColorStop(1, "rgba(0,0,0,0)");
    ctx.save();
    ctx.globalAlpha = .62;
    ctx.fillStyle = footprint;
    ctx.beginPath(); ctx.arc(point.x, point.y, radius, 0, Math.PI * 2); ctx.fill();
    ctx.globalAlpha = .9;
    ctx.strokeStyle = colour;
    ctx.lineWidth = .8;
    ctx.beginPath(); ctx.arc(point.x, point.y, radius, 0, Math.PI * 2); ctx.stroke();
    ctx.restore();
  }
}

function radarRadiusPixels(radar, width, height, radiusKm) {
  const longitude = finiteNumber(radar.longitude);
  const latitude = finiteNumber(radar.latitude);
  if (longitude === null || latitude === null) return 2;
  const centre = project(longitude, latitude, width, height);
  const north = project(longitude, latitude + radiusKm / 111.195, width, height);
  return Math.max(2, Math.hypot(north.x - centre.x, north.y - centre.y));
}

function drawRadarMarkers(ctx, width, height) {
  const radars = (state.historical && state.historical.radars) || [];
  const available = new Set(state.statusRows.map((row) => row.radar));
  state.points = [];
  for (const radar of radars) {
    const longitude = finiteNumber(radar.longitude), latitude = finiteNumber(radar.latitude);
    if (longitude === null || latitude === null) continue;
    const point = project(longitude, latitude, width, height);
    const isAvailable = available.has(radar.slug);
    if (isAvailable) drawRadarIcon(ctx, point.x, point.y, "#22ed5a");
    state.points.push({radar, row: state.statusRows.find((row) => row.radar === radar.slug), x: point.x, y: point.y, available: isAvailable});
  }
}

const RADAR_MARKER_PATH = new Path2D("m 105.27299,306.47299 c -5.563271,-5.56327 -4.78515,-8.17229 9.68489,-32.47299 6.71378,-11.275 14.08231,-22.44963 16.3745,-24.83252 C 135.25928,245.0852 141.59735,241 144.00397,241 c 0.596,0 3.71227,2.18757 6.92503,4.86126 21.47138,17.86865 52.33599,31.90633 83.071,37.78189 7.425,1.41942 14.57245,3.09289 15.88322,3.71881 1.31077,0.62592 3.51096,3.30402 4.88932,5.95132 2.24746,4.31651 2.38604,5.21406 1.34272,8.69636 -0.63987,2.13568 -2.33825,4.80721 -3.77419,5.93671 C 249.76365,309.97375 248.82968,310 179.26514,310 H 108.8 Z m 148.42202,-30.59141 c -19.38552,-1.86726 -44.37804,-8.97954 -63.41647,-18.04682 -46.30905,-22.05523 -78.71133,-65.18928 -89.74402,-119.46759 -7.741899,-38.0884 -3.823402,-74.183997 9.12493,-84.055161 3.49554,-2.664821 4.21601,-2.808917 13.76458,-2.752936 11.92542,0.06992 17.07235,1.596919 35.07597,10.40641 18.76035,9.17977 43.233,26.060557 62.75,43.283787 6.6684,5.88469 8.33871,9.20385 5.23167,10.39614 -1.63132,0.626 -1.89704,0.43166 -17.97429,-13.14541 -30.66541,-25.896625 -60.205,-42.5 -75.6131,-42.5 -5.35144,0 -6.38484,0.336711 -8.9712,2.923077 C 121.29935,65.546804 121,66.503658 121,72.266526 c 0,20.950394 26.37003,61.262834 68.21973,104.288984 44.90622,46.16861 94.18956,78.8583 114.48754,75.93971 8.64674,-1.24329 11.51123,-9.6587 7.6804,-22.56372 -5.09286,-17.15641 -24.20693,-46.63334 -47.18064,-72.76003 -7.53566,-8.56988 -8.66876,-11.67147 -4.2639,-11.67147 1.8321,0 4.44944,2.41601 10.83337,10 30.21019,35.88921 49.07914,69.8619 50.93633,91.70856 1.19754,14.08703 -3.45569,20.7278 -17.67064,25.2183 -13.55672,4.28256 -30.02273,5.41243 -50.34718,3.45472 z m -39.3373,-107.39179 c -0.70436,-1.83554 1.21684,-4.39569 15.50805,-20.6657 6.12383,-6.97176 11.13424,-13.38426 11.13424,-14.25 0,-3.32757 -3.53478,-1.20327 -15.30756,9.19937 -15.65229,13.83066 -19.32449,16.58171 -21.18223,15.86883 C 203.67959,158.32355 203,157.66292 203,157.17422 c 0,-0.4887 3.4875,-3.73791 7.75,-7.22047 4.2625,-3.48255 11.7074,-9.94675 16.54421,-14.36488 l 8.79422,-8.03297 -0.64437,-5.15732 c -1.14459,-9.16101 4.56024,-17.82155 13.50454,-20.50133 12.68006,-3.799036 25.94212,9.51102 22.13568,22.21579 -2.67489,8.92797 -11.36636,14.58193 -20.63558,13.42382 l -5.08156,-0.6349 -9.58634,10.79902 c -5.27248,5.93946 -11.71021,13.38652 -14.30605,16.54902 -4.93782,6.01573 -6.15687,6.74195 -7.11704,4.23979 z");

function drawRadarIcon(ctx, x, y, colour) {
  ctx.save();
  ctx.translate(x, y);
  ctx.fillStyle = colour;
  ctx.scale(.055, .055);
  ctx.translate(-210, -180);
  ctx.fill(RADAR_MARKER_PATH);
  ctx.restore();
}

function project(lon, lat, width, height) {
  const bounds = currentBounds();
  const plot = mapPlotBounds(width, height);
  const centreLon = (bounds.west + bounds.east) / 2;
  const centreLat = (bounds.south + bounds.north) / 2;
  const longitudeFactor = Math.cos(centreLat * Math.PI / 180);
  const projectedWidth = (bounds.east - bounds.west) * longitudeFactor;
  const projectedHeight = bounds.north - bounds.south;
  const scale = Math.min(
    (plot.right - plot.left) / projectedWidth,
    (plot.bottom - plot.top) / projectedHeight,
  );
  const centreX = (plot.left + plot.right) / 2;
  const centreY = (plot.top + plot.bottom) / 2;
  const view = state.mapView;
  return {
    x: centreX + (lon - centreLon) * longitudeFactor * scale * view.zoom + view.panX,
    y: centreY - (lat - centreLat) * scale * view.zoom + view.panY,
  };
}

function mapPlotBounds(width, height) {
  const compact = width <= 850;
  const left = compact ? 10 : Math.max(20, width * .035);
  const rightRail = compact ? 122 : 156;
  const topRail = compact ? 108 : 84;
  const bottomRail = compact ? 106 : 48;
  const top = Math.min(height - 120, topRail);
  return {
    left,
    right: Math.max(left + 120, width - rightRail),
    top,
    bottom: Math.max(top + 160, height - bottomRail),
  };
}

function zoomMap(factor, focus) {
  const canvas = document.getElementById("mapCanvas");
  const rect = canvas.getBoundingClientRect();
  const plot = mapPlotBounds(rect.width, rect.height);
  const centre = {x: (plot.left + plot.right) / 2, y: (plot.top + plot.bottom) / 2};
  const point = focus || centre;
  const previous = state.mapView.zoom;
  const next = Math.max(1, Math.min(8, previous * factor));
  if (next === previous) return;
  state.mapView.panX = point.x - centre.x - ((point.x - centre.x - state.mapView.panX) / previous) * next;
  state.mapView.panY = point.y - centre.y - ((point.y - centre.y - state.mapView.panY) / previous) * next;
  state.mapView.zoom = next;
  drawMap();
}

function zoomMapWithWheel(event) {
  if (!event.ctrlKey && !event.metaKey) return;
  event.preventDefault();
  const rect = event.currentTarget.getBoundingClientRect();
  zoomMap(event.deltaY < 0 ? 1.18 : 1 / 1.18, {x: event.clientX - rect.left, y: event.clientY - rect.top});
}

function resetMapView() {
  state.mapView = {zoom: 1, panX: 0, panY: 0};
  drawMap();
}

function beginMapDrag(event) {
  if (event.button !== 0) return;
  state.mapDrag = {pointerId: event.pointerId, x: event.clientX, y: event.clientY};
  state.mapWasDragged = false;
  event.currentTarget.setPointerCapture(event.pointerId);
  event.currentTarget.classList.add("dragging");
  hideRadarTooltip();
}

function handleMapPointerMove(event) {
  if (!state.mapDrag || state.mapDrag.pointerId !== event.pointerId) return showRadarTooltip(event);
  const deltaX = event.clientX - state.mapDrag.x;
  const deltaY = event.clientY - state.mapDrag.y;
  if (Math.abs(deltaX) + Math.abs(deltaY) > 1) state.mapWasDragged = true;
  state.mapView.panX += deltaX;
  state.mapView.panY += deltaY;
  state.mapDrag.x = event.clientX;
  state.mapDrag.y = event.clientY;
  drawMap();
}

function endMapDrag(event) {
  if (!state.mapDrag || state.mapDrag.pointerId !== event.pointerId) return;
  state.mapDrag = null;
  event.currentTarget.classList.remove("dragging");
}

function scalePosition(value, scale) {
  const minimum = Number(scale.minimum);
  const maximum = Number(scale.maximum);
  if (!Number.isFinite(value) || maximum <= minimum) return 0;
  if (value <= 0 && scale.transform === "log10") return 0;
  const raw = scale.transform === "log10"
    ? (Math.log10(Math.max(value, minimum)) - Math.log10(minimum)) / (Math.log10(maximum) - Math.log10(minimum))
    : (value - minimum) / (maximum - minimum);
  return Math.max(0, Math.min(1, raw));
}

function quantitativeColor(value, scale) {
  if (!Number.isFinite(value)) return "rgba(0,0,0,0)";
  if (value <= 0 && scale.transform === "log10") return scale.zero_colour || "#000";
  const palette = scale.palette || PALETTE;
  const positions = Array.isArray(scale.palette_positions) && scale.palette_positions.length === palette.length
    ? scale.palette_positions.map(Number)
    : palette.length === PALETTE.length
      ? PALETTE_POSITIONS
      : palette.map((_, index) => index / (palette.length - 1));
  const position = scalePosition(value, scale);
  const index = Math.max(0, positions.findIndex((stop) => stop >= position) - 1);
  const endIndex = Math.min(palette.length - 1, index + 1);
  const span = Math.max(positions[endIndex] - positions[index], Number.EPSILON);
  const fraction = Math.max(0, Math.min(1, (position - positions[index]) / span));
  const start = hexToRgb(palette[index]);
  const end = hexToRgb(palette[endIndex]);
  return `rgb(${start.map((channel, offset) => Math.round(channel + (end[offset] - channel) * fraction)).join(",")})`;
}

function hexToRgb(value) {
  const text = value.replace("#", "");
  const expanded = text.length === 3 ? text.split("").map((part) => part + part).join("") : text;
  return [0, 2, 4].map((offset) => parseInt(expanded.slice(offset, offset + 2), 16));
}

function logTicks(minimum, maximum) {
  const ticks = [];
  for (let exponent = Math.floor(Math.log10(minimum)); exponent <= Math.ceil(Math.log10(maximum)); exponent += 1) {
    for (const factor of [1, 2, 5]) {
      const value = factor * 10 ** exponent;
      if (minimum <= value && value <= maximum) ticks.push(value);
    }
  }
  return ticks;
}

function hoursForModelPayload(payload) {
  return [...new Set((payload && payload.frames || [])
    .map((frame) => new Date(frame.time_utc).getUTCHours())
    .filter(Number.isFinite))].sort((left, right) => left - right);
}

function availableHours() {
  return hoursForModelPayload(currentModelDayPayload());
}

function availableModelDates() {
  const assets = state.model && state.model.assets && state.model.assets[state.pulse];
  return Object.keys(assets || {}).sort();
}

async function selectPublishedModelDate(candidates, direction) {
  if (!candidates.length) return false;
  const request = loadRequest();
  for (const date of candidates) {
    const modelDayPayload = await fetchModelDayPayload(date, request.pulse);
    if (!loadIsCurrent(request)) return false;
    const hours = hoursForModelPayload(modelDayPayload);
    if (!hours.length) continue;
    const yearPayload = await fetchHistoricalPayloadForDate(date);
    if (!loadIsCurrent(request)) return false;
    state.date = date;
    state.dates.modelled = date;
    state.modelDayPayload = modelDayPayload;
    state.modelDayKey = modelDayKey(date, request.pulse);
    state.yearPayload = yearPayload;
    state.hour = direction > 0 ? hours[0] : hours[hours.length - 1];
    render();
    return true;
  }
  return false;
}

async function stepHour(direction) {
  if (state.view !== "modelled" || !state.model || ![-1, 1].includes(direction)) return false;
  const hours = availableHours();
  const adjacentHour = direction > 0
    ? hours.find((hour) => hour > state.hour)
    : [...hours].reverse().find((hour) => hour < state.hour);
  if (adjacentHour !== undefined) {
    state.hour = adjacentHour;
    render();
    return true;
  }

  const dates = availableModelDates();
  if (!dates.length) return false;
  const candidates = direction > 0
    ? dates.filter((date) => date > state.date)
    : dates.filter((date) => date < state.date).reverse();
  return await selectPublishedModelDate(candidates, direction);
}

function toggleAnimation() {
  if (state.animation) return stopAnimation();
  const generation = ++state.animationGeneration;
  setAnimationButton(true);
  state.animation = window.setTimeout(() => advanceAnimation(generation), 900);
}

async function advanceAnimation(generation) {
  if (!state.animation || generation !== state.animationGeneration) return;
  const advanced = await stepHour(1);
  if (generation !== state.animationGeneration || !state.animation) return;
  if (!advanced) return stopAnimation();
  state.animation = window.setTimeout(() => advanceAnimation(generation), 900);
}

function stopAnimation() {
  const wasPlaying = Boolean(state.animation);
  if (state.animation) window.clearTimeout(state.animation);
  state.animation = null;
  state.animationGeneration += 1;
  if (wasPlaying) invalidateLoads();
  setAnimationButton(false);
}

function setAnimationButton(playing) {
  const button = document.getElementById("playButton");
  if (!button) return;
  button.textContent = playing ? "❚❚" : "▶";
  button.classList.toggle("active", playing);
  button.title = playing ? "Pause hourly animation" : "Play hourly animation";
  button.setAttribute("aria-label", button.title);
  button.setAttribute("aria-pressed", String(playing));
}

function nearestRadar(event) {
  const rect = event.currentTarget.getBoundingClientRect();
  return state.points.map((point) => ({
    point,
    distance: Math.hypot(point.x - (event.clientX - rect.left), point.y - (event.clientY - rect.top)),
  })).sort((a, b) => a.distance - b.distance)[0];
}

function showRadarTooltip(event) {
  const nearest = nearestRadar(event);
  const tooltip = document.getElementById("mapTooltip");
  if (!nearest || nearest.distance > 22) return hideRadarTooltip();
  const row = nearest.point.row;
  const valueKey = state.view === "observed" ? state.metric : null;
  const value = valueKey && row ? finiteNumber(row[valueKey]) : null;
  const formatted = value !== null ? observedMetric().format(value) : nearest.point.available ? "Observation available" : "No observation for selected date";
  tooltip.innerHTML = `<strong>${escapeHtml(nearest.point.radar.label)}</strong>${escapeHtml(formatted)}<br>${escapeHtml(state.pulse.toUpperCase())} · ${escapeHtml(state.date)}`;
  tooltip.hidden = false;
  const rect = event.currentTarget.getBoundingClientRect();
  tooltip.style.left = `${Math.min(rect.width - 220, event.clientX - rect.left + 12)}px`;
  tooltip.style.top = `${Math.max(8, event.clientY - rect.top - 48)}px`;
}

function hideRadarTooltip() {
  document.getElementById("mapTooltip").hidden = true;
}

function selectRadarAtPoint(event) {
  const nearest = nearestRadar(event);
  if (nearest && nearest.distance < 26) highlightRadar(nearest.point);
}

function highlightRadar(point) {
  document.querySelectorAll("#radarList button").forEach((button) => button.classList.toggle("selected", button.dataset.radar === point.radar.slug));
  document.querySelectorAll("#radarList button").forEach((button) => button.setAttribute("aria-pressed", String(button.dataset.radar === point.radar.slug)));
  if (state.view === "observed") {
    const value = point.row ? finiteNumber(point.row[state.metric]) : null;
    document.getElementById("networkValue").textContent = value !== null ? observedMetric().format(value) : "No observation";
    document.getElementById("networkUnit").textContent = point.radar.label;
    state.selectedRadar = point.radar;
    syncCrowRadarDetail();
  }
}

function syncCrowRadarDetail() {
  const section = document.getElementById("crowDetailSection");
  const detail = document.getElementById("crowRadarDetail");
  const comparisonStatus = document.getElementById("archiveComparisonStatus");
  if (state.view !== "observed" || !state.selectedRadar || !state.historical || state.date < state.historical.first_date || state.date > state.historical.latest_date) {
    section.hidden = true;
    return;
  }
  section.hidden = false;
  document.getElementById("crowDetailHeading").textContent = `${state.selectedRadar.label} ${state.dataset === "mixture-default" ? "mixture-cleaned" : "original"} radar profiles`;
  document.getElementById("crowDetailDescription").textContent = state.dataset === "mixture-default"
    ? "Mixture-cleaned 10-minute profiles, with the same CROW metric definitions."
    : "Raw 10-minute VPTS profiles, calculated in the browser with the CROW metric definitions.";
  setCrowAttribute(detail, "radar", state.selectedRadar.slug);
  setCrowAttribute(detail, "radar-label", state.selectedRadar.label);
  setCrowAttribute(detail, "date", state.date);
  setCrowAttribute(detail, "pulse", state.pulse);
  setCrowAttribute(detail, "interval-hours", detail.getAttribute("interval-hours") || "24");
  setCrowAttribute(detail, "dataset-id", state.dataset);
  setCrowAttribute(detail, "detail-indexes", state.dataset === "mixture-default"
    ? JSON.stringify(Object.fromEntries(Object.entries(state.historical.assets.detail_indexes || {}).map(([year, path]) => [year, assetUrl(path)]))) : "{}");
  setCrowAttribute(detail, "detail-base-url", state.base);
  setCrowAttribute(detail, "object-url-template", state.dataset === "mixture-default"
    ? assetUrl(state.historical.detail_url_template) : state.vptsObjectUrlTemplate);
  comparisonStatus.textContent = state.dataset === "mixture-default" ? "Default mixture processing: slow 1 m/s, fast 8 m/s. Density may be retained without correction; coverage is shown below." : archiveComparisonText(state.selectedRadar.slug);
}

function archiveComparisonText(radar) {
  const index = state.archiveComparisonIndex;
  if (!index) return "UK archive VPTS are available here. No UK-Aloft comparison index has been published.";
  const entry = (index.entries || []).find((candidate) => candidate.uk_radar === radar);
  if (!entry) return "No verified physical-radar UK-Aloft comparison is configured for this radar.";
  if (!entry.report_available) return `${entry.comparison_class} UK-Aloft comparison configured; no comparison report is published yet.`;
  const dens = entry.metrics && entry.metrics.dens;
  const count = dens && dens.count;
  return `${entry.comparison_class} UK-Aloft comparison published${count ? ` (${count} matched density levels)` : ""}.`;
}

function setCrowAttribute(element, name, value) {
  if (element.getAttribute(name) !== String(value)) element.setAttribute(name, value);
}

function showUnavailable() {
  const badge = document.getElementById("statusBadge");
  badge.textContent = "Historical data unavailable";
  badge.className = "badge waiting";
  document.getElementById("mapTitle").textContent = "Historical data unavailable";
  document.getElementById("mapSubtitle").textContent = "Historical artifacts have not been published.";
  document.getElementById("mapResolution").textContent = "No map data";
  document.getElementById("mapSummary").textContent = "Historical radar, modelled migration, and European analysis artifacts are unavailable.";
  document.getElementById("statusList").innerHTML = "<dt>Status</dt><dd>No published artifacts</dd>";
  document.getElementById("radarList").innerHTML = '<p class="empty-state">No radar observations are available.</p>';
  document.getElementById("plotsSection").hidden = true;
  document.getElementById("crowDetailSection").hidden = true;
  document.querySelectorAll(".view-tabs button").forEach((button) => {
    button.classList.remove("active");
    button.setAttribute("aria-pressed", "false");
  });
}

function formatDate(value) {
  if (!value) return "Unknown";
  return new Date(`${value}T12:00:00Z`).toLocaleDateString([], {day: "numeric", month: "short", year: "numeric"});
}
function formatInteger(value) { const parsed = finiteNumber(value); return parsed === null ? "Unknown" : parsed.toLocaleString(); }
function formatTick(value) {
  if (Math.abs(value) >= 1000) return `${Number((value / 1000).toPrecision(3))}k`;
  if (Math.abs(value) >= 1) return String(Number(value.toPrecision(4)));
  return String(Number(value.toPrecision(2)));
}
function escapeHtml(value) { return String(value).replace(/[&<>"']/g, (char) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[char])); }
