"""Stage defaults and constants.

Ported from nexu-io/opentv (Apache-2.0): `sceneBuilder.ts` (swatches, focal
presets, prop catalog, the 24 mm sensor formula), `stage3dActors.ts` (floor
slots, swatches, the two default actors) and `Director3DWorkbench.tsx`
`makeDefaultCameras` — opentv keeps three diverging copies of the camera
defaults; this module is Calliope's single source.
"""

from __future__ import annotations

import copy
import math
from typing import Any

from calliope.stage.models import MAX_ACTORS, StageDocument

SENSOR_HEIGHT_MM = 24.0

ACTOR_SWATCH_COLORS: list[str] = [
    "#22d3ee",
    "#fb7185",
    "#f5b942",
    "#a78bfa",
    "#34d399",
    "#fb923c",
]

PROP_SWATCH_COLORS: list[str] = [
    "#64748b",
    "#94a3b8",
    "#78716c",
    "#475569",
    "#0ea5e9",
    "#f59e0b",
]

# Focal-length presets (`SHOT_PRESETS`): id → millimetres.
SHOT_PRESETS: dict[str, int] = {
    "ews": 16,
    "ws": 24,
    "ms": 35,
    "std": 50,
    "cu": 85,
    "tele": 135,
}

PROP_DEFAULT_COLORS: dict[str, str] = {
    "box": "#64748b",
    "cylinder": "#64748b",
    "sphere": "#94a3b8",
    "wall": "#475569",
    "floor": "#334155",
    "desk": "#78716c",
    "chair": "#57534e",
    "pillar": "#94a3b8",
    "stairs": "#64748b",
    "arch": "#94a3b8",
    "glb": "#94a3b8",
}

FORMATIONS: tuple[str, ...] = ("dialogue", "chase", "standoff", "trio")

# Floor slots actors spawn into (x, z); more than twice CLEARANCE apart so each
# actor blocks at most one slot even after a manual move.
CLEARANCE = 0.8
STAGE_SLOTS: list[tuple[float, float]] = [
    (-1.25, -0.2),
    (1.45, -0.2),
    (-2.2, -1.6),
    (0.6, -1.6),
    (2.3, -1.6),
    (-2.2, 1.2),
    (-0.35, 1.2),
    (2.3, 1.2),
]


def focal_length_to_fov(mm: float) -> float:
    """35 mm full-frame focal length (mm) → vertical FOV (degrees), 24 mm sensor."""
    safe_mm = max(10.0, min(240.0, mm if math.isfinite(mm) else 35.0))
    deg = math.degrees(2 * math.atan(SENSOR_HEIGHT_MM / (2 * safe_mm)))
    return round(max(10.0, min(110.0, deg)) * 10) / 10


def fov_to_focal_length(fov_deg: float) -> int:
    """Vertical FOV (degrees) → approximate focal length (mm), clamped 12–200."""
    safe_fov = max(10.0, min(115.0, fov_deg if math.isfinite(fov_deg) else 40.0))
    mm = SENSOR_HEIGHT_MM / (2 * math.tan(math.radians(safe_fov) / 2))
    return round(max(12.0, min(200.0, mm)))


# `makeDefaultCameras` (the "wide / OTS / low / top" set).
_DEFAULT_CAMERAS: list[dict[str, Any]] = [
    {
        "id": "cam-1",
        "label": "Cam 1 Wide",
        "position": [3.8, 2.4, 4.2],
        "target": [0.0, 1.0, 0.0],
        "fov": 45.0,
        "focalLengthMm": 29,
        "aspectRatio": "16:9",
        "shotPreset": "ws",
    },
    {
        "id": "cam-2",
        "label": "Cam 2 OTS",
        "position": [-1.8, 1.65, 2.2],
        "target": [0.6, 1.25, -0.3],
        "fov": 40.0,
        "focalLengthMm": 33,
        "aspectRatio": "16:9",
        "shotPreset": "ms",
    },
    {
        "id": "cam-3",
        "label": "Cam 3 Low",
        "position": [1.6, 0.55, 2.6],
        "target": [0.0, 1.55, 0.0],
        "fov": 42.0,
        "focalLengthMm": 31,
        "aspectRatio": "16:9",
        "shotPreset": "ms",
    },
    {
        "id": "cam-4",
        "label": "Cam 4 Top",
        "position": [0.2, 5.2, 1.8],
        "target": [0.0, 0.5, 0.0],
        "fov": 48.0,
        "focalLengthMm": 27,
        "aspectRatio": "16:9",
        "shotPreset": "ws",
    },
]


def default_cameras() -> list[dict[str, Any]]:
    return copy.deepcopy(_DEFAULT_CAMERAS)


def default_actors() -> list[dict[str, Any]]:
    """`resolveStageActors`' two-actor fallback — the stage is never empty."""
    return [
        {
            "id": "actor-a",
            "label": "Actor A",
            "color": ACTOR_SWATCH_COLORS[0],
            "position": [-0.8, 0.0, 0.3],
            "rotationY": 0.4,
            "rotation": [0.0, 0.4, 0.0],
            "height": 1.72,
            "posePreset": "dialogue",
        },
        {
            "id": "actor-b",
            "label": "Actor B",
            "color": ACTOR_SWATCH_COLORS[1],
            "position": [0.8, 0.0, -0.3],
            "rotationY": -2.6,
            "rotation": [0.0, -2.6, 0.0],
            "height": 1.7,
            "posePreset": "dialogue",
        },
    ]


def next_actor_slot(actors: list[dict[str, Any]]) -> list[float] | None:
    """The first floor slot at least CLEARANCE away from every existing actor."""
    for x, z in STAGE_SLOTS:
        occupied = any(
            isinstance(a.get("position"), list)
            and len(a["position"]) == 3
            and math.hypot(a["position"][0] - x, a["position"][2] - z) < CLEARANCE
            for a in actors
        )
        if not occupied:
            return [x, 0.0, z]
    return None


def _actor_letter(actors: list[dict[str, Any]]) -> str:
    """The next unused trailing letter A..H (`createStageActor`'s naming)."""
    used = {str(a.get("label") or "").split(" ")[-1] for a in actors}
    for index in range(MAX_ACTORS):
        letter = chr(65 + index)
        if letter not in used:
            return letter
    return chr(65 + len(actors) % 26)


def new_actor(
    actors: list[dict[str, Any]],
    *,
    actor_id: str,
    label: str | None = None,
    color: str | None = None,
    position: list[float] | None = None,
    rotation_y: float = 0.0,
    height: float = 1.72,
    pose_preset: str = "idle",
) -> dict[str, Any]:
    """A new actor record with opentv's `createStageActor` defaults."""
    letter = _actor_letter(actors)
    slot = next_actor_slot(actors)
    placed = position if position is not None else (slot or [0.0, 0.0, 0.0])
    swatch_index = (ord(letter) - 65) % len(ACTOR_SWATCH_COLORS)
    return {
        "id": actor_id,
        "label": label or f"Actor {letter}",
        "color": color or ACTOR_SWATCH_COLORS[swatch_index],
        "position": placed,
        "rotationY": rotation_y,
        "rotation": [0.0, rotation_y, 0.0],
        "height": height,
        "posePreset": pose_preset,
    }


def blank_stage() -> dict[str, Any]:
    """A fresh stage: two default actors, the four default cameras, an 8 s
    (empty) motion timeline. Validated, optional fields absent."""
    doc = StageDocument.model_validate(
        {
            "version": 2,
            "cameras": default_cameras(),
            "actors": default_actors(),
            "props": [],
            "lightingPreset": "studio",
            "presetId": "interior-stage-room",
            "showGrid": True,
            "showThirds": True,
            "activeCameraId": "cam-1",
            "startCameraId": "cam-1",
            "endCameraId": "cam-2",
            "scenePrompt": "",
            "keyLightAngle": 42.0,
            "ambientIntensity": 1.0,
            "snapshots": [],
            "motion": {"durationSec": 8.0, "actorTracks": {}, "cameraTrack": []},
            "gates": {},
        }
    )
    return doc.model_dump(exclude_none=True)
