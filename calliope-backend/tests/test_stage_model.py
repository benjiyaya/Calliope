"""Pure Director Desk stage logic: focal↔FOV math, formations, the
deterministic prompt builder, v1→v2 migration, and StageDocument validation."""

from __future__ import annotations

import math

import pytest
from pydantic import ValidationError

from calliope.stage.defaults import (
    blank_stage,
    focal_length_to_fov,
    fov_to_focal_length,
    new_actor,
    next_actor_slot,
)
from calliope.stage.formations import apply_formation
from calliope.stage.migrate import is_v2, migrate_scene
from calliope.stage.models import JOINT_LIMITS, StageDocument
from calliope.stage.prompt_builder import build_stage_from_prompt


def test_focal_length_to_fov_roundtrip_on_24mm_sensor():
    assert focal_length_to_fov(24) == 53.1
    assert focal_length_to_fov(50) == 27.0
    for mm in (16, 24, 35, 50, 85, 135):
        assert abs(fov_to_focal_length(focal_length_to_fov(mm)) - mm) <= 1
    assert focal_length_to_fov(1) == focal_length_to_fov(10)  # clamped at 10 mm
    # Clamps keep the value finite for garbage input.
    assert math.isfinite(focal_length_to_fov(float("nan")))


def test_formations_slots_and_overflow():
    actors = [{"id": f"a{i}", "position": [9, 0, 9], "rotationY": 0} for i in range(5)]
    placed = apply_formation(actors, "standoff")
    assert placed[0]["position"] == [-1.55, 0.0, 0.0]
    assert placed[1]["rotationY"] == math.pi
    assert placed[1]["posePreset"] == "action"
    # Overflow actors stack behind the formation (never dropped).
    assert placed[3]["position"][0] == 0.0 and placed[3]["position"][1] == 0.0
    assert placed[3]["position"][2] == pytest.approx(-2.1)
    assert placed[4]["position"][2] == pytest.approx(-2.8)
    assert placed[4]["rotationY"] == -math.pi / 2
    assert apply_formation(actors, "unknown")[0]["position"] == [-0.85, 0.0, 0.28]


def test_prompt_builder_environment_precedence_and_lighting_override():
    # cyber beats pavilion when both appear (explicit order, no catch-all).
    cyber = build_stage_from_prompt("a cyber pavilion")
    assert cyber["summary"]["environment"] == "cyber street"
    assert cyber["lightingPreset"] == "cyber"
    pavilion = build_stage_from_prompt("ancient pavilion at sunset")
    assert pavilion["summary"]["environment"] == "pavilion"
    assert pavilion["lightingPreset"] == "golden"
    assert len(pavilion["props"]) == 5
    scifi = build_stage_from_prompt("sci-fi airlock")
    assert scifi["summary"]["environment"] == "sci-fi interior"
    interior = build_stage_from_prompt("two friends talking")
    assert interior["summary"]["environment"] == "studio interior"
    assert interior["lightingPreset"] == "studio"
    assert len(interior["props"]) == 5


def test_prompt_builder_cast_blocking_and_framing():
    trio = build_stage_from_prompt("三人围合对峙")
    assert len(trio["actors"]) == 3
    assert trio["summary"]["pose"] == "action"
    solo_sit = build_stage_from_prompt("solo character sitting at a desk")
    assert len(solo_sit["actors"]) == 1
    assert solo_sit["actors"][0]["posePreset"] == "sit"
    # Chinese prompt → Chinese labels.
    zh = build_stage_from_prompt("赛博街道，霓虹")
    assert zh["actors"][0]["label"].startswith("角色")
    # Camera preference flags pick the active pin.
    assert build_stage_from_prompt("top-down view of a room")["activeCameraId"] == "cam-3"
    assert build_stage_from_prompt("low-angle shot of a room")["activeCameraId"] == "cam-3"
    assert build_stage_from_prompt("close-up of a face")["activeCameraId"] == "cam-4"
    assert build_stage_from_prompt("wide shot of a room")["activeCameraId"] == "cam-1"
    assert build_stage_from_prompt("wide shot")["activeCameraId"] == "cam-1"


def test_migrate_v1_figures_primitives_cameras_and_tracks():
    raw = {
        "objects": [
            {
                "id": "f1",
                "name": "Lead",
                "type": "male",
                "transform": {"position": [1, 0, 2], "rotation": [0, 0.5, 0], "scale": [1, 1, 1]},
                "keyframes": [
                    {"id": "k0", "time": 0, "transform": {"position": [0, 0, 0], "rotation": [0, 0, 0]}},
                    {"id": "k1", "time": 2, "transform": {"position": [2, 0, 0], "rotation": [0, 1, 0]}},
                ],
            },
            {"id": "p1", "name": "Crate", "type": "cylinder", "transform": {"position": [0, 0, 0]}},
            {"id": "c1", "name": "Old Cam", "type": "camera", "transform": {"position": [3, 2, 3]}},
        ],
        "playback": {"duration": 15},
        "gates": [{"name": "cut", "note": "ship it"}],
    }
    doc = migrate_scene(raw)
    assert doc["version"] == 2
    actor = next(a for a in doc["actors"] if a["id"] == "f1")
    assert actor["rotationY"] == 0.5 and actor["label"] == "Lead"
    assert [p["kind"] for p in doc["props"]] == ["cylinder"]
    # Default four pins + the legacy camera object.
    assert [c["id"] for c in doc["cameras"]] == ["cam-1", "cam-2", "cam-3", "cam-4", "c1"]
    track = doc["motion"]["actorTracks"]["f1"]
    assert [(k["time"], k["position"]) for k in track] == [(0.0, [0.0, 0.0, 0.0]), (2.0, [2.0, 0.0, 0.0])]
    assert doc["motion"]["durationSec"] == 15.0
    assert doc["gates"]["cut"]["note"] == "ship it"
    assert is_v2(doc)


def test_migrate_empty_and_v2_passthrough():
    assert migrate_scene({})["version"] == 2
    assert migrate_scene(None)["version"] == 2
    v2 = blank_stage()
    v2["actors"][0]["poseJoints"] = {"headYaw": 0.3}
    v2["captureRequest"] = {"kind": "image"}
    out = migrate_scene(v2)
    assert out["actors"][0]["poseJoints"] == {"headYaw": 0.3}
    assert out["captureRequest"] == {"kind": "image"}  # unknown keys survive (extra=allow)


def test_document_validation_rules():
    doc = blank_stage()
    with pytest.raises(ValidationError):
        StageDocument.model_validate({**doc, "version": 1})
    # Duplicate ids rejected.
    dup = dict(doc)
    dup["actors"] = [dict(doc["actors"][0]), dict(doc["actors"][0])]
    with pytest.raises(ValidationError):
        StageDocument.model_validate(dup)
    # Joint limits enforced.
    with pytest.raises(ValidationError):
        StageDocument.model_validate(
            {**doc, "actors": [{**doc["actors"][0], "poseJoints": {"headYaw": 5.0}}]}
        )
    low, high = JOINT_LIMITS["leftElbow"]
    assert low == 0.0 and high == 2.36
    # Keyframe times must be >= 0; tracks sort by time.
    with pytest.raises(ValidationError):
        StageDocument.model_validate(
            {**doc, "motion": {"durationSec": 8, "actorTracks": {"actor-a": [{"id": "k", "time": -1, "position": [0, 0, 0]}]}, "cameraTrack": []}}
        )
    motion = StageDocument.model_validate(
        {
            **doc,
            "motion": {
                "durationSec": 8,
                "actorTracks": {
                    "actor-a": [
                        {"id": "late", "time": 4, "position": [1, 0, 0]},
                        {"id": "early", "time": 1, "position": [0, 0, 0]},
                    ]
                },
                "cameraTrack": [
                    {"id": "c2", "time": 3, "position": [0, 0, 0], "target": [0, 1, 0]},
                    {"id": "c1", "time": 0, "position": [0, 0, 0], "target": [0, 1, 0]},
                ],
            },
        }
    )
    assert [k.id for k in motion.motion.actorTracks["actor-a"]] == ["early", "late"]
    assert [k.id for k in motion.motion.cameraTrack] == ["c1", "c2"]
    # max 8 actors / 24 cameras / 64 props
    too_many = dict(doc)
    too_many["actors"] = [
        {**doc["actors"][0], "id": f"a{i}"} for i in range(9)
    ]
    with pytest.raises(ValidationError):
        StageDocument.model_validate(too_many)


def test_new_actor_slot_and_naming():
    actors = [{"label": "Actor A", "position": [0, 0, 0]}]
    slot = next_actor_slot(actors)
    assert slot is not None
    actor = new_actor(actors, actor_id="actor-x")
    assert actor["label"] == "Actor B"
    assert actor["id"] == "actor-x"
    assert actor["position"] == slot
