"""Timeline renderer: the ffmpeg pipeline behind the video editor's export.

Ported from nexu-io/opentv ``server/media/ffmpeg.ts::stitchClips`` (Apache-2.0)
as Python + asyncio. Five stages, one ffmpeg pass each:

  1. normalize — every clip becomes a segment at the cut's size/fps (trim,
     speed, color grade, audio volume), so the join works on one timebase;
  2. join — xfade/acrossfade where the incoming clip declares a transition,
     concat elsewhere (concat-demuxer ``-c copy`` when nothing transitions);
  3. mix — voiceover / BGM / SFX amix'ed over the clip audio, then Calliope's
     EBU R128 loudness pass (the legacy export's target, so an untrimmed cut
     sounds like the old stitch);
  4. captions — burned through libass, or a selectable mov_text track; a .srt
     sidecar is written either way;
  5. publish — atomic rename of the staged movie.

Every ``build_*`` / ``plan_*`` function is pure (unit-tested without ffmpeg);
only ``render_timeline`` runs processes. Cancellation reuses
``export.runner``'s running-process registry, so Cancel keeps killing ffmpeg.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import time
import uuid
from pathlib import Path
from typing import Any, Awaitable, Callable

from calliope.export import runner as export_runner
from calliope.timeline import srt as srt_tools
from calliope.timeline.models import (
    MAX_SPEED,
    MIN_SPEED,
    EditorTimelineClip,
    EditorTimelineState,
)

logger = logging.getLogger("calliope.timeline.render")

Progress = Callable[[float, str], Awaitable[None]]

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
VALID_XFADE_TRANSITIONS = ("fade", "dissolve", "wipeleft", "wiperight", "slideleft")
AUDIO_RATE = 48000
AUDIO_BITRATE = "192k"
ANULLSRC = f"anullsrc=channel_layout=stereo:sample_rate={AUDIO_RATE}"
AFORMAT = f"aformat=sample_rates={AUDIO_RATE}:channel_layouts=stereo"
# EBU R128 then back to 48 kHz: loudnorm resamples to 192 kHz internally and
# never resamples back (same note as export/runner.py).
LOUDNORM = "loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000"
_AUDIO_OUT = ("-c:a", "aac", "-b:a", AUDIO_BITRATE, "-ar", str(AUDIO_RATE), "-ac", "2")
_FASTSTART = ("-movflags", "+faststart")

ROLE_BY_TRACK = {"audio-vo": "voiceover", "audio-bgm": "bgm", "audio-sfx": "sfx"}

_encoder_cache: dict[str, list[str]] = {}
_libass_cache: dict[str, bool] = {}


def _f(value: float, digits: int = 3) -> str:
    """Compact fixed-point number for filter args (never scientific notation)."""
    return f"{value:.{digits}f}".rstrip("0").rstrip(".") or "0"


def editor_dimensions(aspect_ratio: str, resolution: str) -> tuple[int, int]:
    """Output size per aspect/resolution (opentv server/workflows/editor-render.ts)."""
    tall = resolution in ("1080p", "2k", "4k")
    sizes = {
        "16:9": (1920, 1080) if tall else (1280, 720),
        "1:1": (1080, 1080) if tall else (720, 720),
        "4:3": (1440, 1080) if tall else (960, 720),
        "3:4": (1080, 1440) if tall else (720, 960),
        "9:16": (1080, 1920) if tall else (720, 1280),
    }
    return sizes.get(aspect_ratio, sizes["9:16"])


def frame_count(seconds: float, fps: float) -> int:
    """A duration in whole video frames at ``fps`` (at least one)."""
    return max(1, round(seconds * fps))


def frame_cap(frames: int, fps: float) -> list[str]:
    """Output options that end a stream at exactly ``frames`` video frames.

    An input-side ``-t`` keeps the partially covered frame: a 6.292 s trim at
    24 fps is 151.008 frames and encodes 152 — one extra frame per clip, which
    drifted long films against the editor's timeline (observed live: 3 clips
    exported 17.000 s for a 16.877 s cut). Frame N starts at N/fps, so a limit
    1 ms before that boundary excludes it and costs the audio one millisecond.
    ``-shortest`` is no replacement: it also drops video when audio runs short."""
    return ["-t", _f(frames / fps - 0.001, 6)]


# ── probes ──────────────────────────────────────────────────────────────────


async def probe_media(path: str | Path) -> dict[str, Any]:
    """ffprobe one media file into the shape the editor's reconciler reads."""
    ffprobe = export_runner._require_binary("ffprobe")
    proc = await asyncio.create_subprocess_exec(
        ffprobe,
        "-v",
        "error",
        "-show_entries",
        "format=duration:stream=codec_type,r_frame_rate,width,height,duration",
        "-of",
        "json",
        str(path),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out, err = await proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed for {path}: {err.decode('utf-8', 'replace')[-500:]}")
    try:
        data = json.loads(out.decode("utf-8", "replace") or "{}")
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"ffprobe returned invalid JSON for {path}") from exc
    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)

    def stream_duration(stream: dict[str, Any] | None) -> float:
        try:
            return float(stream.get("duration") or 0.0) if stream else 0.0
        except (TypeError, ValueError):
            return 0.0

    format_duration = 0.0
    try:
        format_duration = float((data.get("format") or {}).get("duration") or 0.0)
    except (TypeError, ValueError):
        format_duration = 0.0
    duration = format_duration or stream_duration(video) or stream_duration(audio)
    return {
        "durationSec": round(duration, 3),
        "videoDurationSec": round(stream_duration(video) or duration, 3),
        "hasVideo": video is not None,
        "hasAudio": audio is not None,
        "fps": round(export_runner.parse_rate(video.get("r_frame_rate") if video else None), 3),
        "width": int(video.get("width") or 0) if video else 0,
        "height": int(video.get("height") or 0) if video else 0,
    }


# ── stage 1: normalize ──────────────────────────────────────────────────────


def resolve_filter_preset(preset: str | None) -> str | None:
    return {
        "noir": "hue=s=0,eq=contrast=1.15",
        "cinema": "eq=contrast=1.08:saturation=0.92",
        "warm": "colorbalance=rs=.08:gs=.02:bs=-.08",
        "cool": "colorbalance=rs=-.08:gs=.02:bs=.10",
        "vivid": "eq=contrast=1.08:saturation=1.28",
    }.get(preset or "")


def build_clip_video_filter(
    clip: EditorTimelineClip, width: int, height: int, fps: float, speed: float, is_image: bool
) -> str:
    """Letterbox to the cut's frame, color grade, retime, conform fps/pixel format."""
    parts = [
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1"
    ]
    preset_filter = resolve_filter_preset(clip.filterPreset)
    if preset_filter:
        parts.append(preset_filter)
    eq_params: list[str] = []
    if clip.brightness is not None and clip.brightness != 0:
        eq_params.append(f"brightness={max(-1.0, min(1.0, clip.brightness)):.3f}")
    if clip.contrast is not None and clip.contrast != 1:
        eq_params.append(f"contrast={max(0.0, min(3.0, clip.contrast)):.3f}")
    if clip.saturation is not None and clip.saturation != 1:
        eq_params.append(f"saturation={max(0.0, min(3.0, clip.saturation)):.3f}")
    if eq_params:
        parts.append(f"eq={':'.join(eq_params)}")
    if not is_image and speed != 1:
        parts.append(f"setpts=PTS/{speed:.4f}")
    parts.append(f"fps={_f(fps, 6)}")
    parts.append("format=yuv420p")
    return ",".join(parts)


def plan_segment_args(
    clip: EditorTimelineClip,
    src: Path,
    seg_path: Path,
    *,
    width: int,
    height: int,
    fps: float,
    keep_clip_audio: bool,
    probe: dict[str, Any],
    encoder_args: list[str],
) -> list[str]:
    """ffmpeg args that turn one timeline clip into a normalized segment.

    Images loop for their duration over silence; videos are trimmed with input
    ``-ss/-t`` (fast seek), retimed, graded, and keep their own sound unless
    muted, silenced, or ``keep_clip_audio`` is off."""
    is_image = clip.kind == "image" or src.suffix.lower() in IMAGE_EXTENSIONS
    audio_out = (*_AUDIO_OUT,)

    if is_image:
        seg_dur = max(0.5, clip.durationSec)
        return [
            "-y",
            "-loop", "1",
            "-t", _f(seg_dur),
            "-i", str(src),
            "-f", "lavfi",
            "-t", _f(seg_dur),
            "-i", ANULLSRC,
            "-vf", build_clip_video_filter(clip, width, height, fps, 1.0, True),
            *encoder_args,
            "-pix_fmt", "yuv420p",
            *audio_out,
            "-shortest",
            *frame_cap(frame_count(seg_dur, fps), fps),
            str(seg_path),
        ]

    if not probe.get("hasVideo"):
        raise RuntimeError(f"Input clip has no video stream: {src}")
    speed = min(MAX_SPEED, max(MIN_SPEED, clip.speed if clip.speed else 1.0))
    vf = build_clip_video_filter(clip, width, height, fps, speed, False)

    args: list[str] = ["-y"]
    trim_start = max(0.0, clip.trimStartSec or 0.0)
    if trim_start > 0:
        args += ["-ss", _f(trim_start)]
    has_trim_range = clip.trimEndSec is not None and clip.trimEndSec > 0
    trim_source_dur = max(0.2, clip.trimEndSec - trim_start) if has_trim_range else None
    if trim_source_dur is not None:
        args += ["-t", _f(trim_source_dur)]
    args += ["-i", str(src)]
    # How long the clip plays on the timeline (after speed): the segment ends
    # on the nearest whole frame of it.
    played_sec = trim_source_dur / speed if trim_source_dur is not None else float(clip.durationSec)
    cap = frame_cap(frame_count(played_sec, fps), fps)

    use_original_audio = keep_clip_audio and probe.get("hasAudio") and clip.muted is not True
    if not use_original_audio:
        raw_source_dur = (
            trim_source_dur
            if trim_source_dur is not None
            else (
                clip.durationSec * speed
                if clip.durationSec > 0
                else (probe.get("videoDurationSec") or probe.get("durationSec") or 5.0)
            )
        )
        args += ["-f", "lavfi", "-t", _f(max(0.5, raw_source_dur / speed)), "-i", ANULLSRC]
    args += ["-vf", vf]

    if use_original_audio:
        def played_sec(source_sec: float) -> float:
            limit = (
                trim_source_dur / speed
                if trim_source_dur is not None
                else (clip.durationSec if clip.durationSec > 0 else float("inf"))
            )
            return min(max(0.0, source_sec - trim_start) / speed, limit)

        af: list[str] = []
        if speed != 1:
            af.append(f"atempo={speed:.4f}")
        if clip.volume is not None and clip.volume != 1:
            af.append(f"volume={max(0.0, clip.volume)}")
        # Sound that ends before its picture would pull later clips' sound
        # forward across transitions — pad it to the picture's length.
        af.append(
            f"apad=whole_dur={played_sec(probe.get('videoDurationSec') or probe.get('durationSec') or 0.0):.6f}"
        )
        args += ["-af", ",".join(af), "-map", "0:v:0", "-map", "0:a:0"]
    else:
        args += ["-map", "0:v:0", "-map", "1:a:0", "-shortest"]

    args += [*encoder_args, "-pix_fmt", "yuv420p", *audio_out, *cap, str(seg_path)]
    return args


# ── stage 2: join ───────────────────────────────────────────────────────────


def join_transitions(clips: list[EditorTimelineClip]) -> list[bool]:
    """Per clip: does its ``transitionIn`` produce an xfade with the previous?"""
    return [i > 0 and clips[i].transitionIn in VALID_XFADE_TRANSITIONS for i in range(len(clips))]


def _concat_entry(path: Path) -> str:
    """One concat-demuxer list line (single quotes escaped the way ffmpeg reads)."""
    return "file '" + str(path).replace("'", "'\\''") + "'"


def xfade_seconds(built: float, clip: EditorTimelineClip, next_dur: float, fps: float = 24.0) -> float:
    """Seconds of crossfade a join actually gets: 0 for a plain cut; otherwise
    the requested duration shrunk to 45 % of either side (floor one frame) —
    and 0 again when even that cannot fit on both sides (a hard cut instead).

    Snapped to whole frames so xfade's offsets land on frame boundaries."""
    if clip.transitionIn not in VALID_XFADE_TRANSITIONS:
        return 0.0
    frame = 1.0 / fps
    trans = max(frame, min(clip.transitionDurationSec or 0.5, built * 0.45, next_dur * 0.45))
    trans = frame_count(trans, fps) / fps
    if built <= trans + 0.05 or next_dur <= trans + 0.05:
        return 0.0
    return trans


def join_total_sec(
    clips: list[EditorTimelineClip], seg_durations: list[float], fps: float = 24.0
) -> float:
    """The cut's computed length: every crossfade overlaps ``trans`` seconds."""
    total = float(seg_durations[0])
    for i in range(1, len(seg_durations)):
        total += seg_durations[i] - xfade_seconds(total, clips[i], seg_durations[i], fps)
    return round(max(total, 0.1), 6)


def build_join_args(
    seg_paths: list[Path],
    clips: list[EditorTimelineClip],
    seg_durations: list[float],
    out_path: Path,
    *,
    encoder_args: list[str],
    fps: float = 24.0,
    total_sec: float | None = None,
) -> tuple[list[str], Path | None]:
    """xfade/acrossfade chain for transitioned joins, concat elsewhere.

    Returns ``(args, concat_list_path)``; the list file is set only for the
    concat-demuxer fallback (no transitions at all, stream copy).

    The output is capped at ``total_sec`` (default: ``join_total_sec``) in
    whole frames — see ``frame_cap``. ``seg_durations`` should be the
    segments' lengths in whole frames (the pipeline probes them)."""
    if total_sec is None:
        total_sec = join_total_sec(clips, seg_durations, fps)
    limit = frame_cap(frame_count(total_sec, fps), fps)
    if not any(join_transitions(clips)):
        list_path = out_path.with_name("concat.txt")
        list_path.write_text("\n".join(_concat_entry(p) for p in seg_paths), encoding="utf-8")
        return (
            [
                "-y", "-f", "concat", "-safe", "0", "-i", str(list_path),
                "-c", "copy", *_FASTSTART, *limit, str(out_path),
            ],
            list_path,
        )

    args: list[str] = ["-y"]
    for path in seg_paths:
        args += ["-i", str(path)]

    steps: list[str] = []
    current_v, current_a = "[0:v]", "[0:a]"
    current_dur = seg_durations[0]
    for i in range(1, len(seg_paths)):
        clip = clips[i]
        last = i == len(seg_paths) - 1
        out_v = "[vout]" if last else f"[vx{i}]"
        out_a = "[aout]" if last else f"[ax{i}]"

        trans_dur = xfade_seconds(current_dur, clip, seg_durations[i], fps)
        if trans_dur > 0:
            offset = max(0.0, round(current_dur - trans_dur, 3))
            steps.append(
                f"{current_v}[{i}:v]xfade=transition={clip.transitionIn}:duration={trans_dur:.3f}:"
                f"offset={offset:.3f}{out_v}"
            )
            steps.append(f"{current_a}[{i}:a]acrossfade=d={trans_dur:.3f}:c1=tri:c2=tri{out_a}")
        else:
            steps.append(f"{current_v}[{i}:v]concat=n=2:v=1:a=0{out_v}")
            steps.append(f"{current_a}[{i}:a]concat=n=2:v=0:a=1{out_a}")
        current_dur = current_dur + seg_durations[i] - trans_dur
        current_v, current_a = out_v, out_a

    args += [
        "-filter_complex", ";".join(steps),
        "-map", "[vout]", "-map", "[aout]",
        *encoder_args,
        "-pix_fmt", "yuv420p",
        *_AUDIO_OUT,
        *_FASTSTART,
        *limit,
        str(out_path),
    ]
    return args, None


# ── stage 3: mix ────────────────────────────────────────────────────────────


def build_mix_args(
    video_path: Path,
    tracks: list[dict[str, Any]],
    total_video_sec: float,
    out_path: Path,
) -> list[str]:
    """Lay voiceover / BGM / SFX over the clip audio and loudness-normalize.

    Video is stream-copied. ``amix … duration=first`` ends the sound with the
    picture — an output limit such as ``-shortest`` would also drop copied
    video frames."""
    args: list[str] = ["-y", "-i", str(video_path)]
    parts: list[str] = []
    inputs = ["[0:a]"]
    for idx, track in enumerate(tracks):
        index = idx + 1
        if track.get("loop"):
            args += ["-stream_loop", "-1"]
        args += ["-i", str(track["path"])]
        default_vol = 0.25 if track.get("role") == "bgm" else 1.0
        vol = track.get("volume")
        vol = default_vol if vol is None else vol
        delay_ms = max(0, round(float(track.get("startSec") or 0.0) * 1000))
        label = f"[a{index}]"

        chain: list[str] = [AFORMAT]
        has_start = track.get("trimStartSec") is not None and track["trimStartSec"] > 0
        has_dur = track.get("durationSec") is not None and track["durationSec"] > 0
        if has_start or has_dur:
            trim = []
            if has_start:
                trim.append(f"start={_f(track['trimStartSec'])}")
            if has_dur:
                trim.append(f"duration={_f(track['durationSec'])}")
            chain.append(f"atrim={':'.join(trim)},asetpts=PTS-STARTPTS")
        chain.append(f"volume={vol}")
        if delay_ms > 0:
            chain.append(f"adelay={delay_ms}|{delay_ms}")
        if track.get("loop"):
            chain.append(f"atrim=0:{_f(total_video_sec)}")
        parts.append(f"[{index}:a]{','.join(chain)}{label}")
        inputs.append(label)

    end = _f(total_video_sec)
    if len(inputs) > 1:
        parts.append(
            f"{''.join(inputs)}amix=inputs={len(inputs)}:duration=first:"
            f"dropout_transition=2:normalize=0,atrim=end={end},{LOUDNORM}[aout]"
        )
    else:
        parts.append(f"[0:a]atrim=end={end},{LOUDNORM}[aout]")

    args += [
        "-filter_complex", ";".join(parts),
        "-map", "0:v:0", "-map", "[aout]",
        "-c:v", "copy",
        *_AUDIO_OUT,
        *_FASTSTART,
        str(out_path),
    ]
    return args


# ── stage 4: captions ───────────────────────────────────────────────────────


def build_soft_subtitle_args(video_path: Path, srt_path: Path, out_path: Path) -> list[str]:
    """Attach the cues as a selectable mov_text track (video and audio copied)."""
    return [
        "-y",
        "-i", str(video_path),
        "-i", str(srt_path),
        "-map", "0:v:0", "-map", "0:a:0", "-map", "1:0",
        "-c:v", "copy", "-c:a", "copy", "-c:s", "mov_text",
        "-metadata:s:s:0", "language=und",
        *_FASTSTART,
        str(out_path),
    ]


def caption_layout(width: int, height: int) -> tuple[int, int]:
    """(font px, max units per line) for burned captions."""
    size = max(14, round(min(width, height) * 0.055))
    return size, max(1, int(width * 0.85 / size))


def srt_force_style(size: int, height: int, font: str) -> str:
    """Plain-SRT burn style. SRT uses a 288-unit ASS canvas."""
    font_size = _f(size * 1.3 * 288 / height, 2)
    outline = _f(size * 0.055 * 288 / height, 2)
    return (
        f"FontName={font},FontSize={font_size},Bold=1,Alignment=2,MarginV=20,"
        f"PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,BorderStyle=1,"
        f"Outline={outline},Shadow=0"
    )


def build_burn_args(
    out_path: Path,
    *,
    ass_file: str | None,
    srt_file: str | None,
    force_style: str | None,
    encoder_args: list[str],
) -> list[str]:
    """Burn captions with libass. File names are relative: the command runs
    with the private work directory as cwd, so a path never enters the filter
    expression (backslashes and colons would need escaping there)."""
    if ass_file:
        vf = f"subtitles=filename={ass_file}"
    elif srt_file:
        vf = f"subtitles=filename={srt_file}"
        if force_style:
            vf += f":force_style='{force_style}'"
    else:
        raise ValueError("burn needs an ASS or an SRT file")
    return [
        "-y",
        "-i", "captions-in.mp4",
        "-vf", vf,
        "-map", "0:v:0", "-map", "0:a?",
        "-c:a", "copy",
        *encoder_args,
        "-pix_fmt", "yuv420p",
        str(out_path),
    ]


# ── process helpers ─────────────────────────────────────────────────────────


async def _run(
    args: list[str],
    *,
    label: str,
    job_id: int | None,
    expected_sec: float = 0.0,
    on_progress: Callable[[float], None] | None = None,
    cwd: Path | None = None,
) -> None:
    ffmpeg = export_runner._require_binary("ffmpeg")
    cmd = [ffmpeg, "-nostdin", "-nostats", "-progress", "pipe:1", *args]
    logger.info("%s: %s", label, " ".join(cmd))
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=str(cwd) if cwd else None,
    )
    if job_id is not None:
        export_runner.set_running(job_id, proc)
    last_emit = 0.0
    try:
        assert proc.stdout is not None and proc.stderr is not None
        # Drain stderr concurrently — a full pipe buffer would deadlock ffmpeg.
        stderr_task = asyncio.create_task(proc.stderr.read())
        while True:
            line = await proc.stdout.readline()
            if not line:
                break
            text = line.decode("utf-8", "replace").strip()
            if not text.startswith("out_time_us=") or expected_sec <= 0:
                continue
            try:
                out_us = int(text.split("=", 1)[1])
            except ValueError:
                continue
            now = time.monotonic()
            if on_progress and now - last_emit >= 0.5:
                last_emit = now
                on_progress(min(1.0, max(0.0, out_us / (expected_sec * 1_000_000))))
        stderr_bytes = await stderr_task
        returncode = await proc.wait()
    finally:
        if job_id is not None:
            export_runner.clear_running(job_id, proc)
    if returncode != 0:
        tail = stderr_bytes.decode("utf-8", "replace")[-2000:]
        raise RuntimeError(f"ffmpeg {label} failed (exit {returncode}): {tail}")


async def _encoder_args(width: int, height: int, fps: float) -> list[str]:
    ffmpeg = export_runner._require_binary("ffmpeg")
    cached = _encoder_cache.get(ffmpeg)
    if cached is None:
        proc = await asyncio.create_subprocess_exec(
            ffmpeg, "-hide_banner", "-encoders",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        out, _ = await proc.communicate()
        encoders = out.decode("utf-8", "replace")
        if re.search(r"\blibx264\b", encoders):
            cached = ["-c:v", "libx264", "-preset", "medium", "-crf", "20"]
        elif re.search(r"\blibopenh264\b", encoders):
            bitrate = min(50_000_000, max(500_000, round(width * height * fps * 0.15)))
            cached = ["-c:v", "libopenh264", "-b:v", str(bitrate)]
        else:
            raise RuntimeError("FFmpeg needs libx264 or libopenh264 to export H.264 video")
        _encoder_cache[ffmpeg] = cached
    return cached


async def _has_libass() -> bool:
    ffmpeg = export_runner._require_binary("ffmpeg")
    if ffmpeg not in _libass_cache:
        proc = await asyncio.create_subprocess_exec(
            ffmpeg, "-hide_banner", "-filters",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        out, _ = await proc.communicate()
        _libass_cache[ffmpeg] = bool(re.search(r"\bsubtitles\s+V->V", out.decode("utf-8", "replace")))
    return _libass_cache[ffmpeg]


def audio_tracks_for(doc: EditorTimelineState) -> list[dict[str, Any]]:
    """Non-video, unmuted clips as absolute-positioned mix tracks."""
    tracks: list[dict[str, Any]] = []
    for clip in doc.audio_clips():
        tracks.append(
            {
                "path": clip.assetPath,
                "role": ROLE_BY_TRACK.get(clip.track, "voiceover"),
                "startSec": clip.startSec,
                "trimStartSec": clip.trimStartSec,
                "durationSec": clip.durationSec,
                "volume": clip.volume,
                "loop": False,
                "id": clip.id,
            }
        )
    return tracks


def export_cues(doc: EditorTimelineState) -> list[dict[str, Any]]:
    """Visible, non-blank cues with their resolved style, in time order."""
    if doc.subtitle_mode() == "off":
        return []
    cues = [
        {
            "startSec": c.startSec,
            "endSec": c.endSec,
            "text": c.text,
            "style": c.style or doc.defaultSubtitleStyle or "classic",
        }
        for c in doc.subtitles
        if (c.text or "").strip()
    ]
    cues.sort(key=lambda c: (c["startSec"], c["endSec"]))
    return cues


# ── the pipeline ────────────────────────────────────────────────────────────


async def render_timeline(
    doc: EditorTimelineState,
    dest: Path,
    *,
    job_id: int | None = None,
    fps: float | None = None,
    on_progress: Progress | None = None,
) -> list[str]:
    """Render one timeline to ``dest`` (.mp4); returns the produced paths
    (movie, plus the .srt sidecar when there were cues).

    ``fps=None`` lets the clips' own majority frame rate decide (legacy rule)."""
    clips = doc.video_clips()
    if not clips:
        raise RuntimeError("No clips on the video track — add at least one to export")
    pump = _ProgressPump(on_progress)

    width, height = editor_dimensions(doc.aspectRatio, doc.resolution)
    keep_clip_audio = doc.keepClipAudio is not False

    dest.parent.mkdir(parents=True, exist_ok=True)
    # Stage on the destination filesystem so publishing never copies a partial
    # movie, and the rename is atomic.
    work = dest.parent / f".timeline-{job_id or 'x'}-{uuid.uuid4().hex[:8]}"
    work.mkdir(parents=True, exist_ok=True)

    async def stage(percent: float, message: str) -> None:
        if on_progress:
            await on_progress(percent, message)

    try:
        # 1. normalize
        sources: list[Path] = []
        probes: list[dict[str, Any]] = []
        for clip in clips:
            src = Path(clip.assetPath)
            if not src.is_file():
                raise RuntimeError(f"Missing media for '{clip.label or clip.id}': {src}")
            sources.append(src)
            probes.append(
                {}
                if clip.kind == "image" or src.suffix.lower() in IMAGE_EXTENSIONS
                else await probe_media(src)
            )

        # fps=None: a cut that was never saved follows the clips' own majority
        # rate, exactly like the legacy stitch (export.runner.target_fps).
        if fps:
            fps = float(fps)
        elif any(p.get("fps") for p in probes):
            fps = export_runner.target_fps(probes)
        else:
            fps = float(doc.fps)
        encoder_args = await _encoder_args(width, height, fps)

        seg_paths: list[Path] = []
        per_clip = 65.0 / len(clips)
        for i, clip in enumerate(clips):
            seg = work / f"seg-{i:03d}.mp4"
            args = plan_segment_args(
                clip, sources[i], seg,
                width=width, height=height, fps=fps,
                keep_clip_audio=keep_clip_audio, probe=probes[i], encoder_args=encoder_args,
            )
            base = 5.0 + per_clip * i
            await stage(base, f"Normalizing clip {i + 1}/{len(clips)}…")
            await _run(
                args, label=f"normalize #{i}", job_id=job_id,
                expected_sec=float(clip.durationSec),
                on_progress=pump.ffmpeg(base, per_clip, f"Normalizing clip {i + 1}/{len(clips)}…"),
            )
            seg_paths.append(seg)

        # 2. join
        await stage(72.0, "Joining clips…")
        # Each segment's real length in whole frames of its PICTURE (the
        # segment cap makes that the clip's rounded duration; probing it keeps
        # the join honest when a source simply ran short).
        seg_durations = []
        for i, seg in enumerate(seg_paths):
            info = await probe_media(seg)
            video_sec = (
                info["videoDurationSec"] or info["durationSec"] or float(clips[i].durationSec) or 3.0
            )
            seg_durations.append(frame_count(max(0.4, video_sec), fps) / fps)
        expected_total = join_total_sec(clips, seg_durations, fps)
        joined = work / "joined.mp4"
        join_args, _concat_list = build_join_args(
            seg_paths, clips, seg_durations, joined, encoder_args=encoder_args,
            fps=fps, total_sec=expected_total,
        )
        await _run(
            join_args, label="join", job_id=job_id, expected_sec=expected_total,
            on_progress=pump.ffmpeg(72.0, 10.0, "Joining clips…"),
        )
        # The PICTURE decides the cut's length from here on: AAC priming can
        # leave the audio a frame longer than the video, and a container-level
        # duration is the longest stream — taking it carried a silent tail
        # through amix (observed live: 16.92 s of video, 17.00 s of audio).
        joined_info = await probe_media(joined)
        total_sec = float(
            joined_info["videoDurationSec"] or joined_info["durationSec"] or expected_total
        )

        # 3. mix
        await stage(83.0, "Mixing audio…")
        current = joined
        tracks = [t for t in audio_tracks_for(doc) if Path(t["path"]).is_file()]
        mixed = work / "mixed.mp4"
        await _run(
            build_mix_args(joined, tracks, total_sec, mixed),
            label="mix", job_id=job_id, expected_sec=total_sec,
            on_progress=pump.ffmpeg(83.0, 4.0, "Mixing audio…"),
        )
        current = mixed

        # 4. captions
        sidecar: Path | None = None
        cues = export_cues(doc)
        resolved = srt_tools.limit_srt_to_video(srt_tools.build_srt_from_cues(cues), total_sec) if cues else ""
        if resolved.strip():
            await stage(88.0, "Rendering subtitles…")
            (work / "subtitles.srt").write_text(resolved, encoding="utf-8")
            if doc.subtitle_mode() == "burn":
                if not await _has_libass():
                    raise RuntimeError(
                        "Burning subtitles needs FFmpeg with the libass subtitles filter "
                        "(switch Subtitles to 'Soft track' to export without burning)"
                    )
                size, max_units = caption_layout(width, height)
                font = srt_tools.subtitle_font()
                burn_cues = srt_tools.caption_cues(resolved, max_units, cues)
                if any(c["style"] for c in burn_cues):
                    (work / "editor.ass").write_text(
                        srt_tools.editor_ass(burn_cues, width, height, size, font),
                        encoding="utf-8",
                    )
                    burn = build_burn_args(
                        Path("captions.mp4"), ass_file="editor.ass", srt_file=None,
                        force_style=None, encoder_args=encoder_args,
                    )
                else:
                    (work / "burn.srt").write_text(
                        srt_tools.build_srt_from_cues([
                            {"startSec": c["start"] / 1000, "endSec": c["end"] / 1000, "text": c["text"]}
                            for c in burn_cues
                        ]),
                        encoding="utf-8",
                    )
                    burn = build_burn_args(
                        Path("captions.mp4"), ass_file=None, srt_file="burn.srt",
                        force_style=srt_force_style(size, height, font),
                        encoder_args=encoder_args,
                    )
                # Relative names + cwd = work dir: no path enters the filter graph.
                current.replace(work / "captions-in.mp4")
                await _run(
                    burn, label="burn subtitles", job_id=job_id, expected_sec=total_sec,
                    on_progress=pump.ffmpeg(88.0, 7.0, "Burning subtitles…"),
                    cwd=work,
                )
                current = work / "captions.mp4"
            else:
                subtitled = work / "subtitled.mp4"
                try:
                    await _run(
                        build_soft_subtitle_args(current, work / "subtitles.srt", subtitled),
                        label="soft subtitles", job_id=job_id,
                    )
                    current = subtitled
                except RuntimeError:
                    # Fall back to the unsubtitled movie if mov_text muxing fails.
                    logger.exception("Soft subtitle mux failed; exporting without the track")
            sidecar = dest.with_suffix(".srt")
            sidecar.write_text(resolved, encoding="utf-8")

        # 5. publish
        await stage(97.0, "Finalizing…")
        current.replace(dest)
        await pump.drain()
        return [str(dest), *([str(sidecar)] if sidecar else [])]
    finally:
        shutil.rmtree(work, ignore_errors=True)


class _ProgressPump:
    """ffmpeg's stdout is read synchronously; the reporter is async. Each
    ffmpeg fraction schedules one task and ``drain`` awaits them all before
    the pipeline returns, so a failed publish is never silently dropped."""

    def __init__(self, report: Progress | None) -> None:
        self._report = report
        self._tasks: set[asyncio.Task[None]] = set()

    def ffmpeg(self, start: float, span: float, message: str) -> Callable[[float], None] | None:
        if self._report is None:
            return None

        def on_fraction(fraction: float) -> None:
            percent = max(0.0, min(99.0, start + span * fraction))
            task = asyncio.get_running_loop().create_task(self._report(percent, message))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

        return on_fraction

    async def drain(self) -> None:
        if self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)
