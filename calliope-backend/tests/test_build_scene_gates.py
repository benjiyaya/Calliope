"""Director Desk gates + the origin gate: a scene-origin session schedules
exactly one shot call, whatever the prose asks for."""

from __future__ import annotations

import asyncio

import pytest

from calliope.agent.capabilities import shot_ops
from calliope.agent.runtime.main_agent import schedule
from calliope.config import settings
from calliope.db import get_db, migrate_db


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
            ("gates", origin),
        )
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


def test_gates_record_and_persist():
    sid = _mk_session()
    shot_ops.execute(sid, "get_stage", {})
    shot_ops.execute(
        sid, "record_build_scene_gate", {"name": "brief", "note": "locked the camera"}
    )
    shot_ops.execute(sid, "record_build_scene_gate", {"name": "cut"})
    gates = shot_ops.execute(sid, "get_build_scene_gates", {})["gates"]
    assert set(gates) == {"brief", "cut"}
    assert gates["brief"]["note"] == "locked the camera"
    assert gates["brief"]["source"] == "agent"
    assert gates["brief"]["approved_at"]
    # Gates live on the persisted stage document.
    fresh = shot_ops.execute(sid, "get_build_scene_gates", {})["gates"]
    assert set(fresh) == {"brief", "cut"}
    stage = shot_ops.execute(sid, "get_stage", {})["stage"]
    assert stage["gates"]["brief"]["note"] == "locked the camera"


def test_scene_origin_schedules_only_shot():
    plans = schedule("add a table, keyframe a walk, then render all scenes", origin="scene")
    assert [p.grant for p in plans] == ["shot"]
    assert plans[0].required_tool == "add_keyframe"
    plans = schedule("draft the story of a noir film", origin="scene")
    assert [p.grant for p in plans] == ["shot"]
    plans = schedule("build a cyber street from this prompt", origin="scene")
    assert plans[0].required_tool == "build_stage_from_prompt"
    plans = schedule("add an actor by the door", origin="scene")
    assert plans[0].required_tool == "add_actor"


def test_chat_origin_never_schedules_shot():
    plans = schedule("add a table and a lamp")
    assert "shot" not in [p.grant for p in plans]
