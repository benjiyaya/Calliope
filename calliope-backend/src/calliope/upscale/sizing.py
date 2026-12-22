"""Target-size and quality math for the native RTX VSR upscaler (pure)."""
from __future__ import annotations

# SDK limits: output dims must be 8-pixel aligned; the max edge is 16384 px
# (the SDK switches to a hybrid bicubic path above 15360).
ALIGN = 8
MIN_EDGE = 16
MAX_EDGE = 16384
MAX_SCALE = 8.0

QUALITY_MODES: dict[str, str] = {
    "low": "LOW",
    "medium": "MEDIUM",
    "high": "HIGH",
    "ultra": "ULTRA",
    "highbitrate_low": "HIGHBITRATE_LOW",
    "highbitrate_medium": "HIGHBITRATE_MEDIUM",
    "highbitrate_high": "HIGHBITRATE_HIGH",
    "highbitrate_ultra": "HIGHBITRATE_ULTRA",
}


def align8(value: float) -> int:
    """Round to the nearest 8-pixel multiple (minimum 16)."""
    return max(MIN_EDGE, int(round(float(value) / ALIGN)) * ALIGN)


def quality_mode(quality: str | None, *, clean_source: bool = False) -> str:
    """Request quality → SDK QualityLevel member name.

    ``clean_source`` maps the four standard modes onto the SDK's high-bitrate
    family (skips compression-artifact suppression for clean/AI sources)."""
    key = (quality or "high").strip().lower()
    if key not in ("low", "medium", "high", "ultra"):
        raise ValueError(f"quality must be low, medium, high, or ultra (got {quality!r})")
    if clean_source:
        key = f"highbitrate_{key}"
    return QUALITY_MODES[key]


def resolve_target(
    source_width: int,
    source_height: int,
    *,
    scale: float | None = None,
    target_width: int | None = None,
    target_height: int | None = None,
) -> tuple[int, int]:
    """Output dimensions for an upscale request (8-aligned, SDK limits, no downscale)."""
    if source_width <= 0 or source_height <= 0:
        raise ValueError("The source has no video dimensions")
    if target_width is None and target_height is None:
        factor = 2.0 if scale is None else float(scale)
        if factor <= 1.0:
            raise ValueError("scale must be greater than 1.0")
        if factor > MAX_SCALE:
            raise ValueError(f"scale must be at most {MAX_SCALE}")
        want_w = source_width * factor
        want_h = source_height * factor
    elif target_width is not None and target_height is None:
        want_w = float(target_width)
        want_h = want_w * source_height / source_width
    elif target_height is not None and target_width is None:
        want_h = float(target_height)
        want_w = want_h * source_width / source_height
    else:
        want_w = float(target_width or 0)
        want_h = float(target_height or 0)
        if want_w <= 0 or want_h <= 0:
            raise ValueError("target_width and target_height must be positive")
    out_w = align8(want_w)
    out_h = align8(want_h)
    if out_w > MAX_EDGE or out_h > MAX_EDGE:
        raise ValueError(f"The target edge exceeds the SDK limit of {MAX_EDGE}px")
    if out_w <= source_width or out_h <= source_height:
        raise ValueError(
            f"The target must be larger than the source ({source_width}x{source_height} → "
            f"{out_w}x{out_h}); choose a bigger scale or resolution"
        )
    return out_w, out_h
