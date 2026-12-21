"""Project timeline (the video editor's cut): read, save, reset, batch probe."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import ValidationError

from calliope import config
from calliope.db import get_db
from calliope.models.schemas import TimelineProbeRequest, TimelineSaveRequest
from calliope.timeline import store as timeline_store
from calliope.timeline.models import EditorTimelineState
from calliope.timeline.render import probe_media
from calliope.timeline.seed import seed_timeline

router = APIRouter()


def _require_project(project_id: int) -> None:
    conn = get_db(config.settings.db_path)
    try:
        if not conn.execute("SELECT id FROM projects WHERE id = ?", (project_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Project not found")
    finally:
        conn.close()


def _validate(doc: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize a timeline document (422 with the first error's
    location — a bare "validation error" is useless in an autosave retry).

    Optional fields are stored ABSENT, never as null: the web editor's types
    are `field?: number` and it tests `=== undefined` (same rule as the seed)."""
    try:
        return EditorTimelineState.model_validate(doc).model_dump(exclude_none=True)
    except ValidationError as exc:
        errors = exc.errors()
        first = errors[0] if errors else {}
        loc = ".".join(str(part) for part in first.get("loc", ()))
        msg = str(first.get("msg", "")).removeprefix("Value error, ")
        more = f" (+{len(errors) - 1} more)" if len(errors) > 1 else ""
        raise HTTPException(
            status_code=422, detail=f"Invalid timeline — {loc or 'document'}: {msg}{more}"
        ) from exc


def _resolve_in_assets(path: str) -> Path:
    """Editor media must live under assets_dir: /api/file refuses anything
    else, and the renderer must never read an arbitrary client-supplied path."""
    try:
        target = Path(path).resolve()
        target.relative_to(Path(config.settings.assets_dir).resolve())
    except (ValueError, OSError) as exc:
        raise HTTPException(
            status_code=422, detail=f"Media path is outside the assets directory: {path}"
        ) from exc
    return target


@router.get("/{project_id}/timeline")
async def get_timeline(project_id: int) -> dict[str, Any]:
    """The saved cut, or the auto-seed (legacy stitch as a cut) with
    ``persisted: false`` for a project that never opened the editor."""
    _require_project(project_id)
    saved = timeline_store.load_timeline(project_id)
    if saved is None:
        return {"timeline": seed_timeline(project_id), "updated_at": None, "persisted": False}
    return {
        "timeline": saved["timeline"],
        "updated_at": saved["updated_at"],
        "persisted": True,
    }


@router.put("/{project_id}/timeline")
async def put_timeline(project_id: int, payload: TimelineSaveRequest) -> dict[str, Any]:
    """Save the whole document. ``base_updated_at`` is the token the client last
    received; a mismatch means another tab (or a reset) wrote in between."""
    _require_project(project_id)
    doc = _validate(payload.timeline)
    for clip in doc["clips"]:
        _resolve_in_assets(clip["assetPath"])

    current = timeline_store.load_timeline(project_id)
    base = payload.base_updated_at
    if base is not None and (current is None or base != current["updated_at"]):
        raise HTTPException(
            status_code=409,
            detail={
                "code": "stale_timeline",
                "message": "The timeline changed on the server (another tab or a reset). "
                "Reload and retry.",
                "updated_at": current["updated_at"] if current else None,
            },
        )
    updated_at = timeline_store.save_timeline(project_id, doc)
    return {"ok": True, "updated_at": updated_at, "timeline": doc}


@router.delete("/{project_id}/timeline")
async def reset_timeline(project_id: int) -> dict[str, Any]:
    """Drop the saved cut; the project goes back to exporting the auto-seed."""
    _require_project(project_id)
    deleted = timeline_store.delete_timeline(project_id)
    return {
        "ok": True,
        "deleted": deleted,
        "timeline": seed_timeline(project_id),
        "updated_at": None,
        "persisted": False,
    }


@router.post("/{project_id}/timeline/probe")
async def probe_timeline_media(project_id: int, payload: TimelineProbeRequest) -> dict[str, Any]:
    """Batch ffprobe — the editor corrects placeholder durations and preflights
    missing sources in one round trip instead of one request per clip."""
    _require_project(project_id)
    media: dict[str, Any] = {}
    for raw in payload.paths:
        try:
            target = _resolve_in_assets(raw)
        except HTTPException:
            media[raw] = {"exists": False}
            continue
        if not target.is_file():
            media[raw] = {"exists": False}
            continue
        try:
            info = await probe_media(target)
        except RuntimeError as exc:
            media[raw] = {"exists": True, "error": str(exc)}
            continue
        media[raw] = {"exists": True, **info}
    return {"media": media}
