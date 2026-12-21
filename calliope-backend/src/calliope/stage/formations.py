"""Actor formations — opentv `sceneBuilder.ts::applyFormationActors` (Apache-2.0).

Re-lays the EXISTING actors onto a formation's slots (extra actors stack
behind at z = −1.4 − 0.7·n), so a formation never adds or removes people.
"""

from __future__ import annotations

import math
from typing import Any

_FORMATIONS: dict[str, list[dict[str, Any]]] = {
    "dialogue": [
        {"position": [-0.85, 0.0, 0.28], "rotationY": 0.35, "posePreset": "dialogue"},
        {"position": [0.85, 0.0, -0.28], "rotationY": -2.75, "posePreset": "dialogue"},
        {"position": [0.1, 0.0, -1.2], "rotationY": -1.5, "posePreset": "idle"},
    ],
    "chase": [
        {"position": [-1.45, 0.0, 0.4], "rotationY": 0.22, "posePreset": "run"},
        {"position": [0.95, 0.0, -0.15], "rotationY": 0.22, "posePreset": "run"},
        {"position": [-2.4, 0.0, 0.65], "rotationY": 0.25, "posePreset": "action"},
    ],
    "standoff": [
        {"position": [-1.55, 0.0, 0.0], "rotationY": 0.0, "posePreset": "action"},
        {"position": [1.55, 0.0, 0.0], "rotationY": math.pi, "posePreset": "action"},
        {"position": [0.0, 0.0, -1.6], "rotationY": -math.pi / 2, "posePreset": "idle"},
    ],
    "trio": [
        {"position": [-1.1, 0.0, 0.65], "rotationY": 0.55, "posePreset": "dialogue"},
        {"position": [1.1, 0.0, 0.65], "rotationY": math.pi - 0.55, "posePreset": "dialogue"},
        {"position": [0.0, 0.0, -1.1], "rotationY": -math.pi / 2, "posePreset": "point"},
    ],
}

FORMATION_IDS: tuple[str, ...] = tuple(_FORMATIONS)


def apply_formation(actors: list[dict[str, Any]], formation: str) -> list[dict[str, Any]]:
    """Return the actors re-placed on ``formation``'s slots (unknown → dialogue)."""
    slots = _FORMATIONS.get(formation) or _FORMATIONS["dialogue"]
    out: list[dict[str, Any]] = []
    for idx, actor in enumerate(actors):
        moved = dict(actor)
        if idx < len(slots):
            slot = slots[idx]
            moved["position"] = list(slot["position"])
            moved["rotationY"] = slot["rotationY"]
            moved["rotation"] = [0.0, slot["rotationY"], 0.0]
            moved["posePreset"] = slot.get("posePreset") or actor.get("posePreset") or "idle"
        else:
            extra = idx - len(slots) + 1
            moved["position"] = [0.0, 0.0, -1.4 - extra * 0.7]
            moved["rotationY"] = -math.pi / 2
            moved["rotation"] = [0.0, -math.pi / 2, 0.0]
        out.append(moved)
    return out
