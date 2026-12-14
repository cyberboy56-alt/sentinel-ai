"""FastAPI server for SentinelAI: MJPEG feed, REST API, WebSocket alerts, and SOC UI."""

from __future__ import annotations

import asyncio
import logging
import os
import secrets
import shutil
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from typing import Any, Optional

import cv2
import numpy as np
from fastapi import (
    FastAPI,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Request,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from PIL import Image, UnidentifiedImageError
from starlette.concurrency import run_in_threadpool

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


def _env_enabled(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


PUBLIC_DEMO_MODE = _env_enabled("PUBLIC_DEMO_MODE", False)
PUBLIC_CAMERA_ENABLED = _env_enabled("PUBLIC_CAMERA_ENABLED", False)
DEMO_PIPELINE_ENABLED = _env_enabled("DEMO_PIPELINE_ENABLED", True)
CORS_ALLOWED_ORIGINS = [
    origin.strip().rstrip("/")
    for origin in os.getenv(
        "CORS_ALLOWED_ORIGINS",
        "http://localhost:8000,http://127.0.0.1:8000",
    ).split(",")
    if origin.strip()
]

MAX_CAMERA_FRAME_BYTES = 200 * 1024
MAX_CAMERA_FRAME_PIXELS = 640 * 480
MAX_CAMERA_FRAME_DIMENSION = 640
MIN_CAMERA_FRAME_INTERVAL_SECONDS = 1.0
MAX_CAMERA_SESSION_SECONDS = 300


@dataclass
class CameraSession:
    """Short-lived capability token for the single public camera inference slot."""

    session_id: str
    expires_at: float
    last_frame_at: float = 0.0
    frame_lock: asyncio.Lock = field(default_factory=asyncio.Lock)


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
camera_session: Optional[CameraSession] = None
camera_session_lock = asyncio.Lock()


async def _expire_camera_session_locked() -> None:
    """Expire a camera lease after any in-flight frame finishes."""
    global camera_session
    session = camera_session
    if session is not None and time.monotonic() >= session.expires_at:
        async with session.frame_lock:
            if camera_session is session:
                camera_session = None
                pipeline.set_external_source_active(False)


async def _require_camera_session(session_id: Optional[str]) -> CameraSession:
    """Return the active session only when its unguessable token matches."""
    async with camera_session_lock:
        await _expire_camera_session_locked()
        if (
            camera_session is None
            or not session_id
            or not secrets.compare_digest(camera_session.session_id, session_id)
        ):
            raise HTTPException(status_code=404, detail="Camera session is not active.")
        return camera_session


def _require_public_origin(request: Request) -> None:
    """Restrict browser camera control routes to explicitly configured site origins."""
    if not PUBLIC_DEMO_MODE:
        return
    origin = request.headers.get("origin", "").rstrip("/")
    if not origin or origin not in CORS_ALLOWED_ORIGINS:
        raise HTTPException(
            status_code=403,
            detail="This public demo accepts camera sessions only from configured preview origins.",
        )


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Initialize SQLite DB, generate demo video if missing, and start CV worker."""
    init_db()
    SNAPSHOTS_DIR.mkdir(parents=True, exist_ok=True)
    SAMPLE_VIDEOS_DIR.mkdir(parents=True, exist_ok=True)

    broadcaster.set_loop(asyncio.get_running_loop())
    if DEMO_PIPELINE_ENABLED:
        if not DEFAULT_DEMO_PATH.exists():
            logger.info("Generating synthetic demo clip at %s ...", DEFAULT_DEMO_PATH)
            generate_demo_video(DEFAULT_DEMO_PATH)
        pipeline.set_video_source(str(DEFAULT_DEMO_PATH), label="demo_intrusion.mp4")
        pipeline.start()
        logger.info("SentinelAI surveillance engine started.")
    else:
        logger.info("Demo video worker disabled; waiting for browser camera sessions.")
    try:
        yield
    finally:
        pipeline.stop()
        logger.info("SentinelAI surveillance engine stopped.")


app = FastAPI(
    title="SentinelAI — Context-Aware Intruder Detection API",
    version="1.0.0",
    lifespan=lifespan,
    docs_url=None if PUBLIC_DEMO_MODE else "/docs",
    openapi_url=None if PUBLIC_DEMO_MODE else "/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ALLOWED_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "X-Camera-Session"],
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
    return {
        "status": "ok",
        "service": "SentinelAI",
        "camera_inference_enabled": PUBLIC_CAMERA_ENABLED,
    }


@app.post("/camera/session")
async def start_camera_session(request: Request) -> dict[str, Any]:
    """Reserve the one bounded, in-memory browser camera inference slot."""
    global camera_session
    if not PUBLIC_CAMERA_ENABLED:
        raise HTTPException(status_code=404, detail="Public camera inference is disabled.")
    _require_public_origin(request)

    async with camera_session_lock:
        await _expire_camera_session_locked()
        if camera_session is not None:
            raise HTTPException(
                status_code=429,
                detail="The public demo camera slot is busy. Try again shortly.",
                headers={"Retry-After": "30"},
            )
        camera_session = CameraSession(
            session_id=secrets.token_urlsafe(32),
            expires_at=time.monotonic() + MAX_CAMERA_SESSION_SECONDS,
        )
        pipeline.set_external_source_active(True)

    return {
        "session_id": camera_session.session_id,
        "expires_in_seconds": MAX_CAMERA_SESSION_SECONDS,
        "minimum_frame_interval_seconds": MIN_CAMERA_FRAME_INTERVAL_SECONDS,
        "maximum_frame_bytes": MAX_CAMERA_FRAME_BYTES,
        "maximum_width": MAX_CAMERA_FRAME_DIMENSION,
        "maximum_height": MAX_CAMERA_FRAME_DIMENSION,
        "retention": "Frames are processed in memory and are not saved.",
    }


@app.post("/camera/session/{session_id}/frame")
async def analyze_camera_frame(
    session_id: str,
    request: Request,
) -> Response:
    """Infer on one bounded JPEG frame and return an annotated JPEG without storing it."""
    if not PUBLIC_CAMERA_ENABLED:
        raise HTTPException(status_code=404, detail="Public camera inference is disabled.")
    _require_public_origin(request)
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "image/jpeg":
        raise HTTPException(status_code=415, detail="Send one JPEG frame.")

    session = await _require_camera_session(session_id)
    async with session.frame_lock:
        now = time.monotonic()
        if now >= session.expires_at:
            raise HTTPException(status_code=410, detail="Camera session expired.")
        if (
            session.last_frame_at
            and now - session.last_frame_at < MIN_CAMERA_FRAME_INTERVAL_SECONDS
        ):
            raise HTTPException(
                status_code=429,
                detail="Camera frames are limited to one per second.",
                headers={"Retry-After": "1"},
            )

        content_length = request.headers.get("content-length")
        if content_length:
            try:
                if int(content_length) > MAX_CAMERA_FRAME_BYTES:
                    raise HTTPException(status_code=413, detail="JPEG frame is too large.")
            except ValueError as exc:
                raise HTTPException(status_code=400, detail="Invalid Content-Length.") from exc

        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > MAX_CAMERA_FRAME_BYTES:
                raise HTTPException(status_code=413, detail="JPEG frame is too large.")
        if not body:
            raise HTTPException(status_code=400, detail="JPEG frame is empty.")

        try:
            with Image.open(BytesIO(body)) as image:
                if image.format != "JPEG":
                    raise HTTPException(status_code=415, detail="Send one JPEG frame.")
                width, height = image.size
                if (
                    width > MAX_CAMERA_FRAME_DIMENSION
                    or height > MAX_CAMERA_FRAME_DIMENSION
                    or width * height > MAX_CAMERA_FRAME_PIXELS
                ):
                    raise HTTPException(
                        status_code=413,
                        detail="Frame dimensions must not exceed 640 x 480 pixels.",
                    )
                rgb_frame = np.asarray(image.convert("RGB"))
        except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
            raise HTTPException(status_code=400, detail="Invalid JPEG frame.") from exc

        dt_seconds = (
            min(3.0, max(0.1, now - session.last_frame_at))
            if session.last_frame_at
            else 1.0
        )
        session.last_frame_at = now
        frame = cv2.cvtColor(rgb_frame, cv2.COLOR_RGB2BGR)
        annotated_jpeg = await run_in_threadpool(
            pipeline.process_external_frame,
            frame,
            dt_seconds,
        )
        return Response(
            content=annotated_jpeg,
            media_type="image/jpeg",
            headers={
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )


@app.delete("/camera/session/{session_id}")
async def stop_camera_session(session_id: str, request: Request) -> dict[str, str]:
    """Release the active browser camera lease and clear transient tracking state."""
    global camera_session
    if not PUBLIC_CAMERA_ENABLED:
        raise HTTPException(status_code=404, detail="Public camera inference is disabled.")
    _require_public_origin(request)

    async with camera_session_lock:
        await _expire_camera_session_locked()
        session = camera_session
        if (
            session is None
            or not secrets.compare_digest(session.session_id, session_id)
        ):
            raise HTTPException(status_code=404, detail="Camera session is not active.")
        async with session.frame_lock:
            if camera_session is not session:
                raise HTTPException(status_code=404, detail="Camera session is not active.")
            camera_session = None
            pipeline.set_external_source_active(False)
    return {"status": "stopped"}


@app.get("/video_feed")
async def video_feed() -> StreamingResponse:
    """Stream live annotated MJPEG frames from the surveillance pipeline."""
    if PUBLIC_DEMO_MODE:
        raise HTTPException(
            status_code=404,
            detail="Use the bounded browser camera session endpoint for the public demo.",
        )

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
    if PUBLIC_DEMO_MODE:
        raise HTTPException(
            status_code=403,
            detail="Uploads and server-local cameras are disabled in the public demo.",
        )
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
async def update_zone(
    payload: ZoneUpdateRequest,
    camera_session_id: Optional[str] = Header(default=None, alias="X-Camera-Session"),
) -> dict[str, Any]:
    """Update restricted-zone polygon coordinates, night-mode toggle, and dwell threshold."""
    if PUBLIC_DEMO_MODE:
        await _require_camera_session(camera_session_id)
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
async def reset_zone(
    camera_session_id: Optional[str] = Header(default=None, alias="X-Camera-Session"),
) -> dict[str, Any]:
    """Restore the default restricted-zone polygon."""
    if PUBLIC_DEMO_MODE:
        await _require_camera_session(camera_session_id)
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
    if PUBLIC_DEMO_MODE:
        raise HTTPException(
            status_code=403,
            detail="Alert review is disabled in the public, non-persistent demo.",
        )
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
    if PUBLIC_DEMO_MODE:
        await websocket.close(code=1008, reason="Public demo alerts are read by polling.")
        return
    await broadcaster.connect(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        broadcaster.disconnect(websocket)
    except Exception:
        broadcaster.disconnect(websocket)
