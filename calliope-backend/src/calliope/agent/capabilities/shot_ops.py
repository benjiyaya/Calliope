"""Director Desk stage tools.

The stage document is stored on ``shot_composition.scene_json`` as a
``StageDocument`` v2 (see ``calliope.stage.models`` / the web
``lib/stage/types.ts``). These tools are the agent's whole surface in a
Build Scene (shot grant, ``origin='scene'``) session: actors, camera pins,
props, lighting, the deterministic prompt builder, and Calliope's keyframe
motion tracks.

Every mutating tool validates the document before saving (``StageDocument``)
and returns the saved stage. Spatial conventions match the viewport:
Y-up, floor at y=0, ``rotationY`` in radians, prop Euler angles in radians.
"""

from __future__ import annotations

import datetime as _dt
import json
import math
import uuid
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from calliope.agent.capabilities.sql import connect
from calliope.config import settings
from calliope.stage.defaults import (
    FORMATIONS,
    PROP_DEFAULT_COLORS,
    SHOT_PRESETS,
    blank_stage,
    focal_length_to_fov,
    fov_to_focal_length,
    new_actor,
)
from calliope.stage.formations import apply_formation as place_formation
from calliope.stage.migrate import migrate_scene
from calliope.stage.models import (
    ASPECT_RATIOS,
    JOINT_LIMITS,
    LIGHTING_PRESETS,
    MAX_ACTORS,
    MAX_CAMERAS,
    MAX_DURATION_SEC,
    MAX_PROPS,
    POSE_PRESETS,
    PROP_KINDS,
    StageDocument,
)
from calliope.stage.prompt_builder import build_stage_from_prompt

_SHOT_NAMES = (
    "get_stage",
    "list_stage_presets",
    "build_stage_from_prompt",
    "add_actor",
    "update_actor",
    "remove_actor",
    "apply_formation",
    "add_prop",
    "update_prop",
    "remove_prop",
    "add_camera",
    "update_camera",
    "remove_camera",
    "set_active_camera",
    "set_camera_move",
    "set_lighting",
    "set_environment",
    "add_keyframe",
    "update_keyframe",
    "delete_keyframe",
    "move_keyframe_time",
    "set_playback",
    "clear_motion",
    "request_capture",
    "record_build_scene_gate",
    "get_build_scene_gates",
)

# Two keyframes closer than this (seconds) are the same pose (24 fps frame).
KEYFRAME_EPSILON = 1.0 / 24.0


def _blank() -> dict[str, Any]:
    return blank_stage()


def _err(message: str) -> dict[str, Any]:
    return {"ok": False, "error": message}


def _num(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{field} must be finite")
    return number


def _vec3(value: Any, field: str) -> list[float]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(f"{field} must be [x, y, z]")
    return [_num(part, f"{field}[{i}]") for i, part in enumerate(value)]


def _ensure_asset(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a path under the assets directory")
    try:
        target = Path(value).resolve()
        target.relative_to(Path(settings.assets_dir).resolve())
    except (ValueError, OSError) as exc:
        raise ValueError(f"{field} is outside the assets directory: {value}") from exc
    return str(target)


def _clean_joints(joints: Any) -> dict[str, float] | None:
    if joints is None:
        return None
    if not isinstance(joints, dict):
        raise ValueError("pose_joints must be an object of joint → radians")
    out: dict[str, float] = {}
    for key, value in joints.items():
        if key not in JOINT_LIMITS:
            raise ValueError(f"unknown joint '{key}'. Valid joints: {', '.join(JOINT_LIMITS)}")
        if value is None:
            continue
        number = _num(value, key)
        low, high = JOINT_LIMITS[key]
        if not low - 1e-6 <= number <= high + 1e-6:
            raise ValueError(f"{key} out of range [{low}, {high}] radians")
        out[key] = number
    return out or None


def _motion(data: dict[str, Any]) -> dict[str, Any]:
    motion = data.get("motion")
    if not isinstance(motion, dict):
        motion = {"durationSec": 8.0, "actorTracks": {}, "cameraTrack": []}
        data["motion"] = motion
    motion.setdefault("durationSec", 8.0)
    if not isinstance(motion.get("actorTracks"), dict):
        motion["actorTracks"] = {}
    if not isinstance(motion.get("cameraTrack"), list):
        motion["cameraTrack"] = []
    return motion


def _actor(data: dict[str, Any], actor_id: str) -> dict[str, Any] | None:
    return next(
        (a for a in (data.get("actors") or []) if isinstance(a, dict) and a.get("id") == actor_id),
        None,
    )


def _camera(data: dict[str, Any], camera_id: str) -> dict[str, Any] | None:
    return next(
        (c for c in (data.get("cameras") or []) if isinstance(c, dict) and c.get("id") == camera_id),
        None,
    )


def _prop(data: dict[str, Any], prop_id: str) -> dict[str, Any] | None:
    return next(
        (p for p in (data.get("props") or []) if isinstance(p, dict) and p.get("id") == prop_id),
        None,
    )


def _next_camera_id(cameras: list[dict[str, Any]]) -> str:
    highest = 0
    for cam in cameras:
        cid = str(cam.get("id") or "")
        if cid.startswith("cam-") and cid[4:].isdigit():
            highest = max(highest, int(cid[4:]))
    return f"cam-{highest + 1}"


def load(session_id: int) -> dict[str, Any]:
    """Load (migrating legacy v1 documents) the session's stage document."""
    conn = connect()
    try:
        row = conn.execute(
            "SELECT id, scene_json FROM shot_composition WHERE agent_session_id = ?",
            (session_id,),
        ).fetchone()
        if row is None:
            blank = _blank()
            conn.execute(
                """
                INSERT INTO shot_composition (agent_session_id, title, scene_json)
                VALUES (?, 'Scene', ?)
                """,
                (session_id, json.dumps(blank)),
            )
            conn.commit()
            return blank
        try:
            raw = json.loads(row["scene_json"] or "{}")
        except json.JSONDecodeError:
            raw = {}
        try:
            doc = migrate_scene(raw)
        except ValidationError:
            doc = _blank()
        if doc != raw:
            # Persist the migrated/normalized v2 document (no updated_at bump:
            # a read must not invalidate the editor's concurrency token).
            conn.execute(
                "UPDATE shot_composition SET scene_json = ? WHERE id = ?",
                (json.dumps(doc), row["id"]),
            )
            conn.commit()
        return doc
    finally:
        conn.close()


def save(session_id: int, data: dict[str, Any]) -> dict[str, Any]:
    """Validate + persist the stage document. Returns the saved document."""
    doc = StageDocument.model_validate(data).model_dump(exclude_none=True)
    conn = connect()
    try:
        conn.execute(
            """
            UPDATE shot_composition
            SET scene_json = ?, updated_at = CURRENT_TIMESTAMP
            WHERE agent_session_id = ?
            """,
            (json.dumps(doc), session_id),
        )
        conn.commit()
    finally:
        conn.close()
    return doc


def _finalize(session_id: int, data: dict[str, Any], **extra: Any) -> dict[str, Any]:
    saved = save(session_id, data)
    out: dict[str, Any] = {"ok": True}
    out.update(extra)
    out["stage"] = saved
    return out


def _apply_actor_patch(actor: dict[str, Any], args: dict[str, Any]) -> None:
    if args.get("label") is not None:
        actor["label"] = str(args["label"])[:200]
    if args.get("color") is not None:
        actor["color"] = str(args["color"])[:40]
    if args.get("position") is not None:
        actor["position"] = _vec3(args["position"], "position")
    rot_y = args.get("rotation_y", args.get("rotationY"))
    if rot_y is not None:
        y = _num(rot_y, "rotation_y")
        actor["rotationY"] = y
        actor["rotation"] = [0.0, y, 0.0]
    if args.get("rotation") is not None:
        actor["rotation"] = _vec3(args["rotation"], "rotation")
    if args.get("height") is not None:
        height = _num(args["height"], "height")
        if not 0.5 <= height <= 2.5:
            raise ValueError("height must be between 0.5 and 2.5 metres")
        actor["height"] = height
    uniform = args.get("uniform_scale", args.get("uniformScale"))
    if uniform is not None:
        value = _num(uniform, "uniform_scale")
        if not 0.2 <= value <= 4.0:
            raise ValueError("uniform_scale must be between 0.2 and 4")
        actor["uniformScale"] = value
    if args.get("visible") is not None:
        actor["visible"] = bool(args["visible"])
    preset = args.get("pose_preset", args.get("posePreset"))
    if preset is not None:
        if preset not in POSE_PRESETS:
            raise ValueError(f"pose_preset must be one of: {', '.join(POSE_PRESETS)}")
        actor["posePreset"] = preset
    joints = args.get("pose_joints", args.get("poseJoints"))
    if joints is not None:
        cleaned = _clean_joints(joints)
        if cleaned:
            actor["poseJoints"] = cleaned
        else:
            actor.pop("poseJoints", None)


def _apply_prop_patch(prop: dict[str, Any], args: dict[str, Any]) -> None:
    if args.get("label") is not None:
        prop["label"] = str(args["label"])[:200]
    if args.get("kind") is not None:
        kind = str(args["kind"])
        if kind not in PROP_KINDS:
            raise ValueError(f"kind must be one of: {', '.join(PROP_KINDS)}")
        prop["kind"] = kind
    if "glb_path" in args or "glbPath" in args:
        raw_path = args.get("glb_path", args.get("glbPath"))
        if raw_path in (None, ""):
            prop.pop("glbPath", None)
        else:
            prop["glbPath"] = _ensure_asset(raw_path, "glb_path")
    if args.get("position") is not None:
        prop["position"] = _vec3(args["position"], "position")
    if args.get("rotation") is not None:
        prop["rotation"] = _vec3(args["rotation"], "rotation")
    if args.get("scale") is not None:
        scale = _vec3(args["scale"], "scale")
        if any(part <= 0.01 or part > 100 for part in scale):
            raise ValueError("scale components must be in (0.01, 100]")
        prop["scale"] = scale
    if args.get("color") is not None:
        prop["color"] = str(args["color"])[:40]
    if args.get("visible") is not None:
        prop["visible"] = bool(args["visible"])


def _apply_camera_patch(camera: dict[str, Any], args: dict[str, Any]) -> None:
    if args.get("label") is not None:
        camera["label"] = str(args["label"])[:200]
    if args.get("position") is not None:
        camera["position"] = _vec3(args["position"], "position")
    if args.get("target") is not None:
        camera["target"] = _vec3(args["target"], "target")
    focal = args.get("focal_length_mm", args.get("focalLengthMm"))
    fov = args.get("fov")
    if focal is not None:
        mm = _num(focal, "focal_length_mm")
        if not 5 <= mm <= 500:
            raise ValueError("focal_length_mm must be between 5 and 500")
        camera["focalLengthMm"] = mm
        if fov is None:
            camera["fov"] = focal_length_to_fov(mm)
    if fov is not None:
        deg = _num(fov, "fov")
        if not 1.5 <= deg <= 178.5:
            raise ValueError("fov must be between 1.5 and 178.5 degrees")
        camera["fov"] = deg
        if focal is None:
            camera["focalLengthMm"] = fov_to_focal_length(deg)
    if args.get("aspect_ratio") is not None or args.get("aspectRatio") is not None:
        ratio = args.get("aspect_ratio", args.get("aspectRatio"))
        if ratio not in ASPECT_RATIOS:
            raise ValueError(f"aspect_ratio must be one of: {', '.join(ASPECT_RATIOS)}")
        camera["aspectRatio"] = ratio
    if args.get("shot_preset") is not None or args.get("shotPreset") is not None:
        preset = args.get("shot_preset", args.get("shotPreset"))
        if preset not in SHOT_PRESETS:
            raise ValueError(f"shot_preset must be one of: {', '.join(SHOT_PRESETS)}")
        camera["shotPreset"] = preset
    if args.get("linked_node_id") is not None:
        camera["linkedNodeId"] = int(_num(args["linked_node_id"], "linked_node_id"))
    if "last_capture_path" in args or "lastCapturePath" in args:
        raw_path = args.get("last_capture_path", args.get("lastCapturePath"))
        if raw_path in (None, ""):
            camera.pop("lastCapturePath", None)
        else:
            camera["lastCapturePath"] = _ensure_asset(raw_path, "last_capture_path")
    if "last_capture_url" in args or "lastCaptureUrl" in args:
        raw_url = args.get("last_capture_url", args.get("lastCaptureUrl"))
        if raw_url in (None, ""):
            camera.pop("lastCaptureUrl", None)
        else:
            camera["lastCaptureUrl"] = str(raw_url)


def _dispatch_mutation(
    session_id: int, name: str, data: dict[str, Any], args: dict[str, Any]
) -> dict[str, Any]:
    """Run one mutating tool. Returns the tool result (already saved)."""
    if name == "build_stage_from_prompt":
        prompt = str(args.get("prompt") or "").strip()
        if not prompt:
            return _err("prompt is required — describe the scene in plain language")
        parts = build_stage_from_prompt(prompt[:4000])
        data["props"] = parts["props"]
        data["actors"] = parts["actors"]
        data["cameras"] = parts["cameras"]
        data["lightingPreset"] = parts["lightingPreset"]
        data["activeCameraId"] = parts["activeCameraId"]
        data["startCameraId"] = parts["startCameraId"]
        data["endCameraId"] = parts["endCameraId"]
        data["scenePrompt"] = parts["scenePrompt"]
        # Fresh actor ids: the old actor tracks no longer apply.
        motion = _motion(data)
        motion["actorTracks"] = {}
        return _finalize(session_id, data, summary=parts["summary"])

    if name == "add_actor":
        actors = data.setdefault("actors", [])
        if len(actors) >= MAX_ACTORS:
            return _err(f"Actor limit reached ({MAX_ACTORS}). Remove an actor first.")
        actor_id = str(args.get("actor_id") or args.get("id") or f"actor-{uuid.uuid4().hex[:8]}")
        if _actor(data, actor_id):
            return _err(f"actor '{actor_id}' already exists")
        position = _vec3(args["position"], "position") if args.get("position") is not None else None
        rotation_y = (
            _num(args.get("rotation_y", args.get("rotationY")), "rotation_y")
            if args.get("rotation_y", args.get("rotationY")) is not None
            else 0.0
        )
        height = _num(args["height"], "height") if args.get("height") is not None else 1.72
        if not 0.5 <= height <= 2.5:
            return _err("height must be between 0.5 and 2.5 metres")
        preset = args.get("pose_preset", args.get("posePreset")) or "idle"
        if preset not in POSE_PRESETS:
            return _err(f"pose_preset must be one of: {', '.join(POSE_PRESETS)}")
        actor = new_actor(
            actors,
            actor_id=actor_id,
            label=str(args["label"])[:200] if args.get("label") else None,
            color=str(args["color"])[:40] if args.get("color") else None,
            position=position,
            rotation_y=rotation_y,
            height=height,
            pose_preset=preset,
        )
        if args.get("uniform_scale", args.get("uniformScale")) is not None:
            uniform = _num(args.get("uniform_scale", args.get("uniformScale")), "uniform_scale")
            if not 0.2 <= uniform <= 4.0:
                return _err("uniform_scale must be between 0.2 and 4")
            actor["uniformScale"] = uniform
        actors.append(actor)
        return _finalize(session_id, data, actor_id=actor_id)

    if name in {"update_actor", "remove_actor", "apply_formation"}:
        if name == "apply_formation":
            formation = str(args.get("formation") or "").strip().lower()
            if formation not in FORMATIONS:
                return _err(f"formation must be one of: {', '.join(FORMATIONS)}")
            data["actors"] = place_formation(data.get("actors") or [], formation)
            return _finalize(session_id, data, formation=formation)
        actor_id = str(args.get("actor_id") or args.get("id") or "")
        actor = _actor(data, actor_id) if actor_id else None
        if actor is None:
            return _err("actor_id is required and must exist. get_stage first")
        if name == "update_actor":
            _apply_actor_patch(actor, args)
            return _finalize(session_id, data, actor_id=actor_id)
        if len(data.get("actors") or []) <= 1:
            return _err("The stage needs at least one actor — add another before removing this one.")
        data["actors"] = [a for a in data.get("actors") or [] if a is not actor]
        motion = _motion(data)
        motion["actorTracks"].pop(actor_id, None)
        return _finalize(session_id, data, removed=actor_id)

    if name == "add_prop":
        props = data.setdefault("props", [])
        if len(props) >= MAX_PROPS:
            return _err(f"Prop limit reached ({MAX_PROPS}). Remove a prop first.")
        kind = str(args.get("kind") or "box")
        if kind not in PROP_KINDS:
            return _err(f"kind must be one of: {', '.join(PROP_KINDS)}")
        prop_id = str(args.get("prop_id") or args.get("id") or f"prop-{uuid.uuid4().hex[:8]}")
        if _prop(data, prop_id):
            return _err(f"prop '{prop_id}' already exists")
        glb_path = args.get("glb_path", args.get("glbPath"))
        if glb_path in (None, "") and kind == "glb":
            return _err("kind 'glb' needs glb_path (an absolute path under assets_dir)")
        position = _vec3(args["position"], "position") if args.get("position") is not None else [0.0, 0.0, 0.0]
        rotation = _vec3(args["rotation"], "rotation") if args.get("rotation") is not None else [0.0, 0.0, 0.0]
        scale = _vec3(args["scale"], "scale") if args.get("scale") is not None else [1.0, 1.0, 1.0]
        if any(part <= 0.01 or part > 100 for part in scale):
            return _err("scale components must be in (0.01, 100]")
        prop: dict[str, Any] = {
            "id": prop_id,
            "label": str(args["label"])[:200] if args.get("label") else kind.capitalize(),
            "kind": kind,
            "position": position,
            "rotation": rotation,
            "scale": scale,
            "color": str(args["color"])[:40] if args.get("color") else PROP_DEFAULT_COLORS.get(kind, "#64748b"),
        }
        if glb_path not in (None, ""):
            prop["glbPath"] = _ensure_asset(glb_path, "glb_path")
        if args.get("visible") is not None:
            prop["visible"] = bool(args["visible"])
        props.append(prop)
        return _finalize(session_id, data, prop_id=prop_id)

    if name in {"update_prop", "remove_prop"}:
        prop_id = str(args.get("prop_id") or args.get("id") or "")
        prop = _prop(data, prop_id) if prop_id else None
        if prop is None:
            return _err("prop_id is required and must exist. get_stage first")
        if name == "update_prop":
            _apply_prop_patch(prop, args)
            if prop.get("kind") == "glb" and not prop.get("glbPath"):
                return _err("kind 'glb' needs glb_path (an absolute path under assets_dir)")
            return _finalize(session_id, data, prop_id=prop_id)
        data["props"] = [p for p in data.get("props") or [] if p is not prop]
        return _finalize(session_id, data, removed=prop_id)

    if name == "add_camera":
        cameras = data.setdefault("cameras", [])
        if len(cameras) >= MAX_CAMERAS:
            return _err(f"Camera limit reached ({MAX_CAMERAS}). Remove a camera first.")
        camera_id = str(args.get("camera_id") or args.get("id") or _next_camera_id(cameras))
        if _camera(data, camera_id):
            return _err(f"camera '{camera_id}' already exists")
        position = _vec3(args["position"], "position") if args.get("position") is not None else [2.5, 1.8, 3.0]
        target = _vec3(args["target"], "target") if args.get("target") is not None else [0.0, 1.0, 0.0]
        number = camera_id[4:] if camera_id.startswith("cam-") else str(len(cameras) + 1)
        camera: dict[str, Any] = {
            "id": camera_id,
            "label": str(args["label"])[:200] if args.get("label") else f"Cam {number}",
            "position": position,
            "target": target,
        }
        focal = args.get("focal_length_mm", args.get("focalLengthMm"))
        fov = args.get("fov")
        if focal is None and fov is None:
            focal = 35
        if focal is not None:
            mm = _num(focal, "focal_length_mm")
            if not 5 <= mm <= 500:
                return _err("focal_length_mm must be between 5 and 500")
            camera["focalLengthMm"] = mm
            camera["fov"] = focal_length_to_fov(mm)
        if fov is not None:
            deg = _num(fov, "fov")
            if not 1.5 <= deg <= 178.5:
                return _err("fov must be between 1.5 and 178.5 degrees")
            camera["fov"] = deg
            if focal is None:
                camera["focalLengthMm"] = fov_to_focal_length(deg)
        ratio = args.get("aspect_ratio", args.get("aspectRatio")) or "16:9"
        if ratio not in ASPECT_RATIOS:
            return _err(f"aspect_ratio must be one of: {', '.join(ASPECT_RATIOS)}")
        camera["aspectRatio"] = ratio
        preset = args.get("shot_preset", args.get("shotPreset"))
        if preset is not None:
            if preset not in SHOT_PRESETS:
                return _err(f"shot_preset must be one of: {', '.join(SHOT_PRESETS)}")
            camera["shotPreset"] = preset
        cameras.append(camera)
        return _finalize(session_id, data, camera_id=camera_id)

    if name in {"update_camera", "remove_camera"}:
        camera_id = str(args.get("camera_id") or args.get("id") or "")
        camera = _camera(data, camera_id) if camera_id else None
        if camera is None:
            return _err("camera_id is required and must exist. get_stage first")
        if name == "update_camera":
            _apply_camera_patch(camera, args)
            return _finalize(session_id, data, camera_id=camera_id)
        if len(data.get("cameras") or []) <= 1:
            return _err("The stage needs at least one camera — add another before removing this one.")
        data["cameras"] = [c for c in data.get("cameras") or [] if c is not camera]
        fallback = data["cameras"][0]["id"]
        for key in ("activeCameraId", "startCameraId", "endCameraId"):
            if data.get(key) == camera_id:
                data[key] = fallback
        return _finalize(session_id, data, removed=camera_id)

    if name == "set_active_camera":
        camera_id = str(args.get("camera_id") or "")
        if not camera_id or _camera(data, camera_id) is None:
            return _err("camera_id is required and must exist. get_stage first")
        data["activeCameraId"] = camera_id
        return _finalize(session_id, data, active_camera_id=camera_id)

    if name == "set_camera_move":
        start = args.get("start_camera_id", args.get("startCameraId"))
        end = args.get("end_camera_id", args.get("endCameraId"))
        if start is None and end is None:
            return _err("start_camera_id and/or end_camera_id is required")
        if start is not None:
            start_id = str(start)
            if _camera(data, start_id) is None:
                return _err(f"start_camera_id '{start_id}' does not exist")
            data["startCameraId"] = start_id
        if end is not None:
            end_id = str(end)
            if _camera(data, end_id) is None:
                return _err(f"end_camera_id '{end_id}' does not exist")
            data["endCameraId"] = end_id
        return _finalize(
            session_id, data, start_camera_id=data.get("startCameraId"), end_camera_id=data.get("endCameraId")
        )

    if name == "set_lighting":
        preset = args.get("lighting_preset", args.get("lightingPreset"))
        angle = args.get("key_light_angle", args.get("keyLightAngle"))
        ambient = args.get("ambient_intensity", args.get("ambientIntensity"))
        if preset is None and angle is None and ambient is None:
            return _err("Give lighting_preset (studio|cyber|golden), key_light_angle, or ambient_intensity")
        if preset is not None:
            if preset not in LIGHTING_PRESETS:
                return _err(f"lighting_preset must be one of: {', '.join(LIGHTING_PRESETS)}")
            data["lightingPreset"] = preset
        if angle is not None:
            deg = _num(angle, "key_light_angle")
            if not 0 <= deg <= 360:
                return _err("key_light_angle must be between 0 and 360 degrees")
            data["keyLightAngle"] = deg
        if ambient is not None:
            value = _num(ambient, "ambient_intensity")
            if not 0.2 <= value <= 2.0:
                return _err("ambient_intensity must be between 0.2 and 2.0")
            data["ambientIntensity"] = value
        return _finalize(session_id, data)

    if name == "set_environment":
        touched = False
        for alias, field, key, limit in (
            ("scene_prompt", "scenePrompt", "scenePrompt", 4000),
            ("glb_path", "glbPath", "glbPath", None),
            ("backdrop_image_path", "backdropImagePath", "backdropImagePath", None),
        ):
            source = args.get(alias, args.get(field))
            if alias not in args and field not in args:
                continue
            touched = True
            if source in (None, ""):
                if key == "scenePrompt":
                    data["scenePrompt"] = ""
                else:
                    data.pop(key, None)
            elif limit is not None:
                data[key] = str(source)[:limit]
            else:
                data[key] = _ensure_asset(source, alias)
        if not touched:
            return _err("Give scene_prompt, glb_path, or backdrop_image_path")
        return _finalize(session_id, data)

    if name == "add_keyframe":
        actor_id = str(args.get("actor_id") or "")
        actor = _actor(data, actor_id) if actor_id else None
        if actor is None:
            return _err("actor_id is required and must exist. get_stage first")
        if args.get("time") is None:
            return _err("time is required (seconds)")
        time = _num(args.get("time"), "time")
        if time < 0 or time > MAX_DURATION_SEC:
            return _err(f"time must be between 0 and {MAX_DURATION_SEC:g} seconds")
        position = (
            _vec3(args["position"], "position")
            if args.get("position") is not None
            else list(actor.get("position") or [0.0, 0.0, 0.0])
        )
        rot_y_raw = args.get("rotation_y", args.get("rotationY"))
        rotation_y = _num(rot_y_raw, "rotation_y") if rot_y_raw is not None else float(actor.get("rotationY") or 0.0)
        entry: dict[str, Any] = {
            "id": f"kf-{uuid.uuid4().hex[:8]}",
            "time": time,
            "position": position,
            "rotationY": rotation_y,
        }
        if actor.get("uniformScale") is not None:
            entry["uniformScale"] = actor["uniformScale"]
        if isinstance(actor.get("poseJoints"), dict) and actor["poseJoints"]:
            entry["joints"] = dict(actor["poseJoints"])
        motion = _motion(data)
        track = motion["actorTracks"].setdefault(actor_id, [])
        replaced = next(
            (
                kf
                for kf in track
                if isinstance(kf, dict) and abs(float(kf.get("time") or 0.0) - time) < KEYFRAME_EPSILON
            ),
            None,
        )
        if replaced is not None:
            kept_id = str(replaced.get("id") or entry["id"])
            replaced.clear()
            replaced.update(entry)
            replaced["id"] = kept_id
            entry_id = kept_id
        else:
            track.append(entry)
            entry_id = entry["id"]
        track.sort(key=lambda kf: float(kf.get("time") or 0.0))
        if time > float(motion.get("durationSec") or 8.0):
            motion["durationSec"] = min(MAX_DURATION_SEC, time)
        return _finalize(session_id, data, keyframe_id=entry_id)

    if name in {"update_keyframe", "delete_keyframe", "move_keyframe_time"}:
        actor_id = str(args.get("actor_id") or "")
        if not actor_id or _actor(data, actor_id) is None:
            return _err("actor_id is required and must exist. get_stage first")
        keyframe_id = str(args.get("keyframe_id") or "")
        motion = _motion(data)
        track = motion["actorTracks"].get(actor_id)
        found = (
            next((kf for kf in track or [] if isinstance(kf, dict) and kf.get("id") == keyframe_id), None)
            if keyframe_id
            else None
        )
        if found is None:
            return _err("keyframe_id was not found on that actor's track")
        if name == "delete_keyframe":
            if len(track or []) <= 1:
                return _err("The last keyframe stays on the track")
            track.remove(found)
            if not track:
                motion["actorTracks"].pop(actor_id, None)
            return _finalize(session_id, data, removed=keyframe_id)
        if name == "update_keyframe":
            if args.get("time") is not None:
                new_time = _num(args["time"], "time")
                if new_time < 0 or new_time > MAX_DURATION_SEC:
                    return _err(f"time must be between 0 and {MAX_DURATION_SEC:g} seconds")
                found["time"] = new_time
            if args.get("position") is not None:
                found["position"] = _vec3(args["position"], "position")
            rot_y = args.get("rotation_y", args.get("rotationY"))
            if rot_y is not None:
                found["rotationY"] = _num(rot_y, "rotation_y")
            uniform = args.get("uniform_scale", args.get("uniformScale"))
            if uniform is not None:
                value = _num(uniform, "uniform_scale")
                if not 0.2 <= value <= 4.0:
                    return _err("uniform_scale must be between 0.2 and 4")
                found["uniformScale"] = value
            joints = args.get("pose_joints", args.get("poseJoints"))
            if joints is not None:
                cleaned = _clean_joints(joints)
                if cleaned:
                    found["joints"] = cleaned
                else:
                    found.pop("joints", None)
        else:  # move_keyframe_time
            if args.get("time") is None:
                return _err("time is required (seconds)")
            new_time = _num(args["time"], "time")
            if new_time < 0 or new_time > MAX_DURATION_SEC:
                return _err(f"time must be between 0 and {MAX_DURATION_SEC:g} seconds")
            found["time"] = new_time
        track.sort(key=lambda kf: float(kf.get("time") or 0.0))
        latest = float(found.get("time") or 0.0)
        if latest > float(motion.get("durationSec") or 8.0):
            motion["durationSec"] = min(MAX_DURATION_SEC, latest)
        return _finalize(session_id, data, keyframe_id=keyframe_id)

    if name == "set_playback":
        raw = args.get("duration_sec", args.get("duration", args.get("durationSec")))
        if raw is None:
            return _err("duration_sec is required (1..60 seconds)")
        duration = min(MAX_DURATION_SEC, max(1.0, _num(raw, "duration_sec")))
        motion = _motion(data)
        motion["durationSec"] = duration
        return _finalize(session_id, data, duration_sec=duration)

    if name == "clear_motion":
        motion = _motion(data)
        motion["actorTracks"] = {}
        motion["cameraTrack"] = []
        return _finalize(session_id, data)

    if name == "record_build_scene_gate":
        gate = str(args.get("name") or args.get("gate") or "").strip().lower()
        if gate not in ("brief", "cut"):
            return _err("gate name must be 'brief' or 'cut'")
        note = args.get("note")
        note_text = str(note).strip()[:500] if note is not None else None
        gates = data.get("gates") if isinstance(data.get("gates"), dict) else {}
        gates = dict(gates)
        gates[gate] = {
            "approved_at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
            "source": "agent",
            "note": note_text or None,
        }
        data["gates"] = gates
        return _finalize(session_id, data, gate=gate, gates=gates)

    return _err(f"{name} is not a stage tool")


def execute(session_id: int | None, name: str, args: dict[str, Any]) -> dict[str, Any]:
    if session_id is None:
        return _err("stage tools need a Director Desk (Build Scene) session")
    data = load(session_id)
    if name == "get_stage":
        return {"ok": True, "stage": data}
    if name == "list_stage_presets":
        return {
            "ok": True,
            "poses": list(POSE_PRESETS),
            "prop_kinds": list(PROP_KINDS),
            "formations": list(FORMATIONS),
            "shot_presets": dict(SHOT_PRESETS),
            "lighting_presets": list(LIGHTING_PRESETS),
            "aspect_ratios": list(ASPECT_RATIOS),
            "joint_limits": {k: [v[0], v[1]] for k, v in JOINT_LIMITS.items()},
            "limits": {
                "actors": MAX_ACTORS,
                "cameras": MAX_CAMERAS,
                "props": MAX_PROPS,
                "duration_sec": MAX_DURATION_SEC,
            },
        }
    if name == "get_build_scene_gates":
        gates = data.get("gates") if isinstance(data.get("gates"), dict) else {}
        return {"ok": True, "gates": gates}
    if name == "request_capture":
        kind = str(args.get("kind") or "image").strip().lower()
        if kind not in ("image", "video"):
            return _err("kind must be 'image' or 'video'")
        camera_id = args.get("camera_id", args.get("cameraId"))
        if camera_id is not None:
            camera_id = str(camera_id)
            if _camera(data, camera_id) is None:
                return _err(f"camera_id '{camera_id}' does not exist. get_stage first")
        request: dict[str, Any] = {"kind": kind, "source": "agent"}
        if camera_id is not None:
            request["cameraId"] = camera_id
        conn = connect()
        try:
            conn.execute(
                "UPDATE shot_composition SET capture_request_json = ? WHERE agent_session_id = ?",
                (json.dumps(request), session_id),
            )
            conn.commit()
        finally:
            conn.close()
        return {"ok": True, "capture_request": request}
    if name not in _SHOT_NAMES:
        return _err(f"{name} is not a stage tool")
    try:
        return _dispatch_mutation(session_id, name, data, args)
    except ValidationError as exc:  # subclass of ValueError — must come first
        first = exc.errors()[0] if exc.errors() else {"loc": (), "msg": "invalid stage"}
        loc = ".".join(str(part) for part in first.get("loc", ()))
        message = str(first.get("msg") or "invalid stage").removeprefix("Value error, ")
        return _err(f"Invalid stage — {loc}: {message}" if loc else f"Invalid stage — {message}")
    except ValueError as exc:
        return _err(str(exc))
