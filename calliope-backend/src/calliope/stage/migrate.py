"""Migrate legacy Build Scene documents (v1 ``objects[]``) to Director Desk stage v2.

v1 document shape (the open-media mannequin-js port, stored in
``shot_composition.scene_json`` before the Director Desk)::

    {"objects": [{id, name, type, transform: {position, rotation, scale},
                  posture, keyframes: [{id, time, transform, posture}]}],
     "shotParams": {"angle": ..., "composition": ...},
     "playback": {"playing", "elapsed", "speed", "duration"},
     "selectedObjectId": ..., "gates": [...] | {...}}

Conversion rules:

- figure (``male`` / ``female`` / ``child``) → actor at its transform
  (``rotationY`` = rotation[1], ``height`` default 1.72, ``posePreset`` idle);
- primitive (``cube`` / ``plane`` / ``cylinder`` / ``sphere`` / ``capsule`` /
  ``cone`` / ``torus``) → prop with the closest ``PropKind`` (rotation stays
  in radians — the stage stores prop Euler angles in radians);
- ``camera`` objects → extra camera pins after the four defaults;
- object ``keyframes`` → ``motion.actorTracks[actorId]`` (position, rotationY,
  uniformScale only);
- ``playback.duration`` → ``motion.durationSec`` clamped to 1..60;
- ``gates`` (list from the old agent tool, or dict from the router) → the v2
  gates dict.

Dropped on purpose: the mannequin-js v7 ``posture`` arrays (the stage uses the
9-DOF joint model), ``shotParams`` framing angles (camera pins replace them)
and ``selectedObjectId``.
"""

from __future__ import annotations

import datetime as _dt
import math
from typing import Any

from calliope.stage.defaults import (
    ACTOR_SWATCH_COLORS,
    PROP_SWATCH_COLORS,
    blank_stage,
    default_actors,
    default_cameras,
    focal_length_to_fov,
)
from calliope.stage.models import MAX_ACTORS, MAX_CAMERAS, MAX_DURATION_SEC, MAX_PROPS, StageDocument

FIGURE_TYPES = {"male", "female", "child"}
PROP_KIND_MAP = {
    "cube": "box",
    "plane": "floor",
    "cylinder": "cylinder",
    "sphere": "sphere",
    "capsule": "cylinder",
    "cone": "cylinder",
    "torus": "cylinder",
}


def is_v2(raw: Any) -> bool:
    return isinstance(raw, dict) and raw.get("version") == 2


def _num(value: Any, fallback: float) -> float:
    if isinstance(value, bool):
        return fallback
    if isinstance(value, (int, float)) and math.isfinite(float(value)):
        return float(value)
    return fallback


def _vec3(value: Any, fallback: list[float]) -> list[float]:
    if isinstance(value, (list, tuple)) and len(value) == 3:
        return [_num(v, fallback[i]) for i, v in enumerate(value)]
    return list(fallback)


def _transform(obj: dict[str, Any]) -> tuple[list[float], list[float], list[float]]:
    tr = obj.get("transform") if isinstance(obj.get("transform"), dict) else {}
    pos = _vec3(tr.get("position"), [0.0, 0.0, 0.0])
    rot = _vec3(tr.get("rotation"), [0.0, 0.0, 0.0])
    scale = _vec3(tr.get("scale"), [1.0, 1.0, 1.0])
    return pos, rot, scale


def _legacy_gates(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, list):
        out: dict[str, Any] = {}
        stamp = _dt.datetime.now(_dt.timezone.utc).isoformat()
        for entry in raw:
            if isinstance(entry, dict) and entry.get("name"):
                out[str(entry["name"])] = {
                    "approved_at": entry.get("approved_at") or stamp,
                    "source": entry.get("source") or "agent",
                    "note": entry.get("note") or None,
                }
        return out
    return {}


def _from_v1(data: dict[str, Any]) -> dict[str, Any]:
    objects = data.get("objects") if isinstance(data.get("objects"), list) else []
    cameras = default_cameras()
    actors: list[dict[str, Any]] = []
    props: list[dict[str, Any]] = []
    actor_tracks: dict[str, list[dict[str, Any]]] = {}
    max_time = 0.0

    for raw in objects:
        if not isinstance(raw, dict):
            continue
        obj_id = str(raw.get("id") or "").strip()
        name = str(raw.get("name") or obj_id or "").strip()
        kind = str(raw.get("type") or "").strip().lower()
        pos, rot, scale = _transform(raw)
        if kind in FIGURE_TYPES and len(actors) < MAX_ACTORS:
            actor_id = obj_id or f"actor-{len(actors) + 1}"
            actor = {
                "id": actor_id,
                "label": name or actor_id,
                "color": ACTOR_SWATCH_COLORS[len(actors) % len(ACTOR_SWATCH_COLORS)],
                "position": pos,
                "rotationY": rot[1],
                "rotation": [0.0, rot[1], 0.0],
                "height": 1.72,
                "posePreset": "idle",
            }
            actors.append(actor)
            kfs: list[dict[str, Any]] = []
            for idx, kf in enumerate(raw.get("keyframes") or []):
                if not isinstance(kf, dict):
                    continue
                ktr = kf.get("transform") if isinstance(kf.get("transform"), dict) else {}
                kpos = _vec3(ktr.get("position"), pos)
                krot = _vec3(ktr.get("rotation"), [0.0, rot[1], 0.0])
                kscale = _vec3(ktr.get("scale"), [1.0, 1.0, 1.0])
                time = max(0.0, _num(kf.get("time"), 0.0))
                max_time = max(max_time, time)
                entry: dict[str, Any] = {
                    "id": str(kf.get("id") or f"kf-{idx + 1}"),
                    "time": time,
                    "position": kpos,
                    "rotationY": krot[1],
                }
                if abs(kscale[0] - 1.0) > 1e-3 and kscale[0] > 0:
                    entry["uniformScale"] = max(0.2, min(4.0, kscale[0]))
                kfs.append(entry)
            if kfs:
                actor_tracks[actor_id] = kfs
        elif kind in PROP_KIND_MAP and len(props) < MAX_PROPS:
            prop_id = obj_id or f"prop-{len(props) + 1}"
            props.append(
                {
                    "id": prop_id,
                    "label": name or prop_id,
                    "kind": PROP_KIND_MAP[kind],
                    "position": pos,
                    "rotation": rot,
                    "scale": [max(0.05, abs(s)) for s in scale],
                    "color": PROP_SWATCH_COLORS[len(props) % len(PROP_SWATCH_COLORS)],
                }
            )
        elif kind == "camera" and len(cameras) < MAX_CAMERAS:
            cam_id = obj_id or f"cam-{len(cameras) + 1}"
            fov = focal_length_to_fov(35.0)
            cameras.append(
                {
                    "id": cam_id,
                    "label": name or cam_id,
                    "position": pos,
                    "target": [0.0, 1.0, 0.0],
                    "fov": fov,
                    "focalLengthMm": 35,
                    "aspectRatio": "16:9",
                    "shotPreset": "std",
                }
            )

    if not actors:
        actors = default_actors()

    playback = data.get("playback") if isinstance(data.get("playback"), dict) else {}
    duration = _num(playback.get("duration"), 8.0)
    duration = min(MAX_DURATION_SEC, max(1.0, max(duration, max_time)))

    doc: dict[str, Any] = {
        "version": 2,
        "cameras": cameras,
        "actors": actors,
        "props": props,
        "lightingPreset": "studio",
        "presetId": "interior-stage-room",
        "showGrid": True,
        "showThirds": True,
        "activeCameraId": cameras[0]["id"] if cameras else None,
        "startCameraId": cameras[0]["id"] if cameras else None,
        "endCameraId": cameras[1]["id"] if len(cameras) > 1 else None,
        "scenePrompt": "",
        "keyLightAngle": 42.0,
        "ambientIntensity": 1.0,
        "snapshots": [],
        "motion": {"durationSec": duration, "actorTracks": actor_tracks, "cameraTrack": []},
        "gates": _legacy_gates(data.get("gates")),
    }
    return {k: v for k, v in doc.items() if v is not None}


def migrate_scene(raw: Any) -> dict[str, Any]:
    """Return a validated v2 stage document (optional fields absent).

    v2 documents pass through validation (which also strips nulls and
    normalizes optional fields). v1 documents are converted. Anything
    unreadable / empty becomes a blank stage.
    """
    if is_v2(raw):
        return StageDocument.model_validate(raw).model_dump(exclude_none=True)
    if not isinstance(raw, dict):
        return blank_stage()
    if not raw:
        return blank_stage()
    legacy = _from_v1(raw)
    return StageDocument.model_validate(legacy).model_dump(exclude_none=True)
