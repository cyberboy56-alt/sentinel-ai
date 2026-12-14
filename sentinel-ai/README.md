# SentinelAI — Context-Aware AI Intruder Detector

> **Doomsnight 2026 Problem Statement #04:** Distinguish potential security threats from routine surveillance activity using behavior, location, time-of-day context, and operator review.

## Free hosted preview

The GitHub Pages site and the Render Blueprint use browser-local AI. MediaPipe EfficientDet Lite detects people, Pose Landmarker estimates posture, and browser-side tracking, zone checks, dwell scoring, alerts, and the threat timeline run on the visitor's device. Camera frames and selected videos are not uploaded. The public MediaPipe library and model assets are downloaded from Google on first use, so an internet connection is required. Camera access requires HTTPS and user permission.

Alerts and reviews on the static site are held in memory for the current page session only. For persistent SQLite alerts and the full YOLO/ByteTrack backend, run the optional Python service locally or on suitable paid compute. Render's free static site does not include that backend.

The Render Blueprint is `../render.yaml`. It creates a free static site; connect the repository and sync the Blueprint in Render to publish it. The GitHub Pages workflow is `../.github/workflows/sentinelai-pages.yml`; it builds from this directory and deploys on pushes to `main`.

## Project layout

```text
sentinel-ai/
├── backend/
│   ├── main.py             # FastAPI API and MJPEG stream
│   ├── detector.py         # YOLOv8, ByteTrack, zone, dwell, and posture pipeline
│   ├── threat_scorer.py    # Risk scoring and NORMAL/SUSPICIOUS/CRITICAL triage
│   ├── database.py         # SQLite alerts, snapshots, and review feedback
│   └── seed_demo.py        # Synthetic CCTV demo video generator
├── frontend/
│   ├── index.html          # SOC dashboard
│   ├── style.css           # Dark-mode responsive styling
│   ├── app.js              # Local FastAPI dashboard
│   ├── pages-demo.js       # Static-site entry point
│   └── pages-local.js      # Browser-local MediaPipe inference and triage
├── sample_videos/
├── snapshots/
├── Dockerfile              # Optional Python/YOLO backend image
└── requirements.txt
```

## Browser-local AI pipeline

1. EfficientDet Lite detects people; Pose Landmarker estimates their keypoints.
2. IoU tracking assigns browser-session tracker IDs.
3. The bottom-center anchor is checked against the normalized restricted-zone polygon; dwell time is accumulated while inside.
4. Posture, confidence, dwell, zone intrusion, and optional after-hours context contribute to a 0–100 risk score.
5. `0–39` is **NORMAL**, `40–74` is **SUSPICIOUS**, and `75–100` is **CRITICAL**. A restricted-zone breach scores at least 40.
6. Alerts, operator reviews, and chart samples remain in the current browser session.

The default sample zone covers the right-side perimeter. Use **Draw 4-Point Zone** to configure another area. The dwell slider and After-Hours toggle update scoring locally.

## Run the Python backend locally

Python 3.10–3.12 is recommended.

```powershell
cd sentinel-ai
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn backend.main:app --reload
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000) for the dashboard or [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs) for API documentation. The backend downloads YOLO weights on first use. If no video is supplied, it can generate the synthetic demo clip with:

```powershell
python -m backend.seed_demo
```

The backend provides the annotated `/video_feed`, video-source and zone controls, paginated `/alerts`, operator review at `/alerts/{id}/review`, `/stats`, and the `/ws/alerts` WebSocket.

## Optional Docker backend

The Docker image runs the Python/YOLO backend; it is separate from the free static site and requires substantially more resources than a free static host.

```powershell
cd sentinel-ai
docker build -t sentinelai-api .
docker run --rm -p 8000:10000 -e SENTINEL_DATA_DIR=/tmp/sentinelai sentinelai-api
```

## Static build and deployment

Build the static bundle locally with Python:

```powershell
cd sentinel-ai
python build_static_preview.py
```

The output is written to `site/`; it includes the browser-local AI script and the bundled sample clip. GitHub Pages builds and publishes this output through `../.github/workflows/sentinelai-pages.yml`. Render uses the same build command and `site/` publish directory from `../render.yaml`.

## Demo checklist

1. Open the hosted page over HTTPS and allow browser model downloads.
2. Choose the sample clip, a local video, or webcam to start analysis.
3. Draw or reset the restricted zone and adjust dwell/night settings.
4. Watch the live overlay, alert queue, and timeline; try the review actions.
5. Remember: static-site alerts and reviews are not saved after refreshing. Use the Python backend for SQLite persistence.
