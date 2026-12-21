"""Project timeline (video editor cut) — document model, seeding, and rendering.

The timeline is one ``EditorTimelineState`` document per project, ported from
opentv (Apache-2.0). It is the single source of truth for film export once a
row exists in ``edit_timeline``; projects that never opened the editor keep
the legacy auto-stitch, which the seed reproduces exactly.
"""
