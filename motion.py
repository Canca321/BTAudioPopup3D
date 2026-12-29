"""Window motion timing profiles and frame interpolation for the floating popup."""

import math

# (enter_ms, exit_ms) at 1.0x speed
TIMINGS = {
    "spring": (160, 95),
    "glide": (180, 110),
    "side": (180, 110),
    "fade": (140, 100),
    "instant": (0, 0),
}


def motion_settings(popup: dict, entering: bool) -> tuple[str, float]:
    style = str((popup or {}).get("window_animation", "spring"))
    if style not in TIMINGS:
        style = "spring"
    try:
        speed = float((popup or {}).get("window_speed", 1.0))
    except (TypeError, ValueError):
        speed = 1.0
    if not math.isfinite(speed) or speed <= 0:
        speed = 0.5
    speed = max(0.5, min(2.0, speed))
    ms = TIMINGS[style][0 if entering else 1]
    return style, (ms / 1000.0) / speed if ms > 0 else 0.0


def motion_frame(style: str, position: str, entering: bool, t: float) -> tuple[float, float, int]:
    """Return logical offset (dx, dy) and alpha (0..255) for normalized progress t in [0, 1]."""
    p = max(0.0, min(1.0, float(t)))
    if style == "instant":
        return (0.0, 0.0, 255 if entering else 0)

    if style == "fade":
        alpha = int(round(255 * (p if entering else 1.0 - p)))
        return (0.0, 0.0, alpha)

    from_top = position == "top_center"
    from_left = position == "bottom_left"

    if style == "side":
        dist = 42.0 if entering else 30.0
        sign = -1.0 if from_left else 1.0
        if entering:
            ease = 1.0 - (1.0 - p) ** 3
            dx = sign * dist * (1.0 - ease)
            alpha = int(round(255 * min(1.0, p * 1.45)))
        else:
            ease = p * p
            dx = sign * dist * ease
            alpha = int(round(255 * (1.0 - p)))
        return (dx, 0.0, alpha)

    # Vertical motion: "spring" or "glide"
    dist = 38.0 if entering else 26.0
    sign = -1.0 if from_top else 1.0
    if entering:
        if style == "spring":
            c1 = 1.15
            c3 = c1 + 1.0
            ease = 1.0 + c3 * ((p - 1.0) ** 3) + c1 * ((p - 1.0) ** 2)
        else:
            ease = 1.0 - (1.0 - p) ** 3
        dy = sign * dist * (1.0 - ease)
        alpha = int(round(255 * min(1.0, p * 1.55)))
    else:
        ease = p * p
        dy = sign * dist * ease
        alpha = int(round(255 * (1.0 - p)))

    if entering and p >= 1.0:
        return (0.0, 0.0, 255)
    if not entering and p >= 1.0:
        return (0.0, sign * dist, 0)
    return (0.0, dy, max(0, min(255, alpha)))
