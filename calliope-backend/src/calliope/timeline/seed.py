"""Seed a project's timeline from its rendered clips.

The seed IS the legacy auto-stitch expressed as an editable cut: clips in
playback order, a crossfade on every join except an H3 motion-context
continuation (a hard cut — see ``export.runner.join_cuts``), clip audio kept.
A project that never opens the editor therefore exports exactly as before.

Durations come in two flavours. The editor's first load seeds the PLANNED
``clips.duration_sec`` (fast, no ffprobe) and lets the duration reconciler
correct untouched clips from the probe; the export of a never-saved cut seeds
the REAL lengths (``probe_clip_durations`` → ``real_durations``), because the
legacy stitch always played every clip in full — a planned 4 s on a 6.3 s
render must not truncate the film.

Ported from nexu-io/opentv ``timelineUtils.ts::buildInitialTimelineFromCanvas``
(Apache-2.0), re-pointed at Calliope's clips table.
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from calliope import config
from calliope.db import get_db
from calliope.export.runner import XFADE_SEC, join_cuts
from calliope.timeline.models import DEFAULT_FPS, MIN_CLIP_DURATION_SEC, EditorTimelineState
from calliope.timeline.render import probe_media

# Script dialogue is written ``SPEAKER: line`` (optionally ``SPEAKER (beat):``);
# a subtitle shows the line.
_SPEAKER_PREFIX = re.compile(
    r"^\s*\**[A-Z][A-Z0-9 _.'\-]{0,40}(?:\s*\([^)\n]{0,60}\))?\**\s*:\s*"
)
_CUE_GAP_SEC = 0.05
_MIN_CUE_SEC = 0.3
_DEFAULT_CLIP_SEC = 5.0


def _round3(value: float) -> float:
    return round(value * 1000) / 1000


def clip_dialog_lines(clip: dict[str, Any]) -> list[str]:
    """The lines a clip performs: its scene's dialogue indexed by
    ``dialog_lines_covered`` (1-based), without the ``SPEAKER:`` prefix.

    ``dialog_lines_covered`` arrives as a JSON array string from SQLite — never
    index it before parsing (same rule as ``video_agent._clip_dialog``).
    """
    covered = clip.get("dialog_lines_covered")
    if not covered:
        return []
    if isinstance(covered, str):
        try:
            covered = json.loads(covered)
        except (json.JSONDecodeError, TypeError):
            return []
    if not isinstance(covered, list):
        return []
    lines = [ln.strip() for ln in (clip.get("dialog") or "").splitlines() if ln.strip()]
    out: list[str] = []
    for index in covered:
        if not isinstance(index, int) or not 1 <= index <= len(lines):
            continue
        raw = lines[index - 1]
        text = _SPEAKER_PREFIX.sub("", raw, count=1).strip() or raw
        if text and text not in out:
            out.append(text)
    return out


def dialogue_cues(
    clip_id: int, lines: list[str], start_sec: float, duration_sec: float
) -> list[dict[str, Any]]:
    """Spread a clip's lines evenly across its duration, as subtitle cues."""
    if not lines or duration_sec <= 0:
        return []
    slot = duration_sec / len(lines)
    cues: list[dict[str, Any]] = []
    for i, text in enumerate(lines):
        start = start_sec + i * slot
        end = min(start_sec + duration_sec, start + slot)
        cues.append(
            {
                "id": f"sub-clip{clip_id}-{i + 1}",
                "startSec": _round3(start),
                "endSec": _round3(max(start + _MIN_CUE_SEC, end - _CUE_GAP_SEC)),
                "text": text,
            }
        )
    return cues


def seed_timeline(
    project_id: int, real_durations: dict[int, float] | None = None
) -> dict[str, Any]:
    """The auto-stitch as an ``EditorTimelineState`` document (a plain dict).

    ``real_durations`` maps a clip id to its probed length in seconds; those
    clips take the real length and record ``sourceDurationSec``. Every other
    clip falls back to its planned ``clips.duration_sec``."""
    real = real_durations or {}
    conn = get_db(config.settings.db_path)
    try:
        rows = [
            dict(r)
            for r in conn.execute(
                """
                SELECT c.id, c.scene_id, c.order_index, c.duration_sec, c.clip_path,
                       c.video_settings_json, c.dialog_lines_covered,
                       s.heading, s.order_index AS scene_order_index, s.dialog
                FROM clips c JOIN scenes s ON s.id = c.scene_id
                WHERE c.project_id = ? AND c.clip_path IS NOT NULL
                ORDER BY s.order_index, s.id, c.order_index, c.id
                """,
                (project_id,),
            ).fetchall()
        ]
        per_scene = {
            r["scene_id"]: int(r["n"])
            for r in conn.execute(
                "SELECT scene_id, COUNT(*) AS n FROM clips WHERE project_id = ? GROUP BY scene_id",
                (project_id,),
            ).fetchall()
        }
    finally:
        conn.close()

    # Per join (clip k-1 → k): True = hard cut at a motion-context continuation.
    cuts = join_cuts(rows)
    clips: list[dict[str, Any]] = []
    subtitles: list[dict[str, Any]] = []
    cursor = 0.0
    for k, row in enumerate(rows):
        planned = float(row.get("duration_sec") or _DEFAULT_CLIP_SEC)
        probed = real.get(int(row["id"]))
        duration = _round3(max(MIN_CLIP_DURATION_SEC, probed or planned))
        heading = (row.get("heading") or f"Scene {row['scene_order_index']}").strip()
        # "#3" for a scene's only clip, "#3.2" for shot 2 of 3+ (queue labels).
        ref = (
            f"#{row['scene_order_index']}.{row['order_index']}"
            if per_scene.get(row["scene_id"], 1) > 1
            else f"#{row['scene_order_index']}"
        )
        clips.append(
            {
                "id": f"clip-{row['id']}",
                "label": f"{ref} · {heading}",
                "track": "video",
                "assetPath": row["clip_path"],
                "kind": "video",
                "startSec": _round3(cursor),
                "durationSec": duration,
                "sourceDurationSec": _round3(probed) if probed else None,
                "trimStartSec": 0,
                "trimEndSec": duration,
                "speed": 1,
                "volume": 1,
                "muted": False,
                "brightness": 0,
                "contrast": 1,
                "saturation": 1,
                "filterPreset": "none",
                "transitionIn": "none" if k == 0 or cuts[k - 1] else "fade",
                "transitionDurationSec": XFADE_SEC,
                "clipId": row["id"],
            }
        )
        subtitles.extend(
            dialogue_cues(int(row["id"]), clip_dialog_lines(row), cursor, duration)
        )
        cursor = _round3(cursor + duration)

    doc = EditorTimelineState.model_validate(
        {
            "aspectRatio": "16:9",
            "fps": DEFAULT_FPS,
            "resolution": "1080p",
            "clips": clips,
            "subtitles": subtitles,
            # Script dialogue ships as a selectable soft track + .srt sidecar,
            # not burned into the picture; burning turns on only when the user
            # adds or imports cues in the editor (opentv's rule).
            "burnSubtitles": False,
            "softSubtitles": True,
            "keepClipAudio": True,
        }
        )
    # Optional fields are ABSENT, never null: the web editor's types are
    # `field?: number` and its duration reconciler tests `=== undefined` — a
    # `"sourceDurationSec": null` reads as a known, mismatched source length.
    return doc.model_dump(exclude_none=True)


async def probe_clip_durations(project_id: int) -> dict[int, float]:
    """ffprobe every rendered clip of a project: ``{clip id: seconds}``.

    A clip whose file cannot be probed is absent (the seed then keeps its
    planned length for it instead of failing the whole export)."""
    conn = get_db(config.settings.db_path)
    try:
        rows = conn.execute(
            "SELECT id, clip_path FROM clips WHERE project_id = ? AND clip_path IS NOT NULL",
            (project_id,),
        ).fetchall()
    finally:
        conn.close()

    async def one(clip_id: int, path: str) -> tuple[int, float | None]:
        try:
            info = await probe_media(path)
        except RuntimeError:
            return clip_id, None
        return clip_id, (float(info["durationSec"]) if info.get("durationSec") else None)

    probed = await asyncio.gather(*(one(int(r["id"]), r["clip_path"]) for r in rows))
    return {clip_id: seconds for clip_id, seconds in probed if seconds}
