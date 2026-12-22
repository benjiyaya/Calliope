# Changelogs

Dated notes for GitHub releases. Newest first.

- [2026-12-23 video editor + Scene Mockup + canvas refresh + RTX VSR upscale](./2026-12-23-video-editor-scene-mockup-upscale.md) — video editor timeline cut ported from opentv; native RTX VSR upscaler in the editor (standalone job, O(1) memory); Scene Mockup 3D stage; canvas chrome refresh + live HITL cards + workflow input resolver; Russian locale (1.8.0)
- [2026-11-14 agent engine rewrite + gap fixes](./2026-11-14-agent-engine-rewrite.md) — grant-scoped studio runtime replaces the plugin harness; streaming, multimodal attachments, mentions, shell/file tools restored; plain chat converses and status questions read instead of queueing; workflow run-path back on AI Canvas; session rename / link picker / project entry (1.7.0)
- [2026-10-28 Comfy SDK, Router, and clip cards](./2026-10-28-sdk-router-canvas-clips.md) — workflow jobs submit through the Comfy SDK and a local API proxy; optional Router for MiniMax H3 and FLUX 3; each clip is a canvas card wired to its cast (1.6.2)
- [2026-10-16 H3 latent continuation](./2026-10-16-h3-latent-continuation.md) — a clip can continue the previous clip's motion and sound when the workflow has H3 motion-context Load/Save latent nodes; hard cut on those joins; other workflows unchanged; PR #97 (1.6.0)
- [2026-10-06 CLI authoring bridge](./2026-10-06-cli-authoring-bridge.md) — `calliope-cli`: write beats, cast, scenes, clips, and continuity from OpenCode or Cursor; long novels stay out of the in-app generator; hash guard, audit log, no delete / no model / no images-or-video; PR #92 (1.6.0)
- [2026-10-05 deterministic prompts + agent workspace + vision speed](./2026-10-05-deterministic-prompts-workspace-vision.md) — H3 prompts compile instantly (LLM only on Regenerate); your typed prompt wins verbatim; chain/continue + Video source picker removed (video input is workflow-owned); per-session agent scratch file tools for main + sub-agents; 4K vision images resized + cached; sub-agent reasoning streams live; includes PR #83 (1.5.9)
- [2026-09-27 story continuity plans](./2026-09-27-story-continuity.md) — one film plan per project shared by the Video tab and project-linked AI Canvas; H3 compiles a clip from that slice; the prompt modal shows continuity notes and Generate stays available (1.5.8)
- [2026-09-24 clip workflow + runtime budget](./2026-09-24-clip-workflow-runtime-budget.md) — workflow per clip (not per scene); target runtime is a budget that can shrink; media inputs that are directories fail fast with a node-naming error; attachment turns no longer crash the orchestrator, `ask_user` closes its tool batch (1.5.7)
- [2026-09-22 project name alias patch](./2026-09-22-project-name-alias.md) — `name` accepted for a project's title on the REST API and agent tools; fixes storyline builds dead-ending on a 422 (1.5.6)
- [2026-09-22 swarm render/scene fixes](./2026-09-22-swarm-render-scene-fixes.md) — video-role render tools reachable (ask_user recovery); story role gains scene tools; deep-link sessions no longer orphan; canvas auto-seeds new entities (1.5.5)
- [2026-09-19 steering + Asset Library + hardening](./2026-09-19-steering-library-hardening.md) — mid-run steering; Asset Library page (filter + lazy loading); canvas delete that deletes; agent-loop hardening batch; Build Scene Brief/Cut gates (1.5.4)
- [2026-09-16 SSR storage fix](./2026-09-16-ssr-storage-fix.md) — fix the `localStorage.getItem is not a function` crash on Node 22+; new `npm test` guard (1.5.3)
- [2026-09-16 multilingual UI](./2026-09-16-multilingual-ui.md) — seven-language UI (en/zh/es/fr/de/ja/ko); header language switcher; correct backend version; local start scripts (1.5.2)
- [2026-09-13 clip shot brief](./2026-09-13-clip-shot-brief.md) — per-clip brief in the Video composer; two-column Video stage (1.5.1)
- [2026-09-10 Build Scene + scene → clips](./2026-09-10-build-scene-clips.md) — 3D blockout composer; vision/doc input; 1 scene : N shot clips; faithful scripts (1.5.0)
- [2026-09-07 chunking + cards](./2026-09-07-chunking-cards.md) — Story/script generate in chunks; ask_user cards appear (1.4.1)
- [2026-09-06 canvas merge](./2026-09-06-canvas-merge.md) — AI Canvas merges Agents + Playground; skills, memory, question cards (1.4.0)
- [2026-08-31 hardening](./2026-08-31-hardening.md) — Prompt preview fails fast + never blocks Generate (1.3.2)
- [2026-08-31 patch](./2026-08-31-patch.md) — SvelteKit security bump so `npm audit fix --force` is never needed (1.3.1)
- [2026-08-31](./2026-08-31.md) — Prompt review gate, ComfyUI error surfacing, saved scene setups (1.3.0)
- [2026-08-29](./2026-08-29.md) — Model per agent + clip-native export fps + video-extend continue (1.2.3)
- [2026-08-24](./2026-08-24.md) — Agent + Assets Management (1.2.1)
- [2026-08-23](./2026-08-23.md) — 1.2.0 / 1.2.1 video, H3, picker, release notes
