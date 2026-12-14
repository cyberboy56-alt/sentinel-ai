(() => {
  const simulatedMode = new URLSearchParams(window.location.search).get("mode") === "simulated";
  if (!simulatedMode) {
    import("./pages-local.js").catch((error) => {
      console.error("Unable to load browser-local SentinelAI analysis:", error);
      const status = document.getElementById("kpiMonitoringText");
      if (status) status.textContent = "LOCAL AI UNAVAILABLE";
      const feedback = document.getElementById("sourceFeedbackMsg");
      if (feedback) feedback.textContent = `Could not load local AI: ${error.message}`;
    });
    return;
  }

  const byId = (id) => document.getElementById(id);
  const sampleAlerts = [
    {
      id: 2408,
      severity: "CRITICAL",
      tracker: 42,
      score: 86,
      time: "02:11:07 UTC",
      reasons: ["Restricted Zone Breach", "Loitering > 10s", "Crouching Posture"],
    },
    {
      id: 2406,
      severity: "SUSPICIOUS",
      tracker: 31,
      score: 61,
      time: "02:09:42 UTC",
      reasons: ["Restricted Zone Breach", "After-Hours"],
    },
    {
      id: 2404,
      severity: "SUSPICIOUS",
      tracker: 18,
      score: 44,
      time: "02:08:19 UTC",
      reasons: ["Loitering > 10s"],
    },
  ];

  const notice = document.createElement("aside");
  notice.className =
    "border-b border-amber-400/40 bg-amber-950/90 px-4 py-2 text-center text-xs text-amber-100";
  notice.setAttribute("role", "status");
  notice.innerHTML =
    '<strong class="font-mono tracking-wider text-amber-300">STATIC DEMO PREVIEW</strong>' +
    '<span class="ml-2">Metrics and alerts are simulated. Demo and selected videos play locally in your browser; no video is uploaded or analyzed.</span>';
  document.body.prepend(notice);

  const updateClock = () => {
    const clock = byId("utcClock");
    if (clock) clock.textContent = new Date().toISOString().slice(11, 19);
  };
  updateClock();
  window.setInterval(updateClock, 1000);

  const values = {
    kpiMonitoringText: "STATIC DEMO",
    kpiSourceLabel: "Source: simulated scenario",
    kpiFps: "-- FPS",
    kpiPersonsTracked: "2",
    kpiFramesAnalyzed: "18,420",
    kpiNormalFiltered: "94.2%",
    kpiCriticalCount: "1",
    kpiSuspiciousCount: "2",
    kpiFalseAlarmRate: "N/A",
  };
  Object.entries(values).forEach(([id, value]) => {
    const element = byId(id);
    if (element) element.textContent = value;
  });

  const statusText = byId("kpiMonitoringText");
  if (statusText) statusText.className = "text-base font-bold font-mono text-amber-300";
  const statusDot = byId("kpiStatusDot");
  if (statusDot) statusDot.className = "h-2.5 w-2.5 rounded-full bg-amber-400";
  const wsDot = byId("wsDot");
  if (wsDot) wsDot.className = "h-2 w-2 rounded-full bg-amber-400";
  const wsText = byId("wsText");
  if (wsText) wsText.textContent = "STATIC PREVIEW";

  let previewVideo = null;
  let placeholderScene = null;
  const feed = byId("feedContainer");
  if (feed) {
    const video = byId("videoStream");
    const canvas = byId("zoneCanvas");
    if (video) video.remove();
    if (canvas) canvas.remove();

    const scene = document.createElement("div");
    scene.className = "absolute inset-0 bg-slate-950";
    scene.innerHTML = `
      <svg class="h-full w-full" viewBox="0 0 960 540" role="img" aria-label="Illustrated simulated surveillance zone">
        <defs>
          <pattern id="demo-grid" width="40" height="40" patternUnits="userSpaceOnUse">
            <path d="M 40 0 L 0 0 0 40" fill="none" stroke="#1e293b" stroke-width="1"/>
          </pattern>
          <linearGradient id="demo-glow" x1="0" x2="1" y1="0" y2="1">
            <stop offset="0" stop-color="#22d3ee" stop-opacity=".2"/>
            <stop offset="1" stop-color="#22d3ee" stop-opacity=".03"/>
          </linearGradient>
        </defs>
        <rect width="960" height="540" fill="#080f1c"/>
        <rect width="960" height="540" fill="url(#demo-grid)"/>
        <path d="M0 390H960M310 0V540M700 0V540" stroke="#334155" stroke-width="3" stroke-dasharray="10 10"/>
        <rect x="45" y="52" width="245" height="130" rx="8" fill="#111c2c" stroke="#334155"/>
        <rect x="735" y="70" width="180" height="105" rx="8" fill="#111c2c" stroke="#334155"/>
        <polygon points="500,95 880,95 900,448 490,448" fill="url(#demo-glow)" stroke="#22d3ee" stroke-width="3" stroke-dasharray="10 7"/>
        <text x="520" y="128" fill="#67e8f9" font-family="monospace" font-size="16">RESTRICTED ZONE</text>
        <circle cx="605" cy="292" r="20" fill="#7f1d1d" stroke="#f87171" stroke-width="3"/>
        <path d="M605 314v82m-28-48 28-18 30 18m-30 48-24 44m24-44 27 44" fill="none" stroke="#f87171" stroke-width="10" stroke-linecap="round" stroke-linejoin="round"/>
        <rect x="557" y="255" width="98" height="174" rx="8" fill="none" stroke="#ef4444" stroke-width="3"/>
        <text x="557" y="246" fill="#fca5a5" font-family="monospace" font-size="14">DEMO TRACK #042 • 86</text>
        <circle cx="372" cy="334" r="16" fill="#064e3b" stroke="#34d399" stroke-width="3"/>
        <path d="M372 352v72m-24-42 24-16 24 16m-24 42-20 38m20-38 20 38" fill="none" stroke="#34d399" stroke-width="9" stroke-linecap="round" stroke-linejoin="round"/>
        <rect x="331" y="300" width="82" height="166" rx="8" fill="none" stroke="#34d399" stroke-width="3"/>
        <text x="330" y="291" fill="#a7f3d0" font-family="monospace" font-size="14">DEMO TRACK #018 • 12</text>
        <text x="28" y="510" fill="#64748b" font-family="monospace" font-size="13">SYNTHETIC SCHEMATIC — NO CAMERA FEED</text>
      </svg>
      <div class="absolute left-3 top-3 rounded border border-amber-400/50 bg-amber-950/80 px-2 py-1 font-mono text-[10px] tracking-wider text-amber-200">SIMULATED SCENARIO</div>
    `;
    feed.appendChild(scene);
    placeholderScene = scene;

    previewVideo = document.createElement("video");
    previewVideo.className = "absolute inset-0 z-10 h-full w-full bg-black object-contain";
    previewVideo.controls = true;
    previewVideo.playsInline = true;
    previewVideo.preload = "metadata";
    previewVideo.hidden = true;
    previewVideo.setAttribute("aria-label", "Local video preview; no AI analysis");
    feed.appendChild(previewVideo);
  }

  const tracks = byId("activeTracksContainer");
  if (tracks) {
    tracks.innerHTML =
      '<span class="rounded border border-red-500/50 bg-red-500/15 px-2 py-0.5 font-mono text-[11px] text-red-300">DEMO #042 · 86/100</span>' +
      '<span class="rounded border border-emerald-500/40 bg-emerald-500/10 px-2 py-0.5 font-mono text-[11px] text-emerald-300">DEMO #018 · 12/100</span>';
  }

  const disableControl = (id) => {
    const element = byId(id);
    if (!element) return;
    element.disabled = true;
    element.title = "Unavailable in the static demo preview.";
  };
  [
    "drawZoneBtn",
    "cancelDrawBtn",
    "resetZoneBtn",
    "afterHoursToggle",
    "dwellSlider",
    "srcWebcamBtn",
  ].forEach(disableControl);

  const uploadLabel = document.querySelector('label[for="videoUploadInput"]');
  if (uploadLabel) {
    uploadLabel.classList.remove("cursor-not-allowed", "opacity-50");
    uploadLabel.title = "Preview this video locally; it is not uploaded or analyzed.";
  }

  const sourceMessage = byId("sourceFeedbackMsg");
  if (sourceMessage) sourceMessage.textContent = "Static mode: local playback only";
  const zoneMessage = byId("zoneFeedbackMsg");
  if (zoneMessage) zoneMessage.textContent = "Static preview";

  let activeFileUrl = null;
  let currentPreviewName = "";
  const setSourceStatus = (message, isError = false) => {
    if (!sourceMessage) return;
    sourceMessage.textContent = message;
    sourceMessage.className = `text-[11px] font-mono ${
      isError ? "text-red-400" : "text-emerald-400"
    }`;
  };
  const setLocalVideoPreview = (src, name, isObjectUrl = false) => {
    if (!previewVideo) {
      setSourceStatus("Video preview is unavailable in this browser.", true);
      return;
    }

    if (activeFileUrl) URL.revokeObjectURL(activeFileUrl);
    activeFileUrl = isObjectUrl ? src : null;
    currentPreviewName = name;
    previewVideo.src = src;
    previewVideo.hidden = false;
    if (placeholderScene) placeholderScene.classList.add("hidden");
    const sourceLabel = byId("kpiSourceLabel");
    if (sourceLabel) sourceLabel.textContent = `Source: ${name} (local preview)`;

    setSourceStatus(`Loading ${name} · local preview only`);
    previewVideo.load();
    const playRequest = previewVideo.play();
    if (playRequest && typeof playRequest.then === "function") {
      playRequest
        .then(() => setSourceStatus(`Playing ${name} · local preview only`))
        .catch(() => {
          if (!previewVideo.error) {
            setSourceStatus(`Ready: ${name}. Press Play to start.`);
          }
        });
    }
  };

  if (previewVideo) {
    previewVideo.addEventListener("error", () => {
      previewVideo.hidden = true;
      if (placeholderScene) placeholderScene.classList.remove("hidden");
      setSourceStatus(
        `Unable to preview ${currentPreviewName}: this browser cannot decode its video codec. Try H.264 MP4 or WebM.`,
        true
      );
    });
    window.addEventListener(
      "pagehide",
      () => {
        if (activeFileUrl) URL.revokeObjectURL(activeFileUrl);
      },
      { once: true }
    );
  }

  const demoButton = byId("srcDemoBtn");
  if (demoButton) {
    demoButton.disabled = false;
    demoButton.removeAttribute("title");
    demoButton.addEventListener("click", () => {
      setLocalVideoPreview(
        "./static/demo_intrusion_preview.mp4",
        "Sample demo clip"
      );
    });
  }

  const videoUploadInput = byId("videoUploadInput");
  if (videoUploadInput) {
    videoUploadInput.disabled = false;
    videoUploadInput.addEventListener("change", (event) => {
      const file = event.target.files?.[0];
      if (!file) return;

      const supportedVideo =
        file.type.startsWith("video/") || /\.(mp4|avi|mov|mkv|webm)$/i.test(file.name);
      if (!supportedVideo) {
        setSourceStatus("Choose a supported video file.", true);
        videoUploadInput.value = "";
        return;
      }

      setLocalVideoPreview(URL.createObjectURL(file), file.name, true);
      videoUploadInput.value = "";
    });
  }

  const alertQueue = byId("alertQueueList");
  const filterTabs = byId("alertFilterTabs");
  const renderAlerts = (filter = "ALL") => {
    const visibleAlerts = sampleAlerts.filter(
      (alert) =>
        filter === "ALL" ||
        filter === alert.severity ||
        filter === "PENDING"
    );
    if (!alertQueue) return;
    alertQueue.innerHTML = visibleAlerts
      .map((alert) => {
        const critical = alert.severity === "CRITICAL";
        const severityClass = critical
          ? "border-red-500/50 bg-red-950/15"
          : "border-amber-500/40 bg-amber-950/10";
        const badgeClass = critical
          ? "border-red-500/50 bg-red-500/20 text-red-300"
          : "border-amber-500/50 bg-amber-500/20 text-amber-300";
        const barClass = critical ? "bg-red-500" : "bg-amber-400";
        const reasonBadges = alert.reasons
          .map(
            (reason) =>
              `<span class="rounded border border-slate-700 bg-slate-800/90 px-1.5 py-0.5 font-mono text-[10px] text-slate-200">${reason}</span>`
          )
          .join("");
        return `
          <article class="space-y-2 rounded-lg border ${severityClass} p-2.5" data-demo-severity="${alert.severity}">
            <div class="flex gap-2.5">
              <div class="flex h-16 w-24 shrink-0 items-center justify-center rounded border border-slate-700 bg-slate-950 text-center font-mono text-[10px] text-slate-400">DEMO<br>FRAME</div>
              <div class="min-w-0 flex-1">
                <div class="flex items-center justify-between gap-1.5">
                  <span class="rounded border px-1.5 py-0.5 font-mono text-[10px] font-bold ${badgeClass}">${critical ? "CRITICAL INTRUDER" : "SUSPICIOUS"}</span>
                  <span class="font-mono text-[10px] text-slate-400">#${alert.tracker} · ${alert.time}</span>
                </div>
                <div class="mt-1.5 flex items-center gap-2">
                  <div class="h-1.5 flex-1 overflow-hidden rounded-full bg-slate-800"><div class="h-full ${barClass}" style="width:${alert.score}%"></div></div>
                  <span class="font-mono text-xs font-bold ${critical ? "text-red-400" : "text-amber-300"}">${alert.score}/100</span>
                </div>
                <div class="mt-1.5 flex flex-wrap gap-1">${reasonBadges}</div>
              </div>
            </div>
            <div class="flex items-center justify-between gap-2 border-t border-slate-800/80 pt-1.5">
              <span class="font-mono text-[10px] text-slate-400">SIMULATED · Pending</span>
              <div class="flex gap-1.5">
                <button type="button" disabled title="Operator review requires the backend." class="cursor-not-allowed rounded bg-red-600/50 px-2 py-1 text-[11px] font-semibold text-white/70">Confirm Intruder</button>
                <button type="button" disabled title="Operator review requires the backend." class="cursor-not-allowed rounded border border-slate-700 bg-slate-800 px-2 py-1 text-[11px] font-medium text-slate-400">Mark Benign</button>
              </div>
            </div>
          </article>`;
      })
      .join("");
  };

  if (filterTabs) {
    filterTabs.addEventListener("click", (event) => {
      const button = event.target.closest("button[data-filter]");
      if (!button) return;
      filterTabs.querySelectorAll("button[data-filter]").forEach((tab) => {
        tab.classList.toggle("active", tab === button);
      });
      renderAlerts(button.dataset.filter || "ALL");
    });
  }
  renderAlerts();

  const chartCanvas = byId("threatTimelineChart");
  if (chartCanvas && window.Chart) {
    new window.Chart(chartCanvas, {
      type: "line",
      data: {
        labels: ["02:05", "02:06", "02:07", "02:08", "02:09", "02:10", "02:11"],
        datasets: [
          {
            label: "Normal Activity",
            data: [9, 12, 8, 11, 10, 13, 9],
            borderColor: "#34d399",
            backgroundColor: "rgba(52, 211, 153, .08)",
            fill: true,
            tension: 0.35,
          },
          {
            label: "Peak Threat Risk",
            data: [12, 14, 18, 44, 61, 72, 86],
            borderColor: "#ef4444",
            backgroundColor: "rgba(239, 68, 68, .08)",
            fill: true,
            tension: 0.35,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: false,
        scales: {
          x: { ticks: { color: "#64748b" }, grid: { color: "rgba(51, 65, 85, .25)" } },
          y: { min: 0, max: 100, ticks: { color: "#94a3b8", stepSize: 25 }, grid: { color: "rgba(51, 65, 85, .35)" } },
        },
        plugins: {
          legend: { labels: { color: "#cbd5e1", font: { family: "JetBrains Mono" } } },
        },
      },
    });
  }
})();
