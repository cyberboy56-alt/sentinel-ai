"""YOLOv8 + YOLOv8-pose + ByteTrack + PolygonZone surveillance engine for SentinelAI."""

from __future__ import annotations

import logging
import os
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

import cv2
import numpy as np
import supervision as sv
from scipy.optimize import linear_sum_assignment
from ultralytics import YOLO

from backend.database import get_alert_aggregates, insert_alert
from backend.threat_scorer import BehavioralSignals, ThreatAssessment, ThreatScorer

logger = logging.getLogger("sentinel.detector")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("SENTINEL_DATA_DIR", str(PROJECT_ROOT)))
SNAPSHOTS_DIR = DATA_DIR / "snapshots"
SAMPLE_VIDEOS_DIR = DATA_DIR / "sample_videos"

DEFAULT_ZONE_NORMALIZED: list[list[float]] = [
    [0.42, 0.30],
    [0.92, 0.30],
    [0.95, 0.92],
    [0.40, 0.92],
]


def _build_polygon_zone(polygon_px: np.ndarray, width: int, height: int) -> sv.PolygonZone:
    """Create a supervision PolygonZone across supervision 0.18-0.25+ API variants."""
    try:
        return sv.PolygonZone(
            polygon=polygon_px,
            triggering_anchors=[sv.Position.BOTTOM_CENTER],
        )
    except TypeError:
        try:
            return sv.PolygonZone(
                polygon=polygon_px,
                frame_resolution_wh=(width, height),
                triggering_anchors=[sv.Position.BOTTOM_CENTER],
            )
        except TypeError:
            return sv.PolygonZone(
                polygon=polygon_px,
                frame_resolution_wh=(width, height),
            )


def _compute_iou(box_a: np.ndarray, box_b: np.ndarray) -> float:
    """Compute Intersection-over-Union between two [x1, y1, x2, y2] boxes."""
    x_left = max(float(box_a[0]), float(box_b[0]))
    y_top = max(float(box_a[1]), float(box_b[1]))
    x_right = min(float(box_a[2]), float(box_b[2]))
    y_bottom = min(float(box_a[3]), float(box_b[3]))

    if x_right <= x_left or y_bottom <= y_top:
        return 0.0

    inter_area = (x_right - x_left) * (y_bottom - y_top)
    area_a = max(1.0, float((box_a[2] - box_a[0]) * (box_a[3] - box_a[1])))
    area_b = max(1.0, float((box_b[2] - box_b[0]) * (box_b[3] - box_b[1])))
    return inter_area / max(1e-6, area_a + area_b - inter_area)


class _FallbackByteTrack:
    """Two-stage IoU ByteTrack implementation using SciPy linear_sum_assignment.

    Used automatically when supervision>=0.27 omits sv.ByteTrack or when
    compiled tracker extensions (e.g. lap) are unavailable.
    """

    def __init__(
        self,
        high_conf_thresh: float = 0.30,
        match_iou_thresh: float = 0.25,
        max_lost_frames: int = 30,
    ) -> None:
        self.high_conf_thresh = high_conf_thresh
        self.match_iou_thresh = match_iou_thresh
        self.max_lost_frames = max_lost_frames
        self._next_id = 1
        self._tracks: dict[int, dict[str, Any]] = {}

    def _associate(
        self, track_ids: list[int], boxes: np.ndarray, det_indices: list[int]
    ) -> tuple[list[tuple[int, int]], list[int], list[int]]:
        if not track_ids or not det_indices:
            return [], list(track_ids), list(det_indices)

        cost = np.ones((len(track_ids), len(det_indices)), dtype=np.float32)
        for r, tid in enumerate(track_ids):
            t_box = self._tracks[tid]["bbox"]
            for c, d_idx in enumerate(det_indices):
                cost[r, c] = 1.0 - _compute_iou(t_box, boxes[d_idx])

        row_ind, col_ind = linear_sum_assignment(cost)
        matches: list[tuple[int, int]] = []
        matched_rows: set[int] = set()
        matched_cols: set[int] = set()

        for r, c in zip(row_ind, col_ind):
            iou = 1.0 - float(cost[r, c])
            if iou >= self.match_iou_thresh:
                matches.append((track_ids[r], det_indices[c]))
                matched_rows.add(r)
                matched_cols.add(c)

        unmatched_tracks = [
            track_ids[r] for r in range(len(track_ids)) if r not in matched_rows
        ]
        unmatched_dets = [
            det_indices[c] for c in range(len(det_indices)) if c not in matched_cols
        ]
        return matches, unmatched_tracks, unmatched_dets

    def update_with_detections(self, detections: sv.Detections) -> sv.Detections:
        n = len(detections)
        if n == 0:
            expired = []
            for tid, tr in self._tracks.items():
                tr["lost"] += 1
                if tr["lost"] > self.max_lost_frames:
                    expired.append(tid)
            for tid in expired:
                del self._tracks[tid]
            detections.tracker_id = np.empty((0,), dtype=int)
            return detections

        boxes = detections.xyxy
        confs = (
            detections.confidence
            if detections.confidence is not None
            else np.ones((n,), dtype=np.float32)
        )

        high_dets = [i for i in range(n) if float(confs[i]) >= self.high_conf_thresh]
        low_dets = [i for i in range(n) if float(confs[i]) < self.high_conf_thresh]

        assigned_ids = np.full((n,), -1, dtype=int)
        active_tids = list(self._tracks.keys())

        # Stage 1: match high-confidence detections
        m1, rem_tids, rem_high = self._associate(active_tids, boxes, high_dets)
        for tid, d_idx in m1:
            self._tracks[tid]["bbox"] = boxes[d_idx].copy()
            self._tracks[tid]["lost"] = 0
            assigned_ids[d_idx] = tid

        # Stage 2: match remaining tracks to low-confidence detections (ByteTrack core)
        m2, rem_tids, _ = self._associate(rem_tids, boxes, low_dets)
        for tid, d_idx in m2:
            self._tracks[tid]["bbox"] = boxes[d_idx].copy()
            self._tracks[tid]["lost"] = 0
            assigned_ids[d_idx] = tid

        # Age unmatched tracks
        for tid in rem_tids:
            self._tracks[tid]["lost"] += 1
            if self._tracks[tid]["lost"] > self.max_lost_frames:
                del self._tracks[tid]

        # Spawn new tracks for unmatched high-confidence detections
        for d_idx in rem_high:
            tid = self._next_id
            self._next_id += 1
            self._tracks[tid] = {"bbox": boxes[d_idx].copy(), "lost": 0}
            assigned_ids[d_idx] = tid

        # Filter out unmatched low-conf noise detections
        keep_mask = assigned_ids >= 0
        filtered = detections[keep_mask]
        filtered.tracker_id = assigned_ids[keep_mask]
        return filtered


def _create_tracker() -> Any:
    """Return supervision.ByteTrack when available, else SciPy ByteTrack fallback."""
    if hasattr(sv, "ByteTrack"):
        return sv.ByteTrack()
    return _FallbackByteTrack()


class SurveillancePipeline:
    """Thread-safe video ingestion, CV inference, tracking, scoring, and MJPEG encoding."""

    SKELETON_EDGES: tuple[tuple[int, int], ...] = (
        (5, 6), (5, 7), (7, 9), (6, 8), (8, 10),
        (5, 11), (6, 12), (11, 12),
        (11, 13), (13, 15), (12, 14), (14, 16),
    )

    def __init__(
        self,
        det_model_path: str = "yolov8n.pt",
        pose_model_path: str = "yolov8n-pose.pt",
        alert_cooldown_sec: float = 12.0,
        on_new_alert: Optional[Callable[[dict[str, Any]], None]] = None,
    ) -> None:
        SNAPSHOTS_DIR.mkdir(parents=True, exist_ok=True)
        SAMPLE_VIDEOS_DIR.mkdir(parents=True, exist_ok=True)

        self.det_model_path = det_model_path
        self.pose_model_path = pose_model_path
        self.alert_cooldown_sec = alert_cooldown_sec
        self.on_new_alert = on_new_alert

        self._det_model: Optional[YOLO] = None
        self._pose_model: Optional[YOLO] = None
        self._models_lock = threading.Lock()
        self._inference_lock = threading.Lock()

        self._scorer = ThreatScorer()
        self._tracker = _create_tracker()

        self._state_lock = threading.Lock()
        self._zone_normalized: list[list[float]] = [
            list(pt) for pt in DEFAULT_ZONE_NORMALIZED
        ]
        self._after_hours_mode: bool = False
        self._dwell_threshold: int = 10

        self._polygon_zone: Optional[sv.PolygonZone] = None
        self._zone_frame_wh: tuple[int, int] = (0, 0)

        # Video source management
        self._source: str | int = str(SAMPLE_VIDEOS_DIR / "demo_intrusion.mp4")
        self._source_label: str = "demo_intrusion.mp4"
        self._cap: Optional[cv2.VideoCapture] = None
        self._source_fps: float = 20.0
        self._source_changed: bool = True
        self._source_error: Optional[str] = None

        # Per-tracker state
        self._track_state: dict[int, dict[str, Any]] = {}
        self._seen_tracker_ids: set[int] = set()
        self._threat_tracker_ids: set[int] = set()
        self._person_obs_total: int = 0
        self._person_obs_normal: int = 0

        # Live runtime telemetry
        self._running: bool = False
        self._external_source_active: bool = False
        self._worker_thread: Optional[threading.Thread] = None
        self._latest_jpeg: Optional[bytes] = None
        self._frame_event = threading.Event()
        self._total_frames_analyzed: int = 0
        self._current_fps: float = 0.0
        self._active_tracks: list[dict[str, Any]] = []
        self._latest_critical_alert: Optional[dict[str, Any]] = None
        self._timeline_history: deque[dict[str, Any]] = deque(maxlen=60)
        self._last_timeline_sample_ts: float = 0.0

    def _ensure_models_loaded(self) -> tuple[YOLO, YOLO]:
        with self._models_lock:
            if self._det_model is None:
                logger.info("Loading detection model: %s", self.det_model_path)
                self._det_model = YOLO(self.det_model_path)
            if self._pose_model is None:
                logger.info("Loading pose model: %s", self.pose_model_path)
                self._pose_model = YOLO(self.pose_model_path)
            return self._det_model, self._pose_model

    def start(self) -> None:
        """Start the background surveillance processing thread."""
        with self._state_lock:
            if self._running:
                return
            self._running = True
        self._worker_thread = threading.Thread(
            target=self._processing_loop,
            name="SentinelCVWorker",
            daemon=True,
        )
        self._worker_thread.start()

    def stop(self) -> None:
        """Stop the background processing loop and release video capture."""
        with self._state_lock:
            self._running = False
        if self._worker_thread and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=3.0)
        if self._cap is not None:
            self._cap.release()
            self._cap = None

    def set_video_source(self, source: str | int, label: Optional[str] = None) -> tuple[bool, str]:
        """Switch the active video source (webcam index, file path, or demo clip).

        Validates that the source can be opened before switching permanently when
        switching to a webcam, falling back cleanly if unavailable.
        """
        if isinstance(source, int) or (isinstance(source, str) and source.isdigit()):
            cam_idx = int(source)
            test_cap = cv2.VideoCapture(cam_idx)
            if not test_cap.isOpened():
                test_cap.release()
                return False, f"No webcam detected at device index {cam_idx}."
            ok, _ = test_cap.read()
            test_cap.release()
            if not ok:
                return False, f"Webcam {cam_idx} opened but failed to yield frames."
            resolved_source: str | int = cam_idx
            resolved_label = label or f"Webcam #{cam_idx}"
        else:
            src_path = Path(str(source))
            if not src_path.exists():
                return False, f"Video file not found: {src_path.name}"
            test_cap = cv2.VideoCapture(str(src_path))
            if not test_cap.isOpened():
                test_cap.release()
                return False, f"Unable to decode video file: {src_path.name}"
            test_cap.release()
            resolved_source = str(src_path)
            resolved_label = label or src_path.name

        with self._state_lock:
            self._source = resolved_source
            self._source_label = resolved_label
            self._source_changed = True
            self._source_error = None
            self._reset_tracking_state_locked()

        return True, f"Switched video source to {resolved_label}"

    def _reset_tracking_state_locked(self) -> None:
        self._tracker = _create_tracker()
        self._track_state.clear()
        self._active_tracks = []
        self._polygon_zone = None

    def update_config(
        self,
        polygon: Optional[list[list[float]]] = None,
        after_hours_mode: Optional[bool] = None,
        dwell_threshold: Optional[int] = None,
    ) -> dict[str, Any]:
        """Update normalized restricted-zone polygon, after-hours toggle, and dwell threshold."""
        with self._state_lock:
            if polygon is not None and len(polygon) >= 3:
                clamped = [
                    [max(0.0, min(1.0, float(pt[0]))), max(0.0, min(1.0, float(pt[1])))]
                    for pt in polygon
                ]
                self._zone_normalized = clamped
                self._polygon_zone = None
            if after_hours_mode is not None:
                self._after_hours_mode = bool(after_hours_mode)
            if dwell_threshold is not None:
                self._dwell_threshold = max(1, min(120, int(dwell_threshold)))

            return {
                "polygon": [list(pt) for pt in self._zone_normalized],
                "after_hours_mode": self._after_hours_mode,
                "dwell_threshold": self._dwell_threshold,
            }

    def get_latest_jpeg(self) -> bytes:
        """Return the latest annotated JPEG frame, or a placeholder status frame."""
        with self._state_lock:
            frame_bytes = self._latest_jpeg
        if frame_bytes is not None:
            return frame_bytes
        return self._render_status_jpeg(
            "INITIALIZING SENTINEL-AI VISION ENGINE...",
            "Loading YOLOv8n + YOLOv8n-pose + ByteTrack",
        )

    def wait_for_next_frame(self, timeout: float = 0.25) -> None:
        """Block briefly until a fresh frame is available."""
        self._frame_event.wait(timeout=timeout)
        self._frame_event.clear()

    def get_stats(self) -> dict[str, Any]:
        """Return aggregate surveillance KPIs, live state, and timeline history."""
        aggregates = get_alert_aggregates()
        with self._state_lock:
            total_persons = len(self._seen_tracker_ids)
            threat_persons = len(self._threat_tracker_ids)
            if self._person_obs_total > 0:
                normal_filtered_pct = round(
                    (self._person_obs_normal / self._person_obs_total) * 100.0, 1
                )
            elif total_persons > 0:
                normal_filtered_pct = round(
                    ((total_persons - threat_persons) / total_persons) * 100.0, 1
                )
            else:
                normal_filtered_pct = 100.0

            return {
                "monitoring_active": (
                    self._running or self._external_source_active
                )
                and self._source_error is None,
                "active_source": (
                    "Browser Camera" if self._external_source_active else self._source_label
                ),
                "source_error": self._source_error,
                "current_fps": round(self._current_fps, 1),
                "total_frames_analyzed": self._total_frames_analyzed,
                "total_persons_tracked": total_persons,
                "normal_filtered_pct": normal_filtered_pct,
                "suspicious_count": aggregates["suspicious_count"],
                "critical_alerts": aggregates["critical_alerts"],
                "total_alerts": aggregates["total_alerts"],
                "pending_review": aggregates["pending_review"],
                "confirmed_threats": aggregates["confirmed_threats"],
                "false_alarms": aggregates["false_alarms"],
                "false_alarm_rate": aggregates["false_alarm_rate"],
                "after_hours_mode": self._after_hours_mode,
                "dwell_threshold": self._dwell_threshold,
                "zone_polygon": [list(pt) for pt in self._zone_normalized],
                "active_tracks": list(self._active_tracks),
                "latest_critical_alert": self._latest_critical_alert,
                "timeline_history": list(self._timeline_history),
            }

    def set_external_source_active(self, active: bool) -> None:
        """Mark a browser camera session active and reset per-session tracking state."""
        with self._state_lock:
            if self._external_source_active == active:
                return
            self._external_source_active = active
            self._reset_tracking_state_locked()
            self._active_tracks = []
            self._current_fps = 0.0
            self._latest_critical_alert = None
            if active:
                self._seen_tracker_ids.clear()
                self._threat_tracker_ids.clear()
                self._person_obs_total = 0
                self._person_obs_normal = 0
                self._timeline_history.clear()
                self._last_timeline_sample_ts = 0.0
            else:
                self._latest_jpeg = None

    def process_external_frame(self, frame: np.ndarray, dt_seconds: float) -> bytes:
        """Analyze one in-memory browser frame without retaining it as an alert snapshot."""
        with self._inference_lock:
            started_at = time.perf_counter()
            annotated = self.process_frame(
                frame=frame,
                dt_seconds=dt_seconds,
                persist_alerts=False,
            )
            encode_ok, buffer = cv2.imencode(
                ".jpg", annotated, [int(cv2.IMWRITE_JPEG_QUALITY), 78]
            )
            if not encode_ok:
                raise RuntimeError("Unable to encode the analyzed camera frame.")

            elapsed = max(0.001, time.perf_counter() - started_at)
            with self._state_lock:
                self._latest_jpeg = buffer.tobytes()
                self._current_fps = 1.0 / elapsed
            self._frame_event.set()
            return buffer.tobytes()

    def _open_capture(self) -> bool:
        if self._cap is not None:
            self._cap.release()
            self._cap = None

        with self._state_lock:
            source = self._source

        cap = cv2.VideoCapture(source)
        if not cap.isOpened():
            with self._state_lock:
                self._source_error = f"Unable to open video source: {self._source_label}"
            return False

        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        if fps <= 1.0 or fps > 120.0:
            fps = 20.0

        with self._state_lock:
            self._cap = cap
            self._source_fps = fps
            self._source_changed = False
            self._source_error = None
        return True

    def _processing_loop(self) -> None:
        try:
            det_model, pose_model = self._ensure_models_loaded()
        except Exception as exc:
            logger.exception("Failed to initialize YOLO models: %s", exc)
            with self._state_lock:
                self._source_error = f"Model load error: {exc}"
                self._latest_jpeg = self._render_status_jpeg(
                    "MODEL INITIALIZATION ERROR", str(exc)
                )
            return

        prev_loop_ts = time.perf_counter()

        while True:
            with self._state_lock:
                if not self._running:
                    break
                need_reopen = self._source_changed or self._cap is None

            if need_reopen:
                if not self._open_capture():
                    err_msg = self._source_error or "Video source unavailable"
                    with self._state_lock:
                        self._latest_jpeg = self._render_status_jpeg(
                            "VIDEO SOURCE UNAVAILABLE", err_msg
                        )
                    self._frame_event.set()
                    time.sleep(0.5)
                    continue

            cap = self._cap
            assert cap is not None
            ok, frame = cap.read()
            if not ok or frame is None:
                # Loop video files cleanly; for webcam, retry briefly
                with self._state_lock:
                    is_file = isinstance(self._source, str)
                if is_file:
                    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                    with self._state_lock:
                        self._reset_tracking_state_locked()
                    ok, frame = cap.read()
                if not ok or frame is None:
                    with self._state_lock:
                        self._latest_jpeg = self._render_status_jpeg(
                            "RECONNECTING FEED...", self._source_label
                        )
                    self._frame_event.set()
                    time.sleep(0.25)
                    continue

            loop_start = time.perf_counter()
            wall_dt = max(0.001, loop_start - prev_loop_ts)
            prev_loop_ts = loop_start

            with self._state_lock:
                is_file = isinstance(self._source, str)
                source_fps = self._source_fps

            frame_dt = (1.0 / source_fps) if is_file else min(0.5, wall_dt)

            with self._inference_lock:
                annotated_frame = self.process_frame(
                    frame=frame,
                    det_model=det_model,
                    pose_model=pose_model,
                    dt_seconds=frame_dt,
                )

            encode_ok, buffer = cv2.imencode(
                ".jpg", annotated_frame, [int(cv2.IMWRITE_JPEG_QUALITY), 82]
            )
            if encode_ok:
                with self._state_lock:
                    self._latest_jpeg = buffer.tobytes()
                self._frame_event.set()

            elapsed = time.perf_counter() - loop_start
            inst_fps = 1.0 / max(0.001, elapsed)
            with self._state_lock:
                self._current_fps = (
                    inst_fps
                    if self._current_fps == 0.0
                    else (0.75 * self._current_fps + 0.25 * inst_fps)
                )

            # Gentle pacing for prerecorded clips so 15s demo plays at natural speed
            if is_file:
                target_period = 1.0 / max(1.0, source_fps)
                sleep_time = target_period - elapsed
                if sleep_time > 0.002:
                    time.sleep(min(sleep_time, 0.1))

    def process_frame(
        self,
        frame: np.ndarray,
        det_model: Optional[YOLO] = None,
        pose_model: Optional[YOLO] = None,
        dt_seconds: float = 0.05,
        persist_alerts: bool = True,
    ) -> np.ndarray:
        """Run detection, pose estimation, tracking, zone scoring, and HUD annotation."""
        if det_model is None or pose_model is None:
            det_model, pose_model = self._ensure_models_loaded()

        height, width = frame.shape[:2]
        now_wall = time.time()

        with self._state_lock:
            zone_norm = [list(pt) for pt in self._zone_normalized]
            after_hours = self._after_hours_mode
            dwell_threshold = self._dwell_threshold
            if self._polygon_zone is None or self._zone_frame_wh != (width, height):
                poly_px = np.array(
                    [[int(pt[0] * width), int(pt[1] * height)] for pt in zone_norm],
                    dtype=np.int32,
                )
                self._polygon_zone = _build_polygon_zone(poly_px, width, height)
                self._zone_frame_wh = (width, height)
            polygon_zone = self._polygon_zone

        # 1. Object Detection (COCO class 0 = person)
        det_results = det_model.predict(
            frame, classes=[0], conf=0.25, imgsz=640, verbose=False
        )[0]
        detections = sv.Detections.from_ultralytics(det_results)

        # 2. Pose Estimation (YOLOv8-pose)
        pose_results = pose_model.predict(
            frame, conf=0.30, imgsz=640, verbose=False
        )[0]
        pose_boxes = (
            pose_results.boxes.xyxy.cpu().numpy()
            if pose_results.boxes is not None and len(pose_results.boxes) > 0
            else np.empty((0, 4), dtype=np.float32)
        )
        pose_confs = (
            pose_results.boxes.conf.cpu().numpy()
            if pose_results.boxes is not None and len(pose_results.boxes) > 0
            else np.empty((0,), dtype=np.float32)
        )
        pose_kpts = (
            pose_results.keypoints.data.cpu().numpy()
            if pose_results.keypoints is not None and len(pose_results.keypoints) > 0
            else np.empty((0, 17, 3), dtype=np.float32)
        )

        # Fuse high-confidence pose detections if base detector misses crouched subjects
        extra_boxes: list[np.ndarray] = []
        extra_confs: list[float] = []
        for p_idx, pbox in enumerate(pose_boxes):
            pconf = float(pose_confs[p_idx]) if p_idx < len(pose_confs) else 0.0
            if pconf < 0.45:
                continue
            overlaps = any(_compute_iou(pbox, dbox) >= 0.25 for dbox in detections.xyxy)
            if not overlaps:
                extra_boxes.append(pbox)
                extra_confs.append(pconf)

        if extra_boxes:
            merged_xyxy = (
                np.vstack([detections.xyxy, np.array(extra_boxes, dtype=np.float32)])
                if len(detections) > 0
                else np.array(extra_boxes, dtype=np.float32)
            )
            base_confs = (
                detections.confidence
                if detections.confidence is not None and len(detections) > 0
                else np.empty((0,), dtype=np.float32)
            )
            merged_conf = np.concatenate([base_confs, np.array(extra_confs, dtype=np.float32)])
            merged_cls = np.zeros((len(merged_xyxy),), dtype=int)
            detections = sv.Detections(
                xyxy=merged_xyxy, confidence=merged_conf, class_id=merged_cls
            )

        detections = self._tracker.update_with_detections(detections)

        # 3. Zone Intrusion Check
        if len(detections) > 0:
            in_zone_mask = polygon_zone.trigger(detections=detections)
        else:
            in_zone_mask = np.array([], dtype=bool)

        assessments: list[ThreatAssessment] = []
        matched_kpts: list[Optional[np.ndarray]] = []
        track_summaries: list[dict[str, Any]] = []

        for idx in range(len(detections)):
            bbox = detections.xyxy[idx]
            conf = float(detections.confidence[idx]) if detections.confidence is not None else 0.7
            tracker_id = (
                int(detections.tracker_id[idx])
                if detections.tracker_id is not None
                else idx + 1
            )
            in_zone = bool(in_zone_mask[idx]) if idx < len(in_zone_mask) else False

            # Match pose keypoints by highest IoU
            kpts = self._match_pose_keypoints(bbox, pose_boxes, pose_kpts)
            matched_kpts.append(kpts)

            crouching, hands_flag, posture_tags = self._analyze_posture(bbox, kpts)

            with self._state_lock:
                self._seen_tracker_ids.add(tracker_id)
                t_state = self._track_state.setdefault(
                    tracker_id,
                    {
                        "dwell_seconds": 0.0,
                        "last_alert_ts": 0.0,
                        "last_alert_severity": None,
                    },
                )
                if in_zone:
                    t_state["dwell_seconds"] += dt_seconds
                dwell_sec = float(t_state["dwell_seconds"])

            signals = BehavioralSignals(
                tracker_id=tracker_id,
                confidence=conf,
                in_restricted_zone=in_zone,
                dwell_seconds=dwell_sec,
                dwell_threshold=float(dwell_threshold),
                crouching_detected=crouching,
                hands_raised_or_concealed=hands_flag,
                posture_tags=tuple(posture_tags),
                after_hours_mode=after_hours,
            )
            assessment = self._scorer.score(signals)
            assessments.append(assessment)

            with self._state_lock:
                self._person_obs_total += 1
                if assessment.severity == "NORMAL":
                    self._person_obs_normal += 1
                else:
                    self._threat_tracker_ids.add(tracker_id)

            track_summaries.append(
                {
                    "tracker_id": tracker_id,
                    "risk_score": assessment.risk_score,
                    "severity": assessment.severity,
                    "in_zone": in_zone,
                    "dwell_seconds": round(dwell_sec, 1),
                    "reasons": assessment.reasons,
                }
            )

        # 4. Draw Zone, Detections, Skeletons & Tactical HUD
        annotated = self._annotate_frame(
            frame=frame.copy(),
            detections=detections,
            assessments=assessments,
            matched_kpts=matched_kpts,
            zone_norm=zone_norm,
            in_zone_mask=in_zone_mask,
            after_hours=after_hours,
            track_summaries=track_summaries,
        )

        # 5. Persist Suspicious / Critical alerts with cooldown debouncing
        for idx, assessment in enumerate(assessments):
            if not persist_alerts or assessment.severity not in ("SUSPICIOUS", "CRITICAL"):
                continue

            should_log = False
            with self._state_lock:
                t_state = self._track_state.get(assessment.tracker_id)
                if t_state is not None:
                    prev_sev = t_state.get("last_alert_severity")
                    elapsed_since = now_wall - float(t_state.get("last_alert_ts", 0.0))
                    escalated = prev_sev == "SUSPICIOUS" and assessment.severity == "CRITICAL"
                    if prev_sev is None or escalated or elapsed_since >= self.alert_cooldown_sec:
                        should_log = True
                        t_state["last_alert_ts"] = now_wall
                        t_state["last_alert_severity"] = assessment.severity

            if should_log:
                dwell_val = track_summaries[idx]["dwell_seconds"]
                alert_record = self._persist_alert_with_snapshot(
                    annotated_frame=annotated,
                    bbox=detections.xyxy[idx],
                    assessment=assessment,
                    dwell_seconds=dwell_val,
                    after_hours=after_hours,
                )
                if alert_record is not None:
                    if assessment.severity == "CRITICAL":
                        with self._state_lock:
                            self._latest_critical_alert = alert_record
                    if self.on_new_alert is not None:
                        try:
                            self.on_new_alert(alert_record)
                        except Exception as cb_err:
                            logger.debug("Alert callback error: %s", cb_err)

        # 6. Update telemetry & Chart.js time-series sample (~every 1s)
        with self._state_lock:
            self._total_frames_analyzed += 1
            self._active_tracks = track_summaries
            if now_wall - self._last_timeline_sample_ts >= 1.0:
                self._last_timeline_sample_ts = now_wall
                normal_scores = [
                    a.risk_score for a in assessments if a.severity == "NORMAL"
                ]
                threat_scores = [
                    a.risk_score for a in assessments if a.severity != "NORMAL"
                ]
                all_scores = [a.risk_score for a in assessments]
                self._timeline_history.append(
                    {
                        "timestamp": datetime.now(timezone.utc).strftime("%H:%M:%S"),
                        "normal_activity": round(
                            sum(normal_scores) / len(normal_scores), 1
                        )
                        if normal_scores
                        else (12.0 if assessments else 0.0),
                        "threat_score": max(threat_scores)
                        if threat_scores
                        else (max(all_scores) if all_scores else 0),
                        "active_persons": len(assessments),
                    }
                )

        return annotated

    def _match_pose_keypoints(
        self,
        det_box: np.ndarray,
        pose_boxes: np.ndarray,
        pose_kpts: np.ndarray,
    ) -> Optional[np.ndarray]:
        if len(pose_boxes) == 0:
            return None
        best_iou = 0.30
        best_idx = -1
        for i, pbox in enumerate(pose_boxes):
            iou = _compute_iou(det_box, pbox)
            if iou > best_iou:
                best_iou = iou
                best_idx = i
        if best_idx >= 0 and best_idx < len(pose_kpts):
            return pose_kpts[best_idx]
        return None

    def _analyze_posture(
        self, bbox: np.ndarray, kpts: Optional[np.ndarray]
    ) -> tuple[bool, bool, list[str]]:
        """Detect crouching/crawling and hands-raised/concealed postures via YOLOv8-pose."""
        x1, y1, x2, y2 = [float(v) for v in bbox]
        box_w = max(1.0, x2 - x1)
        box_h = max(1.0, y2 - y1)
        aspect_ratio = box_w / box_h

        crouching = False
        hands_flag = False
        tags: list[str] = []

        # Fallback crawling / deep-crouch check from bounding box aspect ratio
        if aspect_ratio > 0.98:
            crouching = True

        if kpts is not None and len(kpts) >= 17:
            def _pt(idx: int) -> tuple[float, float, float]:
                return float(kpts[idx][0]), float(kpts[idx][1]), float(kpts[idx][2])

            nose = _pt(0)
            l_sh, r_sh = _pt(5), _pt(6)
            l_el, r_el = _pt(7), _pt(8)
            l_wr, r_wr = _pt(9), _pt(10)
            l_hip, r_hip = _pt(11), _pt(12)
            l_knee, r_knee = _pt(13), _pt(14)
            l_ank, r_ank = _pt(15), _pt(16)

            sh_pts = [p for p in (l_sh, r_sh) if p[2] > 0.35]
            hip_pts = [p for p in (l_hip, r_hip) if p[2] > 0.35]
            ank_pts = [p for p in (l_ank, r_ank) if p[2] > 0.30]
            knee_pts = [p for p in (l_knee, r_knee) if p[2] > 0.30]

            if sh_pts and hip_pts:
                sh_x = sum(p[0] for p in sh_pts) / len(sh_pts)
                sh_y = sum(p[1] for p in sh_pts) / len(sh_pts)
                hip_x = sum(p[0] for p in hip_pts) / len(hip_pts)
                hip_y = sum(p[1] for p in hip_pts) / len(hip_pts)

                torso_h = max(8.0, abs(hip_y - sh_y))
                torso_dx = abs(hip_x - sh_x)

                # Horizontal torso implies crawling / bent-over stealth
                if torso_dx > torso_h * 1.05:
                    crouching = True

                # Compare lower-body vertical span (hip-to-ankle) vs torso (shoulder-to-hip)
                if ank_pts:
                    ank_y = sum(p[1] for p in ank_pts) / len(ank_pts)
                    leg_h = max(0.0, ank_y - hip_y)
                    if (leg_h / torso_h) < 0.85:
                        crouching = True
                elif knee_pts:
                    knee_y = sum(p[1] for p in knee_pts) / len(knee_pts)
                    thigh_h = max(0.0, knee_y - hip_y)
                    if (thigh_h / torso_h) < 0.45:
                        crouching = True

                # Hands Raised check: wrist clearly above shoulder or nose
                raised = False
                for wr in (l_wr, r_wr):
                    if wr[2] > 0.35:
                        if wr[1] < (sh_y - 0.15 * torso_h):
                            raised = True
                        elif nose[2] > 0.35 and wr[1] < nose[1]:
                            raised = True
                if raised:
                    hands_flag = True
                    tags.append("Hands Raised")

                # Concealed Hands check: torso & elbows clearly visible, wrists occluded or tucked tightly
                elbows_visible = l_el[2] > 0.50 and r_el[2] > 0.50
                wrists_occluded = l_wr[2] < 0.15 and r_wr[2] < 0.15
                torso_cx = (sh_x + hip_x) * 0.5
                wrists_tucked = (
                    l_wr[2] > 0.35
                    and r_wr[2] > 0.35
                    and abs(l_wr[0] - torso_cx) < 0.18 * box_w
                    and abs(r_wr[0] - torso_cx) < 0.18 * box_w
                    and sh_y < l_wr[1] < hip_y + 8.0
                    and sh_y < r_wr[1] < hip_y + 8.0
                )
                if elbows_visible and (wrists_occluded or wrists_tucked) and not raised:
                    hands_flag = True
                    tags.append("Concealed Hands")

        return crouching, hands_flag, tags

    def _annotate_frame(
        self,
        frame: np.ndarray,
        detections: sv.Detections,
        assessments: list[ThreatAssessment],
        matched_kpts: list[Optional[np.ndarray]],
        zone_norm: list[list[float]],
        in_zone_mask: np.ndarray,
        after_hours: bool,
        track_summaries: list[dict[str, Any]],
    ) -> np.ndarray:
        height, width = frame.shape[:2]
        poly_px = np.array(
            [[int(pt[0] * width), int(pt[1] * height)] for pt in zone_norm],
            dtype=np.int32,
        )

        # Determine zone color based on highest severity inside zone
        zone_color = (212, 182, 6)  # Cyan-amber neutral (#06b6d4 in BGR)
        zone_status = "RESTRICTED ZONE [CLEAR]"
        for idx, assessment in enumerate(assessments):
            if idx < len(in_zone_mask) and in_zone_mask[idx]:
                if assessment.severity == "CRITICAL":
                    zone_color = (68, 68, 239)
                    zone_status = "RESTRICTED ZONE [BREACH - CRITICAL]"
                    break
                if assessment.severity == "SUSPICIOUS":
                    zone_color = (11, 158, 245)
                    zone_status = "RESTRICTED ZONE [INTRUSION]"

        # Translucent polygon overlay
        overlay = frame.copy()
        cv2.fillPoly(overlay, [poly_px], zone_color)
        cv2.addWeighted(overlay, 0.16, frame, 0.84, 0, frame)
        cv2.polylines(frame, [poly_px], isClosed=True, color=zone_color, thickness=2)

        # Zone label near first vertex
        zx, zy = int(poly_px[0][0]), max(28, int(poly_px[0][1]) - 8)
        cv2.putText(
            frame,
            zone_status,
            (zx + 4, zy),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.52,
            zone_color,
            2,
            cv2.LINE_AA,
        )

        # Draw skeletons, bounding boxes, anchor dots, and score badges
        for idx in range(len(detections)):
            x1, y1, x2, y2 = [int(v) for v in detections.xyxy[idx]]
            assessment = assessments[idx]
            color = assessment.bgr_color
            kpts = matched_kpts[idx]

            # Pose skeleton
            if kpts is not None:
                for a, b in self.SKELETON_EDGES:
                    if kpts[a][2] > 0.30 and kpts[b][2] > 0.30:
                        pt_a = (int(kpts[a][0]), int(kpts[a][1]))
                        pt_b = (int(kpts[b][0]), int(kpts[b][1]))
                        cv2.line(frame, pt_a, pt_b, color, 1, cv2.LINE_AA)
                for kp_idx in range(5, 17):
                    if kpts[kp_idx][2] > 0.30:
                        cv2.circle(
                            frame,
                            (int(kpts[kp_idx][0]), int(kpts[kp_idx][1])),
                            3,
                            color,
                            -1,
                        )

            # Main box + tactical corner accents
            cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)
            corner = max(8, min(18, (x2 - x1) // 5))
            for cx, cy, dx, dy in (
                (x1, y1, 1, 1),
                (x2, y1, -1, 1),
                (x1, y2, 1, -1),
                (x2, y2, -1, -1),
            ):
                cv2.line(frame, (cx, cy), (cx + dx * corner, cy), color, 3)
                cv2.line(frame, (cx, cy), (cx, cy + dy * corner), color, 3)

            # Bottom-center anchor indicator
            anchor_x = (x1 + x2) // 2
            anchor_y = y2
            cv2.circle(frame, (anchor_x, anchor_y), 5, color, -1)
            cv2.circle(frame, (anchor_x, anchor_y), 7, (255, 255, 255), 1)

            # Badge label
            dwell_val = track_summaries[idx]["dwell_seconds"]
            dwell_txt = f" | {dwell_val:.1f}s" if track_summaries[idx]["in_zone"] else ""
            label = f"ID:{assessment.tracker_id} {assessment.tier_label} [{assessment.risk_score}]{dwell_txt}"
            (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.50, 1)
            pill_y1 = max(24, y1 - th - 10)
            cv2.rectangle(frame, (x1, pill_y1), (x1 + tw + 12, pill_y1 + th + 8), color, -1)
            text_color = (15, 23, 42) if assessment.severity in ("NORMAL", "SUSPICIOUS") else (255, 255, 255)
            cv2.putText(
                frame,
                label,
                (x1 + 6, pill_y1 + th + 3),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.50,
                text_color,
                1,
                cv2.LINE_AA,
            )

        # Top HUD header
        highest_score = max((a.risk_score for a in assessments), default=0)
        hud_color = (
            (68, 68, 239)
            if highest_score >= 75
            else ((11, 158, 245) if highest_score >= 40 else (94, 197, 34))
        )
        cv2.rectangle(frame, (0, 0), (width, 32), (10, 15, 28), -1)
        with self._state_lock:
            fps_disp = self._current_fps
            src_disp = self._source_label
        mode_tag = " | NIGHT MODE (1.3x)" if after_hours else " | DAY MODE"
        hud_text = f"SENTINEL-AI  //  SRC: {src_disp}  //  FPS: {fps_disp:.1f}{mode_tag}"
        cv2.putText(
            frame,
            hud_text,
            (10, 21),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.50,
            (226, 232, 240),
            1,
            cv2.LINE_AA,
        )
        risk_badge = f"MAX RISK: {highest_score:02d}/100"
        cv2.putText(
            frame,
            risk_badge,
            (max(10, width - 175), 21),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.52,
            hud_color,
            2,
            cv2.LINE_AA,
        )
        return frame

    def _persist_alert_with_snapshot(
        self,
        annotated_frame: np.ndarray,
        bbox: np.ndarray,
        assessment: ThreatAssessment,
        dwell_seconds: float,
        after_hours: bool,
    ) -> Optional[dict[str, Any]]:
        SNAPSHOTS_DIR.mkdir(parents=True, exist_ok=True)
        ts_slug = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
        filename = f"alert_{ts_slug}_id{assessment.tracker_id}.jpg"
        filepath = SNAPSHOTS_DIR / filename

        # Save full annotated context frame (with subtle crop/highlight or full view for SOC context)
        snap = annotated_frame.copy()
        h, w = snap.shape[:2]
        x1, y1, x2, y2 = [int(v) for v in bbox]
        # Draw emphasis border around the triggering subject
        cv2.rectangle(
            snap,
            (max(0, x1 - 4), max(0, y1 - 4)),
            (min(w - 1, x2 + 4), min(h - 1, y2 + 4)),
            assessment.bgr_color,
            3,
        )
        cv2.imwrite(str(filepath), snap, [int(cv2.IMWRITE_JPEG_QUALITY), 88])

        snapshot_url = f"/snapshots/{filename}"
        return insert_alert(
            tracker_id=assessment.tracker_id,
            risk_score=assessment.risk_score,
            severity=assessment.severity,
            reasons=assessment.reasons,
            snapshot_url=snapshot_url,
            dwell_seconds=dwell_seconds,
            after_hours=after_hours,
        )

    @staticmethod
    def _render_status_jpeg(title: str, subtitle: str) -> bytes:
        canvas = np.zeros((480, 854, 3), dtype=np.uint8)
        canvas[:] = (15, 23, 42)
        cv2.rectangle(canvas, (20, 20), (834, 460), (51, 65, 85), 2)
        cv2.putText(
            canvas,
            title,
            (48, 225),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.85,
            (56, 189, 248),
            2,
            cv2.LINE_AA,
        )
        cv2.putText(
            canvas,
            subtitle[:85],
            (48, 268),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.55,
            (148, 163, 184),
            1,
            cv2.LINE_AA,
        )
        ok, buf = cv2.imencode(".jpg", canvas)
        return buf.tobytes() if ok else b""
