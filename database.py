"""SQLite persistence layer for SentinelAI alerts and operator review feedback."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = PROJECT_ROOT / "sentinel_alerts.db"

_DB_LOCK = threading.Lock()
_DB_PATH: Path = DEFAULT_DB_PATH


def set_db_path(path: Path | str) -> None:
    """Override the SQLite database file path (primarily for testing)."""
    global _DB_PATH
    _DB_PATH = Path(path)


def _get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(str(_DB_PATH), check_same_thread=False, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def init_db() -> None:
    """Create the alerts table and indexes if they do not already exist."""
    _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _DB_LOCK:
        conn = _get_connection()
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS alerts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    tracker_id INTEGER NOT NULL,
                    risk_score INTEGER NOT NULL,
                    severity TEXT NOT NULL,
                    reasons TEXT NOT NULL,
                    snapshot_url TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'Pending Review',
                    dwell_seconds REAL NOT NULL DEFAULT 0.0,
                    after_hours INTEGER NOT NULL DEFAULT 0,
                    reviewed_at TEXT
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_alerts_timestamp ON alerts (timestamp DESC)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_alerts_severity ON alerts (severity)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_alerts_status ON alerts (status)"
            )
            conn.commit()
        finally:
            conn.close()


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    reasons_raw = row["reasons"]
    try:
        reasons = json.loads(reasons_raw) if reasons_raw else []
    except json.JSONDecodeError:
        reasons = [reasons_raw] if reasons_raw else []

    return {
        "id": row["id"],
        "timestamp": row["timestamp"],
        "tracker_id": row["tracker_id"],
        "risk_score": row["risk_score"],
        "severity": row["severity"],
        "reasons": reasons,
        "snapshot_url": row["snapshot_url"],
        "status": row["status"],
        "dwell_seconds": round(float(row["dwell_seconds"]), 1),
        "after_hours": bool(row["after_hours"]),
        "reviewed_at": row["reviewed_at"],
    }


def insert_alert(
    tracker_id: int,
    risk_score: int,
    severity: str,
    reasons: list[str],
    snapshot_url: str,
    dwell_seconds: float = 0.0,
    after_hours: bool = False,
    timestamp: Optional[str] = None,
) -> dict[str, Any]:
    """Insert a new alert record and return the persisted alert dictionary."""
    ts = timestamp or datetime.now(timezone.utc).isoformat()
    reasons_json = json.dumps(reasons)

    with _DB_LOCK:
        conn = _get_connection()
        try:
            cursor = conn.execute(
                """
                INSERT INTO alerts (
                    timestamp, tracker_id, risk_score, severity,
                    reasons, snapshot_url, status, dwell_seconds, after_hours
                )
                VALUES (?, ?, ?, ?, ?, ?, 'Pending Review', ?, ?)
                """,
                (
                    ts,
                    int(tracker_id),
                    int(risk_score),
                    severity,
                    reasons_json,
                    snapshot_url,
                    float(dwell_seconds),
                    1 if after_hours else 0,
                ),
            )
            conn.commit()
            alert_id = cursor.lastrowid
            row = conn.execute(
                "SELECT * FROM alerts WHERE id = ?", (alert_id,)
            ).fetchone()
            return _row_to_dict(row)
        finally:
            conn.close()


def get_alerts(
    limit: int = 50,
    offset: int = 0,
    severity: Optional[str] = None,
    status: Optional[str] = None,
) -> dict[str, Any]:
    """Return paginated alerts ordered newest-first with optional severity/status filters."""
    clauses: list[str] = []
    params: list[Any] = []

    if severity:
        clauses.append("severity = ?")
        params.append(severity.upper())
    if status:
        clauses.append("status = ?")
        params.append(status)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

    with _DB_LOCK:
        conn = _get_connection()
        try:
            total_row = conn.execute(
                f"SELECT COUNT(*) AS cnt FROM alerts {where_sql}", params
            ).fetchone()
            total = int(total_row["cnt"]) if total_row else 0

            rows = conn.execute(
                f"""
                SELECT * FROM alerts
                {where_sql}
                ORDER BY id DESC
                LIMIT ? OFFSET ?
                """,
                [*params, int(limit), int(offset)],
            ).fetchall()

            return {
                "items": [_row_to_dict(r) for r in rows],
                "total": total,
                "limit": int(limit),
                "offset": int(offset),
            }
        finally:
            conn.close()


def review_alert(alert_id: int, status: str) -> Optional[dict[str, Any]]:
    """Update an alert's operator review status and return the updated record."""
    normalized_map = {
        "confirmed threat": "Confirmed Threat",
        "confirm intruder": "Confirmed Threat",
        "confirmed": "Confirmed Threat",
        "false alarm": "False Alarm",
        "mark benign": "False Alarm",
        "benign": "False Alarm",
    }
    normalized = normalized_map.get(status.strip().lower())
    if normalized is None:
        raise ValueError(
            "Invalid review status. Must be 'Confirmed Threat' or 'False Alarm'."
        )

    reviewed_at = datetime.now(timezone.utc).isoformat()
    with _DB_LOCK:
        conn = _get_connection()
        try:
            cursor = conn.execute(
                """
                UPDATE alerts
                SET status = ?, reviewed_at = ?
                WHERE id = ?
                """,
                (normalized, reviewed_at, int(alert_id)),
            )
            conn.commit()
            if cursor.rowcount == 0:
                return None
            row = conn.execute(
                "SELECT * FROM alerts WHERE id = ?", (int(alert_id),)
            ).fetchone()
            return _row_to_dict(row) if row else None
        finally:
            conn.close()


def get_alert_aggregates() -> dict[str, Any]:
    """Compute aggregate counts and false-alarm rate from logged alerts."""
    with _DB_LOCK:
        conn = _get_connection()
        try:
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_alerts,
                    SUM(CASE WHEN severity = 'SUSPICIOUS' THEN 1 ELSE 0 END) AS suspicious_count,
                    SUM(CASE WHEN severity = 'CRITICAL' THEN 1 ELSE 0 END) AS critical_alerts,
                    SUM(CASE WHEN status = 'Pending Review' THEN 1 ELSE 0 END) AS pending_review,
                    SUM(CASE WHEN status = 'Confirmed Threat' THEN 1 ELSE 0 END) AS confirmed_threats,
                    SUM(CASE WHEN status = 'False Alarm' THEN 1 ELSE 0 END) AS false_alarms
                FROM alerts
                """
            ).fetchone()
        finally:
            conn.close()

    total_alerts = int(row["total_alerts"] or 0)
    suspicious_count = int(row["suspicious_count"] or 0)
    critical_alerts = int(row["critical_alerts"] or 0)
    pending_review = int(row["pending_review"] or 0)
    confirmed_threats = int(row["confirmed_threats"] or 0)
    false_alarms = int(row["false_alarms"] or 0)

    reviewed_total = confirmed_threats + false_alarms
    false_alarm_rate = (
        round((false_alarms / reviewed_total) * 100.0, 1) if reviewed_total > 0 else 0.0
    )

    return {
        "total_alerts": total_alerts,
        "suspicious_count": suspicious_count,
        "critical_alerts": critical_alerts,
        "pending_review": pending_review,
        "confirmed_threats": confirmed_threats,
        "false_alarms": false_alarms,
        "false_alarm_rate": false_alarm_rate,
    }


def clear_alerts() -> None:
    """Delete all alert records (utility for reset/demo re-runs)."""
    with _DB_LOCK:
        conn = _get_connection()
        try:
            conn.execute("DELETE FROM alerts")
            conn.commit()
        finally:
            conn.close()
