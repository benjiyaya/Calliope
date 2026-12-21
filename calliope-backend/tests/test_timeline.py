"""Project timeline API + auto-seed (video editor cut)."""

from __future__ import annotations

import json

import pytest

from calliope.config import settings
from calliope.db import get_db
from calliope.timeline.seed import clip_dialog_lines, dialogue_cues, seed_timeline


def _project(client, title="Cut"):
    return client.post("/api/projects", json={"title": title}).json()["id"]


def _scene(client, pid, order, heading, dialog=None, duration=5):
    return client.post(
        f"/api/projects/{pid}/scenes",
        json={"order_index": order, "heading": heading, "dialog": dialog, "duration_sec": duration},
    ).json()


def _clip_row(pid, scene_id, index=1):
    conn = get_db(settings.db_path)
    try:
        return dict(
            conn.execute(
                "SELECT * FROM clips WHERE scene_id = ? AND project_id = ? ORDER BY order_index, id",
                (scene_id, pid),
            ).fetchall()[index - 1]
        )
    finally:
        conn.close()


def _set_clip(pid, clip_id, **cols):
    conn = get_db(settings.db_path)
    try:
        assignments = ", ".join(f"{k} = ?" for k in cols)
        conn.execute(f"UPDATE clips SET {assignments} WHERE id = ?", (*cols.values(), clip_id))
        conn.commit()
    finally:
        conn.close()


def _asset(pid: int, name: str) -> str:
    """A real (empty) file under the test assets dir — the API refuses paths
    anywhere else."""
    path = settings.assets_dir / str(pid) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    return str(path)


def _doc(pid: int, **clip_over):
    asset = _asset(pid, "a.mp4")
    clip = {
        "id": "clip-a",
        "label": "A",
        "track": "video",
        "assetPath": asset,
        "kind": "video",
        "startSec": 0,
        "durationSec": 4,
        "trimStartSec": 0,
        "trimEndSec": 4,
    }
    clip.update(clip_over)
    return {"aspectRatio": "16:9", "fps": 24, "resolution": "1080p", "clips": [clip], "subtitles": []}


# ── seed ────────────────────────────────────────────────────────────────────


def test_get_timeline_seeds_from_rendered_clips(client):
    pid = _project(client)
    s_a = _scene(client, pid, 1, "Opening", duration=6)
    s_b = _scene(client, pid, 2, "Chase")
    _scene(client, pid, 3, "No video yet")
    _set_clip(pid, _clip_row(pid, s_a["id"])["id"], clip_path="a.mp4")
    _set_clip(pid, _clip_row(pid, s_b["id"])["id"], clip_path="b.mp4")

    body = client.get(f"/api/projects/{pid}/timeline").json()
    assert body["persisted"] is False
    assert body["updated_at"] is None
    doc = body["timeline"]
    assert [c["label"] for c in doc["clips"]] == ["#1 · Opening", "#2 · Chase"]
    assert [c["startSec"] for c in doc["clips"]] == [0, 6]
    assert doc["clips"][0]["durationSec"] == 6
    assert doc["clips"][0]["transitionIn"] == "none"
    # The legacy stitch crossfades every ordinary join.
    assert doc["clips"][1]["transitionIn"] == "fade"
    assert doc["clips"][1]["transitionDurationSec"] == 0.5
    assert doc["clips"][0]["clipId"] == _clip_row(pid, s_a["id"])["id"]
    # Script dialogue ships soft (track + .srt), never burned unasked.
    assert doc["burnSubtitles"] is False
    assert doc["softSubtitles"] is True
    assert doc["keepClipAudio"] is True
    assert doc["aspectRatio"] == "16:9" and doc["resolution"] == "1080p"


def test_seed_hard_cut_at_motion_context_continuation(client):
    pid = _project(client)
    s_a = _scene(client, pid, 1, "A")
    s_b = _scene(client, pid, 2, "B")
    a_id = _clip_row(pid, s_a["id"])["id"]
    b_id = _clip_row(pid, s_b["id"])["id"]
    _set_clip(pid, a_id, clip_path="a.mp4")
    _set_clip(pid, b_id, clip_path="b.mp4", video_settings_json=json.dumps({"continued_from_clip_id": a_id}))

    doc = client.get(f"/api/projects/{pid}/timeline").json()["timeline"]
    assert [c["transitionIn"] for c in doc["clips"]] == ["none", "none"]


def test_seed_multi_clip_scene_labels_and_dialogue_cues(client):
    pid = _project(client)
    dialog = "ALICE: Hello there.\nBOB: Who are you?\n(nobody speaks this)"
    s = _scene(client, pid, 1, "Hall", dialog=dialog, duration=10)
    first = _clip_row(pid, s["id"], 1)["id"]
    client.post(
        f"/api/projects/{pid}/scenes/{s['id']}/clips",
        json={"order_index": 2, "duration_sec": 4, "dialog_lines_covered": [2]},
    )
    _set_clip(pid, first, clip_path="a.mp4", dialog_lines_covered="[1]", duration_sec=6)
    b_id = _clip_row(pid, s["id"], 2)["id"]
    _set_clip(pid, b_id, clip_path="b.mp4")

    doc = client.get(f"/api/projects/{pid}/timeline").json()["timeline"]
    assert [c["label"] for c in doc["clips"]] == ["#1.1 · Hall", "#1.2 · Hall"]
    assert [c["startSec"] for c in doc["clips"]] == [0, 6]
    cues = doc["subtitles"]
    # The speaker prefix is stage directions for the model, not caption text.
    assert [c["text"] for c in cues] == ["Hello there.", "Who are you?"]
    assert cues[0]["startSec"] >= 0 and cues[0]["endSec"] <= 6
    assert cues[1]["startSec"] >= 6 and cues[1]["endSec"] <= 10


def test_clip_dialog_lines_parses_json_column_and_strips_speaker():
    clip = {
        "dialog": "ALICE: Hi.\nBOB: Yo.\nCAROL (whispers): psst",
        "dialog_lines_covered": "[2, 3, 9]",
    }
    assert clip_dialog_lines(clip) == ["Yo.", "psst"]
    assert clip_dialog_lines({"dialog_lines_covered": "not json", "dialog": "x"}) == []
    assert dialogue_cues(7, ["a", "b"], 10, 4) == [
        {"id": "sub-clip7-1", "startSec": 10.0, "endSec": 11.95, "text": "a"},
        {"id": "sub-clip7-2", "startSec": 12.0, "endSec": 13.95, "text": "b"},
    ]


def test_seed_trusts_planned_lengths_unless_probed_ones_are_given(client):
    # The editor's first load seeds the planned lengths (no ffprobe on open)…
    pid = _project(client)
    s = _scene(client, pid, 1, "A", duration=4)
    cid = _clip_row(pid, s["id"])["id"]
    _set_clip(pid, cid, clip_path="a.mp4")
    (planned,) = seed_timeline(pid)["clips"]
    assert (planned["durationSec"], planned["trimEndSec"]) == (4, 4)
    # Absent, not null: the web reconciler tests `=== undefined`.
    assert "sourceDurationSec" not in planned

    # …while a never-saved export must play every clip in full like the
    # legacy stitch, so it seeds the REAL lengths (observed live: a planned
    # 4 s on a 6.29 s render truncated the film by 2.3 s).
    (real,) = seed_timeline(pid, real_durations={cid: 6.292})["clips"]
    assert (real["durationSec"], real["trimEndSec"], real["sourceDurationSec"]) == (
        6.292,
        6.292,
        6.292,
    )
    # A clip the probe could not read keeps its planned length.
    (fallback,) = seed_timeline(pid, real_durations={})["clips"]
    assert fallback["durationSec"] == 4


def test_never_saved_export_seeds_from_probed_lengths(client, monkeypatch):
    import asyncio

    import calliope.timeline.render as render_mod
    import calliope.timeline.seed as seed_mod
    from calliope.export import runner as export_runner

    pid = _project(client)
    s = _scene(client, pid, 1, "A", duration=4)
    cid = _clip_row(pid, s["id"])["id"]
    _set_clip(pid, cid, clip_path="a.mp4")
    seen = {}

    async def fake_probe(project_id):
        return {cid: 9.5}

    async def fake_render(doc, dest, **kwargs):
        seen["durations"] = [c.durationSec for c in doc.video_clips()]
        seen["fps"] = kwargs.get("fps")
        return [str(dest)]

    class Bus:
        async def publish(self, *args, **kwargs):
            return None

    monkeypatch.setattr(seed_mod, "probe_clip_durations", fake_probe)
    monkeypatch.setattr(render_mod, "render_timeline", fake_render)

    out = asyncio.run(
        export_runner._run_timeline_export(
            {"id": 77, "project_id": pid}, Bus(), saved=None, dry_run=False
        )
    )
    assert len(out) == 1
    assert seen["durations"] == [9.5]
    # A never-saved cut lets the clips' own majority frame rate decide.
    assert seen["fps"] is None


# ── save / reload / conflict ────────────────────────────────────────────────


def test_put_then_get_round_trip_and_stale_409(client):
    pid = _project(client)
    doc = _doc(pid)
    doc["clips"][0]["thumbnailUrl"] = "/thumb/a.jpg"  # presentation-only extra

    saved = client.put(f"/api/projects/{pid}/timeline", json={"timeline": doc})
    assert saved.status_code == 200, saved.text
    updated_at = saved.json()["updated_at"]
    assert updated_at
    # Unknown fields survive the round trip; numbers are normalized.
    assert saved.json()["timeline"]["clips"][0]["thumbnailUrl"] == "/thumb/a.jpg"

    got = client.get(f"/api/projects/{pid}/timeline").json()
    assert got["persisted"] is True
    assert got["updated_at"] == updated_at
    assert got["timeline"]["clips"][0]["id"] == "clip-a"

    stale = client.put(
        f"/api/projects/{pid}/timeline",
        json={"timeline": doc, "base_updated_at": "2000-01-01 00:00:00.000"},
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "stale_timeline"
    assert stale.json()["detail"]["updated_at"] == updated_at

    fresh = client.put(
        f"/api/projects/{pid}/timeline", json={"timeline": doc, "base_updated_at": updated_at}
    )
    assert fresh.status_code == 200


def test_consecutive_saves_get_distinct_tokens(client):
    pid = _project(client)
    doc = _doc(pid)
    first = client.put(f"/api/projects/{pid}/timeline", json={"timeline": doc}).json()["updated_at"]
    second = client.put(f"/api/projects/{pid}/timeline", json={"timeline": doc}).json()["updated_at"]
    assert first != second


def test_put_rejects_media_outside_assets_dir(client):
    pid = _project(client)
    doc = _doc(pid)
    doc["clips"][0]["assetPath"] = "C:/Windows/win.ini"
    r = client.put(f"/api/projects/{pid}/timeline", json={"timeline": doc})
    assert r.status_code == 422
    assert "outside the assets directory" in r.json()["detail"]


@pytest.mark.parametrize(
    "bad",
    [
        {"durationSec": -1},
        {"assetPath": ""},
        {"kind": "audio"},  # an audio file on the video track
    ],
)
def test_put_rejects_invalid_clips_with_location(client, bad):
    pid = _project(client)
    doc = _doc(pid)
    doc["clips"][0].update(bad)
    r = client.put(f"/api/projects/{pid}/timeline", json={"timeline": doc})
    assert r.status_code == 422
    assert r.json()["detail"].startswith("Invalid timeline — clips.0")


def test_reset_returns_to_seed(client):
    pid = _project(client)
    _scene(client, pid, 1, "A")
    _set_clip(pid, _clip_row(pid, _scene(client, pid, 2, "B")["id"])["id"], clip_path="b.mp4")
    client.put(f"/api/projects/{pid}/timeline", json={"timeline": _doc(pid)})
    assert client.get(f"/api/projects/{pid}/timeline").json()["persisted"] is True

    body = client.delete(f"/api/projects/{pid}/timeline").json()
    assert body["deleted"] is True
    assert body["persisted"] is False
    assert [c["label"] for c in body["timeline"]["clips"]] == ["#2 · B"]
    assert client.get(f"/api/projects/{pid}/timeline").json()["persisted"] is False


def test_timeline_404_for_unknown_project(client):
    assert client.get("/api/projects/999999/timeline").status_code == 404
    assert (
        client.put("/api/projects/999999/timeline", json={"timeline": _doc(1)}).status_code == 404
    )


# ── export source selection ─────────────────────────────────────────────────


def test_export_defaults_to_timeline_once_saved(client):
    pid = _project(client)
    client.put(f"/api/projects/{pid}/timeline", json={"timeline": _doc(pid)})

    r = client.post(f"/api/jobs/projects/{pid}/export")
    assert r.status_code == 200, r.text
    assert r.json()["job"]["payload"] == {"source": "timeline"}

    forced = client.post(f"/api/jobs/projects/{pid}/export", json={"source": "auto"})
    # No clip in the clips table has a video → the legacy precondition holds.
    assert forced.status_code == 400


def test_export_timeline_source_bypasses_clips_table_precondition(client):
    pid = _project(client)
    # A cut made of library uploads: nothing in clips has a video.
    client.put(f"/api/projects/{pid}/timeline", json={"timeline": _doc(pid)})

    assert client.post(f"/api/jobs/projects/{pid}/export", json={"source": "timeline"}).status_code == 200
    assert client.post(f"/api/jobs/projects/{pid}/export", json={"source": "nonsense"}).status_code == 422


def test_timeline_export_job_dry_run(client):
    import time

    pid = _project(client)
    client.put(f"/api/projects/{pid}/timeline", json={"timeline": _doc(pid)})
    job = client.post(f"/api/jobs/projects/{pid}/export").json()["job"]

    final = None
    for _ in range(40):
        time.sleep(0.25)
        got = client.get(f"/api/jobs/{job['id']}").json()
        if got["status"] in {"done", "failed"}:
            final = got
            break
    assert final is not None and final["status"] == "done", final
    assert len(final["output_paths"]) == 1
    assert final["output_paths"][0].replace("\\", "/").endswith(f"cut-job{job['id']}.mp4")


def test_timeline_export_fails_when_no_video_clip(client):
    import time

    pid = _project(client)
    doc = _doc(pid)
    doc["clips"] = []
    client.put(f"/api/projects/{pid}/timeline", json={"timeline": doc})
    job = client.post(f"/api/jobs/projects/{pid}/export", json={"source": "timeline"}).json()["job"]

    final = None
    for _ in range(40):
        time.sleep(0.25)
        got = client.get(f"/api/jobs/{job['id']}").json()
        if got["status"] in {"done", "failed"}:
            final = got
            break
    assert final is not None and final["status"] == "failed"
    assert "video track" in final["error"]


# ── probe ───────────────────────────────────────────────────────────────────


def test_probe_reports_missing_and_outside_paths(client):
    pid = _project(client)
    inside = _asset(pid, "gone.mp4")
    inside_missing = str(settings.assets_dir / str(pid) / "nope.mp4")
    r = client.post(
        f"/api/projects/{pid}/timeline/probe",
        json={"paths": [inside_missing, "C:/Windows/win.ini", inside]},
    )
    assert r.status_code == 200
    media = r.json()["media"]
    assert media[inside_missing] == {"exists": False}
    assert media["C:/Windows/win.ini"] == {"exists": False}
    # The empty file exists but is not media: reported, never a 500.
    assert media[inside]["exists"] is True
