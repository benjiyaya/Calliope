"""Stage document models (the pydantic mirror of `calliope-web/src/lib/stage/types.ts`).

Wire format — camelCase keys, optional fields ABSENT when unset
(``model_dump(exclude_none=True)``; the web types are ``field?: T`` and its
reconcilers test ``=== undefined``).
"""

from __future__ import annotations

import math
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator, model_validator

PosePreset = Literal["idle", "walk", "run", "sit", "dialogue", "action", "crouch", "point"]
PropKind = Literal[
    "box", "cylinder", "sphere", "wall", "floor", "desk", "chair", "pillar",
    "stairs", "arch", "glb",
]
LightingPreset = Literal["studio", "cyber", "golden"]
AspectRatio = Literal["16:9", "9:16", "1:1", "2.39:1"]

POSE_PRESETS: tuple[str, ...] = (
    "idle", "walk", "run", "sit", "dialogue", "action", "crouch", "point",
)
PROP_KINDS: tuple[str, ...] = (
    "box", "cylinder", "sphere", "wall", "floor", "desk", "chair", "pillar",
    "stairs", "arch", "glb",
)
LIGHTING_PRESETS: tuple[str, ...] = ("studio", "cyber", "golden")
ASPECT_RATIOS: tuple[str, ...] = ("16:9", "9:16", "1:1", "2.39:1")

# Joint slider ranges (radians) — opentv Director3DWorkbench JOINT_CONTROLS.
JOINT_LIMITS: dict[str, tuple[float, float]] = {
    "headYaw": (-1.31, 1.31),  # ±75°
    "headPitch": (-0.79, 0.79),  # ±45°
    "torsoLean": (-0.61, 1.13),  # −35°..+65°
    "leftArmRaise": (-1.05, 2.71),  # −60°..+155°
    "rightArmRaise": (-1.05, 2.71),
    "leftElbow": (0.0, 2.36),  # 0°..+135°
    "rightElbow": (0.0, 2.36),
    "leftLegSwing": (-1.22, 1.66),  # −70°..+95°
    "rightLegSwing": (-1.22, 1.66),
}

MAX_ACTORS = 8
MAX_CAMERAS = 24
MAX_PROPS = 64
MAX_SNAPSHOTS = 24
MAX_DURATION_SEC = 60.0


def _finite(value: Any, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{what} must be a number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{what} must be finite")
    return number


def _vec3(value: Any) -> list[float]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError("must be [x, y, z]")
    return [_finite(part, "coordinate") for part in value]


Vec3 = Annotated[list[float], BeforeValidator(_vec3)]


class _Doc(BaseModel):
    model_config = ConfigDict(extra="allow")


class StagePoseJoints(_Doc):
    headYaw: float | None = None
    headPitch: float | None = None
    torsoLean: float | None = None
    leftArmRaise: float | None = None
    rightArmRaise: float | None = None
    leftElbow: float | None = None
    rightElbow: float | None = None
    leftLegSwing: float | None = None
    rightLegSwing: float | None = None

    @field_validator("*")
    @classmethod
    def _in_range(cls, value: float | None, info: Any) -> float | None:
        if value is None:
            return value
        number = _finite(value, info.field_name)
        low, high = JOINT_LIMITS[info.field_name]
        if not low - 1e-6 <= number <= high + 1e-6:
            raise ValueError(f"{info.field_name} out of range [{low}, {high}] radians")
        return number


class Stage3DCameraPin(_Doc):
    id: str = Field(min_length=1, max_length=80)
    label: str = Field("", max_length=200)
    position: Vec3
    target: Vec3
    fov: float | None = Field(None, gt=1, lt=179)
    aspectRatio: AspectRatio | None = None
    focalLengthMm: float | None = Field(None, ge=5, le=500)
    shotPreset: str | None = Field(None, max_length=40)
    linkedNodeId: int | None = None
    lastCaptureUrl: str | None = None
    lastCapturePath: str | None = None


class Stage3DActor(_Doc):
    id: str = Field(min_length=1, max_length=80)
    label: str = Field("", max_length=200)
    color: str = Field("", max_length=40)
    position: Vec3
    rotationY: float | None = None
    height: float | None = Field(None, ge=0.5, le=2.5)
    rotation: Vec3 | None = None
    scale: Vec3 | None = None
    uniformScale: float | None = Field(None, ge=0.2, le=4)
    visible: bool | None = None
    posePreset: PosePreset | None = None
    poseJoints: StagePoseJoints | None = None


class Stage3DProp(_Doc):
    id: str = Field(min_length=1, max_length=80)
    label: str = Field("", max_length=200)
    kind: PropKind
    glbPath: str | None = None
    position: Vec3
    rotation: Vec3
    scale: Vec3
    color: str = Field("", max_length=40)
    visible: bool | None = None


class Stage3DSnapshot(_Doc):
    id: str = Field(min_length=1, max_length=80)
    cameraId: str = Field("", max_length=80)
    label: str = Field("", max_length=200)
    assetPath: str
    createdAt: str = ""


class StageKeyframe(_Doc):
    id: str = Field(min_length=1, max_length=80)
    time: float = Field(ge=0)
    position: Vec3
    rotationY: float = 0.0
    uniformScale: float | None = Field(None, ge=0.2, le=4)
    joints: StagePoseJoints | None = None


class StageCameraKeyframe(_Doc):
    id: str = Field(min_length=1, max_length=80)
    time: float = Field(ge=0)
    position: Vec3
    target: Vec3
    focalLengthMm: float | None = Field(None, ge=5, le=500)


class StageMotion(_Doc):
    durationSec: float = Field(8.0, ge=1, le=MAX_DURATION_SEC)
    actorTracks: dict[str, list[StageKeyframe]] = Field(default_factory=dict)
    cameraTrack: list[StageCameraKeyframe] = Field(default_factory=list)

    @field_validator("actorTracks")
    @classmethod
    def _sort_tracks(cls, tracks: dict[str, list[StageKeyframe]]) -> dict[str, list[StageKeyframe]]:
        return {key: sorted(items, key=lambda k: k.time) for key, items in tracks.items()}

    @field_validator("cameraTrack")
    @classmethod
    def _sort_camera_track(cls, items: list[StageCameraKeyframe]) -> list[StageCameraKeyframe]:
        return sorted(items, key=lambda k: k.time)


class StageState(_Doc):
    glbPath: str | None = None
    presetId: str | None = Field(None, max_length=80)
    lightingPreset: LightingPreset | None = None
    showGrid: bool | None = None
    activeCameraId: str | None = None
    startCameraId: str | None = None
    endCameraId: str | None = None
    cameras: list[Stage3DCameraPin] = Field(default_factory=list, max_length=MAX_CAMERAS)
    actors: list[Stage3DActor] = Field(default_factory=list, max_length=MAX_ACTORS)
    props: list[Stage3DProp] = Field(default_factory=list, max_length=MAX_PROPS)
    backdropImagePath: str | None = None
    scenePrompt: str | None = Field(None, max_length=4000)
    keyLightAngle: float | None = Field(None, ge=0, le=360)
    ambientIntensity: float | None = Field(None, ge=0.2, le=2.0)
    snapshots: list[Stage3DSnapshot] = Field(default_factory=list, max_length=MAX_SNAPSHOTS)

    @model_validator(mode="after")
    def _unique_ids(self) -> StageState:
        for field_name, items in (
            ("cameras", self.cameras),
            ("actors", self.actors),
            ("props", self.props),
        ):
            ids = [item.id for item in items]
            if len(set(ids)) != len(ids):
                raise ValueError(f"{field_name} ids must be unique")
        return self

    def camera(self, camera_id: str) -> Stage3DCameraPin | None:
        return next((c for c in self.cameras if c.id == camera_id), None)

    def actor(self, actor_id: str) -> Stage3DActor | None:
        return next((a for a in self.actors if a.id == actor_id), None)

    def prop(self, prop_id: str) -> Stage3DProp | None:
        return next((p for p in self.props if p.id == prop_id), None)

    def active_camera(self) -> Stage3DCameraPin | None:
        """The active pin, falling back to the first one (never None when any exists)."""
        return self.camera(self.activeCameraId or "") or (self.cameras[0] if self.cameras else None)


class StageGate(_Doc):
    approved_at: str
    source: str | None = None
    note: str | None = None


class StageDocument(StageState):
    version: Literal[2] = 2
    showThirds: bool | None = None
    motion: StageMotion | None = None
    gates: dict[str, Any] | None = None

    def gate(self, name: str) -> dict[str, Any] | None:
        gates = self.gates if isinstance(self.gates, dict) else {}
        entry = gates.get(name)
        return entry if isinstance(entry, dict) else None
