"""Synthetic CCTV test clip generator for SentinelAI out-of-the-box demos."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Tuple

import cv2
import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SAMPLE_VIDEOS_DIR = PROJECT_ROOT / "sample_videos"
DEFAULT_DEMO_PATH = SAMPLE_VIDEOS_DIR / "demo_intrusion.mp4"


def _draw_background(width: int, height: int) -> np.ndarray:
    """Create a realistic static facility courtyard CCTV background."""
    bg = np.zeros((height, width, 3), dtype=np.uint8)

    # Upper concrete wall & facility facade
    wall_y = int(height * 0.34)
    for y in range(wall_y):
        shade = int(52 + (y / max(1, wall_y)) * 22)
        bg[y, :] = (shade + 8, shade + 4, shade)

    # Courtyard pavement with subtle depth gradient
    for y in range(wall_y, height):
        ratio = (y - wall_y) / max(1, height - wall_y)
        shade = int(72 + ratio * 38)
        bg[y, :] = (shade + 4, shade + 2, shade)

    # Perspective concrete expansion lines
    for x in range(80, width, 150):
        top_x = int(width * 0.5 + (x - width * 0.5) * 0.68)
        cv2.line(bg, (top_x, wall_y), (x, height), (62, 65, 68), 1)
    for gy in (int(height * 0.48), int(height * 0.66), int(height * 0.84)):
        cv2.line(bg, (0, gy), (width, gy), (66, 69, 72), 1)

    # Secure server room / vault doorway on the right (inside default restricted zone)
    door_x1, door_y1 = int(width * 0.67), int(height * 0.11)
    door_x2, door_y2 = int(width * 0.80), wall_y + 6
    cv2.rectangle(bg, (door_x1, door_y1), (door_x2, door_y2), (42, 48, 56), -1)
    cv2.rectangle(bg, (door_x1, door_y1), (door_x2, door_y2), (90, 98, 110), 2)
    cv2.rectangle(bg, (door_x2 + 12, int(height * 0.20)), (door_x2 + 24, int(height * 0.25)), (30, 140, 45), -1)
    cv2.putText(
        bg,
        "RESTRICTED VAULT",
        (door_x1 - 4, door_y1 - 8),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.42,
        (170, 180, 195),
        1,
        cv2.LINE_AA,
    )

    # Yellow hazard boundary stripe on pavement
    cv2.line(
        bg,
        (int(width * 0.41), wall_y + 10),
        (int(width * 0.40), height - 10),
        (45, 165, 210),
        3,
    )

    # Security bollards
    for bx in (int(width * 0.44), int(width * 0.90)):
        by = int(height * 0.42)
        cv2.rectangle(bg, (bx - 6, by - 36), (bx + 6, by), (35, 145, 195), -1)
        cv2.rectangle(bg, (bx - 6, by - 36), (bx + 6, by - 26), (30, 30, 35), -1)

    return bg


def _draw_person(
    frame: np.ndarray,
    foot_x: int,
    foot_y: int,
    scale: float,
    stride_phase: float,
    jacket_color: Tuple[int, int, int],
    pants_color: Tuple[int, int, int],
    crouching: bool = False,
    hands_raised: bool = False,
) -> None:
    """Draw a well-proportioned human figure with natural contrast & shadow."""
    # Ground contact shadow
    shadow_w = int(34 * scale)
    shadow_h = int(10 * scale)
    cv2.ellipse(
        frame,
        (foot_x, foot_y + 2),
        (max(8, shadow_w), max(4, shadow_h)),
        0,
        0,
        360,
        (38, 40, 44),
        -1,
    )

    if crouching:
        body_h = int(112 * scale)
        hip_y = foot_y - int(46 * scale)
        shoulder_y = hip_y - int(44 * scale)
        head_y = shoulder_y - int(20 * scale)
        lean_x = int(10 * scale)
    else:
        body_h = int(165 * scale)
        hip_y = foot_y - int(82 * scale)
        shoulder_y = hip_y - int(54 * scale)
        head_y = shoulder_y - int(24 * scale)
        lean_x = 0

    torso_w = int(36 * scale)
    hip_x = foot_x
    shoulder_x = foot_x + lean_x
    head_x = shoulder_x + (int(6 * scale) if crouching else 0)

    # Legs with stride
    stride = int(math.sin(stride_phase) * 18 * scale) if not crouching else int(8 * scale)
    l_knee = (hip_x - int(10 * scale) + stride // 2, (hip_y + foot_y) // 2)
    r_knee = (hip_x + int(10 * scale) - stride // 2, (hip_y + foot_y) // 2)
    l_foot = (hip_x - int(11 * scale) + stride, foot_y)
    r_foot = (hip_x + int(11 * scale) - stride, foot_y)

    leg_thick = max(6, int(13 * scale))
    cv2.line(frame, (hip_x - int(8 * scale), hip_y), l_knee, pants_color, leg_thick, cv2.LINE_AA)
    cv2.line(frame, l_knee, l_foot, pants_color, max(5, leg_thick - 2), cv2.LINE_AA)
    cv2.line(frame, (hip_x + int(8 * scale), hip_y), r_knee, pants_color, leg_thick, cv2.LINE_AA)
    cv2.line(frame, r_knee, r_foot, pants_color, max(5, leg_thick - 2), cv2.LINE_AA)

    # Shoes
    cv2.ellipse(frame, l_foot, (int(9 * scale), int(4 * scale)), 0, 0, 360, (25, 25, 28), -1)
    cv2.ellipse(frame, r_foot, (int(9 * scale), int(4 * scale)), 0, 0, 360, (25, 25, 28), -1)

    # Torso polygon
    torso_pts = np.array(
        [
            [shoulder_x - torso_w // 2, shoulder_y],
            [shoulder_x + torso_w // 2, shoulder_y],
            [hip_x + int(torso_w * 0.42), hip_y],
            [hip_x - int(torso_w * 0.42), hip_y],
        ],
        dtype=np.int32,
    )
    cv2.fillPoly(frame, [torso_pts], jacket_color)

    # Arms
    arm_thick = max(5, int(10 * scale))
    l_sh = (shoulder_x - torso_w // 2, shoulder_y + int(4 * scale))
    r_sh = (shoulder_x + torso_w // 2, shoulder_y + int(4 * scale))

    if hands_raised:
        l_el = (l_sh[0] - int(12 * scale), l_sh[1] - int(10 * scale))
        r_el = (r_sh[0] + int(12 * scale), r_sh[1] - int(10 * scale))
        l_hand = (l_el[0] - int(2 * scale), shoulder_y - int(18 * scale))
        r_hand = (r_el[0] + int(2 * scale), shoulder_y - int(18 * scale))
    else:
        swing = int(math.sin(stride_phase) * 14 * scale) if not crouching else 0
        l_el = (l_sh[0] - int(6 * scale), l_sh[1] + int(24 * scale))
        r_el = (r_sh[0] + int(6 * scale), r_sh[1] + int(24 * scale))
        l_hand = (l_el[0] - swing // 2, l_el[1] + int(22 * scale))
        r_hand = (r_el[0] + swing // 2, r_el[1] + int(22 * scale))

    skin = (165, 190, 220)
    cv2.line(frame, l_sh, l_el, jacket_color, arm_thick, cv2.LINE_AA)
    cv2.line(frame, l_el, l_hand, jacket_color, max(4, arm_thick - 1), cv2.LINE_AA)
    cv2.circle(frame, l_hand, max(3, int(5 * scale)), skin, -1)

    cv2.line(frame, r_sh, r_el, jacket_color, arm_thick, cv2.LINE_AA)
    cv2.line(frame, r_el, r_hand, jacket_color, max(4, arm_thick - 1), cv2.LINE_AA)
    cv2.circle(frame, r_hand, max(3, int(5 * scale)), skin, -1)

    # Neck + Head + Hair/Hood
    head_r = max(8, int(14 * scale))
    cv2.line(frame, (shoulder_x, shoulder_y), (head_x, head_y + head_r // 2), skin, max(4, int(8 * scale)))
    cv2.circle(frame, (head_x, head_y), head_r, skin, -1)
    cv2.ellipse(
        frame,
        (head_x, head_y - int(4 * scale)),
        (head_r + 1, int(head_r * 0.72)),
        0,
        180,
        360,
        (35, 35, 42),
        -1,
    )
    _ = body_h  # keeps structure clarity


def generate_demo_video(output_path: Path | str = DEFAULT_DEMO_PATH) -> Path:
    """Synthesize a 15-second CCTV test video featuring a passerby and an intruder."""
    out_path = Path(output_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    width, height = 960, 540
    fps = 20
    duration_sec = 15
    total_frames = fps * duration_sec

    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(out_path), fourcc, fps, (width, height))
    if not writer.isOpened():
        raise RuntimeError(f"Failed to create synthetic demo video at {out_path}")

    base_bg = _draw_background(width, height)
    rng = np.random.default_rng(42)

    try:
        for frame_idx in range(total_frames):
            t = frame_idx / fps
            frame = base_bg.copy()

            # Scenario A: Normal passerby on the left sidewalk (t = 0.0s .. 6.0s)
            if 0.0 <= t <= 6.2:
                progress = t / 6.2
                passer_x = int(75 + progress * 220)
                passer_y = int(height * (0.76 - progress * 0.14))
                scale = 0.92 - progress * 0.12
                _draw_person(
                    frame=frame,
                    foot_x=passer_x,
                    foot_y=passer_y,
                    scale=scale,
                    stride_phase=t * 7.5,
                    jacket_color=(165, 130, 85),
                    pants_color=(70, 58, 52),
                    crouching=False,
                    hands_raised=False,
                )

            # Scenario B: Intruder enters restricted zone at t=1.5s and loiters until t=15.0s
            if t >= 1.5:
                if t < 3.2:
                    # Walks into the restricted zone
                    enter_p = (t - 1.5) / 1.7
                    intr_x = int(width * 0.94 - enter_p * (width * 0.25))
                    intr_y = int(height * 0.72 - enter_p * (height * 0.12))
                    stride_phase = t * 6.5
                else:
                    # Loiters near the vault door inside the restricted zone
                    sway = math.sin((t - 3.2) * 1.4) * 18.0
                    intr_x = int(width * 0.69 + sway)
                    intr_y = int(height * 0.61 + math.cos((t - 3.2) * 0.9) * 8.0)
                    stride_phase = (t - 3.2) * 1.2

                # Between t=8.5s and t=14.2s, intruder crouches & raises hands near lock
                is_crouching = 8.5 <= t <= 14.2
                is_hands_raised = 9.5 <= t <= 13.8

                _draw_person(
                    frame=frame,
                    foot_x=intr_x,
                    foot_y=intr_y,
                    scale=0.95,
                    stride_phase=stride_phase,
                    jacket_color=(36, 40, 52),
                    pants_color=(30, 32, 38),
                    crouching=is_crouching,
                    hands_raised=is_hands_raised,
                )

            # Subtle CCTV noise + camera timestamp watermark
            noise = rng.integers(-4, 5, size=(height, width, 3), dtype=np.int16)
            noisy = np.clip(frame.astype(np.int16) + noise, 0, 255).astype(np.uint8)

            cam_ts = f"CAM-04 PERIMETER NORTH  |  00:{int(t):02d}.{int((t % 1)*100):02d}"
            cv2.putText(
                noisy,
                cam_ts,
                (16, height - 16),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.50,
                (200, 210, 220),
                1,
                cv2.LINE_AA,
            )
            writer.write(noisy)
    finally:
        writer.release()

    return out_path


if __name__ == "__main__":
    generated = generate_demo_video()
    print(f"Generated synthetic demo video: {generated}")
