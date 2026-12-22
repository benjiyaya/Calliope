# Motion Recipes — Director Desk

Timing and choreography judgment for keyframed blockout motion on the Director
Desk stage (the same discipline as classic animation-timing practice, expressed
as stage-tool calls). Times are seconds; the timeline max is 60.

## Core pattern: stage → commit

1. `update_actor` — stage the pose (position, `rotation_y`, `pose_joints`)
2. `add_keyframe(actor_id, time)` — pin it
3. change only `time` between commits — interpolation does the rest

Between two keyframes the viewport eases (smoothstep) position, facing, scale
and joints. Spacing controls speed; what you stage controls meaning.

## Easing without an easing control

- **Ease-out** — sample the curve: for a 3 s walk to x=6, key t=0 (x=0),
  t=0.6 (x≈3.4), t=1.5 (x≈5.4), t=3 (x=6).
- **Linear** — 3+ evenly spaced keys flatten the smoothstep.
- **Anticipation** — before the main move, key a small pose in the OPPOSITE
  direction (torso lean back, arm back) one beat early.

## Canonical recipes

**Walk-across:** key the start pose at t=0; `update_actor` position B +
`rotation_y` facing the path → `add_keyframe` at t=d. Mid key at t=d/2 with a
slight y bounce (±0.05) if the walk should feel alive.

**Jump:** crouch (torso lean, legs bent via `pose_joints`) at t=0 → apex
(position y +1, legs extended) at t=0.5 → landing (y 0, knees bent) at t=1 →
settle at t=1.3. The crouch IS the anticipation.

**Head turn / look:** keep position fixed; set `head_yaw`/`head_pitch` joints,
key at 0.2, then turn to the new heading at 0.8.

**Door / prop interaction:** walk to the prop, hold key 0.3 s, raise the arm
(`leftArmRaise`/`leftElbow`) + key, move the prop (`update_prop`) on the beat.

**Two actors crossing:** key actor A's whole track first, then actor B;
overlap the mid times so the crossing reads as intentional.

**Group blocking:** `apply_formation` places the cast (dialogue / chase /
standoff / trio) — key t=0 AFTER the formation so the first pose matches.

## Timing vocabulary

| Read | Key spacing |
|---|---|
| Snap / impact | ≤ 0.2 s |
| Normal action | 0.5–1.5 s |
| Drift / ambience | 3 s+ |
| Hold | duplicate the pose at a later time (never delete the last key) |

## Failure handling

- Actor jumps back mid-playback: a stale keyframe is being sampled —
  `get_stage`, find it, `update_keyframe` or `move_keyframe_time` (don't
  re-stage over it).
- `add_keyframe` refused at t>60: the timeline caps at 60 s — widen the
  choreography, don't fight the cap.
- Actor stops moving: the track only interpolates between ≥2 keyframes; a
  single keyframe holds a pose.
- A pose looks wrong after joint edits: `update_actor` with `pose_joints: {}`
  clears the overrides back to the preset.

## Video → blockout (attached clip recreation)

An attached video arrives as ~8 evenly-spaced frames, each stamped with its
time (`frame at 1.25s`). The frames ARE the storyboard — recreate what you see
instead of improvising.

1. **Read the frames in order** — subjects, start/end positions, the big pose
   changes between consecutive frames.
2. **Build the cast** — `build_stage_from_prompt` for the environment if the
   clip shows one, or `add_actor` per subject, positioned to match frame 1.
3. **Key the opening pose** — `update_actor` to match frame 1 →
   `add_keyframe(actor_id, 0)`.
4. **Walk the frames** — for each later frame at time t stage the change
   (`update_actor` position/rotation/joints) → `add_keyframe(actor_id, t)`
   using the FRAME's timestamp. Key every subject on the SAME timestamps.
5. **Finish** — `set_playback(duration_sec=<clip length>)`, then say what you
   captured and what you approximated.

Fidelity rules: 2–3 keys on fast travel beats one guess; camera motion in the
clip is not subject motion (use camera pins / `set_camera_move` for that); 8
frames can't hold every beat — prioritize start, contact, recoil, end.
