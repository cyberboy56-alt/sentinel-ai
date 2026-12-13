"""FastAPI server for SentinelAI: MJPEG feed, REST API, WebSocket alerts, and SOC UI."""

from __future__ import annotations

import asyncio
import logging
import shutil
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

from fastapi import (
    FastAPI,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.database import get_alert_aggregates, get_alerts, init_db, review_alert
from backend.detector import (
    DEFAULT_ZONE_NORMALIZED,
    SAMPLE_VIDEOS_DIR,
    SNAPSHOTS_DIR,
    SurveillancePipeline,
)
from backend.seed_demo import DEFAULT_DEMO_PATH, generate_demo_video

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("sentinel.api")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_DIR = PROJECT_ROOT / "frontend"


class AlertBroadcaster:
    """Thread-safe bridge pushing detector alerts to connected WebSocket clients."""

    def __init__(self) -> None:
        self._connections: set[WebSocket] = set()
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    def set_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._connections.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self._connections.discard(ws)

    def publish_from_thread(self, alert: dict[str, Any]) -> None:
        if self._loop is None or not self._connections:
            return
        asyncio.run_coroutine_threadsafe(self._broadcast(alert), self._loop)

    async def _broadcast(self, alert: dict[str, Any]) -> None:
        stale: list[WebSocket] = []
        payload = {"type": "alert", "data": alert}
        for ws in list(self._connections):
            try:
                await ws.send_json(payload)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self._connections.discard(ws)


broadcaster = AlertBroadcaster()
pipeline = SurveillancePipeline(on_new_alert=broadcaster.publish_from_thread)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Initialize SQLite DB, generate demo video if missing, and start CV worker."""
    init_db()
    SNAPSHOTS_DIR.mkdir(parents=True, exist_ok=True)
    SAMPLE_VIDEOS_DIR.mkdir(parents=True, exist_ok=True)

    if not DEFAULT_DEMO_PATH.exists():
        logger.info("Generating synthetic demo clip at %s ...", DEFAULT_DEMO_PATH)
        generate_demo_video(DEFAULT_DEMO_PATH)

    broadcaster.set_loop(asyncio.get_running_loop())
    pipeline.set_video_source(str(DEFAULT_DEMO_PATH), label="demo_intrusion.mp4")
    pipeline.start()
    logger.info("SentinelAI surveillance engine started.")
    try:
        yield
    finally:
        pipeline.stop()
        logger.info("SentinelAI surveillance engine stopped.")


app = FastAPI(
    title="SentinelAI — Context-Aware Intruder Detection API",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

SNAPSHOTS_DIR.mkdir(parents=True, exist_ok=True)
SAMPLE_VIDEOS_DIR.mkdir(parents=True, exist_ok=True)
FRONTEND_DIR.mkdir(parents=True, exist_ok=True)

app.mount("/snapshots", StaticFiles(directory=str(SNAPSHOTS_DIR)), name="snapshots")
app.mount("/sample_videos", StaticFiles(directory=str(SAMPLE_VIDEOS_DIR)), name="sample_videos")
app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


class ZoneUpdateRequest(BaseModel):
    """Payload to update the normalized restricted-zone polygon and scoring context."""

    polygon: Optional[list[list[float]]] = Field(
        default=None,
        description="List of normalized [x, y] points (0.0-1.0) defining the restricted zone.",
    )
    after_hours_mode: Optional[bool] = Field(
        default=None,
        description="Enable 1.3x night-mode risk multiplier (11:00 PM - 5:00 AM).",
    )
    dwell_threshold: Optional[int] = Field(
        default=None,
        ge=1,
        le=120,
        description="Seconds inside restricted zone before flagging loitering.",
    )


class ReviewRequest(BaseModel):
    """Human-in-the-loop operator review payload."""

    status: str = Field(..., description="'Confirmed Threat' or 'False Alarm'")


@app.get("/")
async def serve_dashboard() -> FileResponse:
    """Serve the single-page Security Operations Center (SOC) dashboard."""
    index_path = FRONTEND_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="Dashboard frontend not found.")
    return FileResponse(str(index_path))


@app.get("/health")
async def health_check() -> dict[str, Any]:
    """Liveness check endpoint."""
    return {"status": "ok", "service": "SentinelAI"}


@app.get("/video_feed")
async def video_feed() -> StreamingResponse:
    """Stream live annotated MJPEG frames from the surveillance pipeline."""

    async def frame_generator():
        while True:
            frame_bytes = pipeline.get_latest_jpeg()
            if frame_bytes:
                yield (
                    b"--frame\r\n"
                    b"Content-Type: image/jpeg\r\n\r\n" + frame_bytes + b"\r\n"
                )
            await asyncio.sleep(0.04)

    return StreamingResponse(
        frame_generator(),
        media_type="multipart/x-mixed-replace; boundary=frame",
    )


@app.post("/upload_video")
async def upload_or_switch_video(
    request: Request,
    file: Optional[UploadFile] = File(None),
    source_form: Optional[str] = Form(None, alias="source"),
    source_query: Optional[str] = Query(None, alias="source"),
) -> dict[str, Any]:
    """Upload an .mp4/.avi CCTV clip or switch to webcam (source=0) or demo clip."""
    if file is not None and file.filename:
        ext = Path(file.filename).suffix.lower()
        if ext not in {".mp4", ".avi", ".mov", ".mkv"}:
            raise HTTPException(
                status_code=400,
                detail="Unsupported video format. Please upload .mp4, .avi, .mov, or .mkv.",
            )
        safe_name = f"upload_{int(time.time())}_{Path(file.filename).name}"
        dest_path = SAMPLE_VIDEOS_DIR / safe_name
        with dest_path.open("wb") as out_file:
            shutil.copyfileobj(file.file, out_file)

        ok, msg = pipeline.set_video_source(str(dest_path), label=Path(file.filename).name)
        if not ok:
            raise HTTPException(status_code=400, detail=msg)
        return {"status": "ok", "source": Path(file.filename).name, "message": msg}

    source_val = source_form or source_query
    if source_val is None:
        content_type = request.headers.get("content-type", "")
        if "application/json" in content_type:
            try:
                body = await request.json()
                if isinstance(body, dict) and "source" in body:
                    source_val = str(body["source"])
            except Exception:
                pass

    if source_val is None:
        raise HTTPException(
            status_code=400,
            detail="Provide either a video file upload or a 'source' parameter ('0' for webcam, 'demo' for sample clip).",
        )

    cleaned = source_val.strip()
    if cleaned.lower() in {"0", "webcam", "camera"}:
        ok, msg = pipeline.set_video_source(0, label="Live Webcam (0)")
        if not ok:
            raise HTTPException(status_code=400, detail=msg)
        return {"status": "ok", "source": "webcam:0", "message": msg}

    if cleaned.lower() in {"demo", "sample", "demo_intrusion.mp4"}:
        if not DEFAULT_DEMO_PATH.exists():
            generate_demo_video(DEFAULT_DEMO_PATH)
        ok, msg = pipeline.set_video_source(
            str(DEFAULT_DEMO_PATH), label="demo_intrusion.mp4"
        )
        if not ok:
            raise HTTPException(status_code=400, detail=msg)
        return {"status": "ok", "source": "demo_intrusion.mp4", "message": msg}

    candidate = SAMPLE_VIDEOS_DIR / Path(cleaned).name
    if candidate.exists():
        ok, msg = pipeline.set_video_source(str(candidate), label=candidate.name)
        if not ok:
            raise HTTPException(status_code=400, detail=msg)
        return {"status": "ok", "source": candidate.name, "message": msg}

    raise HTTPException(status_code=404, detail=f"Unknown video source: {cleaned}")


@app.post("/update_zone")
async def update_zone(payload: ZoneUpdateRequest) -> dict[str, Any]:
    """Update restricted-zone polygon coordinates, night-mode toggle, and dwell threshold."""
    if payload.polygon is not None:
        if len(payload.polygon) < 3:
            raise HTTPException(
                status_code=400,
                detail="Polygon must contain at least 3 [x, y] coordinate pairs.",
            )
        for pt in payload.polygon:
            if len(pt) != 2:
                raise HTTPException(
                    status_code=400,
                    detail="Each polygon point must be a [x, y] pair.",
                )

    updated = pipeline.update_config(
        polygon=payload.polygon,
        after_hours_mode=payload.after_hours_mode,
        dwell_threshold=payload.dwell_threshold,
    )
    return {"status": "ok", "config": updated}


@app.post("/reset_zone")
async def reset_zone() -> dict[str, Any]:
    """Restore the default restricted-zone polygon."""
    updated = pipeline.update_config(polygon=DEFAULT_ZONE_NORMALIZED)
    return {"status": "ok", "config": updated}


@app.get("/alerts")
async def list_alerts(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    severity: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
) -> dict[str, Any]:
    """Return paginated alert history from SQLite."""
    return get_alerts(limit=limit, offset=offset, severity=severity, status=status)


@app.post("/alerts/{alert_id}/review")
async def submit_alert_review(alert_id: int, payload: ReviewRequest) -> dict[str, Any]:
    """Record operator feedback ('Confirmed Threat' or 'False Alarm') for an alert."""
    try:
        updated = review_alert(alert_id=alert_id, status=payload.status)
    except ValueError as err:
        raise HTTPException(status_code=400, detail=str(err)) from err

    if updated is None:
        raise HTTPException(status_code=404, detail=f"Alert #{alert_id} not found.")

    return {
        "status": "ok",
        "alert": updated,
        "aggregates": get_alert_aggregates(),
    }


@app.get("/stats")
async def get_stats() -> dict[str, Any]:
    """Return aggregate surveillance metrics, false-alarm rate, and live chart series."""
    return pipeline.get_stats()


@app.websocket("/ws/alerts")
async def alerts_websocket(websocket: WebSocket) -> None:
    """Real-time WebSocket stream pushing new SUSPICIOUS and CRITICAL alerts."""
    await broadcaster.connect(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        broadcaster.disconnect(websocket)
    except Exception:
        broadcaster.disconnect(websocket)
