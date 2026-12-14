# SentinelAI — Context-Aware AI Intruder Detector

> **Doomsnight 2026 Problem Statement #04:** Distinguishing genuine security threats from normal surveillance activity using multi-signal behavioral computer vision, context-aware risk scoring, and human-in-the-loop Security Operations Center (SOC) triage.

## GitHub Pages Preview

The dashboard is published at [SentinelAI on GitHub Pages](https://cyberboy56-alt.github.io/sentinel-ai/). The static preview runs object detection, pose analysis, tracking, zone checks, and risk scoring in the visitor's browser. It does not need a Python API or a GitHub Actions secret.

## Render Preview

The Render Blueprint (`render.yaml`) deploys a static site, which Render offers at no compute charge. The site uses the same browser-local AI pipeline as GitHub Pages; it does not provision a paid web service. Free static sites still count against Render's included bandwidth and build-pipeline usage.

The browser downloads the MediaPipe vision library and public model files from Google's CDN on demand. After that, webcam frames and local video stay on the device; they are not sent to Render or GitHub. Camera access requires HTTPS and the visitor's permission. Alerts and operator reviews exist only in the current page session and are not persisted.

Render Free web services have only 512 MB RAM and 0.1 CPU and sleep after 15 minutes idle, so they are not suitable for this two-model YOLO backend. The free deployment avoids that limitation by performing inference in each visitor's browser. To deploy, connect the repository to Render and sync the Blueprint; no API URL or secret is required.

---

## 1. Architecture Overview

```text
sentinel-ai/
├── backend/
│   ├── __init__.py
│   ├── main.py             # FastAPI server (MJPEG stream, REST API, WebSocket alerts, static SOC UI)
│   ├── detector.py         # YOLOv8n + YOLOv8n-pose + ByteTrack + PolygonZone + loitering engine
│   ├── threat_scorer.py    # Context-aware 0-100 risk scoring & Normal/Suspicious/Critical triage
│   ├── database.py         # SQLite persistence for alerts, snapshots, timestamps & operator reviews
│   └── seed_demo.py        # Synthetic 15s CCTV clip generator (normal passerby vs. loitering intruder)
├── frontend/
│   ├── index.html          # Responsive Security Operations Center (SOC) dashboard
│   ├── style.css           # Dark-mode desktop and mobile SOC styling
│   ├── app.js              # Zone drawer, device video uploads, triage & Chart.js
│   ├── pages-demo.js       # Static preview entry point (?mode=simulated for mock data)
│   └── pages-local.js      # Browser-local MediaPipe detection, pose, and risk analysis
├── snapshots/              # Auto-saved annotated frames for triggered alerts
├── sample_videos/          # Uploaded or synthesized CCTV test videos
├── Dockerfile              # Containerized FastAPI/YOLO service for Render
├── requirements.txt
└── README.md
```

### Pipeline Flow
1. **Detection & Multi-Object Tracking (`detector.py`)**:
   - `yolov8n.pt` detects `person` bounding boxes.
   - `supervision.ByteTrack` assigns persistent `tracker_id` values across frames.
   - `yolov8n-pose.pt` extracts 17 COCO body keypoints matched via IoU to each tracked person.
2. **Behavioral Signal Extraction (`detector.py`)**:
   - **Polygon Zone Intrusion:** Checks each tracked person's bottom-center anchor point against a live-configurable `supervision.PolygonZone`.
   - **Loitering / Dwell Time:** Accumulates per-`tracker_id` dwell duration inside the restricted polygon, flagging dwell times exceeding the configurable threshold (default `10s`).
   - **Posture Heuristics:** Analyzes hip-to-ankle vs. shoulder-to-hip vertical ratios, horizontal torso inclination (crawling/crouching), and wrist-to-shoulder/elbow geometry (hands raised or concealed).
   - **Environmental Context:** Supports an **After-Hours / Night Mode** toggle (`11:00 PM – 5:00 AM`) applying a `1.30x` risk multiplier to anomalous behavior.
3. **Context-Aware Threat Scorer (`threat_scorer.py`)**:
   - Outputs a calibrated `0–100` Threat Risk Score and human-readable reason tags:
     - `0–39` **NORMAL** (Green box — filtered from alert queue)
     - `40–74` **SUSPICIOUS** (Amber box — logged to SQLite & SOC triage queue)
     - `75–100` **CRITICAL INTRUDER** (Red box — saves annotated snapshot, logs to SQLite, triggers live banner & WebSocket push)
4. **Human-in-the-Loop SOC Dashboard (`frontend/` & `database.py`)**:
   - Operators inspect snapshots, click 4 points on the live stream to redraw the restricted zone in real time, and mark alerts as **Confirmed Threat** or **False Alarm** to track live False-Positive Rate (FPR).

### Free Static Preview
The GitHub Pages and Render static builds use `frontend/pages-local.js`: MediaPipe EfficientDet Lite detects people, MediaPipe Pose Landmarker estimates posture, and browser-side IoU tracking and the same risk tiers power the overlay, alert queue, and timeline. No camera frames leave the browser. The static preview requires an internet connection to download the library and model assets the first time it is used.

The old simulated dashboard is still available explicitly by adding `?mode=simulated` to the static site URL.

---

## 2. Quick Start Setup

### Prerequisites
- Python `3.10`–`3.12` recommended (for prebuilt PyTorch / Ultralytics / OpenCV wheels).

### Installation
```bash
cd sentinel-ai
python -m venv .venv

# Windows PowerShell:
.venv\Scripts\Activate.ps1
# macOS/Linux:
# source .venv/bin/activate

pip install -r requirements.txt
```

YOLO model weights are intentionally not included in the repository. Ultralytics downloads `yolov8n.pt` and `yolov8n-pose.pt` on first launch, so the first run needs an internet connection.

### Optional: Pre-Generate Synthetic Demo Video
On first launch, `backend/main.py` automatically generates `sample_videos/demo_intrusion.mp4` if missing. You can also generate it manually anytime:
```bash
python -m backend.seed_demo
```

### Launch SentinelAI
Run from inside the `sentinel-ai/` directory:
```bash
uvicorn backend.main:app --reload
```
Then open your browser to:
- **SOC Dashboard:** [http://127.0.0.1:8000](http://127.0.0.1:8000)
- **Interactive API Docs (Swagger):** [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)

### Run the Docker Image
From `sentinel-ai/`:
```bash
docker build -t sentinelai-api .
docker run --rm -p 8000:10000 -e SENTINEL_DATA_DIR=/tmp/sentinelai sentinelai-api
```
The image downloads both YOLO weights during its build. The container starts the synthetic demo pipeline by default; open `http://127.0.0.1:8000`.
Docker is optional for the free static deployment. It runs the full Python/YOLO backend locally and is not included in the free Render Blueprint.

---

## 3. REST & WebSocket API Reference

These endpoints are for the optional local Docker/Python backend. The free static preview does not call them.

| Method & Endpoint | Description |
| :--- | :--- |
| `GET /` | Serves the Security Operations Center (SOC) single-page dashboard. |
| `GET /video_feed` | Live annotated MJPEG stream (`multipart/x-mixed-replace`). |
| `POST /upload_video` | Upload `.mp4`, `.avi`, `.mov`, or `.mkv` clip (`file`) from desktop or mobile, or switch source (`?source=0` for webcam, `?source=demo` for demo clip). |
| `POST /update_zone` | Update normalized polygon coordinates (`[[x,y], ...]`), `after_hours_mode`, and `dwell_threshold`. Public camera sessions must send `X-Camera-Session`. |
| `POST /reset_zone` | Restore the default restricted-zone polygon. Public camera sessions must send `X-Camera-Session`. |
| `POST /camera/session` | Reserve the single public browser-camera inference slot; returns a short-lived session token and limits. |
| `POST /camera/session/{session_id}/frame` | Analyze one bounded JPEG frame in memory and return its annotated JPEG. Public demo only. |
| `DELETE /camera/session/{session_id}` | Release the public browser-camera session. |
| `GET /alerts` | Paginated alert history (`limit`, `offset`, `severity`, `status`) from SQLite. |
| `POST /alerts/{id}/review` | Submit human operator review (`"Confirmed Threat"` or `"False Alarm"`). |
| `GET /stats` | Live KPIs: persons tracked, noise filtered %, alert counts, FPR, and Chart.js timeline. |
| `WS /ws/alerts` | Real-time WebSocket stream pushing new `SUSPICIOUS` and `CRITICAL` alerts. |

---

## 4. Demo Day Runbook

1. **Pre-Flight Check (2 minutes before demo):**
   - Activate `.venv` and run `uvicorn backend.main:app --host 0.0.0.0 --port 8000`.
   - Confirm `sample_videos/demo_intrusion.mp4` loads automatically and YOLOv8 weights (`yolov8n.pt`, `yolov8n-pose.pt`) are cached locally.
2. **Walkthrough Script:**
   - **Step 1 — Noise Filtering:** Point out the **normal passerby** walking on the left sidewalk outside the cyan polygon (`Green Box`, score `~8–15`, **NORMAL**). Highlight the **Noise Filtered %** KPI showing routine traffic is suppressed without flooding operators.
   - **Step 2 — Intrusion & Loitering Escalation:** Watch the **second subject** enter the Restricted Vault polygon (`Amber Box`, **SUSPICIOUS**) and accumulate dwell time past `10s`, escalating into crouching/raised-hands posture (`Red Box`, **CRITICAL INTRUDER**), firing the top red banner and saving a snapshot in `/snapshots`.
   - **Step 3 — Real-Time Context Controls:** Toggle **After-Hours / Night Mode** (`1.3x` multiplier) and adjust the **Loitering Threshold** slider.
   - **Step 4 — Interactive Perimeter Redraw:** Click **Draw 4-Point Zone**, click 4 corners on the live video feed, and show the polygon updating instantaneously on the MJPEG stream.
   - **Step 5 — Human-in-the-Loop Triage:** Click **Confirm Intruder** or **Mark Benign** on an alert card in the Threat Triage Queue and show the **Operator FPR** metric and SQLite audit log updating live.
   - **Step 6 — Live Camera / Custom Clip (Optional):** Switch to **Live Webcam (0)** or upload a custom `.mp4`/`.avi` CCTV clip.

### Mobile Demo
- Open the dashboard URL from a phone on the same network as the server (start Uvicorn with `--host 0.0.0.0` and allow the port through the host firewall). Use a trusted network; this MVP does not include authentication.
- Use the **Live / Alerts / Analytics** dock to navigate; the feed, controls, triage actions, and chart adapt to a narrow screen.
- Tap **Choose video from device** to select a clip from Photos or Files. Depending on the mobile browser, its picker may also offer camera recording. Keep the page open while the upload progress completes.
- Use a supported `.mp4`, `.mov`, `.avi`, or `.mkv` clip. Uploading sends the video to the backend machine for processing.
