---
name: director-desk
description: "Use when the user asks to build, block, frame, light, or ANIMATE a 3D scene in the Director Desk (formerly Build Scene) — actors, props, camera pins and lenses, lighting mood, keyframe motion, or a capture for a generation reference."
version: 1.0.0
license: MIT
metadata:
  author: Calliope
  tags: [director-desk, build-scene, 3d, blockout, cameras, lighting, keyframes]
---

# Director Desk

## Overview

Judgment layer for driving the Director Desk 3D stage through the stage tools.
The tool schemas are the contract; this skill is the workflow. The stage is a
previsualization — mannequin actors, procedural props, camera pins with focal
lengths, a lighting mood, an A→B camera move, and (Calliope) keyframe motion.

## Stage model

- **Actors** (`actor-a`…) — mannequin figures, 1–8. Each has `position [x,y,z]`
  (y-up, floor at y=0), `rotationY` (radians), `height`, `color`, a
  `posePreset` (`idle`, `walk`, `run`, `sit`, `dialogue`, `action`, `crouch`,
  `point`) and optional 9-DOF `poseJoints` overrides in radians:
  `headYaw`, `headPitch`, `torsoLean`, `leftArmRaise`, `rightArmRaise`,
  `leftElbow`, `rightElbow`, `leftLegSwing`, `rightLegSwing`.
- **Cameras** (`cam-1`…) — pins with `position`, `target`, `focalLengthMm`
  (5–500, default 35), `fov` (kept in sync), `aspectRatio`
  (`16:9`, `9:16`, `1:1`, `2.39:1`), `shotPreset` (`ews`=16 `ws`=24 `ms`=35
  `std`=50 `cu`=85 `tele`=135 mm). `activeCameraId` is the pin the viewport
  looks through; `startCameraId`/`endCameraId` are the A→B move the recorder
  plays.
- **Props** — procedural set pieces by `kind` (`box`, `cylinder`, `sphere`,
  `wall`, `floor`, `desk`, `chair`, `pillar`, `stairs`, `arch`) or imported
  `glb` sets. Rotation is Euler XYZ in **radians**.
- **Lighting** — mood preset `studio` | `cyber` | `golden`, plus
  `keyLightAngle` (0–360°) and `ambientIntensity` (0.2–2.0).
- **Motion** — `motion.durationSec` (1–60, default 8), per-actor keyframe
  tracks (`actorTracks[actorId]`), and the camera track.

`get_stage` first, always — it is cheap and tells you every id, transform, and
keyframe. `list_stage_presets` when you want valid names/limits.

## Preferred workflow

1. `get_stage` — see what is there.
2. **Fast path:** `build_stage_from_prompt(prompt)` — a plain-language scene
   description (Chinese or English) becomes environment props, actors on a
   blocking formation, a lighting mood and four camera pins, deterministically.
   Use it when the user describes a new scene; then refine.
3. **Refine the cast:** `add_actor` / `update_actor` (stage a pose) /
   `remove_actor`; `apply_formation` (`dialogue`, `chase`, `standoff`, `trio`)
   to re-block everyone at once.
4. **Set and props:** `add_prop`, `update_prop`, `remove_prop`.
5. **Cameras:** `add_camera`, `update_camera` (move/label/lens), `remove_camera`,
   `set_active_camera` (what the viewport sees), `set_camera_move` (A→B pins).
   Lenses: change `focal_length_mm` — `fov` follows.
6. **Look:** `set_lighting`; `set_environment` for the scene prompt or a GLB /
   backdrop.
7. **Motion:** stage → `add_keyframe` → stage → `add_keyframe` (see
   `references/motion-recipes.md`).
8. `request_capture(kind, camera_id?)` when the user wants the frame as a
   generation reference. The viewport fulfils it on its next poll — no GPU.

## Rules

- **Stage, then commit.** `update_actor` / `update_prop` write the live state;
  `add_keyframe(actor_id, time)` pins the actor's CURRENT pose at a second.
  Within 1/24 s it replaces (upsert) — use `move_keyframe_time` to retime.
- **Never rewrite a committed track by staging.** `update_actor` after a track
  exists only stages; edit at-keyframe poses with `update_keyframe`, not by
  re-staging.
- **The last keyframe / actor / camera is protected** — add before removing.
- **Duration ≤ 60 s.** `set_playback(duration_sec)` clamps 1–60; keyframe times
  are 0–60 and extend `durationSec` automatically.
- **Paths** (`glb_path`, `backdrop_image_path`) must be absolute under
  `assets_dir` — never invent a path outside it.
- **Gates:** `record_build_scene_gate(name='brief'|'cut', note=…)` records the
  user's approval; `get_build_scene_gates` reads them. Ask before mutating after
  a barely answer, and before a final capture.
- **Captures** land in `shot_capture`; the user syncs pins to the canvas. There
  is no export-video tool — the user clicks Record A→B.

## When a capability seems missing

Don't invent tool names or hand-roll ids. Check `get_stage` first; if the
capability truly doesn't exist as a tool, say so — it's an app-feature gap.
