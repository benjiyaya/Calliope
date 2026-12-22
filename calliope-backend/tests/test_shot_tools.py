"""Director Desk stage tools: JSON-CRUD on shot_composition.scene_json (a
StageDocument v2), the deterministic prompt builder, camera pins and lenses,
prop path containment, keyframe track ownership, and the 60 s cap. The
composition is per session (origin 'scene')."""

from __future__ import annotations

import asyncio
import json

import pytest

from calliope.agent.capabilities import shot_ops
from calliope.config import settings
from calliope.db import get_db, migrate_db
from calliope.stage.defaults import focal_length_to_fov, fov_to_focal_length


@pytest.fixture(autouse=True)
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "assets_dir", tmp_path / "assets")
    asyncio.run(migrate_db(settings.db_path))


def _mk_session(origin: str = "scene") -> int:
    conn = get_db(settings.db_path)
    try:
        cur = conn.execute(
            "INSERT INTO agent_sessions (title, project_id, origin) VALUES (?, NULL, ?)",
            ("shot-test", origin),
        )
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


def _run(sid: int, tool: str, args: dict | None = None) -> dict:
    return shot_ops.execute(sid, tool, args or {})


def _stage(sid: int) -> dict:
    return _run(sid, "get_stage")["stage"]


def _asset(name: str) -> str:
    path = settings.assets_dir / "sets" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"glTF")
    return str(path)


def test_get_stage_seeds_one_blank_stage_per_session():
    sid = _mk_session()
    first = _run(sid, "get_stage")["stage"]
    again = _run(sid, "get_stage")["stage"]
    other = _run(_mk_session(), "get_stage")["stage"]
    assert first == again
    assert other is not first
    assert first["version"] == 2
    assert [a["id"] for a in first["actors"]] == ["actor-a", "actor-b"]
    assert [c["id"] for c in first["cameras"]] == ["cam-1", "cam-2", "cam-3", "cam-4"]
    assert first["activeCameraId"] == "cam-1"
    assert first["startCameraId"] == "cam-1" and first["endCameraId"] == "cam-2"
    assert first["motion"]["durationSec"] == 8.0
    assert first["lightingPreset"] == "studio"
    # Optional fields are absent, never null.
    assert all(value is not None for value in first.values())


def test_list_stage_presets():
    sid = _mk_session()
    out = _run(sid, "list_stage_presets")
    assert out["ok"] is True
    assert out["poses"] == [
        "idle", "walk", "run", "sit", "dialogue", "action", "crouch", "point",
    ]
    assert out["formations"] == ["dialogue", "chase", "standoff", "trio"]
    assert out["shot_presets"]["cu"] == 85
    assert out["lighting_presets"] == ["studio", "cyber", "golden"]
    assert out["limits"]["actors"] == 8 and out["limits"]["duration_sec"] == 60.0
    assert "headYaw" in out["joint_limits"]


def test_add_update_remove_actor_roundtrip():
    sid = _mk_session()
    _run(sid, "get_stage")
    added = _run(
        sid,
        "add_actor",
        {"actor_id": "hero", "label": "Hero", "position": [1, 0, 2], "pose_preset": "run"},
    )
    assert added["ok"] is True
    hero = next(a for a in added["stage"]["actors"] if a["id"] == "hero")
    assert hero["label"] == "Hero"
    assert hero["position"] == [1.0, 0.0, 2.0]
    assert hero["posePreset"] == "run"
    # Duplicate id rejected.
    assert _run(sid, "add_actor", {"actor_id": "hero"})["ok"] is False
    updated = _run(
        sid,
        "update_actor",
        {"actor_id": "hero", "rotation_y": 1.2, "pose_joints": {"headYaw": 0.5}},
    )
    hero = next(a for a in updated["stage"]["actors"] if a["id"] == "hero")
    assert hero["rotationY"] == 1.2 and hero["rotation"] == [0.0, 1.2, 0.0]
    assert hero["poseJoints"] == {"headYaw": 0.5}
    # Out-of-range joints are refused with the joint name.
    refused = _run(sid, "update_actor", {"actor_id": "hero", "pose_joints": {"headYaw": 9}})
    assert refused["ok"] is False and "headYaw" in refused["error"]
    # Clear joint overrides back to the preset.
    cleared = _run(sid, "update_actor", {"actor_id": "hero", "pose_joints": {}})
    hero = next(a for a in cleared["stage"]["actors"] if a["id"] == "hero")
    assert "poseJoints" not in hero
    # Remove; the last remaining actor is protected.
    removed = _run(sid, "remove_actor", {"actor_id": "hero"})
    assert removed["ok"] is True and removed["removed"] == "hero"
    _run(sid, "remove_actor", {"actor_id": "actor-a"})
    last = _run(sid, "remove_actor", {"actor_id": "actor-b"})
    assert last["ok"] is False and "at least one actor" in last["error"]


def test_actor_limit_is_eight():
    sid = _mk_session()
    _run(sid, "get_stage")  # seeds 2 default actors
    for index in range(6):
        assert _run(sid, "add_actor", {"actor_id": f"extra-{index}"})["ok"] is True
    assert len(_stage(sid)["actors"]) == 8
    refused = _run(sid, "add_actor", {"actor_id": "one-too-many"})
    assert refused["ok"] is False and "Actor limit" in refused["error"]


def test_apply_formation_reblocks_existing_actors():
    sid = _mk_session()
    _run(sid, "get_stage")
    out = _run(sid, "apply_formation", {"formation": "chase"})
    actors = out["stage"]["actors"]
    assert actors[0]["position"] == [-1.45, 0.0, 0.4]
    assert actors[0]["posePreset"] == "run"
    assert actors[1]["rotationY"] == 0.22
    bad = _run(sid, "apply_formation", {"formation": "nope"})
    assert bad["ok"] is False and "dialogue" in bad["error"]


def test_add_update_remove_prop_and_glb_containment():
    sid = _mk_session()
    _run(sid, "get_stage")
    added = _run(
        sid,
        "add_prop",
        {"prop_id": "table", "kind": "desk", "label": "Table", "position": [0, 0, 1]},
    )
    assert added["ok"] is True
    prop = added["stage"]["props"][0]
    assert prop["kind"] == "desk" and prop["label"] == "Table"
    assert prop["rotation"] == [0.0, 0.0, 0.0] and prop["scale"] == [1.0, 1.0, 1.0]
    # kind glb requires a contained glb_path.
    assert _run(sid, "add_prop", {"kind": "glb"})["ok"] is False
    outside = str(settings.data_dir / "outside.glb")
    assert _run(sid, "add_prop", {"kind": "glb", "glb_path": outside})["ok"] is False
    inside = _asset("stage.glb")
    glb = _run(sid, "add_prop", {"prop_id": "set", "kind": "glb", "glb_path": inside})
    assert glb["ok"] is True
    updated = _run(
        sid, "update_prop", {"prop_id": "table", "color": "#ff0000", "scale": [2, 1, 1]}
    )
    prop = next(p for p in updated["stage"]["props"] if p["id"] == "table")
    assert prop["color"] == "#ff0000" and prop["scale"] == [2.0, 1.0, 1.0]
    assert _run(sid, "update_prop", {"prop_id": "nope"})["ok"] is False
    removed = _run(sid, "remove_prop", {"prop_id": "set"})
    assert [p["id"] for p in removed["stage"]["props"]] == ["table"]


def test_camera_crud_lens_sync_and_camera_move():
    sid = _mk_session()
    _run(sid, "get_stage")
    added = _run(sid, "add_camera", {"label": "Cam 5 Tele", "focal_length_mm": 85})
    assert added["ok"] is True and added["camera_id"] == "cam-5"
    cam = next(c for c in added["stage"]["cameras"] if c["id"] == "cam-5")
    assert cam["focalLengthMm"] == 85.0
    assert cam["fov"] == focal_length_to_fov(85.0)
    assert cam["aspectRatio"] == "16:9"
    # Changing focal recomputes fov; changing fov recomputes focal.
    out = _run(sid, "update_camera", {"camera_id": "cam-5", "focal_length_mm": 24})
    cam = next(c for c in out["stage"]["cameras"] if c["id"] == "cam-5")
    assert cam["fov"] == focal_length_to_fov(24.0)
    out = _run(sid, "update_camera", {"camera_id": "cam-5", "fov": 40})
    cam = next(c for c in out["stage"]["cameras"] if c["id"] == "cam-5")
    assert cam["focalLengthMm"] == fov_to_focal_length(40)
    # Active + A→B move.
    out = _run(sid, "set_active_camera", {"camera_id": "cam-5"})
    assert out["stage"]["activeCameraId"] == "cam-5"
    out = _run(sid, "set_camera_move", {"start_camera_id": "cam-1", "end_camera_id": "cam-5"})
    assert out["stage"]["startCameraId"] == "cam-1"
    assert out["stage"]["endCameraId"] == "cam-5"
    assert _run(sid, "set_active_camera", {"camera_id": "ghost"})["ok"] is False
    assert _run(sid, "set_camera_move", {"end_camera_id": "ghost"})["ok"] is False
    # Removing the active/end camera falls back to the first pin.
    out = _run(sid, "remove_camera", {"camera_id": "cam-5"})
    assert out["stage"]["activeCameraId"] == "cam-1"
    assert out["stage"]["endCameraId"] == "cam-1"
    # Removing down to one is allowed; the last one is protected.
    for cam_id in ("cam-4", "cam-3", "cam-2"):
        assert _run(sid, "remove_camera", {"camera_id": cam_id})["ok"] is True
    last = _run(sid, "remove_camera", {"camera_id": "cam-1"})
    assert last["ok"] is False and "at least one camera" in last["error"]
    assert _run(sid, "add_camera", {"aspect_ratio": "4:3"})["ok"] is False


def test_set_lighting_and_environment_paths():
    sid = _mk_session()
    _run(sid, "get_stage")
    out = _run(
        sid,
        "set_lighting",
        {"lighting_preset": "cyber", "key_light_angle": 120, "ambient_intensity": 1.4},
    )
    stage = out["stage"]
    assert stage["lightingPreset"] == "cyber"
    assert stage["keyLightAngle"] == 120.0
    assert stage["ambientIntensity"] == 1.4
    assert _run(sid, "set_lighting", {"lighting_preset": "disco"})["ok"] is False
    assert _run(sid, "set_lighting", {"key_light_angle": 500})["ok"] is False
    # Environment: prompt + contained glb/backdrop paths.
    inside = _asset("backdrop.png")
    out = _run(
        sid,
        "set_environment",
        {"scene_prompt": "rooftop at dawn", "backdrop_image_path": inside},
    )
    assert out["stage"]["scenePrompt"] == "rooftop at dawn"
    assert out["stage"]["backdropImagePath"] == str(settings.assets_dir / "sets" / "backdrop.png")
    outside = str(settings.data_dir / "escape.png")
    assert _run(sid, "set_environment", {"backdrop_image_path": outside})["ok"] is False
    assert _run(sid, "set_environment", {"glb_path": outside})["ok"] is False
    # Clearing with null removes the optional key.
    cleared = _run(sid, "set_environment", {"backdrop_image_path": None})
    assert "backdropImagePath" not in cleared["stage"]


def test_build_stage_from_prompt_replaces_cast_props_and_cameras():
    sid = _mk_session()
    _run(sid, "get_stage")
    _run(sid, "add_keyframe", {"actor_id": "actor-a", "time": 0})
    out = _run(sid, "build_stage_from_prompt", {"prompt": "cyber street at night, two actors arguing, wide"})
    assert out["ok"] is True
    stage = out["stage"]
    assert stage["lightingPreset"] == "cyber"
    assert len(stage["actors"]) == 2
    assert len(stage["cameras"]) == 4
    assert len(stage["props"]) == 4
    assert all(p["id"].startswith("prop-") for p in stage["props"])
    assert stage["scenePrompt"].startswith("cyber street")
    assert out["summary"]["environment"] == "cyber street"
    # Fresh actor ids → stale actor tracks dropped.
    assert stage["motion"]["actorTracks"] == {}
    # Framing keywords pick the active pin.
    close = _run(sid, "build_stage_from_prompt", {"prompt": "close-up of a solo actor in a studio"})
    assert close["stage"]["activeCameraId"] == "cam-4"
    assert len(close["stage"]["actors"]) == 1
    assert close["stage"]["lightingPreset"] == "studio"
    top = _run(sid, "build_stage_from_prompt", {"prompt": "top-down view of a sci-fi corridor"})
    cam3 = next(c for c in top["stage"]["cameras"] if c["id"] == "cam-3")
    assert cam3["label"] == "Cam 3 Top"
    assert top["stage"]["activeCameraId"] == "cam-3"
    assert _run(sid, "build_stage_from_prompt", {"prompt": "  "})["ok"] is False


def test_keyframe_track_ownership_upsert_and_protection():
    """update_actor stages the live pose; add_keyframe pins it; staging again
    never rewrites committed keyframes; last keyframe is protected."""
    sid = _mk_session()
    _run(sid, "get_stage")
    _run(sid, "update_actor", {"actor_id": "actor-a", "position": [0, 0, 0], "rotation_y": 0})
    added = _run(sid, "add_keyframe", {"actor_id": "actor-a", "time": 0})
    assert added["ok"] is True and added["keyframe_id"].startswith("kf-")
    _run(sid, "update_actor", {"actor_id": "actor-a", "position": [5, 0, 0], "rotation_y": 1.0})
    _run(sid, "add_keyframe", {"actor_id": "actor-a", "time": 2})
    track = _stage(sid)["motion"]["actorTracks"]["actor-a"]
    assert len(track) == 2
    assert track[0]["position"] == [0.0, 0.0, 0.0]
    assert track[1]["position"] == [5.0, 0.0, 0.0] and track[1]["rotationY"] == 1.0
    # Staging again does NOT touch the committed track.
    _run(sid, "update_actor", {"actor_id": "actor-a", "position": [9, 9, 9]})
    track = _stage(sid)["motion"]["actorTracks"]["actor-a"]
    assert track[1]["position"] == [5.0, 0.0, 0.0]
    # Within 1/24 s a new keyframe replaces (upsert) rather than appends.
    _run(sid, "add_keyframe", {"actor_id": "actor-a", "time": 2.01})
    track = _stage(sid)["motion"]["actorTracks"]["actor-a"]
    assert len(track) == 2
    assert track[1]["position"] == [9.0, 9.0, 9.0]
    # Update + retime.
    kf_id = track[1]["id"]
    out = _run(
        sid, "update_keyframe", {"actor_id": "actor-a", "keyframe_id": kf_id, "time": 3}
    )
    assert out["stage"]["motion"]["actorTracks"]["actor-a"][1]["time"] == 3.0
    out = _run(
        sid, "move_keyframe_time", {"actor_id": "actor-a", "keyframe_id": kf_id, "time": 4}
    )
    assert out["stage"]["motion"]["actorTracks"]["actor-a"][1]["time"] == 4.0
    assert _run(sid, "update_keyframe", {"actor_id": "actor-a", "keyframe_id": "ghost"})["ok"] is False
    # Delete; the last remaining keyframe is protected.
    first_id = _stage(sid)["motion"]["actorTracks"]["actor-a"][0]["id"]
    assert _run(
        sid, "delete_keyframe", {"actor_id": "actor-a", "keyframe_id": first_id}
    )["ok"] is True
    last = _stage(sid)["motion"]["actorTracks"]["actor-a"]
    assert len(last) == 1
    refused = _run(sid, "delete_keyframe", {"actor_id": "actor-a", "keyframe_id": last[0]["id"]})
    assert refused["ok"] is False and "The last keyframe stays" in refused["error"]
    # A keyframe past the current duration extends motion.durationSec.
    out = _run(sid, "add_keyframe", {"actor_id": "actor-b", "time": 12})
    assert out["stage"]["motion"]["durationSec"] == 12.0
    assert _run(sid, "add_keyframe", {"actor_id": "actor-b", "time": 61})["ok"] is False


def test_clear_motion_and_playback_cap():
    sid = _mk_session()
    _run(sid, "get_stage")
    _run(sid, "add_keyframe", {"actor_id": "actor-a", "time": 0})
    _run(sid, "add_keyframe", {"actor_id": "actor-a", "time": 2})
    out = _run(sid, "set_playback", {"duration_sec": 120})
    assert out["stage"]["motion"]["durationSec"] == 60.0
    out = _run(sid, "set_playback", {"duration_sec": 0.5})
    assert out["stage"]["motion"]["durationSec"] == 1.0
    cleared = _run(sid, "clear_motion")
    assert cleared["stage"]["motion"]["actorTracks"] == {}
    assert cleared["stage"]["motion"]["cameraTrack"] == []
    assert cleared["stage"]["motion"]["durationSec"] == 1.0


def test_request_capture_writes_the_composition_column():
    sid = _mk_session()
    _run(sid, "get_stage")
    out = _run(sid, "request_capture", {"kind": "image", "camera_id": "cam-2"})
    assert out["ok"] is True
    assert out["capture_request"]["cameraId"] == "cam-2"
    conn = get_db(settings.db_path)
    try:
        raw = conn.execute(
            "SELECT capture_request_json FROM shot_composition WHERE agent_session_id = ?",
            (sid,),
        ).fetchone()["capture_request_json"]
    finally:
        conn.close()
    assert json.loads(raw) == {"kind": "image", "source": "agent", "cameraId": "cam-2"}
    assert _run(sid, "request_capture", {"camera_id": "ghost"})["ok"] is False
    assert _run(sid, "request_capture", {"kind": "audio"})["ok"] is False


def test_gates_round_trip():
    sid = _mk_session()
    _run(sid, "get_stage")
    out = _run(sid, "record_build_scene_gate", {"name": "brief", "note": "locked the camera"})
    assert out["ok"] is True
    gates = _run(sid, "get_build_scene_gates")["gates"]
    assert list(gates) == ["brief"]
    assert gates["brief"]["note"] == "locked the camera"
    assert gates["brief"]["source"] == "agent"
    assert gates["brief"]["approved_at"]
    _run(sid, "record_build_scene_gate", {"name": "cut"})
    gates = _run(sid, "get_build_scene_gates")["gates"]
    assert set(gates) == {"brief", "cut"}
    assert _run(sid, "record_build_scene_gate", {"name": "final"})["ok"] is False


def test_legacy_v1_scene_is_migrated_on_load():
    sid = _mk_session()
    conn = get_db(settings.db_path)
    legacy = {
        "objects": [
            {
                "id": "hero",
                "name": "Hero",
                "type": "female",
                "transform": {"position": [1, 0, 2], "rotation": [0, 0.5, 0]},
                "posture": {"version": 7, "data": [[0, 0, 0]] * 26},
                "keyframes": [
                    {"id": "k1", "time": 0, "transform": {"position": [0, 0, 0], "rotation": [0, 0, 0]}},
                    {"id": "k2", "time": 2, "transform": {"position": [2, 0, 0], "rotation": [0, 1, 0]}},
                ],
            },
            {"id": "box", "name": "Box", "type": "cube", "transform": {"position": [0, 0, 0]}},
        ],
        "playback": {"duration": 12},
        "shotParams": {"angle": "wide"},
        "gates": [{"name": "brief", "note": "ok"}],
    }
    try:
        conn.execute(
            "INSERT INTO shot_composition (agent_session_id, title, scene_json) VALUES (?, 'Scene', ?)",
            (sid, json.dumps(legacy)),
        )
        conn.commit()
    finally:
        conn.close()
    stage = _stage(sid)
    assert stage["version"] == 2
    hero = next(a for a in stage["actors"] if a["id"] == "hero")
    assert hero["position"] == [1.0, 0.0, 2.0] and hero["rotationY"] == 0.5
    assert stage["props"][0]["kind"] == "box"
    track = stage["motion"]["actorTracks"]["hero"]
    assert [kf["position"] for kf in track] == [[0.0, 0.0, 0.0], [2.0, 0.0, 0.0]]
    assert track[1]["rotationY"] == 1.0
    assert stage["motion"]["durationSec"] == 12.0
    assert stage["gates"]["brief"]["note"] == "ok"
    # The migrated v2 document was persisted back.
    conn = get_db(settings.db_path)
    try:
        raw = conn.execute(
            "SELECT scene_json FROM shot_composition WHERE agent_session_id = ?", (sid,)
        ).fetchone()["scene_json"]
    finally:
        conn.close()
    assert json.loads(raw)["version"] == 2


def test_unknown_tool_names_error():
    sid = _mk_session()
    _run(sid, "get_stage")
    assert _run(sid, "run_workflow")["ok"] is False
    assert shot_ops.execute(None, "get_stage", {})["ok"] is False
    assert shot_ops.execute(_mk_session(), "get_stage", {})["ok"] is True
