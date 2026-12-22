"""Scene Mockup agent: directions are writes, replies speak the model's
summary (never item counts), and the deterministic builder handles urban
streets + walking poses."""
from __future__ import annotations

import asyncio
import json

import pytest

from calliope.agent.capabilities import shot_ops
from calliope.agent.llm import ChatTurn, ToolCall
from calliope.agent.runtime import subagent as subagent_mod
from calliope.agent.runtime.main_agent import handle, schedule
from calliope.config import settings
from calliope.db import get_db, migrate_db
from calliope.stage.prompt_builder import build_stage_from_prompt


class Scripted:
    def __init__(self, turns: list[ChatTurn]) -> None:
        self.turns = list(turns)
        self.prompts: list[str] = []
        self.tools: list[list[str]] = []

    def __call__(self, *_args, **_kwargs):
        return self

    async def chat(self, messages, tools=None, *, temperature=0.2):
        del temperature
        self.prompts.append(
            "\n".join(
                str(item.get("content") or "")
                for item in messages
                if item.get("role") in ("system", "user")
            )
        )
        self.tools.append([tool["function"]["name"] for tool in (tools or [])])
        if not self.turns:
            raise AssertionError("the scripted model ran out of replies")
        return self.turns.pop(0)

    async def chat_with_tools(
        self,
        messages,
        temperature=0.7,
        tools=None,
        tool_choice=None,
        on_token=None,
        on_reasoning=None,
        on_usage=None,
    ):
        turn = await self.chat(messages, tools)
        return {
            "role": "assistant",
            "content": turn.content or "",
            "tool_calls": [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {"name": call.name, "arguments": json.dumps(call.arguments)},
                }
                for call in turn.tool_calls
            ],
        }

    async def close(self) -> None:
        return None


@pytest.fixture(autouse=True)
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "assets_dir", tmp_path / "assets")
    asyncio.run(migrate_db(settings.db_path))


def _scene_session() -> int:
    conn = get_db(settings.db_path)
    try:
        cur = conn.execute(
            "INSERT INTO agent_sessions (title, project_id, origin) VALUES ('scene', NULL, 'scene')"
        )
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


def _plan(message: str):
    return schedule(message, origin="scene")[0]


def test_scene_directions_are_writes_and_questions_are_reads():
    anim = _plan("create animation of Actor A and B walking on the busy urban street, "
                 "Actor B step forward 2 more step, and a car hit B.")
    assert anim.write_required is True and anim.required_tool == "add_keyframe"

    cleanup = _plan("well, have 10 stage then you should clean that up!! not me?")
    assert cleanup.write_required is True
    assert cleanup.required_tool == "build_stage_from_prompt"

    description = _plan(
        "busy urban street crossroad with crosswalk, traffic light on a pole, city "
        "buildings, two pedestrians walking side by side, a car crossing the intersection"
    )
    assert description.write_required is True
    assert description.required_tool == "build_stage_from_prompt"

    motion = _plan("Actor B step forward 2 more step, and a car hit B.")
    assert motion.write_required is True and motion.required_tool == "add_keyframe"

    for question in ("what is on the stage?", "list the props on the stage", "hi"):
        plan = _plan(question)
        assert plan.write_required is False and plan.required_tool is None, question


@pytest.mark.asyncio
async def test_scene_reply_is_the_models_summary_not_item_counts(monkeypatch):
    sid = _scene_session()
    scripted = Scripted(
        [
            ChatTurn(
                content="",
                tool_calls=[
                    ToolCall(
                        id="c1",
                        name="add_actor",
                        arguments={"actor_id": "hero", "label": "Hero"},
                    )
                ],
            ),
            ChatTurn(content="Added Hero to the stage and kept the cast in place."),
        ]
    )
    monkeypatch.setattr(subagent_mod, "LLMClient", scripted)
    result = await handle(sid, None, "add the hero actor", origin="scene")
    assert result.task_status == "verified"
    assert result.text == "Added Hero to the stage and kept the cast in place."
    assert "stage items" not in result.text


@pytest.mark.asyncio
async def test_scene_failure_says_stage_was_not_changed(monkeypatch):
    sid = _scene_session()
    scripted = Scripted(
        [ChatTurn(content="Sure, I will clean it up."), ChatTurn(content="Done."), ChatTurn(content="Done.")]
    )
    monkeypatch.setattr(subagent_mod, "LLMClient", scripted)
    result = await handle(sid, None, "clean that up and build the street", origin="scene")
    assert result.task_status == "failed"
    assert result.text == "The stage was not changed."
    assert "stage items" not in result.text


@pytest.mark.asyncio
async def test_scene_question_answers_with_the_models_text(monkeypatch):
    sid = _scene_session()
    scripted = Scripted([ChatTurn(content="Two actors and four cameras are on the stage.")])
    monkeypatch.setattr(subagent_mod, "LLMClient", scripted)
    result = await handle(sid, None, "what is on the stage?", origin="scene")
    assert result.task_status == "verified"
    assert result.text == "Two actors and four cameras are on the stage."
    assert "stage items" not in result.text


def test_prompt_builder_urban_street_and_walking_pose():
    parts = build_stage_from_prompt(
        "busy urban street crossroad with crosswalk, traffic light on a pole, city "
        "buildings, two pedestrians walking side by side, a car crossing the "
        "intersection, overcast daylight, wide street level view"
    )
    assert parts["summary"]["environment"] == "urban street"
    assert parts["summary"]["pose"] == "walk"
    assert parts["lightingPreset"] == "studio"
    labels = {prop["label"] for prop in parts["props"]}
    assert {"Street Floor", "Crosswalk", "City Building Left", "City Building Right",
            "Traffic Light", "Car"} <= labels
    assert [actor["posePreset"] for actor in parts["actors"]] == ["walk", "walk"]
    # The cyber street default still wins for "cyber street" prompts.
    cyber = build_stage_from_prompt("cyber street at night, neon signs")
    assert cyber["summary"]["environment"] == "cyber street"


def test_rebuilding_the_stage_removes_the_old_place():
    sid = _scene_session()
    first = shot_ops.execute(sid, "build_stage_from_prompt", {"prompt": "cyber street at night"})
    assert first["ok"] is True
    old_ids = {prop["id"] for prop in first["stage"]["props"]}
    old_actors = {actor["id"] for actor in first["stage"]["actors"]}
    second = shot_ops.execute(
        sid,
        "build_stage_from_prompt",
        {"prompt": "busy urban street crossroad with crosswalk, traffic light, city buildings, a car"},
    )
    assert second["ok"] is True
    stage = second["stage"]
    new_ids = {prop["id"] for prop in stage["props"]}
    new_actors = {actor["id"] for actor in stage["actors"]}
    assert new_ids.isdisjoint(old_ids) and new_actors.isdisjoint(old_actors)
    labels = {prop["label"] for prop in stage["props"]}
    assert "Traffic Light" in labels and "Neon Pillar A" not in labels
    assert stage["motion"]["actorTracks"] == {}

@pytest.mark.asyncio
async def test_animation_request_must_call_add_keyframe(monkeypatch):
    sid = _scene_session()
    shot_ops.execute(sid, "build_stage_from_prompt", {"prompt": "cyber street at night"})
    scripted = Scripted(
        [
            # Attempt 1: the model rebuilds the set instead of animating it.
            ChatTurn(
                content="",
                tool_calls=[
                    ToolCall(
                        id="c1",
                        name="build_stage_from_prompt",
                        arguments={"prompt": "cyber street at night"},
                    )
                ],
            ),
            ChatTurn(content="Rebuilt the set."),
            # Attempt 2: recovery note names add_keyframe -> the model keys motion.
            ChatTurn(
                content="",
                tool_calls=[
                    ToolCall(
                        id="c2",
                        name="add_actor",
                        arguments={"actor_id": "walker", "label": "Walker", "pose_preset": "walk"},
                    ),
                    ToolCall(
                        id="c3",
                        name="add_keyframe",
                        arguments={"actor_id": "walker", "time": 0},
                    ),
                ],
            ),
            ChatTurn(content="Keyed the walk."),
        ]
    )
    monkeypatch.setattr(subagent_mod, "LLMClient", scripted)
    result = await handle(
        sid,
        None,
        "now make Actor A and Actor B walk two steps forward toward the crosswalk",
        origin="scene",
    )
    assert result.task_status == "verified"
    assert result.text == "Keyed the walk."
    assert any("add_keyframe was not called" in item for item in scripted.prompts[2:])
    stage = shot_ops.execute(sid, "get_stage", {})["stage"]
    assert "walker" in stage["motion"]["actorTracks"]

