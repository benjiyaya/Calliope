"""Deterministic prompt → stage builder.

Ported from nexu-io/opentv `web/src/components/workbenches/director3d/sceneBuilder.ts`
(`buildSceneFromPrompt`, Apache-2.0): CN/EN keyword detection picks an
environment's prop set, a lighting mood, an actor count and blocking, and four
camera pins. No LLM — ``build_stage_from_prompt`` is the instant path; the
agent chat is the creative one.

Two opentv bugs fixed on the way (see the Calliope notes below):
- the environment was chosen by an ``else if (isInterior || true)`` catch-all
  with dead branches behind it; here the order is explicit (cyber → pavilion →
  scifi → interior) and the first match wins;
- ``preferLow`` / ``preferCloseup`` / ``preferWide`` were computed and never
  used; here they pick ``activeCameraId`` (as does ``preferTop``).
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from calliope.stage.defaults import ACTOR_SWATCH_COLORS, SHOT_PRESETS, focal_length_to_fov
from calliope.stage.formations import apply_formation

# Explicit urban/street-world cues win over the generic cyber street set
# ("cyber street" still maps to cyber: it carries none of these words).
_URBAN = re.compile(
    r"urban|downtown|crosswalk|cross\s*road|crossroad|intersection|traffic\s*light|"
    r"sidewalk|city\s*(?:street|road|buildings?)|skyscraper|pedestrian|\bcars?\b|vehicle|"
    r"斑马线|红绿灯|十字路口|城市|大楼|汽车|行人|人行道|马路",
    re.IGNORECASE,
)
_CYBER = re.compile(r"cyber|赛博|neon|霓虹|street|街|雨夜|alley|巷|rain", re.IGNORECASE)
_PAVILION = re.compile(r"pavilion|ancient|古风|亭|武侠|仙侠|palace|宫|temple|寺|江湖", re.IGNORECASE)
_SCIFI = re.compile(r"sci-?fi|科幻|airlock|舱门|spaceship|飞船|lab|实验|机舱|corridor", re.IGNORECASE)

_SUNSET = re.compile(r"sunset|golden|落日|黄昏|夕阳|暖光", re.IGNORECASE)
_NIGHT = re.compile(r"night|moon|月夜|夜晚|暗|neon|赛博", re.IGNORECASE)
_STUDIO = re.compile(r"studio|棚拍|明亮|白天", re.IGNORECASE)

_SOLO = re.compile(r"solo|single|1\s*person|1\s*character|单人|独角|1人|一人", re.IGNORECASE)
_TRIO = re.compile(r"trio|three|3\s*person|3\s*character|三人|3人|围合", re.IGNORECASE)
_SIT = re.compile(r"sit|坐|谈判|桌|咖啡|office|desk|餐", re.IGNORECASE)
_CHASE = re.compile(r"chase|追逐|奔跑|run|逃", re.IGNORECASE)
_STANDOFF = re.compile(r"standoff|对峙|决斗|fight|打斗|action|交锋", re.IGNORECASE)
_CROUCH = re.compile(r"crouch|蹲|潜伏|隐蔽", re.IGNORECASE)
_POINT = re.compile(r"point|指|指挥", re.IGNORECASE)

_LOW = re.compile(r"low-?angle|低仰|仰拍|低机位", re.IGNORECASE)
_TOP = re.compile(r"top-?down|俯拍|上帝视角|bird", re.IGNORECASE)
_CLOSEUP = re.compile(r"close-?up|特写|近景", re.IGNORECASE)
_CJK = re.compile(r"[\u4e00-\u9fff]")


def _token() -> str:
    return uuid.uuid4().hex[:8]


def _prop(
    token: str, idx: int, en: str, zh: str, is_zh: bool, kind: str,
    position: list[float], rotation: list[float], scale: list[float], color: str,
) -> dict[str, Any]:
    return {
        "id": f"prop-{token}-{idx}",
        "label": zh if is_zh else en,
        "kind": kind,
        "position": list(position),
        "rotation": list(rotation),
        "scale": list(scale),
        "color": color,
    }


def _urban_props(t: str, zh: bool) -> list[dict[str, Any]]:
    return [
        _prop(t, 1, "Street Floor", "街面", zh, "floor", [0, 0, 0], [0, 0, 0], [1.8, 1, 1.8], "#1f2937"),
        _prop(t, 2, "Crosswalk", "斑马线", zh, "box", [0, 0.02, 1.05], [0, 0, 0], [1.5, 0.02, 0.55], "#e2e8f0"),
        _prop(t, 3, "City Building Left", "左侧城市大楼", zh, "wall", [-3.2, 0, -2.8], [0, 0.25, 0], [1.1, 1.6, 1], "#475569"),
        _prop(t, 4, "City Building Right", "右侧城市大楼", zh, "wall", [3.2, 0, -2.8], [0, -0.25, 0], [1.1, 1.6, 1], "#334155"),
        _prop(t, 5, "Traffic Light", "红绿灯", zh, "pillar", [2.5, 0, 1.3], [0, 0, 0], [0.18, 1.1, 0.18], "#f59e0b"),
        _prop(t, 6, "Car", "汽车", zh, "box", [-2.7, 0, 1.6], [0, 0.35, 0], [1.15, 0.65, 0.55], "#ef4444"),
    ]


def _cyber_props(t: str, zh: bool) -> list[dict[str, Any]]:
    return [
        _prop(t, 1, "Street Floor", "湿润街面", zh, "floor", [0, 0, 0], [0, 0, 0], [1.3, 1, 1.1], "#1e293b"),
        _prop(t, 2, "Neon Pillar A", "霓虹立柱 A", zh, "pillar", [-2.6, 0, -2.0], [0, 0, 0], [0.8, 1.2, 0.8], "#0ea5e9"),
        _prop(t, 3, "Neon Pillar B", "霓虹立柱 B", zh, "pillar", [2.6, 0, -2.0], [0, 0, 0], [0.8, 1.2, 0.8], "#fb7185"),
        _prop(t, 4, "Alley Wall", "街巷后墙", zh, "wall", [0, 0, -3.2], [0, 0, 0], [1.5, 1.1, 1], "#334155"),
    ]


def _pavilion_props(t: str, zh: bool) -> list[dict[str, Any]]:
    return [
        _prop(t, 1, "Stone Terrace", "石阶基台", zh, "floor", [0, 0, 0], [0, 0, 0], [1.2, 1, 1.2], "#78716c"),
        _prop(t, 2, "Pavilion Pillar L", "古风立柱左", zh, "pillar", [-1.8, 0, -1.6], [0, 0, 0], [0.9, 1, 0.9], "#991b1b"),
        _prop(t, 3, "Pavilion Pillar R", "古风立柱右", zh, "pillar", [1.8, 0, -1.6], [0, 0, 0], [0.9, 1, 0.9], "#991b1b"),
        _prop(t, 4, "Stone Stairs", "石阶", zh, "stairs", [0, 0, -2.6], [0, 0, 0], [1.3, 0.8, 0.8], "#a8a29e"),
        _prop(t, 5, "Pavilion Arch", "亭门拱顶", zh, "arch", [0, 0, -1.8], [0, 0, 0], [1.25, 1, 1], "#78716c"),
    ]


def _scifi_props(t: str, zh: bool) -> list[dict[str, Any]]:
    return [
        _prop(t, 1, "Deck Floor", "甲板地板", zh, "floor", [0, 0, 0], [0, 0, 0], [1.2, 1, 1.2], "#334155"),
        _prop(t, 2, "Airlock Arch", "气闸拱门", zh, "arch", [0, 0, -2.1], [0, 0, 0], [1.2, 1, 1.2], "#64748b"),
        _prop(t, 3, "Control Console", "控制台", zh, "desk", [-1.6, 0, -0.8], [0, 0.4, 0], [0.85, 1.15, 0.8], "#475569"),
        _prop(t, 4, "Bulkhead Wall", "舱壁墙面", zh, "wall", [0, 0, -3.1], [0, 0, 0], [1.4, 1.05, 1], "#475569"),
    ]


def _interior_props(t: str, zh: bool) -> list[dict[str, Any]]:
    return [
        _prop(t, 1, "Stage Floor", "片场地面", zh, "floor", [0, 0, 0], [0, 0, 0], [1.1, 1, 1.1], "#475569"),
        _prop(t, 2, "Back Wall", "背景墙", zh, "wall", [0, 0, -2.8], [0, 0, 0], [1.35, 1, 1], "#64748b"),
        _prop(t, 3, "Studio Desk", "桌面", zh, "desk", [0, 0, 0], [0, 0, 0], [1.1, 1, 1], "#78716c"),
        _prop(t, 4, "Chair A", "座椅 A", zh, "chair", [-0.95, 0, 0.25], [0, 1.5708, 0], [1, 1, 1], "#57534e"),
        _prop(t, 5, "Chair B", "座椅 B", zh, "chair", [0.95, 0, -0.25], [0, -1.5708, 0], [1, 1, 1], "#57534e"),
    ]


def _camera(cam_id: str, label: str, position: list[float], target: list[float], mm: int, preset: str) -> dict[str, Any]:
    return {
        "id": cam_id,
        "label": label,
        "position": position,
        "target": target,
        "fov": focal_length_to_fov(mm),
        "focalLengthMm": mm,
        "aspectRatio": "16:9",
        "shotPreset": preset,
    }


def build_stage_from_prompt(prompt: str) -> dict[str, Any]:
    """Parse a CN/EN scene description into stage state parts (no LLM).

    Returns ``{props, actors, cameras, lightingPreset, activeCameraId,
    startCameraId, endCameraId, scenePrompt, summary}`` — the caller replaces
    those fields on the document. Labels follow the prompt's language.
    """
    lower = prompt.lower()
    is_zh = bool(_CJK.search(prompt))
    token = _token()

    # 1. Environment (explicit precedence: urban → cyber → pavilion → scifi → interior)
    if _URBAN.search(lower):
        lighting, props, env_name = "studio", _urban_props(token, is_zh), "urban street"
    elif _CYBER.search(lower):
        lighting, props, env_name = "cyber", _cyber_props(token, is_zh), "cyber street"
    elif _PAVILION.search(lower):
        lighting, props, env_name = "golden", _pavilion_props(token, is_zh), "pavilion"
    elif _SCIFI.search(lower):
        lighting, props, env_name = "cyber", _scifi_props(token, is_zh), "sci-fi interior"
    else:
        lighting, props, env_name = "studio", _interior_props(token, is_zh), "studio interior"

    # Explicit lighting words win over the environment default.
    if _SUNSET.search(lower):
        lighting = "golden"
    elif _NIGHT.search(lower):
        lighting = "cyber"
    elif _STUDIO.search(lower):
        lighting = "studio"

    # 2. Cast and blocking
    actor_count = 3 if _TRIO.search(lower) else 1 if _SOLO.search(lower) else 2
    is_sit = bool(_SIT.search(lower))
    is_chase = bool(_CHASE.search(lower))
    is_standoff = bool(_STANDOFF.search(lower))
    is_crouch = bool(_CROUCH.search(lower))
    is_point = bool(_POINT.search(lower))
    is_walk = bool(_WALK.search(lower))
    if is_sit:
        pose = "sit"
    elif is_chase:
        pose = "run"
    elif is_walk:
        pose = "walk"
    elif is_standoff:
        pose = "action"
    elif is_crouch:
        pose = "crouch"
    elif is_point:
        pose = "point"
    else:
        pose = "dialogue"

    letters = ("A", "B", "C")
    actors: list[dict[str, Any]] = []
    for i in range(actor_count):
        actors.append(
            {
                "id": f"actor-{token}-{i + 1}",
                "label": f"角色 {letters[i]}" if is_zh else f"Actor {letters[i]}",
                "color": ACTOR_SWATCH_COLORS[i % len(ACTOR_SWATCH_COLORS)],
                "position": [0.0, 0.0, 0.0],
                "rotationY": 0.0,
                "height": 1.74 if i == 0 else 1.7,
                "posePreset": pose,
            }
        )
    formation = "trio" if actor_count == 3 else "chase" if is_chase else "standoff" if is_standoff else "dialogue"
    posed = apply_formation(actors, formation)
    for idx, actor in enumerate(posed):
        if is_sit:
            actor["position"] = (
                [-0.9, 0.0, 0.25] if idx == 0 else [0.9, 0.0, -0.25] if idx == 1 else [0.0, 0.0, -1.05]
            )
            actor["posePreset"] = "sit"
        elif is_crouch:
            actor["posePreset"] = "crouch"
        elif is_walk:
            actor["posePreset"] = "walk"

    # 3. Camera pins + framing
    cameras: list[dict[str, Any]] = [
        _camera("cam-1", "Cam 1 全景" if is_zh else "Cam 1 Wide", [3.8, 2.2, 4.2], [0.0, 1.0, 0.0], 24, "ws"),
        _camera("cam-2", "Cam 2 正反打" if is_zh else "Cam 2 OTS", [-1.8, 1.55, 2.1], [0.6, 1.25, -0.2], 50, "std"),
        _camera("cam-3", "Cam 3 低仰拍" if is_zh else "Cam 3 Low", [1.5, 0.45, 2.4], [0.0, 1.45, 0.0], 35, "ms"),
        _camera("cam-4", "Cam 4 特写" if is_zh else "Cam 4 Close", [-0.2, 1.5, 1.85], [-0.65, 1.38, 0.25], 85, "cu"),
    ]
    prefer_top = bool(_TOP.search(lower))
    prefer_low = bool(_LOW.search(lower))
    prefer_closeup = bool(_CLOSEUP.search(lower))
    prefer_wide = bool(_WIDE.search(lower))
    if prefer_top:
        cameras[2] = _camera(
            "cam-3", "Cam 3 俯拍" if is_zh else "Cam 3 Top", [0.1, 5.4, 1.4], [0.0, 0.4, 0.0], 24, "ws"
        )
        active = "cam-3"
    elif prefer_low:
        active = "cam-3"
    elif prefer_closeup:
        active = "cam-4"
    else:
        # preferWide is the default framing — it names cam-1 explicitly.
        active = "cam-1"

    return {
        "props": props,
        "actors": posed,
        "cameras": cameras,
        "lightingPreset": lighting,
        "activeCameraId": active,
        "startCameraId": "cam-1",
        "endCameraId": "cam-2",
        "scenePrompt": prompt[:4000],
        "summary": {
            "environment": env_name,
            "actors": actor_count,
            "pose": pose,
            "lighting": lighting,
            "activeCamera": active,
            "framing": "top" if prefer_top else "low" if prefer_low else "close-up" if prefer_closeup else "wide" if prefer_wide else "wide (default)",
        },
    }


_WALK = re.compile(r"\bwalk(?:ing|s)?\b|行走|步行|走路", re.IGNORECASE)
_WIDE = re.compile(r"wide|全景|广角", re.IGNORECASE)
