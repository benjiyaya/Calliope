"""Native RTX VSR upscale job: streaming ffmpeg decode → NVIDIA VFX SDK → encode.

Memory is O(1) in the video length: one frame is decoded, pushed to the GPU
(one reusable CuPy array), upscaled by the SDK, copied back and written to the
encoder's stdin. A 1-hour video never sits in RAM — that is why upscaling is a
standalone asset job (one video file → one new MP4) and never part of the film
export pipeline.

Audio is carried over from the source file (stream-copied when MP4-compatible,
AAC otherwise); frame count / fps / duration are preserved, so the upscaled
file can replace the source clip on the editor timeline with trims intact.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import json
import logging
import os
import re
import shutil
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

from calliope import config
from calliope.export import runner as export_runner
from calliope.queue.manager import queue_manager
from calliope.upscale.sizing import quality_mode, resolve_target

logger = logging.getLogger("calliope.upscale")

PROGRESS_MIN_INTERVAL_SEC = 1.0
_MP4_AUDIO_COPYABLE = frozenset({"aac", "mp3", "ac3", "eac3", "alac"})

_progress: dict[int, dict[str, Any]] = {}


def progress_for(job_id: int) -> dict[str, Any] | None:
    """Live progress snapshot for a running upscale job (None when not running)."""
    snapshot = _progress.get(job_id)
    return dict(snapshot) if snapshot else None


def _cancelled() -> BaseException:
    from calliope.queue.worker import _CancelledByUser

    return _CancelledByUser()


def _safe_stem(stem: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", stem or "").strip("-.")
    return cleaned[:80] or "clip"


def _parse_rate(rate: Any) -> tuple[float, str]:
    """ffprobe rate string ("30000/1001") → (fps float, safe rational string)."""
    text = str(rate or "").strip()
    if "/" in text:
        num, _, den = text.partition("/")
        try:
            value = float(num) / float(den)
            if value > 0:
                return value, text
        except (ValueError, ZeroDivisionError):
            pass
    try:
        value = float(text)
        if value > 0:
            return value, f"{value:.6f}"
    except ValueError:
        pass
    return 30.0, "30/1"


async def probe_video_source(path: Path) -> dict[str, Any]:
    """ffprobe the source: display dimensions (rotation applied), fps, duration, audio."""
    ffprobe = export_runner._require_binary("ffprobe")
    proc = await asyncio.create_subprocess_exec(
        ffprobe,
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_streams",
        "-show_format",
        str(path),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out, err = await proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError(
            f"ffprobe failed for {path}: {err.decode('utf-8', 'replace')[-500:]}"
        )
    try:
        data = json.loads(out.decode("utf-8", "replace") or "{}")
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"ffprobe returned invalid JSON for {path}") from exc
    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if video is None:
        raise RuntimeError("The file has no video stream to upscale")
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    width = int(video.get("width") or 0)
    height = int(video.get("height") or 0)

    # ffmpeg auto-rotates on decode: compute the DISPLAY dimensions we will
    # actually receive over the rawvideo pipe (and encode without a rotation tag).
    rotation = 0
    for side in video.get("side_data_list") or []:
        if isinstance(side, dict) and side.get("rotation") is not None:
            try:
                rotation = int(float(side["rotation"]))
                break
            except (TypeError, ValueError):
                continue
    if rotation == 0:
        tags = video.get("tags") or {}
        try:
            rotation = int(float(tags.get("rotate") or 0))
        except (TypeError, ValueError):
            rotation = 0
    if abs(rotation) % 180 == 90:
        width, height = height, width

    fps, fps_rational = _parse_rate(video.get("r_frame_rate") or video.get("avg_frame_rate"))

    def _seconds(value: Any) -> float:
        try:
            return float(value or 0.0)
        except (TypeError, ValueError):
            return 0.0

    duration = (
        _seconds((data.get("format") or {}).get("duration"))
        or _seconds(video.get("duration"))
        or _seconds(audio.get("duration") if audio else 0)
    )
    return {
        "width": width,
        "height": height,
        "fps": round(fps, 6),
        "fps_rational": fps_rational,
        "duration": round(duration, 3),
        "has_audio": audio is not None,
        "audio_codec": str(audio.get("codec_name") or "") if audio else "",
        "rotation": rotation,
    }


def build_decode_cmd(src: Path) -> list[str]:
    """ffmpeg: source video → raw RGB24 frames on stdout (one frame at a time)."""
    ffmpeg = export_runner._require_binary("ffmpeg")
    return [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(src),
        "-map",
        "0:v:0",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-",
    ]


def build_encode_cmd(
    src: Path,
    out_path: Path,
    out_width: int,
    out_height: int,
    fps_rational: str,
    *,
    has_audio: bool,
    audio_codec: str = "",
) -> list[str]:
    """ffmpeg: raw RGB24 frames on stdin → H.264 MP4 (+ audio from the source)."""
    ffmpeg = export_runner._require_binary("ffmpeg")
    cmd = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{out_width}x{out_height}",
        "-r",
        fps_rational,
        "-i",
        "-",
    ]
    if has_audio:
        cmd += ["-i", str(src), "-map", "0:v:0", "-map", "1:a:0"]
    else:
        cmd += ["-map", "0:v:0"]
    cmd += ["-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p"]
    if has_audio:
        if (audio_codec or "").lower() in _MP4_AUDIO_COPYABLE:
            cmd += ["-c:a", "copy"]
        else:
            cmd += ["-c:a", "aac", "-b:a", "192k"]
    cmd += ["-movflags", "+faststart", str(out_path)]
    return cmd


def output_path(project_id: int, job_id: int, src: Path, out_width: int, out_height: int) -> Path:
    dest_dir = Path(config.settings.assets_dir) / str(project_id) / "upscale"
    return dest_dir / f"{_safe_stem(src.stem)}-job{job_id}-{out_width}x{out_height}.mp4"


async def run_upscale(
    job: dict[str, Any],
    payload: dict[str, Any],
    bus: Any,
    *,
    dry_run: bool = False,
) -> list[str]:
    """Run one upscale job; returns the output path list."""
    project_id = int(job["project_id"])
    job_id = int(job["id"])
    src = Path(str(payload.get("asset_path") or ""))
    if not src.is_file():
        raise RuntimeError(f"Source video not found: {src}")

    probe = await probe_video_source(src)
    out_w, out_h = resolve_target(
        probe["width"],
        probe["height"],
        scale=payload.get("scale"),
        target_width=payload.get("target_width"),
        target_height=payload.get("target_height"),
    )
    quality = quality_mode(
        payload.get("quality"), clean_source=bool(payload.get("clean_source"))
    )
    raw_strength = payload.get("strength")
    strength = 1.0 if raw_strength is None else float(raw_strength)

    dest = output_path(project_id, job_id, src, out_w, out_h)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dry_run:
        shutil.copyfile(src, dest)
        return [str(dest)]

    from calliope.upscale.engine import SuperResEngine, probe_capabilities

    caps = probe_capabilities()
    if not caps.get("available"):
        raise RuntimeError(caps.get("reason") or "RTX VSR is unavailable")

    part = dest.parent / f".{dest.stem}.{uuid.uuid4().hex[:8]}.part.mp4"
    frame_bytes = probe["width"] * probe["height"] * 3
    total_frames = (
        max(1, int(round(probe["duration"] * probe["fps"]))) if probe["duration"] else 0
    )
    start_message = (
        f"RTX VSR {probe['width']}x{probe['height']} → {out_w}x{out_h} ({quality.lower()})…"
    )
    _progress[job_id] = {
        "percent": 0.0,
        "message": start_message,
        "frames": 0,
        "total_frames": total_frames,
    }
    await bus.publish(
        "job.progress",
        {"job_id": job_id, "kind": "upscale", "percent": 0.0, "message": start_message},
    )

    engine = SuperResEngine(
        probe["width"],
        probe["height"],
        out_w,
        out_h,
        quality=quality,
        strength=strength,
    )
    dec: asyncio.subprocess.Process | None = None
    enc: asyncio.subprocess.Process | None = None
    dec_err_file = tempfile.TemporaryFile()
    enc_err_file = tempfile.TemporaryFile()
    # One dedicated worker thread keeps every CUDA call on the same thread
    # (the SDK effect + CuPy device context stay stable across frames).
    gpu_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    loop = asyncio.get_running_loop()
    try:
        await loop.run_in_executor(gpu_pool, engine.open)
        dec = await asyncio.create_subprocess_exec(
            *build_decode_cmd(src),
            stdout=asyncio.subprocess.PIPE,
            stderr=dec_err_file,
        )
        enc = await asyncio.create_subprocess_exec(
            *build_encode_cmd(
                src,
                part,
                out_w,
                out_h,
                probe["fps_rational"],
                has_audio=probe["has_audio"],
                audio_codec=probe["audio_codec"],
            ),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=enc_err_file,
        )
        export_runner.set_running(job_id, enc)

        assert dec.stdout is not None and enc.stdin is not None
        frames = 0
        last_publish = 0.0
        while True:
            if queue_manager.is_cancelled(job_id):
                raise _cancelled()
            try:
                frame = await dec.stdout.readexactly(frame_bytes)
            except asyncio.IncompleteReadError as eof:
                if eof.partial:
                    raise RuntimeError("ffmpeg decode produced a truncated frame") from eof
                break
            out_frame = await loop.run_in_executor(gpu_pool, engine.process, frame)
            try:
                enc.stdin.write(out_frame)
                await enc.stdin.drain()
            except (BrokenPipeError, ConnectionResetError) as exc:
                if queue_manager.is_cancelled(job_id):
                    raise _cancelled() from exc
                raise RuntimeError("ffmpeg encoder closed early") from exc
            frames += 1
            now = time.monotonic()
            percent = min(99.0, frames / total_frames * 100.0) if total_frames else 0.0
            if now - last_publish >= PROGRESS_MIN_INTERVAL_SEC:
                last_publish = now
                message = f"Upscaling frame {frames}" + (
                    f" / ~{total_frames}" if total_frames else ""
                )
                _progress[job_id] = {
                    "percent": round(percent, 1),
                    "message": message,
                    "frames": frames,
                    "total_frames": total_frames,
                }
                await bus.publish(
                    "job.progress",
                    {
                        "job_id": job_id,
                        "kind": "upscale",
                        "percent": round(percent, 1),
                        "message": message,
                    },
                )

        try:
            enc.stdin.close()
        except OSError:
            pass
        dec_rc = await dec.wait()
        enc_rc = await enc.wait()
        if queue_manager.is_cancelled(job_id):
            raise _cancelled()
        if dec_rc != 0:
            dec_err_file.seek(0)
            tail = dec_err_file.read().decode("utf-8", "replace")[-800:]
            raise RuntimeError(f"ffmpeg decode failed (exit {dec_rc}): {tail}")
        if enc_rc != 0:
            enc_err_file.seek(0)
            tail = enc_err_file.read().decode("utf-8", "replace")[-800:]
            raise RuntimeError(f"ffmpeg encode failed (exit {enc_rc}): {tail}")
        if frames == 0:
            raise RuntimeError("No video frames were decoded from the source")
        os.replace(part, dest)
        _progress[job_id] = {
            "percent": 100.0,
            "message": "Upscale complete",
            "frames": frames,
            "total_frames": total_frames,
        }
        await bus.publish(
            "job.progress",
            {"job_id": job_id, "kind": "upscale", "percent": 100.0, "message": "Upscale complete"},
        )
        return [str(dest)]
    except BaseException:
        for proc in (dec, enc):
            if proc is not None and proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    finally:
        if enc is not None:
            export_runner.clear_running(job_id, enc)
        try:
            await loop.run_in_executor(gpu_pool, engine.close)
        except Exception:  # noqa: BLE001 - cleanup must not mask the job outcome
            logger.exception("Upscale engine close failed (job %s)", job_id)
        gpu_pool.shutdown(wait=False)
        dec_err_file.close()
        enc_err_file.close()
        _progress.pop(job_id, None)
