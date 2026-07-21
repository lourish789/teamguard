/* Lagos Flood-Risk AI — frontend logic */
const API = "";

const map = L.map("map", { zoomControl: true }).setView([6.53, 3.42], 11);
L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
  maxZoom: 18,
  attribution: "&copy; OpenStreetMap contributors",
}).addTo(map);

const lgaMarkers = {};              // lga -> circleMarker
const routeLayer = L.layerGroup().addTo(map); // route polylines + node dots
let NODES = [];                     // routable junctions

async function api(path) {
  const res = await fetch(API + path);
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || res.statusText);
  }
  return res.json();
}

/* ------------------------------- tabs ------------------------------- */
document.querySelectorAll(".tab").forEach((t) =>
  t.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((x) => x.classList.remove("active"));
    document.querySelectorAll(".tabpane").forEach((p) => p.classList.add("hidden"));
    t.classList.add("active");
    document.getElementById("tab-" + t.dataset.tab).classList.remove("hidden");
    if (t.dataset.tab === "closures") loadClosures();
  })
);

/* ------------------------------ health ------------------------------ */
async function checkHealth() {
  const el = document.getElementById("status");
  try {
    const h = await api("/api/health");
    el.textContent = `● ${h.model} · ${h.lga_count} LGAs`;
    el.className = "status ok";
  } catch {
    el.textContent = "● API offline";
    el.className = "status err";
  }
}

/* --------------------- LGA map markers + ranking -------------------- */
async function loadAll() {
  const list = document.getElementById("ranking-list");
  const banner = document.getElementById("banner");
  try {
    const data = await api("/api/risk/all");

    // banner
    if (data.highest_risk) {
      const h = data.highest_risk;
      banner.innerHTML = `⚠️ Highest-risk zone now:
        <span class="bpill" style="background:${h.color}">${h.lga} · ${h.simple_level}</span>
        ${h.explanation}`;
    }

    list.innerHTML = "";
    data.results.forEach((r) => {
      const radius = 9 + (r.risk_score / 100) * 20;
      const m = L.circleMarker([r.latitude, r.longitude], {
        radius,
        color: r.color,
        fillColor: r.color,
        fillOpacity: 0.55,
        weight: 2,
      })
        .addTo(map)
        .bindPopup(popupHtml(r));
      m.on("click", () => selectLGA(r));
      lgaMarkers[r.lga] = m;

      const row = document.createElement("div");
      row.className = "rank-row";
      row.innerHTML = `<span class="rank-dot" style="background:${r.color}"></span>
        <span class="rname">${r.lga}</span>
        <span class="rscore">${r.risk_score.toFixed(0)}</span>`;
      row.onclick = () => {
        map.setView([r.latitude, r.longitude], 12);
        lgaMarkers[r.lga].openPopup();
        selectLGA(r);
      };
      list.appendChild(row);
    });
  } catch (e) {
    banner.textContent = "Could not load conditions: " + e.message;
  }
}

function popupHtml(r) {
  return `<b>${r.lga}</b><br>${r.simple_level} flood risk — ${r.risk_score.toFixed(
    0
  )}/100<br><small>Rain 24h: ${r.weather.rain_forecast_24h_mm} mm</small>`;
}

/* clicking an LGA -> show risk + its flagged roads */
async function selectLGA(r) {
  showResult(r);
  const el = document.getElementById("result");
  el.insertAdjacentHTML(
    "beforeend",
    `<div class="factors" id="lga-roads"><h4>Roads in ${r.lga}</h4>
     <div class="road-list">Checking road conditions…</div></div>`
  );
  try {
    const data = await api("/api/roads/segments?lga=" + encodeURIComponent(r.lga));
    const target = document.querySelector("#lga-roads .road-list");
    if (!data.segments.length) {
      target.textContent = "No mapped road segments in this LGA.";
      return;
    }
    target.innerHTML = data.segments.map(roadItemHtml).join("");
  } catch {
    /* ignore */
  }
}

function roadItemHtml(s) {
  const flag = s.flagged ? `<span class="flag-badge">CLOSURE RISK</span>` : "";
  return `<div class="road-item ${s.closure_level}">
    <div class="rtitle"><span>${s.name}${flag}</span>
      <span class="rpci">PCI ${s.pci}</span></div>
    <div class="rreason">${s.reason}</div>
  </div>`;
}

/* ----------------------------- risk card ---------------------------- */
function showResult(r) {
  const el = document.getElementById("result");
  const color = r.color;
  const loc = r.matched_hotspot ? `${r.matched_hotspot} · ` : "";
  const factors = r.top_factors
    .map(
      (f) => `<div class="factor">
        <div class="flabel"><span>${f.factor}</span><span>${Math.round(
        f.contribution * 100
      )}%</span></div>
        <div class="bar"><span style="width:${Math.round(f.contribution * 100)}%"></span></div>
      </div>`
    )
    .join("");
  el.innerHTML = `
    <div class="rhead">
      <div class="gauge" style="background:${color}">${r.risk_score.toFixed(0)}</div>
      <div class="meta">
        <h3>${r.lga}</h3>
        <div class="cat" style="color:${color}">${r.simple_level} · ${r.risk_category} flood risk</div>
        <div class="loc">${loc}${r.latitude.toFixed(3)}, ${r.longitude.toFixed(3)}</div>
      </div>
    </div>
    <div class="expl">${r.explanation}</div>
    <div class="factors"><h4>Why</h4>${factors}</div>
    <div class="weatherline">🌧️ Forecast 24h: <b>${r.weather.rain_forecast_24h_mm} mm</b> ·
      Last 72h: ${r.weather.rain_last_72h_mm} mm · Source: ${r.weather.source} · Model: ${r.model}</div>`;
  el.classList.remove("hidden");
}

/* ------------------------------ search ------------------------------ */
async function search(q) {
  if (!q) return;
  const el = document.getElementById("result");
  el.classList.remove("hidden");
  el.innerHTML = `<div class="expl">Checking flood risk for “${q}”…</div>`;
  try {
    const r = await api("/api/risk?location=" + encodeURIComponent(q));
    await selectLGA(r);
    map.setView([r.latitude, r.longitude], 12);
    if (lgaMarkers[r.lga]) lgaMarkers[r.lga].openPopup();
  } catch (e) {
    el.innerHTML = `<div class="expl">⚠️ ${e.message}</div>`;
  }
}
document.getElementById("search-form").addEventListener("submit", (e) => {
  e.preventDefault();
  search(document.getElementById("search-input").value.trim());
});
document.querySelectorAll(".chip").forEach((c) =>
  c.addEventListener("click", () => {
    document.getElementById("search-input").value = c.dataset.q;
    search(c.dataset.q);
  })
);

/* --------------------------- route planner -------------------------- */
async function loadNodes() {
  NODES = await api("/api/nodes");
  NODES.sort((a, b) => a.name.localeCompare(b.name));
  const from = document.getElementById("from-node");
  const to = document.getElementById("to-node");
  NODES.forEach((n) => {
    from.add(new Option(`${n.name} (${n.lga})`, n.id));
    to.add(new Option(`${n.name} (${n.lga})`, n.id));
  });
  from.value = "mile12";
  to.value = "cms";
}

function drawRoute(coords, color, dashed) {
  return L.polyline(coords, {
    color,
    weight: 5,
    opacity: 0.9,
    dashArray: dashed ? "8 8" : null,
  }).addTo(routeLayer);
}

document.getElementById("route-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const from_id = document.getElementById("from-node").value;
  const to_id = document.getElementById("to-node").value;
  const el = document.getElementById("route-result");
  el.classList.remove("hidden");
  el.innerHTML = `<div class="route-card">Finding safest route…</div>`;
  routeLayer.clearLayers();
  try {
    const r = await api(`/api/route?from_id=${from_id}&to_id=${to_id}`);
    renderRoute(r);
  } catch (err) {
    el.innerHTML = `<div class="route-card">⚠️ ${err.message}</div>`;
  }
});

function renderRoute(r) {
  routeLayer.clearLayers();
  const recCoords = r.recommended.nodes.map((n) => [n.lat, n.lon]);
  const fastCoords = r.fastest.nodes.map((n) => [n.lat, n.lon]);

  // draw fastest (grey dashed) first, recommended (blue) on top
  if (!r.routes_identical) drawRoute(fastCoords, "#94a3b8", true);
  drawRoute(recCoords, "#38bdf8", false);
  r.recommended.nodes.forEach((n) =>
    L.circleMarker([n.lat, n.lon], { radius: 4, color: "#38bdf8", fillColor: "#fff", fillOpacity: 1, weight: 2 }).addTo(routeLayer)
  );
  map.fitBounds(L.polyline(recCoords.concat(fastCoords)).getBounds(), { padding: [40, 40] });

  const avoided = r.avoided_roads.length
    ? `<div class="avoided"><h4>Roads avoided</h4>
        <div class="road-list">${r.avoided_roads.map(roadItemHtml).join("")}</div></div>`
    : "";

  const el = document.getElementById("route-result");
  el.innerHTML = `<div class="route-card">
    <h3>${r.origin.name} → ${r.destination.name}</h3>
    <div class="route-line rec">
      <span class="rtag">RECOMMENDED</span>
      <span>${r.recommended.nodes.map((n) => n.name).join(" › ")}</span>
    </div>
    <div class="rmeta">${r.recommended.total_time_min} min · ${r.recommended.total_distance_km} km ·
      ${r.recommended.flagged_count} closure-risk road(s)</div>
    ${
      r.routes_identical
        ? ""
        : `<div class="route-line fast"><span class="rtag">FASTEST</span>
             <span>${r.fastest.nodes.map((n) => n.name).join(" › ")}</span></div>
           <div class="rmeta">${r.fastest.total_time_min} min · ${r.fastest.total_distance_km} km</div>`
    }
    <div class="advisory">🧭 ${r.advisory}</div>
    ${avoided}
  </div>`;
}

/* ----------------------------- closures ----------------------------- */
async function loadClosures() {
  const el = document.getElementById("closure-list");
  el.textContent = "Loading…";
  try {
    const data = await api("/api/closures");
    if (!data.segments.length) {
      el.innerHTML = `<p class="lead">No roads at elevated closure risk right now. 🎉</p>`;
      return;
    }
    el.innerHTML =
      `<p class="lead">${data.flagged_count} flagged · ${data.at_risk_count} at elevated risk.</p>` +
      data.segments.map(roadItemHtml).join("");
  } catch (e) {
    el.textContent = "Could not load closures: " + e.message;
  }
}

/* ------------------------------- init ------------------------------- */
checkHealth();
loadAll();
loadNodes();
