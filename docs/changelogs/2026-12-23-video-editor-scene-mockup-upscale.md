# Calliope 1.8.0 — video editor, Scene Mockup, canvas refresh, native RTX VSR upscale

Release **v1.8.0**, 2026-12-23. Three opentv-inspired workbenches land in Calliope — a real video editor for the project timeline, the 3D Scene Mockup stage, and a refreshed AI Canvas — plus native NVIDIA RTX Video Super Resolution upscaling and a batch of agent/canvas generation fixes.

## Video editor for the project timeline

`/project/{id}/editor` is now a real cut editor (ported from nexu-io/opentv, Apache-2.0 — attribution in `THIRD_PARTY_NOTICES.md`):

- **Timeline**: V1 video, T1 subtitles, A1 voiceover, A2 BGM·SFX tracks; drag, trim, split, duplicate, delete, close gaps, magnetic snapping, zoom, undo/redo (40 entries), autosave with conflict reload (409).
- **Inspector per selection**: clip duration/speed/volume, color grade presets + sliders, transition type/duration, timing + label; audio clip volume/track/trim; subtitle text/style/timing; project export settings (aspect ratio, 720p/1080p, fps, subtitle mode).
- **Subtitles have three destinations**: burn in (libass, classic/cinema/vivid styles), soft selectable track + `.srt` sidecar, or off. Script dialogue is seeded as a soft track; adding or importing cues in the editor switches to burn.
- **Media bin**: Clips (rendered project clips + takes), Assets (characters, locations, items, scene stills, Library uploads, Scene Mockup captures), Subtitles ("From Script" import). **Add** appends to the target track.
- **Frame-exact export**: the renderer (Python port of opentv's stitch pipeline) trims/speeds/grades each clip, joins with xfade/acrossfade or hard cuts, mixes VO/BGM/SFX, loudness-normalizes at 48 kHz, applies captions and writes H.264 MP4 (+ `.srt` when soft). Export stays `source`-selectable: `timeline` (the saved cut, or its auto-seed) or `auto` (the legacy stitch). Projects that never open the editor export exactly as before — the auto-seed reproduces the legacy stitch (0.5 s fades, hard cut on H3 motion continuations).
- The Film view exports through the saved timeline, and the Video stage links to **Edit timeline**.

## Native RTX Video Super Resolution upscale

Upscale any video clip directly in Calliope — no ComfyUI node graph involved:

- Right-click a video clip on the timeline → **Upscale with RTX VSR…** (or the inspector's **Upscale (RTX VSR)** button). Pick 1.5× / 2× / 4× (8-px aligned, up to the SDK's 16384 px edge), Fast / Balanced / High / Ultra quality, clean-source (high-bitrate) mode and strength.
- Live progress with **Cancel**; when it finishes: **Replace clip on timeline** (trims, transitions and duration intact — VSR preserves frame count, fps and audio) or **Add to timeline**. Finished upscales also appear in the Clips bin tab.
- Runs as a standalone `upscale` job that streams one frame at a time: ffmpeg decode → NVIDIA VFX SDK (`nvidia-vfx` + CuPy, in-process) → ffmpeg encode with audio passthrough. Memory is O(1) in the video length, so hour-long sources are fine — and the film export pipeline is untouched.
- Optional dependency, never vendored: `pip install nvidia-vfx cupy-cuda13x` (or `pip install -e ".[upscale]"`). `GET /api/jobs/upscale/capabilities` reports availability and the dialog explains what is missing. Requires an NVIDIA RTX GPU (Turing or newer) and a recent driver.

## Scene Mockup (3D stage, formerly Director Desk)

`/build-scene` is now the opentv Director3D workbench ported to Svelte 5 + Three.js (Apache-2.0), replacing the mannequin-js Build Scene:

- Stage document v2: actors (9-DOF mannequin rigs, pose presets + joints), camera pins (focal length, FOV, shot presets, aspect gate, captures), props (procedural + GLB), lighting presets, snapshots, motion (A→B camera move + actor keyframe tracks), brief/cut gates.
- 26 agent tools on the `shot` grant (read stage, build from plain-language prompt, actors/props/cameras, formations, lighting, keyframes, playback, capture requests, gates) plus the builtin `director-desk` skill.
- A **3D Stage** card on the canvas opens the same workbench and receives captures; captures and recorded blockout clips feed the Video-stage pickers.
- Legacy Build Scene compositions migrate on read; uploads accept `.glb/.gltf/.obj` models.

## Canvas UI refresh

AI Canvas gets opentv's chrome on `@xyflow/svelte`:

- Top bar (inline title rename, project chip with Unlink / Sandbox + link, sync pill, jobs popover, 3D Stage, Video Editor, Tidy), tool rail with drawers (Nodes, Assets, Add node, Tools), bottom bar (zoom slider + presets + Fit + minimap, auto-layout), node param dock for the selected card (prompt, wired references, Send to agent, Generate, Regenerate), multi-select align/distribute toolbar, context menus, quick-connect on dropped wires, semantic role-coloured edges + link notes.
- **Simpler canvas interaction**: drag pans, wheel zooms, click selects — no separate select/hand tool.
- New backend endpoints: `POST /api/canvas/{id}/nodes/duplicate` (artifacts + workflow cards) and `POST /api/canvas/{id}/tidy` (Python port of opentv's compact auto-layout).

## Canvas agent actually generates

A pass of fixes so sandbox chats drive image/video generation end to end:

- A sandbox message that names a workflow (for example a workflow mention in the composer) is no longer refused with "This chat is not linked to a project." — the canvas plan runs and other project-scoped cues are dropped. Follow-ups keep conversation context, including earlier workflow mentions.
- **HITL cards appear live**: tool rows publish as `agent.message`, so `ask_user` question cards and generation review cards show up without a page refresh. Review confirmations are persisted (`review/confirmed`) so reloading cannot queue the same batch twice; canvas reviews keep `kind="canvas"`.
- **Odd-tagged workflows work**: a shared resolver (`comfyui/input_map.py`) maps semantic keys (`prompt`, `width`, `height`, …) onto real node ids — including legacy/odd tags like a textarea titled `(input:image) Input Image` and two `(input:int)` nodes labelled Width/Height. Canvas tools store resolved inputs, `list_workflows` reports `prompt_node_id` + semantic inputs, and manual run / regenerate use the same resolver.
- Canvas node tools accept `prompt` + role-keyed `input_values`; `run_canvas_node` reviews a batch with `node_ids` in one card; review commit queues the reviewed cards, tracks node status + `job_id` and explains why a card was skipped instead of a bare "Nothing to generate."
- Canvas polish: workflow-to-output wires derived from shared `job_id`, output card titles taken from the source card, dock prompt passed through on Generate, regenerate moves the wire, the canvas chat-expand button is no longer hidden under the top bar.

## Russian localization

- Russian UI added by contributor **sw1tcher** (PRs #107 and #108), registered in the single locale controller; `t()` now falls back gracefully for unregistered locale codes and `LANGUAGE_OPTIONS` drives the switcher.

## For contributors

- Tests: backend **1007 passed, 2 skipped** (new `tests/test_upscale.py`, `tests/test_agent_canvas_chat.py`, `tests/test_workflow_input_map.py`); web `npm test` (editor timeline, stage utilities, canvas layout) passing; `npm run check` at the pre-existing baseline.
- `contracts.json` regenerated (adds `review/confirmed`); optional extra `.[upscale]` in `pyproject.toml`; `THIRD_PARTY_NOTICES.md` lists the opentv ports (video editor, Director3D stage, canvas chrome — Apache-2.0). The NVIDIA VFX SDK dependency is external and proprietary.
