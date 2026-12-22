"""Workflow input resolution: canonical roles, legacy/odd tags (Krea 2 style),
canvas node creation and review commit with real-world schemas."""
from __future__ import annotations

import asyncio
import json

import pytest

from calliope.agent.capabilities import catalog
from calliope.agent.capabilities.review import commit_review
from calliope.comfyui.input_map import (
    prompt_input,
    prompt_node_id,
    resolve_input_values,
    workflow_inputs,
)
from calliope.config import settings
from calliope.db import get_db, migrate_db

# The real Krea 2 - t2i_2pass_API shape: a textarea tagged "(input:image)
# Input Image" (actually the prompt) and two "(input:int)" primitives labeled
# Width / Height.
KREA_SCHEMA = [
    {"nodeId": "27", "label": "Input Image", "role": "image", "kind": "textarea", "defaultValue": "old prompt", "required": True},
    {"nodeId": "40", "label": "Width", "role": "int", "kind": "number", "defaultValue": 1280, "required": True},
    {"nodeId": "41", "label": "Height", "role": "int", "kind": "number", "defaultValue": 720, "required": True},
]
KREA_WORKFLOW = {
    "27": {"class_type": "PrimitiveStringMultiline", "inputs": {"value": "old prompt"}, "_meta": {"title": "(input:image) Input Image"}},
    "40": {"class_type": "PrimitiveInt", "inputs": {"value": 1280}, "_meta": {"title": "(input:int) Width"}},
    "41": {"class_type": "PrimitiveInt", "inputs": {"value": 720}, "_meta": {"title": "(input:int) Height"}},
    "6": {"class_type": "EmptyLatentImage", "inputs": {"width": 1280, "height": 720}, "_meta": {"title": "Empty Latent Image"}},
}

CANONICAL_SCHEMA = [
    {"nodeId": "10", "label": "Main Prompt", "role": "prompt", "kind": "textarea", "defaultValue": ""},
    {"nodeId": "11", "label": "W", "role": "width", "kind": "number", "defaultValue": 1024},
    {"nodeId": "12", "label": "H", "role": "height", "kind": "number", "defaultValue": 1024},
]


def test_krea_prompt_slot_falls_back_to_the_text_input():
    inputs = workflow_inputs(KREA_WORKFLOW, KREA_SCHEMA)
    assert prompt_node_id(inputs) == "27"
    assert prompt_input(inputs)["label"] == "Input Image"


def test_krea_width_height_resolve_by_label_when_role_is_int():
    inputs = workflow_inputs(KREA_WORKFLOW, KREA_SCHEMA)
    resolved = resolve_input_values(
        inputs,
        {"prompt": "beach at sunset", "width": 720, "height": 720, "bogus_key": 1},
        set(KREA_WORKFLOW),
    )
    assert resolved == {"27": "beach at sunset", "40": 720, "41": 720}
    # Explicit node ids pass through untouched.
    assert resolve_input_values(inputs, {"6": {"width": 64}}, set(KREA_WORKFLOW)) == {
        "6": {"width": 64}
    }


def test_canonical_roles_win_and_parsing_fallback_works():
    workflow = {
        "10": {"class_type": "CLIPTextEncode", "inputs": {"text": ""}, "_meta": {"title": "Main Prompt (Input:prompt)"}},
        "11": {"class_type": "EmptyLatentImage", "inputs": {"width": 1}, "_meta": {"title": "W (Input:width)"}},
    }
    inputs = workflow_inputs(workflow, None)  # no stored schema → parse titles
    assert prompt_node_id(inputs) == "10"
    assert resolve_input_values(inputs, {"prompt": "hi", "width": 512}) == {
        "10": "hi",
        "11": 512,
    }


@pytest.fixture
def board(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "assets_dir", tmp_path / "assets")
    asyncio.run(migrate_db(settings.db_path))
    conn = get_db(settings.db_path)
    try:
        cur = conn.execute(
            "INSERT INTO workflows (name, kind, workflow_json, input_schema, is_enabled) "
            "VALUES ('Krea 2 - t2i_2pass_API', 'image', ?, ?, 1)",
            (json.dumps(KREA_WORKFLOW), json.dumps(KREA_SCHEMA)),
        )
        workflow_id = int(cur.lastrowid)
        cur = conn.execute(
            "INSERT INTO agent_sessions (title, status, origin) VALUES ('Sandbox', 'idle', 'chat')"
        )
        session_id = int(cur.lastrowid)
        conn.commit()
    finally:
        conn.close()
    return {"workflow_id": workflow_id, "session_id": session_id}


def test_create_canvas_node_resolves_krea_inputs_to_node_ids(board):
    created = asyncio.run(
        catalog.execute(
            "create_canvas_node",
            {
                "type": "workflow",
                "title": "Beach",
                "workflow_id": board["workflow_id"],
                "prompt": "beach at sunset",
                "input_values": {"width": 720, "height": 720},
            },
            None,
            board["session_id"],
        )
    )
    assert created["ok"] is True
    assert created["input_values"] == {"27": "beach at sunset", "40": 720, "41": 720}
    conn = get_db(settings.db_path)
    try:
        row = conn.execute(
            "SELECT input_values_json FROM canvas_node WHERE id = ?", (created["node_id"],)
        ).fetchone()
    finally:
        conn.close()
    assert json.loads(row["input_values_json"]) == created["input_values"]


def test_list_workflows_reports_semantic_inputs(board):
    listed = asyncio.run(catalog.execute("list_workflows", {}, None, board["session_id"]))
    wf = next(w for w in listed["workflows"] if w["id"] == board["workflow_id"])
    assert wf["prompt_node_id"] == "27"
    assert [(i["role"], i["node_id"]) for i in wf["inputs"]] == [
        ("prompt", "27"),
        ("width", "40"),
        ("height", "41"),
    ]


@pytest.mark.asyncio
async def test_review_commit_resolves_legacy_literal_keys_and_queues(board):
    # A card stored the way the old tool wrote it: literal "prompt"/"height"
    # keys instead of node ids (the observed live failure).
    created = await catalog.execute(
        "create_canvas_node",
        {"type": "workflow", "title": "Beach", "workflow_id": board["workflow_id"]},
        None,
        board["session_id"],
    )
    node_id = created["node_id"]
    conn = get_db(settings.db_path)
    try:
        conn.execute(
            "UPDATE canvas_node SET input_values_json = ? WHERE id = ?",
            (json.dumps({"prompt": "old", "height": 720}), node_id),
        )
        conn.commit()
    finally:
        conn.close()
    result = await commit_review(
        None,
        board["session_id"],
        "canvas",
        [{"id": node_id, "entity": "canvas_node", "prompt": "reviewed prompt"}],
    )
    assert result["ok"] is True and len(result["jobs"]) == 1
    conn = get_db(settings.db_path)
    try:
        job = conn.execute("SELECT * FROM jobs WHERE id = ?", (result["jobs"][0]["id"],)).fetchone()
        node_row = conn.execute(
            "SELECT status, job_id FROM canvas_node WHERE id = ?", (node_id,)
        ).fetchone()
    finally:
        conn.close()
    payload = json.loads(job["payload_json"])
    assert payload["prompt"] == "reviewed prompt"
    assert payload["input_values"]["27"] == "reviewed prompt"
    assert payload["input_values"]["41"] == 720
    # No literal semantic keys survive into the ComfyUI payload.
    assert "prompt" not in payload["input_values"] and "height" not in payload["input_values"]
    assert node_row["status"] == "pending" and int(node_row["job_id"]) == int(job["id"])


@pytest.mark.asyncio
async def test_commit_review_explains_nothing_to_generate(board):
    # A text card in the batch cannot be queued; the error names why.
    created = await catalog.execute(
        "create_canvas_node", {"type": "text", "title": "note"}, None, board["session_id"]
    )
    result = await commit_review(
        None,
        board["session_id"],
        "canvas",
        [{"id": created["node_id"], "entity": "canvas_node", "prompt": "hi"}],
    )
    assert result["ok"] is False
    assert "Nothing to generate" in result["error"]
    assert "not a workflow card" in result["error"]
