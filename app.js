/**
 * SentinelAI Security Operations Center (SOC) Frontend Controller
 * Handles live MJPEG stream overlay, 4-point polygon zone configuration,
 * WebSocket + polling alert queue updates, operator review feedback, and Chart.js telemetry.
 */

const state = {
  drawMode: false,
  draftPoints: [],
  activePolygon: [
    [0.42, 0.30],
    [0.92, 0.30],
    [0.95, 0.92],
    [0.40, 0.92],
  ],
  alerts: [],
  alertFilter: "ALL",
  lastCriticalId: null,
  dismissedCriticalId: null,
  timelineChart: null,
  ws: null,
};

// DOM Elements
const els = {
  utcClock: document.getElementById("utcClock"),
  wsDot: document.getElementById("wsDot"),
  wsText: document.getElementById("wsText"),
  criticalBanner: document.getElementById("criticalBanner"),
  criticalBannerText: document.getElementById("criticalBannerText"),
  criticalBannerInspectBtn: document.getElementById("criticalBannerInspectBtn"),
  criticalBannerDismissBtn: document.getElementById("criticalBannerDismissBtn"),

  kpiStatusDot: document.getElementById("kpiStatusDot"),
  kpiMonitoringText: document.getElementById("kpiMonitoringText"),
  kpiSourceLabel: document.getElementById("kpiSourceLabel"),
  kpiFps: document.getElementById("kpiFps"),
  kpiPersonsTracked: document.getElementById("kpiPersonsTracked"),
  kpiFramesAnalyzed: document.getElementById("kpiFramesAnalyzed"),
  kpiNormalFiltered: document.getElementById("kpiNormalFiltered"),
  kpiCriticalCount: document.getElementById("kpiCriticalCount"),
  kpiSuspiciousCount: document.getElementById("kpiSuspiciousCount"),
  kpiFalseAlarmRate: document.getElementById("kpiFalseAlarmRate"),

  feedContainer: document.getElementById("feedContainer"),
  videoStream: document.getElementById("videoStream"),
  zoneCanvas: document.getElementById("zoneCanvas"),
  drawZoneBtn: document.getElementById("drawZoneBtn"),
  cancelDrawBtn: document.getElementById("cancelDrawBtn"),
  resetZoneBtn: document.getElementById("resetZoneBtn"),
  drawInstructionBadge: document.getElementById("drawInstructionBadge"),
  drawPointCount: document.getElementById("drawPointCount"),
  zoneFeedbackMsg: document.getElementById("zoneFeedbackMsg"),

  afterHoursToggle: document.getElementById("afterHoursToggle"),
  dwellSlider: document.getElementById("dwellSlider"),
  dwellValueLabel: document.getElementById("dwellValueLabel"),

  srcDemoBtn: document.getElementById("srcDemoBtn"),
  srcWebcamBtn: document.getElementById("srcWebcamBtn"),
  videoUploadInput: document.getElementById("videoUploadInput"),
  sourceFeedbackMsg: document.getElementById("sourceFeedbackMsg"),
  uploadProgressWrap: document.getElementById("uploadProgressWrap"),
  uploadProgressText: document.getElementById("uploadProgressText"),
  uploadProgressPercent: document.getElementById("uploadProgressPercent"),
  uploadProgressBar: document.getElementById("uploadProgressBar"),
  activeTracksContainer: document.getElementById("activeTracksContainer"),

  alertFilterTabs: document.getElementById("alertFilterTabs"),
  alertQueueList: document.getElementById("alertQueueList"),

  snapshotModal: document.getElementById("snapshotModal"),
  modalTitle: document.getElementById("modalTitle"),
  modalImage: document.getElementById("modalImage"),
  modalMeta: document.getElementById("modalMeta"),
  modalCloseBtn: document.getElementById("modalCloseBtn"),
};

// ---------------- Clock ----------------
function updateClock() {
  const now = new Date();
  els.utcClock.textContent = now.toISOString().substring(11, 19);
}
setInterval(updateClock, 1000);
updateClock();

// ---------------- Canvas Zone Overlay ----------------
function syncCanvasSize() {
  const rect = els.feedContainer.getBoundingClientRect();
  if (rect.width > 0 && rect.height > 0) {
    els.zoneCanvas.width = Math.round(rect.width);
    els.zoneCanvas.height = Math.round(rect.height);
    renderZoneCanvas();
  }
}

const resizeObserver = new ResizeObserver(syncCanvasSize);
resizeObserver.observe(els.feedContainer);

function renderZoneCanvas() {
  const canvas = els.zoneCanvas;
  const ctx = canvas.getContext("2d");
  if (!ctx) return;

  const w = canvas.width;
  const h = canvas.height;
  ctx.clearRect(0, 0, w, h);

  // Draw active normalized zone subtly when in draw mode so operator sees reference
  if (state.drawMode && state.activePolygon.length >= 3) {
    ctx.save();
    ctx.beginPath();
    state.activePolygon.forEach((pt, idx) => {
      const px = pt[0] * w;
      const py = pt[1] * h;
      if (idx === 0) ctx.moveTo(px, py);
      else ctx.lineTo(px, py);
    });
    ctx.closePath();
    ctx.strokeStyle = "rgba(148, 163, 184, 0.35)";
    ctx.setLineDash([6, 6]);
    ctx.lineWidth = 1.5;
    ctx.stroke();
    ctx.restore();
  }

  // Draw in-progress user polygon points
  if (state.drawMode && state.draftPoints.length > 0) {
    ctx.save();
    ctx.beginPath();
    state.draftPoints.forEach((pt, idx) => {
      const px = pt[0] * w;
      const py = pt[1] * h;
      if (idx === 0) ctx.moveTo(px, py);
      else ctx.lineTo(px, py);
    });
    if (state.draftPoints.length >= 3) {
      ctx.closePath();
      ctx.fillStyle = "rgba(6, 182, 212, 0.20)";
      ctx.fill();
    }
    ctx.strokeStyle = "#22d3ee";
    ctx.lineWidth = 2.5;
    ctx.stroke();

    state.draftPoints.forEach((pt, idx) => {
      const px = pt[0] * w;
      const py = pt[1] * h;
      ctx.beginPath();
      ctx.arc(px, py, 6, 0, Math.PI * 2);
      ctx.fillStyle = "#06b6d4";
      ctx.fill();
      ctx.strokeStyle = "#ffffff";
      ctx.lineWidth = 2;
      ctx.stroke();

      ctx.fillStyle = "#ffffff";
      ctx.font = "bold 11px JetBrains Mono, monospace";
      ctx.fillText(String(idx + 1), px + 9, py - 6);
    });
    ctx.restore();
  }
}

function setDrawMode(enabled) {
  state.drawMode = enabled;
  state.draftPoints = [];
  els.drawPointCount.textContent = "0";

  if (enabled) {
    els.zoneCanvas.classList.remove("pointer-events-none");
    els.zoneCanvas.classList.add("cursor-crosshair");
    els.drawInstructionBadge.classList.remove("hidden");
    els.cancelDrawBtn.classList.remove("hidden");
    els.drawZoneBtn.disabled = true;
    els.drawZoneBtn.classList.add("opacity-50");
  } else {
    els.zoneCanvas.classList.add("pointer-events-none");
    els.zoneCanvas.classList.remove("cursor-crosshair");
    els.drawInstructionBadge.classList.add("hidden");
    els.cancelDrawBtn.classList.add("hidden");
    els.drawZoneBtn.disabled = false;
    els.drawZoneBtn.classList.remove("opacity-50");
  }
  renderZoneCanvas();
}

els.zoneCanvas.addEventListener("click", async (evt) => {
  if (!state.drawMode) return;
  const rect = els.zoneCanvas.getBoundingClientRect();
  const normX = Math.max(0, Math.min(1, (evt.clientX - rect.left) / rect.width));
  const normY = Math.max(0, Math.min(1, (evt.clientY - rect.top) / rect.height));

  state.draftPoints.push([Number(normX.toFixed(4)), Number(normY.toFixed(4))]);
  els.drawPointCount.textContent = String(state.draftPoints.length);
  renderZoneCanvas();

  if (state.draftPoints.length === 4) {
    const completedPolygon = [...state.draftPoints];
    setDrawMode(false);
    await pushZoneConfig({ polygon: completedPolygon }, "Zone updated");
  }
});

els.drawZoneBtn.addEventListener("click", () => setDrawMode(true));
els.cancelDrawBtn.addEventListener("click", () => setDrawMode(false));

els.resetZoneBtn.addEventListener("click", async () => {
  try {
    const res = await fetch("/reset_zone", { method: "POST" });
    const data = await res.json();
    if (res.ok && data.config) {
      state.activePolygon = data.config.polygon;
      showZoneMessage("Default zone restored");
    }
  } catch (err) {
    showZoneMessage("Reset failed", true);
  }
});

function showZoneMessage(msg, isError = false) {
  els.zoneFeedbackMsg.textContent = msg;
  els.zoneFeedbackMsg.className = `text-[11px] font-mono ${
    isError ? "text-red-400" : "text-cyan-400"
  }`;
  setTimeout(() => {
    if (els.zoneFeedbackMsg.textContent === msg) {
      els.zoneFeedbackMsg.textContent = "";
    }
  }, 3000);
}

async function pushZoneConfig(payload, successMsg = "Updated") {
  try {
    const res = await fetch("/update_zone", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) {
      showZoneMessage(data.detail || "Update failed", true);
      return;
    }
    if (data.config && data.config.polygon) {
      state.activePolygon = data.config.polygon;
    }
    showZoneMessage(successMsg);
  } catch (err) {
    showZoneMessage("Connection error", true);
  }
}

// Context Controls
els.afterHoursToggle.addEventListener("change", (e) => {
  const enabled = e.target.checked;
  pushZoneConfig(
    { after_hours_mode: enabled },
    enabled ? "Night mode ON (1.3x)" : "Day mode active"
  );
});

let dwellDebounce = null;
els.dwellSlider.addEventListener("input", (e) => {
  const val = Number(e.target.value);
  els.dwellValueLabel.textContent = `${val}s`;
  clearTimeout(dwellDebounce);
  dwellDebounce = setTimeout(() => {
    pushZoneConfig({ dwell_threshold: val }, `Loitering > ${val}s`);
  }, 200);
});

// Keep quick navigation in sync with the section currently in view on phones.
const mobileNavLinks = Array.from(document.querySelectorAll("[data-nav-target]"));
mobileNavLinks.forEach((link) => {
  link.addEventListener("click", () => {
    mobileNavLinks.forEach((item) => item.removeAttribute("aria-current"));
    link.setAttribute("aria-current", "location");
  });
});

if ("IntersectionObserver" in window && mobileNavLinks.length > 0) {
  const sectionObserver = new IntersectionObserver(
    (entries) => {
      const visibleSection = entries
        .filter((entry) => entry.isIntersecting)
        .sort((a, b) => b.intersectionRatio - a.intersectionRatio)[0];
      if (!visibleSection) return;

      mobileNavLinks.forEach((link) => {
        if (link.dataset.navTarget === visibleSection.target.id) {
          link.setAttribute("aria-current", "location");
        } else {
          link.removeAttribute("aria-current");
        }
      });
    },
    { rootMargin: "-15% 0px -60% 0px", threshold: [0, 0.2, 0.5] }
  );

  ["liveFeed", "alertPanel", "analyticsPanel"].forEach((id) => {
    const section = document.getElementById(id);
    if (section) sectionObserver.observe(section);
  });
}

// ---------------- Video Source Switching ----------------
function setSourceStatus(msg, isError = false) {
  els.sourceFeedbackMsg.textContent = msg;
  els.sourceFeedbackMsg.className = `text-[11px] font-mono ${
    isError ? "text-red-400" : "text-emerald-400"
  }`;
}

async function switchSource(sourceName) {
  setSourceStatus("Switching...");
  try {
    const res = await fetch(`/upload_video?source=${encodeURIComponent(sourceName)}`, {
      method: "POST",
    });
    const data = await res.json();
    if (!res.ok) {
      setSourceStatus(data.detail || "Switch failed", true);
      return;
    }
    setSourceStatus(data.source || "Switched");
  } catch (err) {
    setSourceStatus("Failed to reach backend", true);
  }
}

els.srcDemoBtn.addEventListener("click", () => switchSource("demo"));
els.srcWebcamBtn.addEventListener("click", () => switchSource("0"));

function updateUploadProgress(percent, filename) {
  const safePercent = Math.max(0, Math.min(100, Math.round(percent)));
  els.uploadProgressWrap.classList.remove("hidden");
  els.uploadProgressText.textContent = filename;
  els.uploadProgressPercent.textContent = `${safePercent}%`;
  els.uploadProgressBar.style.width = `${safePercent}%`;
  els.uploadProgressBar.setAttribute("aria-valuenow", String(safePercent));
}

els.videoUploadInput.addEventListener("change", async (e) => {
  const file = e.target.files?.[0];
  if (!file) return;

  const formData = new FormData();
  formData.append("file", file);
  setSourceStatus(`Uploading ${file.name}...`);
  updateUploadProgress(0, `Preparing ${file.name}`);

  const xhr = new XMLHttpRequest();
  xhr.open("POST", "/upload_video");
  xhr.timeout = 10 * 60 * 1000;
  xhr.upload.addEventListener("progress", (event) => {
    if (event.lengthComputable) {
      updateUploadProgress((event.loaded / event.total) * 100, `Uploading ${file.name}`);
    }
  });
  xhr.addEventListener("load", () => {
    let data = {};
    try {
      data = JSON.parse(xhr.responseText);
    } catch (err) {
      setSourceStatus("Server returned an unreadable response", true);
      return;
    }

    if (xhr.status < 200 || xhr.status >= 300) {
      setSourceStatus(data.detail || "Upload failed", true);
      return;
    }

    updateUploadProgress(100, `Ready: ${file.name}`);
    setSourceStatus(`Loaded: ${file.name}`);
    fetchStats();
  });
  xhr.addEventListener("error", () => {
    setSourceStatus("Upload failed. Check your connection and try again.", true);
  });
  xhr.addEventListener("timeout", () => {
    setSourceStatus("Upload timed out. Try a shorter video or a stronger connection.", true);
  });
  xhr.send(formData);
  e.target.value = "";
});

// ---------------- Chart.js Threat Timeline ----------------
function initTimelineChart() {
  const ctx = document.getElementById("threatTimelineChart").getContext("2d");
  state.timelineChart = new Chart(ctx, {
    type: "line",
    data: {
      labels: [],
      datasets: [
        {
          label: "Normal Activity Score",
          data: [],
          borderColor: "#22c55e",
          backgroundColor: "rgba(34, 197, 94, 0.10)",
          borderWidth: 2,
          tension: 0.35,
          fill: true,
          pointRadius: 1.5,
        },
        {
          label: "Peak Threat Risk Score",
          data: [],
          borderColor: "#ef4444",
          backgroundColor: "rgba(239, 68, 68, 0.16)",
          borderWidth: 2.5,
          tension: 0.3,
          fill: true,
          pointRadius: 2.5,
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      animation: { duration: 250 },
      interaction: { mode: "index", intersect: false },
      scales: {
        x: {
          ticks: { color: "#64748b", maxTicksLimit: 10, font: { family: "JetBrains Mono", size: 10 } },
          grid: { color: "rgba(51, 65, 85, 0.25)" },
        },
        y: {
          min: 0,
          max: 100,
          ticks: { color: "#94a3b8", stepSize: 25, font: { family: "JetBrains Mono", size: 10 } },
          grid: { color: "rgba(51, 65, 85, 0.35)" },
        },
      },
      plugins: {
        legend: { display: false },
        tooltip: {
          backgroundColor: "rgba(15, 23, 42, 0.95)",
          borderColor: "rgba(56, 189, 248, 0.4)",
          borderWidth: 1,
          titleFont: { family: "JetBrains Mono" },
          bodyFont: { family: "JetBrains Mono" },
        },
      },
    },
  });
}

function updateTimelineChart(history) {
  if (!state.timelineChart || !Array.isArray(history)) return;
  state.timelineChart.data.labels = history.map((pt) => pt.timestamp);
  state.timelineChart.data.datasets[0].data = history.map((pt) => pt.normal_activity);
  state.timelineChart.data.datasets[1].data = history.map((pt) => pt.threat_score);
  state.timelineChart.update("none");
}

// ---------------- Alert Queue & Operator Review ----------------
function escapeHtml(text) {
  const div = document.createElement("div");
  div.textContent = String(text ?? "");
  return div.innerHTML;
}

function formatTime(isoStr) {
  if (!isoStr) return "--:--:--";
  const d = new Date(isoStr);
  return Number.isNaN(d.getTime()) ? isoStr : d.toLocaleTimeString();
}

function getFilteredAlerts() {
  if (state.alertFilter === "CRITICAL") {
    return state.alerts.filter((a) => a.severity === "CRITICAL");
  }
  if (state.alertFilter === "SUSPICIOUS") {
    return state.alerts.filter((a) => a.severity === "SUSPICIOUS");
  }
  if (state.alertFilter === "PENDING") {
    return state.alerts.filter((a) => a.status === "Pending Review");
  }
  return state.alerts;
}

function renderAlerts() {
  const items = getFilteredAlerts();
  if (items.length === 0) {
    els.alertQueueList.innerHTML = `
      <div class="text-center py-12 text-slate-500 text-xs font-mono">
        No matching alerts in queue. Routine activity is filtered out.
      </div>`;
    return;
  }

  els.alertQueueList.innerHTML = items
    .map((alert) => {
      const isCrit = alert.severity === "CRITICAL";
      const borderCls = isCrit
        ? "border-red-500/50 bg-red-950/15"
        : "border-amber-500/40 bg-amber-950/10";
      const badgeCls = isCrit
        ? "bg-red-500/20 text-red-300 border-red-500/50"
        : "bg-amber-500/20 text-amber-300 border-amber-500/50";
      const barColor = isCrit ? "bg-red-500" : "bg-amber-400";
      const sevLabel = isCrit ? "CRITICAL INTRUDER" : "SUSPICIOUS";

      const reasonsHtml = (alert.reasons || [])
        .map(
          (r) =>
            `<span class="px-1.5 py-0.5 rounded bg-slate-800/90 border border-slate-700 text-[10px] font-mono text-slate-200">${escapeHtml(
              r
            )}</span>`
        )
        .join("");

      let reviewBadge = `<span class="text-[10px] font-mono text-slate-400">Pending Review</span>`;
      if (alert.status === "Confirmed Threat") {
        reviewBadge = `<span class="px-2 py-0.5 rounded bg-red-500/20 border border-red-500/40 text-[10px] font-mono text-red-300">Confirmed Threat</span>`;
      } else if (alert.status === "False Alarm") {
        reviewBadge = `<span class="px-2 py-0.5 rounded bg-emerald-500/15 border border-emerald-500/40 text-[10px] font-mono text-emerald-300">False Alarm</span>`;
      }

      return `
        <article class="rounded-lg border ${borderCls} p-2.5 space-y-2 transition">
          <div class="flex gap-2.5">
            <button
              type="button"
              onclick="openSnapshotModal(${alert.id})"
              class="shrink-0 w-24 h-16 rounded overflow-hidden border border-slate-700 bg-black hover:border-cyan-400 transition"
              title="Click to inspect snapshot"
            >
              <img src="${escapeHtml(alert.snapshot_url)}" alt="Snapshot #${alert.id}" class="w-full h-full object-cover" />
            </button>

            <div class="flex-1 min-w-0">
              <div class="flex items-center justify-between gap-1.5">
                <span class="px-1.5 py-0.5 rounded border text-[10px] font-mono font-bold ${badgeCls}">
                  ${sevLabel}
                </span>
                <span class="text-[10px] font-mono text-slate-400">
                  ID #${alert.tracker_id} • ${formatTime(alert.timestamp)}
                </span>
              </div>

              <!-- 0-100 Risk Score Gauge -->
              <div class="mt-1.5 flex items-center gap-2">
                <div class="flex-1 h-1.5 rounded-full bg-slate-800 overflow-hidden">
                  <div class="h-full ${barColor}" style="width: ${Math.min(100, Math.max(0, alert.risk_score))}%"></div>
                </div>
                <span class="font-mono text-xs font-bold ${isCrit ? "text-red-400" : "text-amber-300"}">
                  ${alert.risk_score}/100
                </span>
              </div>

              <div class="mt-1.5 flex flex-wrap gap-1">
                ${reasonsHtml}
              </div>
            </div>
          </div>

          <div class="flex items-center justify-between gap-2 pt-1.5 border-t border-slate-800/80">
            <div>${reviewBadge}</div>
            <div class="alert-actions flex items-center gap-1.5">
              <button
                type="button"
                onclick="submitReview(${alert.id}, 'Confirmed Threat')"
                class="px-2 py-1 rounded bg-red-600/80 hover:bg-red-500 text-[11px] font-semibold text-white transition"
              >
                Confirm Intruder
              </button>
              <button
                type="button"
                onclick="submitReview(${alert.id}, 'False Alarm')"
                class="px-2 py-1 rounded bg-slate-800 hover:bg-emerald-700/80 border border-slate-700 text-[11px] font-medium text-slate-200 transition"
              >
                Mark Benign
              </button>
            </div>
          </div>
        </article>
      `;
    })
    .join("");
}

window.submitReview = async function submitReview(alertId, status) {
  try {
    const res = await fetch(`/alerts/${alertId}/review`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ status }),
    });
    const data = await res.json();
    if (!res.ok) return;

    const idx = state.alerts.findIndex((a) => a.id === alertId);
    if (idx !== -1) {
      state.alerts[idx] = data.alert;
      renderAlerts();
    }
    if (data.aggregates) {
      els.kpiFalseAlarmRate.textContent = `${data.aggregates.false_alarm_rate.toFixed(1)}%`;
    }
  } catch (err) {
    console.error("Review failed:", err);
  }
};

window.openSnapshotModal = function openSnapshotModal(alertId) {
  const alert = state.alerts.find((a) => a.id === alertId);
  if (!alert) return;

  els.modalTitle.textContent = `ALERT #${alert.id} // TRACKER ID #${alert.tracker_id} // RISK ${alert.risk_score}/100`;
  els.modalImage.src = alert.snapshot_url;
  els.modalMeta.innerHTML = `
    <div class="flex flex-wrap gap-1.5">
      ${(alert.reasons || [])
        .map(
          (r) =>
            `<span class="px-2 py-0.5 rounded bg-slate-800 border border-slate-700 font-mono text-[11px]">${escapeHtml(
              r
            )}</span>`
        )
        .join("")}
    </div>
    <div class="font-mono text-slate-400">Status: <span class="text-white">${escapeHtml(alert.status)}</span></div>
  `;
  els.snapshotModal.classList.remove("hidden");
};

els.modalCloseBtn.addEventListener("click", () => {
  els.snapshotModal.classList.add("hidden");
});
els.snapshotModal.addEventListener("click", (e) => {
  if (e.target === els.snapshotModal) {
    els.snapshotModal.classList.add("hidden");
  }
});

// Filter tabs
els.alertFilterTabs.addEventListener("click", (e) => {
  const btn = e.target.closest("button[data-filter]");
  if (!btn) return;
  state.alertFilter = btn.dataset.filter;
  els.alertFilterTabs.querySelectorAll("button").forEach((b) => b.classList.remove("active"));
  btn.classList.add("active");
  renderAlerts();
});

// Critical Banner actions
els.criticalBannerDismissBtn.addEventListener("click", () => {
  state.dismissedCriticalId = state.lastCriticalId;
  els.criticalBanner.classList.add("hidden");
});
els.criticalBannerInspectBtn.addEventListener("click", () => {
  if (state.lastCriticalId !== null) {
    window.openSnapshotModal(state.lastCriticalId);
  }
});

function showCriticalBanner(alert) {
  if (!alert || alert.id === state.dismissedCriticalId) return;
  state.lastCriticalId = alert.id;
  els.criticalBannerText.textContent = `Tracker #${alert.tracker_id} | Score ${alert.risk_score}/100 | ${(alert.reasons || []).join(", ")}`;
  els.criticalBanner.classList.remove("hidden");
}

// ---------------- Polling & WebSocket ----------------
async function fetchAlerts() {
  try {
    const res = await fetch("/alerts?limit=40");
    if (!res.ok) return;
    const data = await res.json();
    state.alerts = data.items || [];
    renderAlerts();
  } catch (err) {
    console.debug("Alert fetch error:", err);
  }
}

async function fetchStats() {
  try {
    const res = await fetch("/stats");
    if (!res.ok) return;
    const stats = await res.json();

    // Update KPI cards
    const active = Boolean(stats.monitoring_active);
    els.kpiMonitoringText.textContent = active ? "ONLINE" : "DEGRADED";
    els.kpiMonitoringText.className = `text-base font-bold font-mono ${
      active ? "text-emerald-400" : "text-red-400"
    }`;
    els.kpiStatusDot.className = `h-2.5 w-2.5 rounded-full ${
      active ? "bg-emerald-400 animate-pulse" : "bg-red-500"
    }`;
    els.kpiSourceLabel.textContent = `Source: ${stats.active_source || "unknown"}`;
    els.kpiFps.textContent = `${Number(stats.current_fps || 0).toFixed(1)} FPS`;

    els.kpiPersonsTracked.textContent = String(stats.total_persons_tracked ?? 0);
    els.kpiFramesAnalyzed.textContent = String(stats.total_frames_analyzed ?? 0);
    els.kpiNormalFiltered.textContent = `${Number(stats.normal_filtered_pct ?? 100).toFixed(1)}%`;
    els.kpiCriticalCount.textContent = String(stats.critical_alerts ?? 0);
    els.kpiSuspiciousCount.textContent = String(stats.suspicious_count ?? 0);
    els.kpiFalseAlarmRate.textContent = `${Number(stats.false_alarm_rate ?? 0).toFixed(1)}%`;

    if (Array.isArray(stats.zone_polygon)) {
      state.activePolygon = stats.zone_polygon;
    }

    // Sync controls if changed externally
    if (typeof stats.after_hours_mode === "boolean") {
      els.afterHoursToggle.checked = stats.after_hours_mode;
    }
    if (typeof stats.dwell_threshold === "number" && document.activeElement !== els.dwellSlider) {
      els.dwellSlider.value = String(stats.dwell_threshold);
      els.dwellValueLabel.textContent = `${stats.dwell_threshold}s`;
    }

    // Render live tracks strip
    const tracks = stats.active_tracks || [];
    if (tracks.length === 0) {
      els.activeTracksContainer.innerHTML = `<span class="text-xs text-slate-500 italic">No subjects currently in FOV</span>`;
    } else {
      els.activeTracksContainer.innerHTML = tracks
        .map((t) => {
          const cls =
            t.severity === "CRITICAL"
              ? "bg-red-500/20 border-red-500/50 text-red-300"
              : t.severity === "SUSPICIOUS"
              ? "bg-amber-500/20 border-amber-500/50 text-amber-300"
              : "bg-emerald-500/15 border-emerald-500/40 text-emerald-300";
          const dwellTxt = t.in_zone ? ` • ${t.dwell_seconds}s` : "";
          return `<span class="px-2 py-0.5 rounded border text-[11px] font-mono ${cls}">ID #${t.tracker_id}: ${t.risk_score}/100${dwellTxt}</span>`;
        })
        .join("");
    }

    if (stats.latest_critical_alert && stats.latest_critical_alert.id !== state.lastCriticalId) {
      showCriticalBanner(stats.latest_critical_alert);
    }

    updateTimelineChart(stats.timeline_history || []);
  } catch (err) {
    console.debug("Stats fetch error:", err);
  }
}

function connectAlertWebSocket() {
  const proto = window.location.protocol === "https:" ? "wss" : "ws";
  const wsUrl = `${proto}://${window.location.host}/ws/alerts`;
  const ws = new WebSocket(wsUrl);
  state.ws = ws;

  ws.onopen = () => {
    els.wsDot.className = "h-2 w-2 rounded-full bg-emerald-400";
    els.wsText.textContent = "LIVE TELEMETRY";
  };

  ws.onmessage = (event) => {
    try {
      const msg = JSON.parse(event.data);
      if (msg.type === "alert" && msg.data) {
        const incoming = msg.data;
        const exists = state.alerts.some((a) => a.id === incoming.id);
        if (!exists) {
          state.alerts.unshift(incoming);
          state.alerts = state.alerts.slice(0, 60);
          renderAlerts();
        }
        if (incoming.severity === "CRITICAL") {
          showCriticalBanner(incoming);
        }
      }
    } catch (err) {
      console.debug("WS message parse error:", err);
    }
  };

  ws.onclose = () => {
    els.wsDot.className = "h-2 w-2 rounded-full bg-amber-400";
    els.wsText.textContent = "POLLING FALLBACK";
    setTimeout(connectAlertWebSocket, 3000);
  };
}

// Initialize Dashboard
initTimelineChart();
syncCanvasSize();
fetchAlerts();
fetchStats();
connectAlertWebSocket();
setInterval(fetchStats, 1200);
setInterval(fetchAlerts, 4000);
