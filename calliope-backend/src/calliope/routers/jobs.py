from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from calliope.agent.video_agent import (
    enqueue_video_jobs,
    preview_clip_prompt,
    rewrite_clip_prompts,
)
from calliope.comfyui.client import ComfyUIClient
from calliope.config import settings
from calliope.db import get_db
from calliope.events.bus import event_bus
from calliope.export.runner import kill_running
from calliope.models.schemas import (
    BatchPromptRequest,
    ExportFilmRequest,
    GenerateVideosRequest,
    JobCreate,
    PreviewPromptRequest,
    UpscaleRequest,
)
from calliope.queue.manager import queue_manager
from calliope.timeline import store as timeline_store

router = APIRouter()


def _job_public(job: dict[str, Any]) -> dict[str, Any]:
    out = dict(job)
    out["payload"] = json.loads(job.get("payload_json") or "{}")
    out["output_paths"] = json.loads(job.get("output_paths_json") or "[]")
    out.pop("payload_json", None)
    out.pop("output_paths_json", None)
    if job.get("kind") == "upscale" and job.get("status") == "running":
        from calliope.upscale.runner import progress_for

        live = progress_for(int(job["id"]))
        if live:
            out["progress"] = live
    return out


@router.get("")
async def list_jobs(
    project_id: int | None = None,
    status: str | None = None,
    limit: int = Query(100, ge=1, le=500),
) -> list[dict[str, Any]]:
    return [_job_public(j) for j in queue_manager.list_jobs(project_id, status, limit)]


@router.get("/queue-status")
async def queue_status() -> dict[str, Any]:
    return {"paused": queue_manager.paused}


@router.get("/upscale/capabilities")
async def upscale_capabilities(refresh: bool = False) -> dict[str, Any]:
    """Is the native RTX VSR path usable on this machine (nvidia-vfx + CuPy + GPU)?"""
    from calliope.upscale.engine import probe_capabilities

    return {"ok": True, **probe_capabilities(refresh=refresh)}


@router.post("/pause")
async def pause_queue() -> dict[str, Any]:
    queue_manager.paused = True
    return {"ok": True, "paused": True}


@router.post("/resume")
async def resume_queue() -> dict[str, Any]:
    queue_manager.paused = False
    return {"ok": True, "paused": False}


@router.post("/projects/{project_id}/generate-videos")
async def generate_videos(
    project_id: int, payload: GenerateVideosRequest | None = None
) -> dict[str, Any]:
    body = payload or GenerateVideosRequest()
    try:
        jobs = await enqueue_video_jobs(
            project_id,
            scene_ids=body.scene_ids,
            clip_ids=body.clip_ids,
            workflow_id=body.workflow_id,
            input_values_override=body.input_values,
            prompts=body.prompts,
            router_model=body.router_model,
            router_images=body.router_images,
            router_duration_sec=body.duration_sec,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "jobs": [_job_public(j) for j in jobs]}


@router.post("/projects/{project_id}/preview-prompt")
async def preview_prompt(project_id: int, payload: PreviewPromptRequest) -> dict[str, Any]:
    """HITL review step: the exact prompt a Generate would send, no enqueue."""
    clip_id = payload.clip_id
    if clip_id is None and payload.scene_id is None:
        raise HTTPException(status_code=400, detail="clip_id or scene_id required")
    if clip_id is None:
        # Legacy scene addressing resolves to the scene's default (first) clip.
        conn = get_db(settings.db_path)
        try:
            row = conn.execute(
                "SELECT id FROM clips WHERE scene_id = ? AND project_id = ? "
                "ORDER BY order_index, id LIMIT 1",
                (payload.scene_id, project_id),
            ).fetchone()
        finally:
            conn.close()
        if not row:
            raise HTTPException(status_code=404, detail="Scene has no clips")
        clip_id = int(row["id"])
    try:
        return await preview_clip_prompt(
            project_id,
            clip_id,
            workflow_id=payload.workflow_id,
            input_values=payload.input_values,
            force=payload.force,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/projects/{project_id}/batch-prompt")
async def batch_prompt(project_id: int, payload: BatchPromptRequest) -> dict[str, Any]:
    """Compile H3 prompts for many clips, queueing nothing.

    Answers "regenerate this one shot's prompt" (clip_ids=[id]) and "fill in the
    missing prompts" (no clip_ids, only_missing=True) with the same call. Runs
    every rewrite before any job row exists, so the LLM keeps the GPU to itself
    and a later generate-videos spends zero LLM calls on the saved drafts.
    """
    try:
        return await rewrite_clip_prompts(
            project_id,
            clip_ids=payload.clip_ids,
            only_missing=payload.only_missing,
            workflow_id=payload.workflow_id,
            input_values=payload.input_values,
            force=payload.force,
            save=payload.save,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/projects/{project_id}/export")
async def export_film(
    project_id: int, payload: ExportFilmRequest | None = None
) -> dict[str, Any]:
    body = payload or ExportFilmRequest()
    source = body.source or (
        "timeline" if timeline_store.load_timeline(project_id) is not None else "auto"
    )
    conn = get_db(settings.db_path)
    try:
        if source == "auto":
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM clips WHERE project_id = ? AND clip_path IS NOT NULL",
                (project_id,),
            ).fetchone()
            if not row or row["n"] == 0:
                raise HTTPException(
                    status_code=400,
                    detail="No clips to export — generate videos first",
                )
        # The timeline path checks its own video track inside the job (the
        # saved cut may hold images and audio the clips table knows nothing about).
        # Supersede leftover pending exports so a re-Export always starts fresh
        conn.execute(
            """
            UPDATE jobs SET status = 'failed', error = 'superseded by new export',
            completed_at = CURRENT_TIMESTAMP
            WHERE project_id = ? AND kind = 'export' AND status = 'pending'
            """,
            (project_id,),
        )
        # Commit BEFORE enqueue: queue_manager.enqueue writes on its own connection.
        conn.commit()
    finally:
        conn.close()
    job = queue_manager.enqueue(
        project_id=project_id, kind="export", payload={"source": source}
    )
    await event_bus.publish(
        "job.created",
        {
            "job_id": job["id"],
            "kind": "export",
            "message": "Export film",
            "project_id": project_id,
        },
    )
    return {"ok": True, "job": _job_public(job)}


@router.post("/projects/{project_id}/upscale")
async def upscale_video(project_id: int, payload: UpscaleRequest) -> dict[str, Any]:
    """Queue a native RTX VSR upscale job for one video file in the assets dir.

    Runs outside the film export: the result is a new MP4 asset that can
    replace a timeline clip or be added to the cut."""
    from calliope.upscale.engine import probe_capabilities

    caps = probe_capabilities()
    if not caps.get("available"):
        raise HTTPException(
            status_code=503,
            detail=caps.get("reason") or "RTX VSR is unavailable on this machine",
        )
    try:
        resolved = Path(payload.asset_path).resolve()
        resolved.relative_to(Path(settings.assets_dir).resolve())
    except (ValueError, OSError) as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Video path is outside the assets directory: {payload.asset_path}",
        ) from exc
    if not resolved.is_file():
        raise HTTPException(status_code=422, detail=f"Video file not found: {payload.asset_path}")

    conn = get_db(settings.db_path)
    try:
        if not conn.execute("SELECT id FROM projects WHERE id = ?", (project_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Project not found")
        # Supersede leftover pending upscales of the SAME source file so a
        # re-run always starts fresh (other files keep their queue entries).
        rows = conn.execute(
            "SELECT id, payload_json FROM jobs WHERE project_id = ? AND kind = 'upscale' "
            "AND status = 'pending'",
            (project_id,),
        ).fetchall()
        for row in rows:
            try:
                old_payload = json.loads(row["payload_json"] or "{}")
            except (json.JSONDecodeError, TypeError):
                old_payload = {}
            if old_payload.get("asset_path") == payload.asset_path:
                conn.execute(
                    "UPDATE jobs SET status = 'failed', error = 'superseded by new upscale', "
                    "completed_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (row["id"],),
                )
        conn.commit()
    finally:
        conn.close()

    job = queue_manager.enqueue(
        project_id=project_id,
        kind="upscale",
        clip_id=payload.clip_id,
        payload=payload.model_dump(exclude_none=True),
    )
    await event_bus.publish(
        "job.created",
        {
            "job_id": job["id"],
            "kind": "upscale",
            "message": "RTX VSR upscale",
            "project_id": project_id,
        },
    )
    return {"ok": True, "job": _job_public(job)}


@router.post("")
async def create_job(payload: JobCreate, project_id: int = Query(...)) -> dict[str, Any]:
    job = queue_manager.enqueue(
        project_id=project_id,
        kind=payload.kind,
        workflow_id=payload.workflow_id,
        scene_id=payload.scene_id,
        clip_id=payload.clip_id,
        payload={
            "input_values": payload.input_values or {},
            "character_id": payload.character_id,
            "location_id": payload.location_id,
        },
    )
    return _job_public(job)


@router.get("/{job_id}")
async def get_job(job_id: int) -> dict[str, Any]:
    job = queue_manager.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return _job_public(job)


@router.post("/{job_id}/retry")
async def retry_job(job_id: int) -> dict[str, Any]:
    job = queue_manager.retry(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return _job_public(job)


@router.post("/{job_id}/cancel")
async def cancel_job(job_id: int) -> dict[str, Any]:
    job = queue_manager.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not cancellable")
    ok = queue_manager.cancel(job_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Job not cancellable")
    if job["kind"] in ("export", "upscale"):
        # Export and upscale run local ffmpeg, not Comfy — kill the process instead.
        kill_running(job_id)
    else:
        client = ComfyUIClient()
        try:
            await client.interrupt()
        finally:
            await client.close()
    return {"ok": True}
