"""Sandbox canvas chat: workflow mentions route to canvas, follow-ups keep
context, ask_user pauses say "Waiting", review pauses prepare a card, and tool
rows reach the live chat as agent.message events."""
from __future__ import annotations

import asyncio
import json

import pytest

from calliope.agent.capabilities import catalog
from calliope.agent.capabilities.review import commit_review
from calliope.agent.harness import log as session_log
from calliope.agent.harness.runner import Runner
from calliope.agent.llm import ChatTurn, ToolCall
from calliope.agent.runtime import subagent as subagent_mod
from calliope.agent.runtime.main_agent import handle, schedule
from calliope.config import settings
from calliope.db import get_db, migrate_db


class Scripted:
    def __init__(self, turns: list[ChatTurn]) -> None:
        self.turns = list(turns)
        self.tools: list[list[str]] = []
        self.prompts: list[str] = []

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
                    "function": {
                        "name": call.name,
                        "arguments": json.dumps(call.arguments),
                    },
                }
                for call in turn.tool_calls
            ],
        }

    async def close(self) -> None:
        return None


@pytest.fixture
def board(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "assets_dir", tmp_path / "assets")
    asyncio.run(migrate_db(settings.db_path))
    workflow = {
        "10": {
            "class_type": "CLIPTextEncode",
            "inputs": {"text": ""},
            "_meta": {"title": "Main Prompt (Input:prompt)"},
        },
        "11": {
            "class_type": "EmptyLatentImage",
            "inputs": {"width": 1024},
            "_meta": {"title": "W (Input:width)"},
        },
        "12": {
            "class_type": "EmptyLatentImage",
            "inputs": {"height": 1024},
            "_meta": {"title": "H (Input:height)"},
        },
    }
    conn = get_db(settings.db_path)
    try:
        cur = conn.execute(
            "INSERT INTO workflows (name, kind, workflow_json, is_enabled) "
            "VALUES ('Krea 2 - t2i_2pass_API', 'image', ?, 1)",
            (json.dumps(workflow),),
        )
        workflow_id = int(cur.lastrowid)
        cur = conn.execute(
            "INSERT INTO agent_sessions (project_id, title, status, origin) "
            "VALUES (NULL, 'Sandbox', 'idle', 'chat')"
        )
        sandbox_id = int(cur.lastrowid)
        cur = conn.execute(
            "INSERT INTO projects (title, idea) VALUES ('Film', 'a valley')"
        )
        project_id = int(cur.lastrowid)
        cur = conn.execute(
            "INSERT INTO agent_sessions (project_id, title, status, origin) "
            "VALUES (?, 'Studio', 'idle', 'chat')",
            (project_id,),
        )
        linked_id = int(cur.lastrowid)
        conn.commit()
    finally:
        conn.close()
    return {
        "workflow_id": workflow_id,
        "sandbox_id": sandbox_id,
        "project_id": project_id,
        "linked_id": linked_id,
    }


def _snapshot_nodes(session_id: int, canvas_id: int | None = None) -> list[dict]:
    conn = get_db(settings.db_path)
    try:
        if canvas_id is None:
            row = conn.execute(
                "SELECT id FROM canvas WHERE agent_session_id = ? AND project_id IS NULL",
                (session_id,),
            ).fetchone()
            canvas_id = int(row["id"]) if row else None
        if canvas_id is None:
            return []
        return [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM canvas_node WHERE canvas_id = ? ORDER BY id", (canvas_id,)
            ).fetchall()
        ]
    finally:
        conn.close()


@pytest.mark.asyncio
async def test_sandbox_workflow_mention_create_node_and_role_inputs(board, monkeypatch):
    scripted = Scripted(
        [
            ChatTurn(
                content="",
                tool_calls=[
                    ToolCall(
                        id="call_node",
                        name="create_canvas_node",
                        arguments={
                            "type": "workflow",
                            "title": "Beach 1",
                            "workflow_id": board["workflow_id"],
                            "prompt": "beach portrait one",
                            "input_values": {"width": 720, "height": 720},
                        },
                    )
                ],
            ),
            ChatTurn(content="Done."),
        ]
    )
    monkeypatch.setattr(subagent_mod, "LLMClient", scripted)
    goal = (
        "use the idea \"beach portrait\" as prompts and create 10 images "
        "using @Krea 2 - t2i_2pass_API . using 720 res size as input."
    )
    mentions = [
        {
            "type": "workflow",
            "id": board["workflow_id"],
            "name": "Krea 2 - t2i_2pass_API",
            "kind": "image",
        }
    ]
    result = await handle(board["sandbox_id"], None, goal, mentions=mentions)
    assert result.text != "This chat is not linked to a project."
    assert result.call is not None and result.call.agent_id == "canvas"
    assert "create_canvas_node" in scripted.tools[0]
    nodes = _snapshot_nodes(board["sandbox_id"])
    assert len(nodes) == 1
    values = json.loads(nodes[0]["input_values_json"])
    assert values["10"] == "beach portrait one"  # prompt role → node 10
    assert values["11"] == 720  # width role → node 11
    assert values["12"] == 720  # height role → node 12


def test_negated_project_does_not_schedule_story():
    plans = schedule("create image only , I don't need project")
    assert plans == []
    assert schedule("create a new film project from this idea")
    plans = schedule("create a new film project from this idea")
    assert plans[0].grant == "story"


def test_workflow_mention_drops_idea_story_read():
    appendix = (
        "[Calliope context]\n"
        'workflow_id=153 name="Krea 2 - t2i_2pass_API" kind=image — the user picked '
        "this workflow; create a canvas node for it (create_canvas_node with this "
        "workflow_id) and run_canvas_node to prepare the review card. The user "
        "presses Generate."
    )
    plans = schedule("use the idea as prompts, create 10 images\n\n" + appendix)
    assert [plan.grant for plan in plans] == ["canvas"]


@pytest.mark.asyncio
async def test_sandbox_followup_keeps_workflow_context_and_skips_project_plans(
    board, monkeypatch
):
    session_log.append_event(
        board["sandbox_id"],
        "user/message",
        {
            "role": "user",
            "content": "create 10 images using @Krea 2 - t2i_2pass_API",
            "mentions": [
                {
                    "type": "workflow",
                    "id": board["workflow_id"],
                    "name": "Krea 2 - t2i_2pass_API",
                    "kind": "image",
                }
            ],
        },
    )
    session_log.append_event(
        board["sandbox_id"],
        "assistant/message",
        {"role": "assistant", "content": "Which workflow should I use?"},
    )
    scripted = Scripted([ChatTurn(content="On it.")])
    monkeypatch.setattr(subagent_mod, "LLMClient", scripted)
    planned: list = []

    async def capture_plan(tasks, note):
        planned.append(tasks)

    result = await handle(
        board["sandbox_id"],
        None,
        "create image only , I don't need project",
        on_plan=capture_plan,
    )
    assert result.text == "On it."
    assert result.task_status == "verified"
    assert planned and planned[0][0]["role"] == "canvas"
    assert "run_canvas_node" in scripted.tools[0]
    assert "generate_story" not in scripted.tools[0]
    prompt = scripted.prompts[0]
    assert "Earlier in this chat" in prompt
    assert "create 10 images using @Krea 2 - t2i_2pass_API" in prompt
    assert f"workflow_id={board['workflow_id']}" in prompt


@pytest.mark.asyncio
async def test_ask_user_pause_says_waiting_not_press_generate(board, monkeypatch):
    scripted = Scripted(
        [
            ChatTurn(
                content="",
                tool_calls=[
                    ToolCall(
                        id="call_q",
                        name="ask_user",
                        arguments={"question": "Which beat?", "options": ["A", "B"]},
                    )
                ],
            )
        ]
    )
    monkeypatch.setattr(subagent_mod, "LLMClient", scripted)
    result = await handle(board["linked_id"], board["project_id"], "Add a beat")
    assert result.task_status == "blocked"
    assert result.call is not None and result.call.blocked_kind == "input"
    assert result.text == "Waiting for your answer."
    assert "press Generate" not in result.text


@pytest.mark.asyncio
async def test_review_pause_batches_nodes_and_queues_nothing(board, monkeypatch):
    listed = await catalog.execute("list_workflows", {}, None, board["sandbox_id"])
    workflow = next(w for w in listed["workflows"] if w["id"] == board["workflow_id"])
    roles = {item["role"] for item in workflow["inputs"]}
    assert {"prompt", "width", "height"} <= roles

    node_a = await catalog.execute(
        "create_canvas_node",
        {
            "type": "workflow",
            "title": "Shot A",
            "workflow_id": board["workflow_id"],
            "prompt": "prompt A",
            "input_values": {"width": 720, "height": 720},
        },
        None,
        board["sandbox_id"],
    )
    node_b = await catalog.execute(
        "create_canvas_node",
        {
            "type": "workflow",
            "title": "Shot B",
            "workflow_id": board["workflow_id"],
            "prompt": "prompt B",
            "input_values": {"width": 720, "height": 720},
        },
        None,
        board["sandbox_id"],
    )
    scripted = Scripted(
        [
            ChatTurn(
                content="",
                tool_calls=[
                    ToolCall(
                        id="call_run",
                        name="run_canvas_node",
                        arguments={"node_ids": [node_a["node_id"], node_b["node_id"]]},
                    )
                ],
            )
        ]
    )
    monkeypatch.setattr(subagent_mod, "LLMClient", scripted)
    tool_results: list[dict] = []

    async def capture_tool(name, args, result):
        tool_results.append(result)

    result = await handle(
        board["sandbox_id"],
        None,
        "canvas: run the two cards",
        mentions=None,
        on_tool=capture_tool,
    )
    assert result.task_status == "blocked"
    assert result.call is not None and result.call.blocked_kind == "review"
    assert result.text == "Review the prompt and the reference media, then press Generate."
    conn = get_db(settings.db_path)
    try:
        assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0
    finally:
        conn.close()
    review = next(item for item in tool_results if item.get("awaiting_review"))["review"]
    assert review["kind"] == "canvas"
    assert [item["prompt"] for item in review["items"]] == ["prompt A", "prompt B"]

    # Pressing Generate commits the reviewed cards: one job each, node tracked.
    confirmed = await commit_review(
        None,
        board["sandbox_id"],
        "canvas",
        [
            {"id": item["id"], "entity": item["entity"], "prompt": item["prompt"]}
            for item in review["items"]
        ],
    )
    assert confirmed["ok"] is True and len(confirmed["jobs"]) == 2
    conn = get_db(settings.db_path)
    try:
        jobs = conn.execute("SELECT * FROM jobs ORDER BY id").fetchall()
        assert len(jobs) == 2
        payload = json.loads(jobs[0]["payload_json"])
        assert payload["prompt"] == "prompt A"
        assert payload["input_values"]["10"] == "prompt A"
        assert payload["input_values"]["11"] == 720
        assert payload["source"] == "canvas"
        node_row = conn.execute(
            "SELECT status, job_id FROM canvas_node WHERE id = ?", (node_a["node_id"],)
        ).fetchone()
        assert node_row["status"] == "pending"
        assert int(node_row["job_id"]) == int(jobs[0]["id"])
    finally:
        conn.close()


@pytest.mark.asyncio
async def test_runner_publishes_tool_row_as_agent_message(board, monkeypatch):
    import calliope.events.bus as bus_mod

    events: list[tuple[str, dict]] = []

    async def fake_publish(event_type, data=None):
        events.append((event_type, data or {}))

    monkeypatch.setattr(bus_mod.event_bus, "publish", fake_publish)
    runner = Runner()
    result = {
        "ok": True,
        "awaiting_input": True,
        "question": "Which?",
        "options": ["A", "B"],
        "scope": "info",
        "question_seq": 0,
    }
    await runner._on_tool(board["sandbox_id"], "ask_user", {"question": "Which?"}, result)
    assert result["question_seq"] > 0
    tool_messages = [
        data for event_type, data in events if event_type == "agent.message"
    ]
    assert tool_messages, "tool row must be published as agent.message"
    message = tool_messages[0]["message"]
    assert message["role"] == "tool"
    assert message["tool_name"] == "ask_user"
    assert message["session_id"] == board["sandbox_id"]
    assert message["tool_result"]["options"] == ["A", "B"]
    assert message["tool_result"]["question_seq"] == result["question_seq"]
    assert isinstance(message["id"], int) and message["id"] > 0


# ── regression tests for the 2026-12-22 bug-hunt fixes ──────────────────────


def test_new_project_phrase_still_schedules_project_creation():
    from calliope.agent.runtime.main_agent import _wants_project

    assert _wants_project("new project about a cat detective")
    assert _wants_project("new film about space pirates")
    plans = schedule("new film about space pirates")
    assert [p.grant for p in plans][:2] == ["story", "script"]
    assert plans[0].required_tool == "generate_story"


def test_conversation_context_keeps_mid_turn_steering(board):
    sid = board["sandbox_id"]
    session_log.append_event(sid, "user/message", {"content": "make a beach image"})
    session_log.append_event(sid, "assistant/message", {"content": "Review the prompt, then press Generate."})
    session_log.append_event(sid, "steering/message", {"content": "actually a sunset"})
    session_log.append_event(sid, "user/message", {"content": "so?"})
    ctx = session_log.conversation_context(sid, current_goal="so?")
    assert "actually a sunset" in ctx
    assert "User: so?" not in ctx


def test_confirmed_review_is_marked_consumed_for_reloads(board):
    sid = board["sandbox_id"]
    result = {
        "ok": True,
        "awaiting_review": True,
        "review": {
            "kind": "canvas",
            "items": [{"id": 1, "entity": "canvas_node"}, {"id": 2, "entity": "canvas_node"}],
        },
    }
    session_log.append_event(sid, "tool/result", {"tool_name": "run_canvas_node", "tool_result": result})
    rows = session_log.derive_chat_rows(session_log.read_events(sid))
    assert rows[-1]["tool_result"]["awaiting_review"] is True
    session_log.append_event(
        sid,
        session_log.REVIEW_CONFIRMED,
        {"kind": "canvas", "keys": ["canvas_node:1", "canvas_node:2"]},
    )
    rows = session_log.derive_chat_rows(session_log.read_events(sid))
    assert rows[-1]["tool_result"]["awaiting_review"] is False
    assert rows[-1]["tool_result"]["confirmed"] is True


def test_worker_settles_canvas_node_status(board):
    from calliope.queue.worker import _settle_canvas_node

    conn = get_db(settings.db_path)
    try:
        cur = conn.execute(
            "INSERT INTO canvas (agent_session_id, title) VALUES (?, 'Sandbox')",
            (board["sandbox_id"],),
        )
        canvas_id = int(cur.lastrowid)
        cur = conn.execute(
            "INSERT INTO canvas_node (canvas_id, type, title, status, job_id) "
            "VALUES (?, 'workflow', 'Card', 'pending', 7)",
            (canvas_id,),
        )
        node_id = int(cur.lastrowid)
        conn.commit()
    finally:
        conn.close()
    _settle_canvas_node(7, "done")
    conn = get_db(settings.db_path)
    try:
        row = conn.execute("SELECT status FROM canvas_node WHERE id = ?", (node_id,)).fetchone()
        assert row["status"] == "done"
    finally:
        conn.close()
