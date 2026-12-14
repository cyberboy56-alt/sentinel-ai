(() => {
  const VISION_VERSION = "1.4.0";
  const OBJECT_MODEL =
    "https://storage.googleapis.com/mediapipe-models/object_detector/efficientdet_lite0/float16/1/efficientdet_lite0.tflite";
  const POSE_MODEL =
    "https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_lite/float16/1/pose_landmarker_lite.task";
  const FRAME_INTERVAL_MS = 200;
  const ALERT_COOLDOWN_MS = 12000;
  const byId = (id) => document.getElementById(id);
  const els = {
    banner: byId("criticalBanner"),
    bannerText: byId("criticalBannerText"),
    statusDot: byId("kpiStatusDot"),
    monitoring: byId("kpiMonitoringText"),
    source: byId("kpiSourceLabel"),
    fps: byId("kpiFps"),
    persons: byId("kpiPersonsTracked"),
    frames: byId("kpiFramesAnalyzed"),
    normal: byId("kpiNormalFiltered"),
    critical: byId("kpiCriticalCount"),
    suspicious: byId("kpiSuspiciousCount"),
    falseAlarmRate: byId("kpiFalseAlarmRate"),
    feed: byId("feedContainer"),
    image: byId("videoStream"),
    canvas: byId("zoneCanvas"),
    webcamButton: byId("srcWebcamBtn"),
    sampleButton: byId("srcDemoBtn"),
    uploadInput: byId("videoUploadInput"),
    sourceMessage: byId("sourceFeedbackMsg"),
    zoneMessage: byId("zoneFeedbackMsg"),
    drawButton: byId("drawZoneBtn"),
    cancelDrawButton: byId("cancelDrawBtn"),
    resetZoneButton: byId("resetZoneBtn"),
    afterHours: byId("afterHoursToggle"),
    dwellSlider: byId("dwellSlider"),
    dwellLabel: byId("dwellValueLabel"),
    tracks: byId("activeTracksContainer"),
    alertQueue: byId("alertQueueList"),
    alertFilters: byId("alertFilterTabs"),
    chartCanvas: byId("threatTimelineChart"),
    wsDot: byId("wsDot"),
    wsText: byId("wsText"),
  };
  const defaultZone = [
    [0.42, 0.3],
    [0.92, 0.3],
    [0.95, 0.92],
    [0.4, 0.92],
  ];
  const state = {
    active: false,
    starting: false,
    runId: 0,
    stream: null,
    videoUrl: null,
    detector: null,
    poseLandmarker: null,
    modelPromise: null,
    lastVideoTime: -1,
    lastTimestampMs: 0,
    lastFrameMs: 0,
    frameHandle: 0,
    source: "",
    tracks: new Map(),
    nextTrackerId: 1,
    zone: defaultZone,
    afterHours: false,
    dwellThreshold: 10,
    drawing: false,
    draftPoints: [],
    alertFilter: "ALL",
    alerts: [],
    reviewCount: 0,
    falseAlarmCount: 0,
    totalFrames: 0,
    personObservations: 0,
    normalObservations: 0,
    currentTracks: [],
    timeline: [],
    lastTimelineSampleMs: 0,
    chart: null,
    dismissedCriticalId: null,
  };

  const captureVideo = document.createElement("video");
  captureVideo.id = "videoStream";
  captureVideo.className = els.image.className;
  captureVideo.autoplay = true;
  captureVideo.muted = true;
  captureVideo.playsInline = true;
  captureVideo.setAttribute("aria-label", "Browser-local SentinelAI analysis feed");
  els.image.replaceWith(captureVideo);

  const notice = document.createElement("aside");
  notice.className =
    "border-b border-cyan-400/40 bg-cyan-950/90 px-4 py-2 text-center text-xs text-cyan-100";
  notice.setAttribute("role", "status");
  notice.textContent =
    "BROWSER-LOCAL AI - Video, detections, and reviews stay in this browser. Public MediaPipe models are downloaded from Google; camera frames are never uploaded.";
  document.body.prepend(notice);

  const emptyState = document.createElement("div");
  emptyState.className =
    "absolute inset-0 z-10 flex items-center justify-center bg-slate-950/90 px-4 text-center font-mono text-sm text-slate-400";
  emptyState.textContent =
    "Choose the sample clip, your own video, or webcam to start local AI analysis.";
  els.feed.appendChild(emptyState);

  const stopButton = document.createElement("button");
  stopButton.type = "button";
  stopButton.textContent = "Stop Analysis";
  stopButton.className =
    "hidden rounded-md border border-red-500/50 bg-red-950/50 px-3 py-2 text-xs font-semibold text-red-200 hover:bg-red-900/70";
  els.webcamButton.insertAdjacentElement("afterend", stopButton);

  function setStatus(message, isError = false) {
    els.sourceMessage.textContent = message;
    els.sourceMessage.className = `text-[11px] font-mono ${
      isError ? "text-red-400" : "text-emerald-400"
    }`;
    if (isError) {
      els.monitoring.textContent = "LOCAL AI ERROR";
      els.monitoring.className = "text-base font-bold font-mono text-red-400";
      els.statusDot.className = "h-2.5 w-2.5 rounded-full bg-red-400";
    }
  }

  function setZoneStatus(message, isError = false) {
    els.zoneMessage.textContent = message;
    els.zoneMessage.className = `text-[11px] font-mono ${
      isError ? "text-red-400" : "text-cyan-400"
    }`;
  }

  function setSourceControls(enabled) {
    els.webcamButton.disabled = !enabled;
    els.sampleButton.disabled = !enabled;
    els.uploadInput.disabled = !enabled;
    stopButton.classList.toggle("hidden", enabled);
    [els.drawButton, els.resetZoneButton, els.afterHours, els.dwellSlider].forEach(
      (control) => {
        control.disabled = !state.active;
      }
    );
  }

  async function createModels(delegate) {
    const moduleUrl = `https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@${VISION_VERSION}/vision_bundle.mjs`;
    const visionUrl = `https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@${VISION_VERSION}/wasm`;
    const { FilesetResolver, ObjectDetector, PoseLandmarker } = await import(moduleUrl);
    const vision = await FilesetResolver.forVisionTasks(visionUrl);
    const detector = await ObjectDetector.createFromOptions(vision, {
      baseOptions: { modelAssetPath: OBJECT_MODEL, delegate },
      runningMode: "VIDEO",
      scoreThreshold: 0.4,
      maxResults: 12,
    });
    try {
      const poseLandmarker = await PoseLandmarker.createFromOptions(vision, {
        baseOptions: { modelAssetPath: POSE_MODEL, delegate },
        runningMode: "VIDEO",
        numPoses: 8,
        minPoseDetectionConfidence: 0.4,
        minPosePresenceConfidence: 0.4,
        minTrackingConfidence: 0.4,
      });
      return { detector, poseLandmarker };
    } catch (error) {
      detector.close();
      throw error;
    }
  }

  async function ensureModels() {
    if (state.detector && state.poseLandmarker) return;
    if (!state.modelPromise) {
      state.modelPromise = (async () => {
        try {
          return await createModels("GPU");
        } catch (gpuError) {
          console.warn("GPU inference unavailable; retrying with CPU:", gpuError);
          return createModels("CPU");
        }
      })().catch((error) => {
        state.modelPromise = null;
        throw error;
      });
    }
    const models = await state.modelPromise;
    state.detector = models.detector;
    state.poseLandmarker = models.poseLandmarker;
  }

  function resetRunMetrics() {
    state.tracks.clear();
    state.nextTrackerId = 1;
    state.alerts = [];
    state.reviewCount = 0;
    state.falseAlarmCount = 0;
    state.totalFrames = 0;
    state.personObservations = 0;
    state.normalObservations = 0;
    state.currentTracks = [];
    state.timeline = [];
    state.lastTimelineSampleMs = 0;
    state.lastFrameMs = 0;
    state.lastVideoTime = -1;
    state.lastTimestampMs = 0;
    state.dismissedCriticalId = null;
    renderAlerts();
    renderChart();
    updateStats();
  }

  function stopMedia() {
    if (state.stream) {
      state.stream.getTracks().forEach((track) => track.stop());
      state.stream = null;
    }
    captureVideo.pause();
    captureVideo.srcObject = null;
    captureVideo.removeAttribute("src");
    captureVideo.load();
    if (state.videoUrl) {
      URL.revokeObjectURL(state.videoUrl);
      state.videoUrl = null;
    }
  }

  function stopAnalysis(message = "Analysis stopped") {
    state.runId += 1;
    state.active = false;
    state.starting = false;
    if (state.frameHandle) cancelAnimationFrame(state.frameHandle);
    state.frameHandle = 0;
    stopMedia();
    state.currentTracks = [];
    state.currentFps = 0;
    emptyState.classList.remove("hidden");
    setSourceControls(true);
    els.source.textContent = "Source: none";
    setStatus(message);
    updateStats();
    drawOverlay();
  }

  function clearAndPrepareSource(source) {
    resetRunMetrics();
    state.source = source;
    els.source.textContent = `Source: ${source}`;
    emptyState.classList.add("hidden");
    state.starting = true;
    setSourceControls(false);
    setStatus("Loading browser-local AI models...");
  }

  async function startCamera() {
    stopAnalysis("Requesting camera permission...");
    const runId = state.runId;
    clearAndPrepareSource("Browser webcam");
    try {
      if (!navigator.mediaDevices?.getUserMedia) {
        throw new Error("Secure browser camera access is not available.");
      }
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: false,
        video: { width: { ideal: 640 }, height: { ideal: 480 }, frameRate: { ideal: 15 } },
      });
      if (state.runId !== runId) {
        stream.getTracks().forEach((track) => track.stop());
        return;
      }
      state.stream = stream;
      captureVideo.srcObject = state.stream;
      await captureVideo.play();
      if (state.runId !== runId) return;
      await ensureModels();
      if (state.runId !== runId) return;
      beginAnalysis(runId);
    } catch (error) {
      if (state.runId === runId) stopAnalysis(`Camera or model error: ${error.message}`);
    }
  }

  async function startVideo(url, sourceName, revokeOnStop = false) {
    stopAnalysis("Preparing video...");
    const runId = state.runId;
    clearAndPrepareSource(sourceName);
    try {
      captureVideo.srcObject = null;
      captureVideo.src = url;
      captureVideo.loop = true;
      captureVideo.muted = true;
      captureVideo.playsInline = true;
      if (revokeOnStop) state.videoUrl = url;
      await captureVideo.play();
      if (state.runId !== runId) return;
      await ensureModels();
      if (state.runId !== runId) return;
      beginAnalysis(runId);
    } catch (error) {
      if (state.runId === runId) stopAnalysis(`Video or model error: ${error.message}`);
    }
  }

  function beginAnalysis(runId) {
    if (state.runId !== runId) return;
    state.starting = false;
    state.active = true;
    state.lastVideoTime = -1;
    setSourceControls(false);
    els.monitoring.textContent = "LOCAL AI ACTIVE";
    els.monitoring.className = "text-base font-bold font-mono text-emerald-400";
    els.statusDot.className = "h-2.5 w-2.5 rounded-full bg-emerald-400 animate-pulse";
    els.wsText.textContent = "ON-DEVICE";
    els.wsDot.className = "h-2 w-2 rounded-full bg-emerald-400";
    setStatus("Analyzing locally - frames are not uploaded");
    state.frameHandle = requestAnimationFrame((time) => analyzeLoop(time, runId));
  }

  function area(box) {
    return Math.max(0, box.width) * Math.max(0, box.height);
  }

  function intersectionOverUnion(a, b) {
    const left = Math.max(a.x, b.x);
    const top = Math.max(a.y, b.y);
    const right = Math.min(a.x + a.width, b.x + b.width);
    const bottom = Math.min(a.y + a.height, b.y + b.height);
    const overlap = Math.max(0, right - left) * Math.max(0, bottom - top);
    const union = area(a) + area(b) - overlap;
    return union > 0 ? overlap / union : 0;
  }

  function detectPeople(video, timestampMs) {
    const result = state.detector.detectForVideo(video, timestampMs);
    const width = video.videoWidth;
    const height = video.videoHeight;
    return (result.detections || [])
      .map((detection) => {
        const category = (detection.categories || []).find(
          (item) =>
            String(item.categoryName || "").toLowerCase() === "person" ||
            item.index === 0
        );
        if (!category || !detection.boundingBox) return null;
        const box = detection.boundingBox;
        const x = Math.max(0, box.originX);
        const y = Math.max(0, box.originY);
        const right = Math.min(width, box.originX + box.width);
        const bottom = Math.min(height, box.originY + box.height);
        if (right <= x || bottom <= y) return null;
        return {
          bbox: { x, y, width: right - x, height: bottom - y },
          confidence: Number(category.score || 0),
        };
      })
      .filter(Boolean);
  }

  function poseLandmarksToPixels(landmarks, width, height) {
    return (landmarks || []).map((point) => ({
      x: point.x * width,
      y: point.y * height,
      score: Math.max(Number(point.visibility ?? 1), Number(point.presence ?? 0)),
    }));
  }

  function matchPoses(detections, poseResult, width, height) {
    const available = detections.map((detection) => ({
      bbox: detection.bbox,
      keypoints: null,
      overlap: 0,
    }));
    for (const rawLandmarks of poseResult.landmarks || []) {
      const keypoints = poseLandmarksToPixels(rawLandmarks, width, height);
      const visible = keypoints.filter((point) => point.score > 0.2);
      if (visible.length < 5) continue;
      const left = Math.min(...visible.map((point) => point.x));
      const top = Math.min(...visible.map((point) => point.y));
      const right = Math.max(...visible.map((point) => point.x));
      const bottom = Math.max(...visible.map((point) => point.y));
      const poseBox = { x: left, y: top, width: right - left, height: bottom - top };
      let best = -1;
      let bestIou = 0;
      available.forEach((candidate, index) => {
        if (candidate.keypoints) return;
        const overlap = intersectionOverUnion(candidate.bbox, poseBox);
        if (overlap > bestIou) {
          best = index;
          bestIou = overlap;
        }
      });
      if (best >= 0 && bestIou >= 0.05) {
        available[best].keypoints = keypoints;
      }
    }
    return available.map((item) => item.keypoints);
  }

  function meanPoint(points) {
    if (!points.length) return null;
    return {
      x: points.reduce((sum, point) => sum + point.x, 0) / points.length,
      y: points.reduce((sum, point) => sum + point.y, 0) / points.length,
    };
  }

  function analyzePosture(box, points) {
    const width = Math.max(1, box.width);
    const height = Math.max(1, box.height);
    let crouching = width / height > 0.98;
    let handsFlag = false;
    const tags = [];
    if (!points || points.length < 29) return { crouching, handsFlag, tags };

    const point = (index) => points[index];
    const nose = point(0);
    const shoulders = [point(11), point(12)].filter((item) => item.score > 0.35);
    const hips = [point(23), point(24)].filter((item) => item.score > 0.35);
    const ankles = [point(27), point(28)].filter((item) => item.score > 0.3);
    const knees = [point(25), point(26)].filter((item) => item.score > 0.3);
    if (!shoulders.length || !hips.length) return { crouching, handsFlag, tags };

    const shoulder = meanPoint(shoulders);
    const hip = meanPoint(hips);
    const torsoHeight = Math.max(8, Math.abs(hip.y - shoulder.y));
    if (Math.abs(hip.x - shoulder.x) > torsoHeight * 1.05) crouching = true;
    if (ankles.length) {
      const ankleY = meanPoint(ankles).y;
      if (Math.max(0, ankleY - hip.y) / torsoHeight < 0.85) crouching = true;
    } else if (knees.length) {
      const kneeY = meanPoint(knees).y;
      if (Math.max(0, kneeY - hip.y) / torsoHeight < 0.45) crouching = true;
    }

    const leftWrist = point(15);
    const rightWrist = point(16);
    const leftElbow = point(13);
    const rightElbow = point(14);
    let raised = false;
    for (const wrist of [leftWrist, rightWrist]) {
      if (wrist.score > 0.35) {
        if (wrist.y < shoulder.y - 0.15 * torsoHeight) raised = true;
        else if (nose.score > 0.35 && wrist.y < nose.y) raised = true;
      }
    }
    if (raised) {
      handsFlag = true;
      tags.push("Hands Raised");
    }

    const elbowsVisible = leftElbow.score > 0.5 && rightElbow.score > 0.5;
    const wristsOccluded = leftWrist.score < 0.15 && rightWrist.score < 0.15;
    const torsoCenterX = (shoulder.x + hip.x) / 2;
    const wristsTucked =
      leftWrist.score > 0.35 &&
      rightWrist.score > 0.35 &&
      Math.abs(leftWrist.x - torsoCenterX) < 0.18 * width &&
      Math.abs(rightWrist.x - torsoCenterX) < 0.18 * width &&
      shoulder.y < leftWrist.y &&
      leftWrist.y < hip.y + 8 &&
      shoulder.y < rightWrist.y &&
      rightWrist.y < hip.y + 8;
    if (elbowsVisible && (wristsOccluded || wristsTucked) && !raised) {
      handsFlag = true;
      tags.push("Concealed Hands");
    }
    return { crouching, handsFlag, tags };
  }

  function updateTracks(detections, nowMs) {
    const activeTracks = [...state.tracks.values()].filter(
      (track) => nowMs - track.lastSeenMs <= 2000
    );
    const unmatched = new Set(activeTracks.map((track) => track.trackerId));
    const next = [];
    for (const detection of detections) {
      let matched = null;
      let bestIou = 0.25;
      for (const track of activeTracks) {
        if (!unmatched.has(track.trackerId)) continue;
        const overlap = intersectionOverUnion(track.bbox, detection.bbox);
        if (overlap > bestIou) {
          bestIou = overlap;
          matched = track;
        }
      }
      if (!matched) {
        matched = {
          trackerId: state.nextTrackerId++,
          dwellSeconds: 0,
          lastSeenMs: nowMs,
          lastAlertMs: 0,
          lastAlertSeverity: null,
        };
      } else {
        unmatched.delete(matched.trackerId);
      }
      const dtSeconds = Math.min(
        2,
        Math.max(0, (nowMs - matched.lastSeenMs) / 1000)
      );
      matched.lastSeenMs = nowMs;
      matched.bbox = detection.bbox;
      matched.confidence = detection.confidence;
      matched.keypoints = detection.keypoints;
      matched.dtSeconds = dtSeconds;
      state.tracks.set(matched.trackerId, matched);
      next.push(matched);
    }
    for (const [trackerId, track] of state.tracks) {
      if (nowMs - track.lastSeenMs > 2000) state.tracks.delete(trackerId);
    }
    return next;
  }

  function pointInPolygon(point, polygon) {
    let inside = false;
    for (let i = 0, j = polygon.length - 1; i < polygon.length; j = i++) {
      const [xi, yi] = polygon[i];
      const [xj, yj] = polygon[j];
      const crosses =
        yi > point[1] !== yj > point[1] &&
        point[0] < ((xj - xi) * (point[1] - yi)) / (yj - yi || 1e-9) + xi;
      if (crosses) inside = !inside;
    }
    return inside;
  }

  function scoreThreat(track, inZone) {
    const reasons = [];
    const confidence = Math.max(0, Math.min(1, track.confidence));
    const dwell = Math.max(0, track.dwellSeconds);
    const threshold = Math.max(1, state.dwellThreshold);
    const basePoints = Math.round(confidence * 1000) / 100;
    const zonePoints = inZone ? 40 : 0;
    if (inZone) reasons.push("Restricted Zone Breach");

    let dwellPoints = 0;
    if (inZone && dwell > 0) {
      if (dwell > threshold) {
        const ratio = Math.min(1, (dwell - threshold) / threshold);
        dwellPoints = 25 + Math.round(ratio * 1000) / 100;
        reasons.push(`Loitering > ${threshold}s`);
      } else if (dwell >= threshold * 0.4) {
        const ramp = (dwell - threshold * 0.4) / (threshold * 0.6);
        dwellPoints = Math.round(ramp * 1600) / 100;
        reasons.push(`Dwell ${dwell.toFixed(1)}s in Zone`);
      }
    }

    const posture = analyzePosture(track.bbox, track.keypoints);
    let posturePoints = 0;
    if (posture.crouching) {
      posturePoints += inZone ? 28 : 22;
      reasons.push("Crouching Posture");
    }
    if (posture.handsFlag) {
      posturePoints += 18;
      reasons.push(...posture.tags);
    }

    let rawScore = basePoints + zonePoints + dwellPoints + posturePoints;
    let multiplier = 1;
    const hasRiskSignal = inZone || posture.crouching || posture.handsFlag;
    if (state.afterHours) {
      if (hasRiskSignal) {
        multiplier = 1.3;
        reasons.push("After-Hours");
      } else {
        rawScore += 6;
      }
    }
    const riskScore = Math.max(0, Math.min(100, Math.round(rawScore * multiplier)));
    const severity =
      riskScore >= 75 ? "CRITICAL" : riskScore >= 40 ? "SUSPICIOUS" : "NORMAL";
    if (severity === "NORMAL" && reasons.length === 0) reasons.push("Routine Passage");
    return { riskScore, severity, reasons, posture };
  }

  function maybeAddAlert(track, assessment, nowMs) {
    if (assessment.severity === "NORMAL") return;
    const escalated =
      track.lastAlertSeverity === "SUSPICIOUS" &&
      assessment.severity === "CRITICAL";
    if (
      track.lastAlertSeverity &&
      !escalated &&
      nowMs - track.lastAlertMs < ALERT_COOLDOWN_MS
    ) {
      return;
    }
    const alert = {
      id: `${track.trackerId}-${Math.round(nowMs)}`,
      trackerId: track.trackerId,
      riskScore: assessment.riskScore,
      severity: assessment.severity,
      reasons: assessment.reasons,
      timestamp: new Date().toISOString(),
      status: null,
    };
    state.alerts.unshift(alert);
    state.alerts = state.alerts.slice(0, 60);
    track.lastAlertMs = nowMs;
    track.lastAlertSeverity = assessment.severity;
    state.dismissedCriticalId = null;
    renderAlerts();
  }

  function assessDetections(detections, nowMs, width, height) {
    const people = updateTracks(detections, nowMs);
    const summaries = [];
    for (const track of people) {
      const anchor = [
        (track.bbox.x + track.bbox.width / 2) / width,
        (track.bbox.y + track.bbox.height) / height,
      ];
      const inZone = pointInPolygon(anchor, state.zone);
      if (inZone) track.dwellSeconds += track.dtSeconds;
      const assessment = scoreThreat(track, inZone);
      track.inZone = inZone;
      track.riskScore = assessment.riskScore;
      track.severity = assessment.severity;
      track.reasons = assessment.reasons;
      track.posture = assessment.posture;
      maybeAddAlert(track, assessment, nowMs);
      summaries.push(track);
    }
    return summaries;
  }

  function colorFor(severity) {
    if (severity === "CRITICAL") return "#ef4444";
    if (severity === "SUSPICIOUS") return "#f59e0b";
    return "#22c55e";
  }

  function drawOverlay() {
    const context = els.canvas.getContext("2d");
    if (!context) return;
    const width = els.canvas.width;
    const height = els.canvas.height;
    const pixelRatio = window.devicePixelRatio || 1;
    context.clearRect(0, 0, width, height);
    if (state.zone.length >= 3) {
      context.beginPath();
      state.zone.forEach(([x, y], index) => {
        if (index === 0) context.moveTo(x * width, y * height);
        else context.lineTo(x * width, y * height);
      });
      context.closePath();
      context.fillStyle = "rgba(34, 211, 238, .13)";
      context.fill();
      context.strokeStyle = "#22d3ee";
      context.lineWidth = 2 * pixelRatio;
      context.stroke();
    }
    if (state.drawing && state.draftPoints.length) {
      context.beginPath();
      state.draftPoints.forEach(([x, y], index) => {
        if (index === 0) context.moveTo(x * width, y * height);
        else context.lineTo(x * width, y * height);
      });
      context.strokeStyle = "#67e8f9";
      context.lineWidth = 2 * pixelRatio;
      context.setLineDash([6 * pixelRatio, 4 * pixelRatio]);
      context.stroke();
      context.setLineDash([]);
    }

    const videoWidth = captureVideo.videoWidth || width;
    const videoHeight = captureVideo.videoHeight || height;
    const scaleX = width / videoWidth;
    const scaleY = height / videoHeight;
    const visibleTracks = state.currentTracks;
    for (const track of visibleTracks) {
      const color = colorFor(track.severity);
      const x = track.bbox.x * scaleX;
      const y = track.bbox.y * scaleY;
      const boxWidth = track.bbox.width * scaleX;
      const boxHeight = track.bbox.height * scaleY;
      context.strokeStyle = color;
      context.lineWidth = 2 * pixelRatio;
      context.strokeRect(x, y, boxWidth, boxHeight);
      context.fillStyle = color;
      context.beginPath();
      context.arc(x + boxWidth / 2, y + boxHeight, 4 * pixelRatio, 0, Math.PI * 2);
      context.fill();

      const text = `ID ${track.trackerId}  ${track.severity} ${track.riskScore}`;
      const fontSize = 11 * pixelRatio;
      context.font = `600 ${fontSize}px monospace`;
      const labelWidth = context.measureText(text).width + 10 * pixelRatio;
      const labelY = Math.max(0, y - 22 * pixelRatio);
      context.fillRect(x, labelY, labelWidth, 20 * pixelRatio);
      context.fillStyle = "#0f172a";
      context.fillText(text, x + 5 * pixelRatio, labelY + 14 * pixelRatio);

      if (track.keypoints) drawSkeleton(context, track.keypoints, scaleX, scaleY, color, pixelRatio);
    }
    context.fillStyle = "rgba(2, 6, 23, .82)";
    context.fillRect(0, 0, width, 26 * pixelRatio);
    context.font = `600 ${11 * pixelRatio}px monospace`;
    context.fillStyle = "#e2e8f0";
    context.fillText(
      `SENTINELAI LOCAL  //  ${state.source || "READY"}  //  ${state.afterHours ? "NIGHT" : "DAY"} MODE`,
      8 * pixelRatio,
      17 * pixelRatio
    );
    const maxRisk = Math.max(0, ...visibleTracks.map((track) => track.riskScore));
    context.textAlign = "right";
    context.fillStyle = colorFor(
      maxRisk >= 75 ? "CRITICAL" : maxRisk >= 40 ? "SUSPICIOUS" : "NORMAL"
    );
    context.fillText(`MAX RISK: ${maxRisk}/100`, width - 8 * pixelRatio, 17 * pixelRatio);
    context.textAlign = "left";
  }

  function drawSkeleton(context, keypoints, scaleX, scaleY, color, pixelRatio) {
    const edges = [
      [11, 12], [11, 13], [13, 15], [12, 14], [14, 16],
      [11, 23], [12, 24], [23, 24], [23, 25], [25, 27], [24, 26], [26, 28],
    ];
    context.strokeStyle = color;
    context.lineWidth = pixelRatio;
    for (const [start, end] of edges) {
      const a = keypoints[start];
      const b = keypoints[end];
      if (a?.score > 0.3 && b?.score > 0.3) {
        context.beginPath();
        context.moveTo(a.x * scaleX, a.y * scaleY);
        context.lineTo(b.x * scaleX, b.y * scaleY);
        context.stroke();
      }
    }
  }

  function updateStats() {
    const critical = state.currentTracks.filter((track) => track.severity === "CRITICAL");
    const suspicious = state.currentTracks.filter((track) => track.severity === "SUSPICIOUS");
    const reviewed = state.reviewCount;
    const falseRate = reviewed ? (state.falseAlarmCount / reviewed) * 100 : 0;
    els.monitoring.textContent = state.active ? "LOCAL AI ACTIVE" : "READY";
    els.monitoring.className = `text-base font-bold font-mono ${
      state.active ? "text-emerald-400" : "text-amber-300"
    }`;
    els.statusDot.className = `h-2.5 w-2.5 rounded-full ${
      state.active ? "bg-emerald-400 animate-pulse" : "bg-amber-400"
    }`;
    els.persons.textContent = String(state.nextTrackerId - 1);
    els.frames.textContent = state.totalFrames.toLocaleString();
    els.normal.textContent = `${
      state.personObservations
        ? ((state.normalObservations / state.personObservations) * 100).toFixed(1)
        : "0.0"
    }%`;
    els.critical.textContent = String(critical.length);
    els.suspicious.textContent = String(suspicious.length);
    els.falseAlarmRate.textContent = reviewed ? `${falseRate.toFixed(1)}%` : "N/A";
    els.fps.textContent = `${state.currentFps ? state.currentFps.toFixed(1) : "0.0"} FPS`;
    renderTracks();
    updateCriticalBanner(critical);
  }

  function renderTracks() {
    els.tracks.replaceChildren();
    if (state.currentTracks.length === 0) {
      const empty = document.createElement("span");
      empty.className = "text-xs text-slate-500";
      empty.textContent = "No people detected in the latest frame.";
      els.tracks.appendChild(empty);
      return;
    }
    for (const track of state.currentTracks) {
      const chip = document.createElement("span");
      chip.className =
        "rounded border border-cyan-500/30 bg-cyan-500/10 px-2 py-0.5 font-mono text-[11px] text-cyan-200";
      chip.textContent = `TRACK #${track.trackerId} - ${track.riskScore}/100 ${track.severity}`;
      els.tracks.appendChild(chip);
    }
  }

  function renderAlerts() {
    const visible = state.alerts.filter((alert) => {
      if (state.alertFilter === "PENDING") return !alert.status;
      return state.alertFilter === "ALL" || alert.severity === state.alertFilter;
    });
    els.alertQueue.replaceChildren();
    if (!visible.length) {
      const empty = document.createElement("p");
      empty.className = "p-3 text-xs text-slate-400";
      empty.textContent = "No suspicious or critical events in this browser session.";
      els.alertQueue.appendChild(empty);
      return;
    }
    for (const alert of visible) {
      const critical = alert.severity === "CRITICAL";
      const article = document.createElement("article");
      article.className = `space-y-2 rounded-lg border p-2.5 ${
        critical ? "border-red-500/50 bg-red-950/15" : "border-amber-500/40 bg-amber-950/10"
      }`;
      const heading = document.createElement("div");
      heading.className = "flex items-center justify-between gap-2";
      const severity = document.createElement("span");
      severity.className = `font-mono text-xs font-bold ${
        critical ? "text-red-300" : "text-amber-300"
      }`;
      severity.textContent = `${critical ? "CRITICAL INTRUDER" : "SUSPICIOUS"} - TRACK #${alert.trackerId}`;
      const score = document.createElement("span");
      score.className = "font-mono text-sm font-bold text-white";
      score.textContent = `${alert.riskScore}/100`;
      heading.append(severity, score);
      article.appendChild(heading);

      const time = document.createElement("p");
      time.className = "font-mono text-[10px] text-slate-400";
      time.textContent = `${new Date(alert.timestamp).toLocaleTimeString()} - IN-MEMORY`;
      article.appendChild(time);

      const reasons = document.createElement("div");
      reasons.className = "flex flex-wrap gap-1";
      for (const reason of alert.reasons) {
        const badge = document.createElement("span");
        badge.className =
          "rounded border border-slate-700 bg-slate-800/90 px-1.5 py-0.5 font-mono text-[10px] text-slate-200";
        badge.textContent = reason;
        reasons.appendChild(badge);
      }
      article.appendChild(reasons);

      if (alert.status) {
        const reviewed = document.createElement("p");
        reviewed.className = "text-[10px] font-mono text-cyan-300";
        reviewed.textContent = `Local review: ${alert.status}`;
        article.appendChild(reviewed);
      } else {
        const actions = document.createElement("div");
        actions.className = "flex gap-2";
        for (const [label, status] of [
          ["Confirm Intruder", "Confirmed Threat"],
          ["Mark Benign", "False Alarm"],
        ]) {
          const button = document.createElement("button");
          button.type = "button";
          button.className =
            "rounded border border-slate-700 px-2 py-1 text-[10px] font-semibold text-slate-200 hover:bg-slate-800";
          button.textContent = label;
          button.addEventListener("click", () => {
            alert.status = status;
            state.reviewCount += 1;
            if (status === "False Alarm") state.falseAlarmCount += 1;
            renderAlerts();
            updateStats();
          });
          actions.appendChild(button);
        }
        article.appendChild(actions);
      }
      els.alertQueue.appendChild(article);
    }
  }

  function renderChart() {
    if (!els.chartCanvas || !window.Chart) return;
    if (!state.chart) {
      state.chart = new window.Chart(els.chartCanvas, {
        type: "line",
        data: {
          labels: [],
          datasets: [
            {
              label: "Normal Activity",
              data: [],
              borderColor: "#34d399",
              backgroundColor: "rgba(52, 211, 153, .08)",
              fill: true,
              tension: 0.35,
            },
            {
              label: "Peak Threat Risk",
              data: [],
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
    state.chart.data.labels = state.timeline.map((entry) => entry.timestamp);
    state.chart.data.datasets[0].data = state.timeline.map((entry) => entry.normalActivity);
    state.chart.data.datasets[1].data = state.timeline.map((entry) => entry.threatScore);
    state.chart.update("none");
  }

  function updateCriticalBanner(criticalTracks) {
    if (!criticalTracks.length) {
      els.banner.classList.add("hidden");
      return;
    }
    const track = criticalTracks[0];
    if (state.dismissedCriticalId !== track.trackerId) {
      els.bannerText.textContent = `Tracker #${track.trackerId} - ${track.riskScore}/100 - ${track.reasons.join(", ")}`;
      els.banner.classList.remove("hidden");
    }
  }

  function syncCanvasSize() {
    const rect = els.feed.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;
    const pixelRatio = window.devicePixelRatio || 1;
    els.canvas.width = Math.round(rect.width * pixelRatio);
    els.canvas.height = Math.round(rect.height * pixelRatio);
    drawOverlay();
  }

  function addTimelineSample(nowMs) {
    if (nowMs - state.lastTimelineSampleMs < 1000) return;
    state.lastTimelineSampleMs = nowMs;
    const normal = state.currentTracks
      .filter((track) => track.severity === "NORMAL")
      .map((track) => track.riskScore);
    const threats = state.currentTracks
      .filter((track) => track.severity !== "NORMAL")
      .map((track) => track.riskScore);
    const all = state.currentTracks.map((track) => track.riskScore);
    state.timeline.push({
      timestamp: new Date().toLocaleTimeString(),
      normalActivity: normal.length
        ? Math.round((normal.reduce((sum, score) => sum + score, 0) / normal.length) * 10) / 10
        : state.currentTracks.length
          ? 12
          : 0,
      threatScore: threats.length ? Math.max(...threats) : Math.max(0, ...all),
    });
    state.timeline = state.timeline.slice(-60);
    renderChart();
  }

  function analyzeLoop(rafTime, runId) {
    if (!state.active || state.runId !== runId) return;
    if (
      captureVideo.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA &&
      captureVideo.currentTime !== state.lastVideoTime &&
      rafTime - state.lastFrameMs >= FRAME_INTERVAL_MS
    ) {
      try {
        const timestampMs = Math.max(rafTime, state.lastTimestampMs + 1);
        state.lastVideoTime = captureVideo.currentTime;
        state.lastTimestampMs = timestampMs;
        const detections = detectPeople(captureVideo, timestampMs);
        if (detections.length) {
          const poses = state.poseLandmarker.detectForVideo(captureVideo, timestampMs);
          const keypoints = matchPoses(
            detections,
            poses,
            captureVideo.videoWidth,
            captureVideo.videoHeight
          );
          detections.forEach((detection, index) => {
            detection.keypoints = keypoints[index];
          });
        }
        const processedAt = performance.now();
        const previousFrameMs = state.lastFrameMs;
        state.lastFrameMs = processedAt;
        state.currentFps = previousFrameMs
          ? 1000 / Math.max(1, processedAt - previousFrameMs)
          : 0;
        state.totalFrames += 1;
        state.personObservations += detections.length;
        state.currentTracks = assessDetections(
          detections,
          processedAt,
          captureVideo.videoWidth,
          captureVideo.videoHeight
        );
        state.normalObservations += state.currentTracks.filter(
          (track) => track.severity === "NORMAL"
        ).length;
        addTimelineSample(processedAt);
        updateStats();
        drawOverlay();
      } catch (error) {
        console.error("Browser-local inference failed:", error);
        stopAnalysis(`Local inference stopped: ${error.message}`);
        return;
      }
    }
    state.frameHandle = requestAnimationFrame((time) => analyzeLoop(time, runId));
  }

  function setDrawMode(enabled) {
    state.drawing = enabled;
    state.draftPoints = [];
    byId("drawPointCount").textContent = "0";
    els.canvas.classList.toggle("pointer-events-none", !enabled);
    els.canvas.classList.toggle("cursor-crosshair", enabled);
    byId("drawInstructionBadge").classList.toggle("hidden", !enabled);
    els.cancelDrawButton.classList.toggle("hidden", !enabled);
    drawOverlay();
  }

  els.canvas.addEventListener("click", (event) => {
    if (!state.drawing) return;
    const rect = els.canvas.getBoundingClientRect();
    state.draftPoints.push([
      Number(Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width)).toFixed(4)),
      Number(Math.max(0, Math.min(1, (event.clientY - rect.top) / rect.height)).toFixed(4)),
    ]);
    byId("drawPointCount").textContent = String(state.draftPoints.length);
    drawOverlay();
    if (state.draftPoints.length === 4) {
      state.zone = [...state.draftPoints];
      setDrawMode(false);
      setZoneStatus("Restricted zone updated locally");
    }
  });
  if ("ResizeObserver" in window) new ResizeObserver(syncCanvasSize).observe(els.feed);
  window.addEventListener("resize", syncCanvasSize);

  els.drawButton.addEventListener("click", () => setDrawMode(true));
  els.cancelDrawButton.addEventListener("click", () => setDrawMode(false));
  els.resetZoneButton.addEventListener("click", () => {
    state.zone = defaultZone.map((point) => [...point]);
    drawOverlay();
    setZoneStatus("Default zone restored locally");
  });
  els.afterHours.addEventListener("change", () => {
    state.afterHours = els.afterHours.checked;
  });
  els.dwellSlider.addEventListener("input", () => {
    state.dwellThreshold = Number(els.dwellSlider.value);
    els.dwellLabel.textContent = `${state.dwellThreshold}s`;
  });
  els.webcamButton.addEventListener("click", startCamera);
  els.sampleButton.addEventListener("click", () => {
    const sampleUrl = new URL("./demo_intrusion_preview.mp4", import.meta.url).href;
    void startVideo(sampleUrl, "Sample demo clip");
  });
  stopButton.addEventListener("click", () => stopAnalysis());
  els.uploadInput.disabled = false;
  els.uploadInput.addEventListener("change", (event) => {
    const file = event.target.files?.[0];
    if (!file) return;
    if (!file.type.startsWith("video/") && !/\.(mp4|mov|avi|mkv)$/i.test(file.name)) {
      setStatus("Choose a supported video file.", true);
      els.uploadInput.value = "";
      return;
    }
    void startVideo(URL.createObjectURL(file), file.name, true);
    els.uploadInput.value = "";
  });
  els.alertFilters.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-filter]");
    if (!button) return;
    els.alertFilters.querySelectorAll("button[data-filter]").forEach((tab) => {
      tab.classList.toggle("active", tab === button);
    });
    state.alertFilter = button.dataset.filter || "ALL";
    renderAlerts();
  });
  byId("criticalBannerDismissBtn").addEventListener("click", () => {
    const critical = state.currentTracks.find((track) => track.severity === "CRITICAL");
    state.dismissedCriticalId = critical?.trackerId ?? null;
    els.banner.classList.add("hidden");
  });
  byId("criticalBannerInspectBtn").addEventListener("click", () => {
    els.feed.scrollIntoView({ behavior: "smooth", block: "center" });
  });
  const clock = byId("utcClock");
  const updateClock = () => {
    clock.textContent = new Date().toISOString().slice(11, 19);
  };
  updateClock();
  window.setInterval(updateClock, 1000);
  window.addEventListener("pagehide", stopMedia, { once: true });

  setSourceControls(true);
  els.afterHours.checked = false;
  els.dwellSlider.value = String(state.dwellThreshold);
  els.dwellLabel.textContent = `${state.dwellThreshold}s`;
  els.wsText.textContent = "ON-DEVICE AI";
  els.wsDot.className = "h-2 w-2 rounded-full bg-cyan-400";
  els.source.textContent = "Source: none";
  setStatus("Ready - choose a source; first model load needs internet");
  setZoneStatus("Zone coordinates stay in this browser");
  syncCanvasSize();
  updateStats();
  renderAlerts();
  renderChart();
})();
