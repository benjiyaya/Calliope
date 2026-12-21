"""3D Director Desk stage document — model, defaults, migration, prompt builder.

Ported from nexu-io/opentv (Apache-2.0): the stage document (``Stage3DState``),
its deterministic prompt-to-scene builder, the formations, the focal-length
math and the default camera set. Calliope additions: keyframe motion, gates,
and absolute asset paths.

The document is stored as ``shot_composition.scene_json`` (camelCase keys ARE
the wire format — the web editor's TypeScript types read it as-is).
"""
