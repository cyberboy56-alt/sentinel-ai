"""Context-aware threat scoring and triage engine for SentinelAI."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class BehavioralSignals:
    """Extracted per-track behavioral and environmental signals for one frame."""

    tracker_id: int
    confidence: float
    in_restricted_zone: bool
    dwell_seconds: float
    dwell_threshold: float = 10.0
    crouching_detected: bool = False
    hands_raised_or_concealed: bool = False
    posture_tags: tuple[str, ...] = ()
    after_hours_mode: bool = False


@dataclass(frozen=True)
class ThreatAssessment:
    """Calibrated 0-100 risk score, triage tier, and human-readable explanations."""

    tracker_id: int
    risk_score: int
    severity: str  # "NORMAL" | "SUSPICIOUS" | "CRITICAL"
    tier_label: str  # "NORMAL" | "SUSPICIOUS" | "CRITICAL INTRUDER"
    reasons: list[str] = field(default_factory=list)
    breakdown: dict[str, Any] = field(default_factory=dict)

    @property
    def bgr_color(self) -> tuple[int, int, int]:
        """Return OpenCV BGR bounding-box color for the triage tier."""
        if self.severity == "CRITICAL":
            return (68, 68, 239)  # Red (#ef4444)
        if self.severity == "SUSPICIOUS":
            return (11, 158, 245)  # Amber (#f59e0b)
        return (94, 197, 34)  # Green (#22c55e)


class ThreatScorer:
    """Combines CV behavioral signals and environmental context into a 0-100 risk score."""

    AFTER_HOURS_MULTIPLIER: float = 1.30

    def score(self, signals: BehavioralSignals) -> ThreatAssessment:
        """Compute calibrated risk score, severity tier, and reason badges."""
        reasons: list[str] = []
        conf = max(0.0, min(1.0, float(signals.confidence)))
        dwell = max(0.0, float(signals.dwell_seconds))
        threshold = max(1.0, float(signals.dwell_threshold))

        # 1. Base detection confidence contribution (0-10 points)
        base_points = round(conf * 10.0, 2)

        # 2. Restricted Zone intrusion (0 or 32 points)
        zone_points = 0.0
        if signals.in_restricted_zone:
            zone_points = 32.0
            reasons.append("Restricted Zone Breach")

        # 3. Loitering / Dwell Time contribution (0-35 points)
        dwell_points = 0.0
        if signals.in_restricted_zone and dwell > 0.0:
            if dwell > threshold:
                overtime_ratio = min(1.0, (dwell - threshold) / threshold)
                dwell_points = 25.0 + round(overtime_ratio * 10.0, 2)
                reasons.append(f"Loitering > {int(threshold)}s")
            elif dwell >= threshold * 0.4:
                ramp = (dwell - threshold * 0.4) / (threshold * 0.6)
                dwell_points = round(ramp * 16.0, 2)
                reasons.append(f"Dwell {dwell:.1f}s in Zone")

        # 4. Pose heuristic signals (crouching/crawling + hands raised/concealed)
        posture_points = 0.0
        if signals.crouching_detected:
            posture_points += 28.0 if signals.in_restricted_zone else 22.0
            reasons.append("Crouching Posture")

        if signals.hands_raised_or_concealed:
            posture_points += 18.0
            if signals.posture_tags:
                for tag in signals.posture_tags:
                    if tag not in reasons:
                        reasons.append(tag)
            else:
                reasons.append("Hands Raised/Concealed")

        raw_score = base_points + zone_points + dwell_points + posture_points

        # 5. After-hours / Night Mode multiplier
        has_risk_signal = (
            signals.in_restricted_zone
            or signals.crouching_detected
            or signals.hands_raised_or_concealed
        )
        multiplier = 1.0
        if signals.after_hours_mode:
            if has_risk_signal:
                multiplier = self.AFTER_HOURS_MULTIPLIER
                reasons.append("After-Hours")
            else:
                # Normal passerby outside zone at night gets a mild baseline bump
                # without triggering false alarms.
                raw_score += 6.0

        final_score = int(max(0, min(100, round(raw_score * multiplier))))

        if final_score >= 75:
            severity = "CRITICAL"
            tier_label = "CRITICAL INTRUDER"
        elif final_score >= 40:
            severity = "SUSPICIOUS"
            tier_label = "SUSPICIOUS"
        else:
            severity = "NORMAL"
            tier_label = "NORMAL"
            if not reasons:
                reasons.append("Routine Passage")

        breakdown = {
            "base_confidence": base_points,
            "zone_intrusion": zone_points,
            "loitering_dwell": dwell_points,
            "posture": posture_points,
            "after_hours_multiplier": multiplier,
            "raw_score": round(raw_score, 2),
        }

        return ThreatAssessment(
            tracker_id=signals.tracker_id,
            risk_score=final_score,
            severity=severity,
            tier_label=tier_label,
            reasons=reasons,
            breakdown=breakdown,
        )
