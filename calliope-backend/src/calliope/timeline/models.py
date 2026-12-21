"""Timeline document models.

The wire format is opentv's ``EditorTimelineState`` verbatim (camelCase keys),
so the web editor's TypeScript types round-trip without translation. The
document round-trips through the server mostly untouched: unknown fields are
kept (``extra="allow"``) so a client can stash presentation-only data
(thumbnails, source clip ids) that the renderer does not need.

Ported from nexu-io/opentv ``shared/types.ts`` (Apache-2.0).
"""

from __future__ import annotations

import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

EditorTrackKind = Literal["video", "audio-vo", "audio-bgm", "audio-sfx"]
EditorTransitionType = Literal[
    "none", "fade", "dissolve", "wipeleft", "wiperight", "slideleft"
]
EditorFilterPreset = Literal["none", "cinema", "noir", "warm", "cool", "vivid"]
EditorClipKind = Literal["video", "image", "audio"]
EditorAspectRatio = Literal["16:9", "9:16", "1:1", "4:3"]
EditorResolution = Literal["720p", "1080p"]
SubtitleStyleKind = Literal["classic", "cinema", "vivid"]

# Same limits the editor UI enforces (opentv timelineUtils.ts).
MIN_CLIP_DURATION_SEC = 0.2
MIN_SPEED = 0.5
MAX_SPEED = 2.0
DEFAULT_FPS = 24.0
MAX_FPS = 120.0

MAX_CLIPS = 500
MAX_SUBTITLES = 2000


class _Doc(BaseModel):
    model_config = ConfigDict(extra="allow")

    @field_validator("*", mode="before")
    @classmethod
    def _reject_non_finite(cls, value: Any) -> Any:
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError("must be a finite number")
        return value


class SubtitleCue(_Doc):
    id: str = Field(min_length=1, max_length=200)
    startSec: float = Field(0.0, ge=0)
    endSec: float = Field(0.0, ge=0)
    text: str = Field("", max_length=4000)
    style: SubtitleStyleKind | None = None

    @model_validator(mode="after")
    def _ordered(self) -> SubtitleCue:
        if self.endSec < self.startSec:
            raise ValueError(f"subtitle {self.id}: endSec is before startSec")
        return self


class EditorTimelineClip(_Doc):
    id: str = Field(min_length=1, max_length=200)
    label: str = Field("", max_length=300)
    track: EditorTrackKind = "video"
    assetPath: str = Field(min_length=1)
    kind: EditorClipKind = "video"
    startSec: float = Field(0.0, ge=0)
    durationSec: float = Field(5.0, gt=0)
    sourceDurationSec: float | None = Field(None, gt=0)
    trimStartSec: float | None = Field(None, ge=0)
    trimEndSec: float | None = Field(None, gt=0)
    speed: float | None = Field(None, gt=0, le=MAX_SPEED * 4)
    volume: float | None = Field(None, ge=0, le=4)
    muted: bool | None = None
    brightness: float | None = Field(None, ge=-1, le=1)
    contrast: float | None = Field(None, ge=0, le=3)
    saturation: float | None = Field(None, ge=0, le=3)
    filterPreset: EditorFilterPreset | None = None
    transitionIn: EditorTransitionType | None = None
    transitionDurationSec: float | None = Field(None, gt=0)

    @model_validator(mode="after")
    def _kinds_match(self) -> EditorTimelineClip:
        if self.kind == "audio" and self.track == "video":
            raise ValueError(f"clip {self.id}: an audio file cannot sit on the video track")
        if self.kind != "audio" and self.track != "video":
            raise ValueError(f"clip {self.id}: only audio files sit on audio tracks")
        return self


class EditorTimelineState(_Doc):
    aspectRatio: EditorAspectRatio = "16:9"
    fps: float = Field(24.0, gt=0, le=MAX_FPS)
    resolution: EditorResolution = "1080p"
    clips: list[EditorTimelineClip] = Field(default_factory=list, max_length=MAX_CLIPS)
    subtitles: list[SubtitleCue] = Field(default_factory=list, max_length=MAX_SUBTITLES)
    defaultSubtitleStyle: SubtitleStyleKind | None = None
    burnSubtitles: bool | None = None
    # Calliope addition: with burnSubtitles false, ship the cues as a selectable
    # soft track + .srt sidecar instead of dropping them. burn=true wins.
    softSubtitles: bool | None = None
    keepClipAudio: bool | None = None
    lastRenderedAssetPath: str | None = None

    def subtitle_mode(self) -> Literal["off", "soft", "burn"]:
        """How cues reach the export. opentv's default (both flags unset) is
        "burn when cues exist"; an explicit false on both hides them."""
        if not any((c.text or "").strip() for c in self.subtitles):
            return "off"
        if self.burnSubtitles is True:
            return "burn"
        if self.burnSubtitles is False:
            return "soft" if self.softSubtitles is True else "off"
        return "burn"

    def video_clips(self) -> list[EditorTimelineClip]:
        """Video-track clips in timeline order (the server never trusts the
        client's array order — opentv sorts the same way before stitching)."""
        return sorted(
            (c for c in self.clips if c.track == "video"), key=lambda c: (c.startSec, c.id)
        )

    def audio_clips(self) -> list[EditorTimelineClip]:
        return [c for c in self.clips if c.track != "video" and c.muted is not True]
