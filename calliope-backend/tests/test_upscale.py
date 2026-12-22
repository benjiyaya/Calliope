"""Native RTX VSR upscaler: sizing/quality math, ffmpeg command builders,
router validation, and a real tiny upscale through the NVIDIA VFX SDK."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from calliope.config import settings
from calliope.db import get_db, migrate_db
from calliope.upscale import engine, runner
from calliope.upscale.sizing import align8, quality_mode, resolve_target

HAS_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
CAPS = engine.probe_capabilities()


def _make_clip(
    path: Path, *, width: int = 64, height: int = 64, duration: float = 0.5, audio: bool = True
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-f", "lavfi", "-i", f"testsrc=size={width}x{height}:rate=12:duration={duration}",
    ]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p"]
    if audio:
        cmd += ["-c:a", "aac", "-shortest"]
    cmd += [str(path)]
    subprocess.run(cmd, check=True, capture_output=True)


def _probe(path: Path) -> dict:
    out = subprocess.run(
        [
            "ffprobe", "-v", "error", "-print_format", "json",
            "-show_streams", "-show_format", str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return json.loads(out)


# ── sizing + quality ───────────────────────────────────────────────────────


def test_align_and_scale_targets():
    assert align8(180) == 176  # round-half-to-even: 22.5 → 22 * 8
    assert align8(181) == 184
    assert align8(1) == 16
    assert resolve_target(1280, 720, scale=2) == (2560, 1440)
    assert resolve_target(1280, 720, scale=1.5) == (1920, 1080)
    assert resolve_target(1280, 720, target_height=2160) == (3840, 2160)
    assert resolve_target(1280, 720, target_width=2560, target_height=1440) == (2560, 1440)


def test_target_must_be_larger_and_within_sdk_limits():
    with pytest.raises(ValueError, match="greater than 1"):
        resolve_target(640, 360, scale=1.0)
    with pytest.raises(ValueError, match="larger"):
        resolve_target(640, 360, target_width=640, target_height=360)
    with pytest.raises(ValueError, match="16384"):
        resolve_target(4096, 2160, scale=5)
    with pytest.raises(ValueError, match="at most"):
        resolve_target(640, 360, scale=9)


def test_quality_modes_and_clean_source():
    assert quality_mode("high") == "HIGH"
    assert quality_mode(None) == "HIGH"
    assert quality_mode("ultra", clean_source=True) == "HIGHBITRATE_ULTRA"
    assert quality_mode("low", clean_source=True) == "HIGHBITRATE_LOW"
    with pytest.raises(ValueError):
        quality_mode("bogus")


def test_ffmpeg_command_builders(tmp_path):
    src = tmp_path / "in.mp4"
    out = tmp_path / "out.part.mp4"
    decode = runner.build_decode_cmd(src)
    assert "rawvideo" in decode and "rgb24" in decode
    assert decode[-1] == "-" and decode[-2] == "rgb24"
    encode = runner.build_encode_cmd(
        src, out, 1280, 720, "24000/1001", has_audio=True, audio_codec="aac"
    )
    joined = " ".join(encode)
    assert "-s 1280x720" in joined and "-r 24000/1001" in joined
    assert "-c:a copy" in joined and "-map 1:a:0" in joined
    assert "-movflags +faststart" in joined and encode[-1] == str(out)
    # Non-MP4-compatible audio is transcoded instead of copied.
    transcode = runner.build_encode_cmd(
        src, out, 640, 360, "24/1", has_audio=True, audio_codec="pcm_s16le"
    )
    assert "-c:a aac" in " ".join(transcode)
    # Silent source: no second input / audio map.
    silent = runner.build_encode_cmd(src, out, 640, 360, "24/1", has_audio=False)
    assert "-c:a" not in " ".join(silent) and silent.count("-i") == 1


# ── router ─────────────────────────────────────────────────────────────────


def _project(client) -> int:
    res = client.post("/api/projects", json={"title": "Up", "idea": "x"})
    assert res.status_code == 200, res.text
    return int(res.json()["id"])


def test_capabilities_endpoint(client, monkeypatch):
    monkeypatch.setattr(
        engine,
        "probe_capabilities",
        lambda refresh=False: {"available": True, "device": "RTX", "sdk": "1.3.1"},
    )
    res = client.get("/api/jobs/upscale/capabilities")
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True and body["available"] is True and body["device"] == "RTX"


def test_upscale_endpoint_refuses_when_unavailable(client, monkeypatch):
    pid = _project(client)
    monkeypatch.setattr(
        engine,
        "probe_capabilities",
        lambda refresh=False: {"available": False, "reason": "cuda missing"},
    )
    res = client.post(
        f"/api/jobs/projects/{pid}/upscale",
        json={"asset_path": str(Path(settings.assets_dir) / "x.mp4")},
    )
    assert res.status_code == 503
    assert "cuda missing" in res.json()["detail"]


def test_upscale_endpoint_validates_path_and_project(client, monkeypatch):
    pid = _project(client)
    monkeypatch.setattr(
        engine, "probe_capabilities", lambda refresh=False: {"available": True}
    )
    monkeypatch.setattr("calliope.routers.jobs.queue_manager.paused", True, raising=False)
    from calliope.queue.manager import queue_manager

    previous = queue_manager.paused
    queue_manager.paused = True
    try:
        outside = client.post(
            f"/api/jobs/projects/{pid}/upscale",
            json={"asset_path": "C:/Windows/System32/x.mp4"},
        )
        assert outside.status_code == 422
        missing = client.post(
            f"/api/jobs/projects/{pid}/upscale",
            json={"asset_path": str(Path(settings.assets_dir) / "nope.mp4")},
        )
        assert missing.status_code == 422
        video = Path(settings.assets_dir) / "1" / "clip.mp4"
        video.parent.mkdir(parents=True, exist_ok=True)
        video.write_bytes(b"not a real video")
        no_project = client.post(
            "/api/jobs/projects/99999/upscale",
            json={"asset_path": str(video)},
        )
        assert no_project.status_code == 404
        ok = client.post(
            f"/api/jobs/projects/{pid}/upscale",
            json={"asset_path": str(video), "scale": 2, "quality": "ultra", "clean_source": True},
        )
        assert ok.status_code == 200, ok.text
        job = ok.json()["job"]
        assert job["kind"] == "upscale" and job["status"] == "pending"
        assert job["payload"]["scale"] == 2 and job["payload"]["clean_source"] is True

        # A second request for the same source supersedes the pending first one.
        again = client.post(
            f"/api/jobs/projects/{pid}/upscale", json={"asset_path": str(video), "scale": 4}
        )
        assert again.status_code == 200
        conn = get_db(settings.db_path)
        try:
            old = conn.execute(
                "SELECT status, error FROM jobs WHERE id = ?", (job["id"],)
            ).fetchone()
        finally:
            conn.close()
        assert old["status"] == "failed" and "superseded" in old["error"]
    finally:
        queue_manager.paused = previous


def test_cancel_upscale_job_kills_local_process_path(client, monkeypatch):
    pid = _project(client)
    from calliope.queue.manager import queue_manager

    previous = queue_manager.paused
    queue_manager.paused = True
    killed: list[int] = []
    monkeypatch.setattr("calliope.routers.jobs.kill_running", lambda job_id: killed.append(job_id))
    try:
        video = Path(settings.assets_dir) / "1" / "clip.mp4"
        video.parent.mkdir(parents=True, exist_ok=True)
        video.write_bytes(b"x")
        monkeypatch.setattr(engine, "probe_capabilities", lambda refresh=False: {"available": True})
        created = client.post(
            f"/api/jobs/projects/{pid}/upscale", json={"asset_path": str(video)}
        ).json()["job"]
        res = client.post(f"/api/jobs/{created['id']}/cancel")
        assert res.status_code == 200
        assert killed == [created["id"]]  # local kill path, no Comfy interrupt
    finally:
        queue_manager.paused = previous


# ── runner ─────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_runner_dry_run_copies_source(tmp_path, monkeypatch):
    if not HAS_FFMPEG:
        pytest.skip("ffmpeg not installed")
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "assets_dir", tmp_path / "assets")
    await migrate_db(settings.db_path)
    src = tmp_path / "assets" / "1" / "clip.mp4"
    _make_clip(src)

    class Bus:
        async def publish(self, *_a, **_k):
            return None

    outputs = await runner.run_upscale(
        {"id": 7, "project_id": 1}, {"asset_path": str(src), "scale": 2}, Bus(), dry_run=True
    )
    assert len(outputs) == 1 and Path(outputs[0]).is_file()
    assert Path(outputs[0]).read_bytes() == src.read_bytes()


@pytest.mark.asyncio
async def test_runner_real_upscale_preserves_duration_fps_audio(tmp_path, monkeypatch):
    if not HAS_FFMPEG:
        pytest.skip("ffmpeg not installed")
    if not CAPS.get("available"):
        pytest.skip(f"RTX VSR unavailable: {CAPS.get('reason')}")
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "assets_dir", tmp_path / "assets")
    await migrate_db(settings.db_path)
    src = tmp_path / "assets" / "1" / "clip.mp4"
    _make_clip(src, width=64, height=64, duration=0.5, audio=True)

    events: list[tuple[str, dict]] = []

    class Bus:
        async def publish(self, event_type, data=None):
            events.append((event_type, data or {}))

    outputs = await runner.run_upscale(
        {"id": 11, "project_id": 1},
        {"asset_path": str(src), "scale": 2, "quality": "high"},
        Bus(),
    )
    assert len(outputs) == 1
    out = Path(outputs[0])
    assert out.is_file() and out.name.endswith("-128x128.mp4")
    probe = _probe(out)
    video = next(s for s in probe["streams"] if s["codec_type"] == "video")
    audio = next(s for s in probe["streams"] if s["codec_type"] == "audio")
    assert (video["width"], video["height"]) == (128, 128)
    assert video["codec_name"] == "h264" and audio["codec_name"] == "aac"
    # Frame count + fps preserved.
    src_probe = _probe(src)
    src_video = next(s for s in src_probe["streams"] if s["codec_type"] == "video")
    assert video.get("nb_frames") == src_video.get("nb_frames")
    assert video["r_frame_rate"] == src_video["r_frame_rate"]
    progress = [data for kind, data in events if kind == "job.progress"]
    assert progress and progress[-1]["percent"] == 100.0
    assert not list((tmp_path / "assets" / "1" / "upscale").glob("*.part.mp4"))


@pytest.mark.asyncio
async def test_runner_cancel_cleans_up_partial_file(tmp_path, monkeypatch):
    if not HAS_FFMPEG:
        pytest.skip("ffmpeg not installed")
    if not CAPS.get("available"):
        pytest.skip(f"RTX VSR unavailable: {CAPS.get('reason')}")
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "assets_dir", tmp_path / "assets")
    await migrate_db(settings.db_path)
    conn = get_db(settings.db_path)
    try:
        cur = conn.execute("INSERT INTO projects (title, idea) VALUES ('Up', 'x')")
        pid = int(cur.lastrowid)
        cur = conn.execute(
            "INSERT INTO jobs (project_id, kind, status, error) "
            "VALUES (?, 'upscale', 'failed', 'cancelled')",
            (pid,),
        )
        job_id = int(cur.lastrowid)
        conn.commit()
    finally:
        conn.close()
    src = tmp_path / "assets" / "1" / "clip.mp4"
    _make_clip(src, width=64, height=64, duration=0.5, audio=False)

    class Bus:
        async def publish(self, *_a, **_k):
            return None

    from calliope.queue.worker import _CancelledByUser

    with pytest.raises(_CancelledByUser):
        await runner.run_upscale(
            {"id": job_id, "project_id": pid},
            {"asset_path": str(src), "scale": 2},
            Bus(),
        )
    out_dir = tmp_path / "assets" / str(pid) / "upscale"
    if out_dir.exists():
        assert not list(out_dir.glob("*.part.mp4"))
        assert not list(out_dir.glob("*-job*.mp4"))
