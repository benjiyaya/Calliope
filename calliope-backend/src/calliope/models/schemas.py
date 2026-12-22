from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field


class ProjectCreate(BaseModel):
    """`name` is accepted as an alias for `title` — LLM agents and external API
    clients very often emit `name` for the required project title field and get
    an opaque 422 otherwise."""

    model_config = ConfigDict(populate_by_name=True)

    title: str = Field(..., min_length=1, max_length=200, validation_alias=AliasChoices("title", "name"))
    idea: str | None = None
    genre: str | None = None
    tone: str | None = None
    target_duration: str | None = None


class ProjectUpdate(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    title: str | None = Field(
        None, min_length=1, max_length=200, validation_alias=AliasChoices("title", "name")
    )
    idea: str | None = None
    genre: str | None = None
    tone: str | None = None
    target_duration: str | None = None
    cover_path: str | None = None
    status: str | None = None


class ProjectStats(BaseModel):
    scene_count: int
    character_count: int
    asset_ready_count: int
    asset_total_count: int


class Project(BaseModel):
    id: int
    title: str
    # `idea` is the full source text and is present only on the single-project
    # response. It defaults to None so the *list* response can omit it -- a list
    # of projects must not ship every novel to the browser on each page load.
    idea: str | None = None
    idea_preview: str | None = None
    genre: str | None
    tone: str | None
    target_duration: str | None
    cover_path: str | None = None
    status: str
    # "builtin" = the in-app generators own the content. "external" = it was
    # authored outside Calliope (calliope-cli), so the web UI hides the buttons
    # that would overwrite it. Defaults to the column's own default so a
    # response that forgot to select it is still valid.
    ingest_mode: str = "builtin"
    created_at: datetime
    updated_at: datetime
    stats: ProjectStats | None = None

    model_config = ConfigDict(from_attributes=True)


class ProjectList(BaseModel):
    projects: list[Project]


class ProjectStats(BaseModel):
    scene_count: int = 0
    character_count: int = 0
    asset_ready_count: int = 0
    asset_total_count: int = 0


class BeatCreate(BaseModel):
    order_index: int = 0
    title: str = Field(..., min_length=1)
    description: str | None = None


class BeatUpdate(BaseModel):
    order_index: int | None = None
    title: str | None = None
    description: str | None = None


class CharacterCreate(BaseModel):
    name: str = Field(..., min_length=1)
    role: str | None = None
    age: str | None = None
    appearance: str | None = None
    personality: str | None = None
    consistency_prompt: str | None = None


class CharacterUpdate(BaseModel):
    name: str | None = None
    role: str | None = None
    age: str | None = None
    appearance: str | None = None
    personality: str | None = None
    consistency_prompt: str | None = None
    portrait_path: str | None = None
    sheet_path: str | None = None


class LocationCreate(BaseModel):
    name: str = Field(..., min_length=1)
    description: str | None = None
    consistency_prompt: str | None = None


class LocationUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    consistency_prompt: str | None = None
    reference_image_path: str | None = None


class ItemCreate(BaseModel):
    name: str = Field(..., min_length=1)
    description: str | None = None
    consistency_prompt: str | None = None


class ItemUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    consistency_prompt: str | None = None
    reference_image_path: str | None = None


class SceneCreate(BaseModel):
    order_index: int = 0
    heading: str | None = None
    action: str | None = None
    dialog: str | None = None
    duration_sec: int | None = None
    workflow_id: int | None = None
    env_image_path: str | None = None
    beat_id: int | None = None
    character_ids: list[int] = Field(default_factory=list)
    location_id: int | None = None
    item_ids: list[int] = Field(default_factory=list)


class SceneUpdate(BaseModel):
    order_index: int | None = None
    heading: str | None = None
    action: str | None = None
    dialog: str | None = None
    duration_sec: int | None = None
    workflow_id: int | None = None
    env_image_path: str | None = None
    beat_id: int | None = None
    character_ids: list[int] | None = None
    location_id: int | None = None
    item_ids: list[int] | None = None
    video_path: str | None = None
    # Persisted video-stage setup: form input_values, prompt draft + metadata.
    # Serialized into scenes.video_settings_json.
    video_settings: dict[str, Any] | None = None


class SceneReorder(BaseModel):
    scene_ids: list[int]


class ClipCreate(BaseModel):
    order_index: int | None = None  # default: append at end of the scene
    description: str | None = None
    shot_size: str | None = None
    dialog_lines_covered: list[int] | None = None
    duration_sec: int | None = None
    workflow_id: int | None = None
    video_settings: dict[str, Any] | None = None


class ClipUpdate(BaseModel):
    order_index: int | None = None
    description: str | None = None
    shot_size: str | None = None
    dialog_lines_covered: list[int] | None = None
    duration_sec: int | None = None
    workflow_id: int | None = None
    clip_path: str | None = None
    video_settings: dict[str, Any] | None = None


class ClipReorder(BaseModel):
    clip_ids: list[int]


class ExpandClipsRequest(BaseModel):
    scene_ids: list[int] | None = None
    guidance: str | None = None
    clip_cap: int | None = None


class WorkflowCreate(BaseModel):
    name: str = Field(..., min_length=1)
    kind: Literal["image", "video"] = "image"
    workflow_json: dict[str, Any]
    description: str | None = None
    prompt_profile: Literal["prose", "minimax_h3_ref"] | None = None
    strict_mode: bool = True


class WorkflowUpdate(BaseModel):
    name: str | None = None
    kind: Literal["image", "video"] | None = None
    description: str | None = None
    prompt_profile: Literal["prose", "minimax_h3_ref"] | None = None
    is_enabled: bool | None = None
    strict_mode: bool | None = None
    workflow_json: dict[str, Any] | None = None


class WorkflowAnalyze(BaseModel):
    workflow_json: dict[str, Any]


class JobCreate(BaseModel):
    scene_id: int | None = None
    clip_id: int | None = None
    kind: str
    workflow_id: int | None = None
    input_values: dict[str, Any] | None = None
    character_id: int | None = None
    location_id: int | None = None


class GenerateAssetsRequest(BaseModel):
    character_ids: list[int] | None = None
    location_ids: list[int] | None = None
    item_ids: list[int] | None = None
    missing_only: bool = True
    workflow_id: int | None = None
    input_values: dict[str, Any] | None = None
    # For characters: which image slot to write. Default/UI is "sheet" only
    # (sheet includes face close-up). "portrait" remains for legacy queued jobs.
    asset_target: str | None = "sheet"
    # Optional one-shot prompt override (must still be user-visible text from the UI).
    prompt: str | None = None
    # Opt-in Comfy Router model. Empty keeps the local workflow path.
    router_model: str | None = None


class GenerateScenesRequest(BaseModel):
    replace: bool = True
    # When set (or inferred from existing scenes), regenerate must produce at least this many.
    scene_count: int | None = None


class GenerateVideosRequest(BaseModel):
    # Clip scoping is canonical; scene_ids expands to all clips of those scenes.
    scene_ids: list[int] | None = None
    clip_ids: list[int] | None = None
    workflow_id: int | None = None
    input_values: dict[str, Any] | None = None
    # Clip-id → confirmed prompt text (from the review modal). Wins over the
    # LLM rewrite and over any saved draft.
    prompts: dict[int, str] | None = None
    # Opt-in Comfy Router model. Empty keeps the local workflow path.
    router_model: str | None = None
    # Reference-to-video images for Router MiniMax H3, in picker order.
    # Each item is a local path or {"path", "name"}.
    router_images: list[Any] | None = None
    # Duration box on the Router form. Clip duration is used when this is omitted.
    duration_sec: float | None = None


class PreviewPromptRequest(BaseModel):
    scene_id: int | None = None
    clip_id: int | None = None
    workflow_id: int | None = None
    # Live Video-tab form values. Image and video slots here are the files the
    # H3 rewrite must describe; they win over the saved clip setup.
    input_values: dict[str, Any] | None = None
    # Skip a fresh saved draft and rewrite from the current references.
    force: bool = False


class BatchPromptRequest(BaseModel):
    """Compile many clips' H3 prompts up front. Queues no render.

    Leave ``clip_ids`` empty for the whole project (in playback order) — that is
    the "fill in the gaps" case. Pass one id to recompile a single shot.
    """

    clip_ids: list[int] | None = None
    workflow_id: int | None = None
    input_values: dict[str, Any] | None = None
    only_missing: bool = False
    save: bool = True
    # Default false: compile = the instant deterministic template. force=true
    # asks the LLM for a fresh rewrite per clip (slow — one call per clip).
    force: bool = False


class TimelineSaveRequest(BaseModel):
    """PUT the whole video-editor cut (opentv's EditorTimelineState document)."""

    timeline: dict[str, Any]
    # Server updated_at the client last saw. A mismatch means another tab (or
    # a reset) wrote in between → 409 and the client reloads.
    base_updated_at: str | None = None


class TimelineProbeRequest(BaseModel):
    """Batch ffprobe for the editor's duration reconciliation and preflight."""

    paths: list[str] = Field(default_factory=list, max_length=500)


class ExportFilmRequest(BaseModel):
    # "timeline" renders the saved edit (or its auto-seed); "auto" is the legacy
    # stitch over clips in playback order. None = timeline when a saved cut
    # exists, auto otherwise.
    source: Literal["timeline", "auto"] | None = None


class UpscaleRequest(BaseModel):
    """Native RTX VSR upscale of one video file (a standalone asset job)."""

    asset_path: str = Field(min_length=1, max_length=2000)
    # Scale relative to the source (default 2x), or explicit target dimensions
    # (one of them derives the other from the source aspect).
    scale: float | None = Field(default=None, gt=1.0, le=8.0)
    target_width: int | None = Field(default=None, ge=16, le=16384)
    target_height: int | None = Field(default=None, ge=16, le=16384)
    quality: Literal["low", "medium", "high", "ultra"] = "high"
    # High-bitrate mode for clean/AI sources (skips artifact suppression).
    clean_source: bool = False
    strength: float = Field(default=1.0, ge=0.0, le=1.0)
    clip_id: int | None = None
