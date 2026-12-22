"""Map semantic input names (prompt, width, height, …) onto a workflow's slots.

The workflow's stored ``input_schema`` (or ``parse_dynamic_inputs`` when no
schema was saved) is the source of truth. Canonical role tags win; legacy or
odd workflow tags — e.g. a textarea titled ``(input:image) Input Image`` and
two ``(input:int)`` nodes labeled Width/Height (Krea 2 - t2i_2pass_API) — are
matched by kind + label so the agent's canvas tools, the review commit and the
manual Regenerate/run endpoints agree with what the user sees in the form.
"""
from __future__ import annotations

import json
import re
from typing import Any

from calliope.comfyui.parser import parse_dynamic_inputs
from calliope.comfyui.roles import normalize_input_role

_TEXT_KINDS = ("text", "textarea", "string", "prompt")

# Semantic key → accepted key spellings (lowercase).
_KEY_ALIASES: dict[str, frozenset[str]] = {
    "prompt": frozenset({"prompt", "positive", "text"}),
    "negative": frozenset({"negative", "neg"}),
    "width": frozenset({"width", "w"}),
    "height": frozenset({"height", "h"}),
    "seed": frozenset({"seed"}),
    "duration": frozenset({"duration", "dur", "length", "seconds"}),
    "character": frozenset({"character", "char", "portrait", "sheet", "face", "ref"}),
    "location": frozenset({"location", "loc", "environment", "env", "background", "scene"}),
    "image": frozenset({"image", "img"}),
    "video": frozenset({"video", "vid"}),
    "audio": frozenset({"audio", "sound", "sfx"}),
}

# Semantic name → label fragments used when a workflow's role tags are
# non-canonical (e.g. both Width and Height tagged "(input:int)").
_LABEL_KEYS: dict[str, tuple[str, ...]] = {
    "width": ("width",),
    "height": ("height",),
    "seed": ("seed",),
    "duration": ("duration", "second", "length"),
    "negative": ("negative", "neg"),
}


def workflow_inputs(workflow_json: Any, input_schema: Any = None) -> list[dict[str, Any]]:
    """The workflow's dynamic input slots (stored schema first, then parse)."""
    schema = input_schema
    if isinstance(schema, str):
        try:
            schema = json.loads(schema)
        except json.JSONDecodeError:
            schema = None
    if (
        isinstance(schema, list)
        and schema
        and all(isinstance(item, dict) and item.get("nodeId") is not None for item in schema)
    ):
        return [dict(item) for item in schema]
    nodes = workflow_json
    if isinstance(nodes, str):
        try:
            nodes = json.loads(nodes or "{}")
        except json.JSONDecodeError:
            nodes = {}
    if isinstance(nodes, dict) and nodes:
        return parse_dynamic_inputs(nodes)
    return []


def _label(item: dict[str, Any]) -> str:
    return str(item.get("label") or "").lower()


def _is_text(item: dict[str, Any]) -> bool:
    return str(item.get("kind") or "").lower() in _TEXT_KINDS


def prompt_input(inputs: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The slot that receives the prompt text.

    Order: canonical ``prompt`` role → untagged legacy text input → any
    non-negative text input (covers a textarea tagged with the ``image`` role
    whose label is "Input Image", as in Krea 2 - t2i_2pass_API)."""
    for item in inputs:
        if normalize_input_role(item.get("role")) == "prompt":
            return item
    untagged = [item for item in inputs if not item.get("role") and _is_text(item)]
    for item in untagged:
        if "neg" in _label(item):
            continue
        if any(key in _label(item) for key in ("prompt", "positive", "text")):
            return item
    for item in untagged:
        if "neg" not in _label(item):
            return item
    for item in inputs:
        if normalize_input_role(item.get("role")) == "negative":
            continue
        if _is_text(item):
            return item
    return None


def prompt_node_id(inputs: list[dict[str, Any]]) -> str | None:
    target = prompt_input(inputs)
    return str(target["nodeId"]) if target is not None else None


def resolve_input(inputs: list[dict[str, Any]], key: str) -> dict[str, Any] | None:
    """Find the slot a semantic key (role name or node id) names."""
    name = str(key).strip().lower()
    if not name:
        return None
    for canonical, aliases in _KEY_ALIASES.items():
        if name not in aliases:
            continue
        if canonical == "prompt":
            return prompt_input(inputs)
        for item in inputs:
            if normalize_input_role(item.get("role")) == canonical:
                return item
        for fragment in _LABEL_KEYS.get(canonical, (canonical,)):
            for item in inputs:
                if fragment in _label(item):
                    return item
        return None
    # An explicit role name as stored (e.g. "int", "float", "image").
    for item in inputs:
        if normalize_input_role(item.get("role")) == name:
            return item
    # An explicit node id.
    for item in inputs:
        if str(item.get("nodeId")) == str(key):
            return item
    return None


def resolve_input_values(
    inputs: list[dict[str, Any]],
    raw: Any,
    node_ids: Any = None,
) -> dict[str, Any]:
    """Resolve a role/named dict onto node-id keys.

    Keys that already are a workflow node id pass through untouched; semantic
    names (prompt, width, height, …) map onto their slot; anything else is
    dropped (it would never reach a ComfyUI node)."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return {}
    if not isinstance(raw, dict):
        return {}
    known_ids = {str(item.get("nodeId")) for item in inputs}
    for node_id in node_ids or ():
        known_ids.add(str(node_id))
    out: dict[str, Any] = {}
    for key, value in raw.items():
        text = str(key)
        if text in known_ids:
            out[text] = value
            continue
        target = resolve_input(inputs, text)
        if target is not None:
            out[str(target["nodeId"])] = value
    return out


def workflow_node_ids(workflow_json: Any) -> set[str]:
    """Every ComfyUI node id in the workflow (values may target any node)."""
    nodes = workflow_json
    if isinstance(nodes, str):
        try:
            nodes = json.loads(nodes or "{}")
        except json.JSONDecodeError:
            nodes = {}
    if not isinstance(nodes, dict):
        return set()
    return {str(key) for key in nodes if re.fullmatch(r"[\w:-]+", str(key))}
