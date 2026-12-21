"""Timeline renderer: pure ffmpeg command builders, subtitles, and one real render.

The builders are the Python port of opentv's ``stitchClips``; each test pins
the argument shape the ffmpeg filter graph depends on. The last test runs real
ffmpeg (skipped when the binary is missing) so a filter typo cannot ship.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from calliope.export import runner as export_runner
from calliope.timeline import render, srt
from calliope.timeline.models import EditorTimelineClip, EditorTimelineState

HAS_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def _clip(**over) -> EditorTimelineClip:
    base = {
        "id": "c1",
        "label": "Clip",
        "track": "video",
        "assetPath": "a.mp4",
        "kind": "video",
        "startSec": 0,
        "durationSec": 5,
        "trimStartSec": 0,
        "trimEndSec": 5,
        "speed": 1,
        "volume": 1,
        "muted": False,
        "brightness": 0,
        "contrast": 1,
        "saturation": 1,
        "filterPreset": "none",
        "transitionIn": "none",
        "transitionDurationSec": 0.5,
    }
    base.update(over)
    return EditorTimelineClip.model_validate(base)


def _doc(clips, **over) -> EditorTimelineState:
    base = {"aspectRatio": "16:9", "fps": 24, "resolution": "1080p", "clips": clips, "subtitles": []}
    base.update(over)
    return EditorTimelineState.model_validate(base)


def _join(args: list[str]) -> str:
    return " ".join(args)


# ── dimensions / filters ────────────────────────────────────────────────────


def test_editor_dimensions_per_aspect_and_resolution():
    assert render.editor_dimensions("16:9", "1080p") == (1920, 1080)
    assert render.editor_dimensions("16:9", "720p") == (1280, 720)
    assert render.editor_dimensions("9:16", "1080p") == (1080, 1920)
    assert render.editor_dimensions("1:1", "720p") == (720, 720)
    assert render.editor_dimensions("4:3", "1080p") == (1440, 1080)
    assert render.editor_dimensions("whatever", "1080p") == (1080, 1920)


def test_clip_video_filter_grade_speed_fps():
    clip = _clip(filterPreset="warm", brightness=0.2, contrast=1.5, saturation=0.5)
    vf = render.build_clip_video_filter(clip, 1920, 1080, 24, 1.5, False)
    assert vf.startswith(
        "scale=1920:1080:force_original_aspect_ratio=decrease,"
        "pad=1920:1080:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1"
    )
    assert "colorbalance=rs=.08:gs=.02:bs=-.08" in vf
    assert "eq=brightness=0.200:contrast=1.500:saturation=0.500" in vf
    assert "setpts=PTS/1.5000" in vf
    assert vf.endswith(",fps=24,format=yuv420p")


def test_clip_video_filter_clamps_and_skips_neutral_values():
    # The model rejects out-of-range grades on save; the filter still clamps,
    # because a document written by an older client must not break ffmpeg.
    clip = _clip()
    clip.brightness, clip.contrast, clip.saturation = 5, 9, -2
    vf = render.build_clip_video_filter(clip, 1280, 720, 23.976, 1, False)
    assert "eq=brightness=1.000:contrast=3.000:saturation=0.000" in vf
    assert "setpts" not in vf
    assert "fps=23.976" in vf


# ── stage 1: normalize ──────────────────────────────────────────────────────


def test_segment_args_video_keeps_own_audio_with_trim_speed_volume():
    clip = _clip(trimStartSec=1, trimEndSec=4, speed=1.5, volume=0.5)
    args = render.plan_segment_args(
        clip, Path("a.mp4"), Path("seg.mp4"),
        width=1280, height=720, fps=24, keep_clip_audio=True,
        probe={"hasVideo": True, "hasAudio": True, "durationSec": 6, "videoDurationSec": 6},
        encoder_args=["-c:v", "libx264"],
    )
    joined = _join(args)
    # Input-side seek/trim before -i, then the clip filter.
    assert joined.index("-ss 1") < joined.index("-t 3") < joined.index("-i a.mp4")
    assert "-vf " in joined and "setpts=PTS/1.5000" in joined
    assert "-af atempo=1.5000,volume=0.5,apad=whole_dur=2.000000" in joined
    assert "-map 0:v:0 -map 0:a:0" in joined
    # 3 s of source at 1.5x = 2 s = 48 frames, ended on that frame boundary.
    assert joined.endswith("-ar 48000 -ac 2 -t 1.999 seg.mp4")
    assert "anullsrc" not in joined


def test_segment_args_muted_or_silent_clip_gets_silence():
    for clip, probe in (
        (_clip(muted=True), {"hasVideo": True, "hasAudio": True, "durationSec": 5}),
        (_clip(), {"hasVideo": True, "hasAudio": False, "durationSec": 5}),
    ):
        args = render.plan_segment_args(
            clip, Path("a.mp4"), Path("seg.mp4"),
            width=1280, height=720, fps=24, keep_clip_audio=True, probe=probe,
            encoder_args=["-c:v", "libx264"],
        )
        joined = _join(args)
        assert "-f lavfi -t 5 -i anullsrc=channel_layout=stereo:sample_rate=48000" in joined
        assert "-map 0:v:0 -map 1:a:0 -shortest" in joined
        assert "-t 5" in joined  # output limited to the clip's duration


def test_segment_args_keep_clip_audio_off_silences_everything():
    args = render.plan_segment_args(
        _clip(), Path("a.mp4"), Path("seg.mp4"),
        width=1280, height=720, fps=24, keep_clip_audio=False,
        probe={"hasVideo": True, "hasAudio": True, "durationSec": 5},
        encoder_args=["-c:v", "libx264"],
    )
    assert "anullsrc" in _join(args)


def test_segment_args_image_loops_for_its_duration():
    clip = _clip(id="img", kind="image", assetPath="still.png", durationSec=3.2)
    args = render.plan_segment_args(
        clip, Path("still.png"), Path("seg.mp4"),
        width=1080, height=1920, fps=24, keep_clip_audio=True, probe={},
        encoder_args=["-c:v", "libx264"],
    )
    joined = _join(args)
    assert joined.startswith("-y -loop 1 -t 3.2 -i still.png -f lavfi -t 3.2 -i anullsrc")
    assert "setpts" not in joined and "-shortest" in joined


def test_segment_args_reject_video_file_without_video_stream():
    with pytest.raises(RuntimeError, match="no video stream"):
        render.plan_segment_args(
            _clip(), Path("a.mp3"), Path("seg.mp4"),
            width=1280, height=720, fps=24, keep_clip_audio=True,
            probe={"hasVideo": False, "hasAudio": True}, encoder_args=[],
        )


# ── stage 2: join ───────────────────────────────────────────────────────────


def test_join_args_xfade_chain_offsets():
    clips = [_clip(id="a"), _clip(id="b", transitionIn="fade"), _clip(id="c", transitionIn="dissolve", transitionDurationSec=1)]
    args, list_file = render.build_join_args(
        [Path("s0.mp4"), Path("s1.mp4"), Path("s2.mp4")], clips, [5.0, 5.0, 5.0], Path("joined.mp4"),
        encoder_args=["-c:v", "libx264"],
    )
    joined = _join(args)
    assert list_file is None
    assert "[0:v][1:v]xfade=transition=fade:duration=0.500:offset=4.500[vx1]" in joined
    assert "[0:a][1:a]acrossfade=d=0.500:c1=tri:c2=tri[ax1]" in joined
    # built = 5 + 5 - 0.5 = 9.5 → the 1 s dissolve starts at 8.5
    assert "[vx1][2:v]xfade=transition=dissolve:duration=1.000:offset=8.500[vout]" in joined
    assert "[ax1][2:a]acrossfade=d=1.000:c1=tri:c2=tri[aout]" in joined
    assert "-map [vout] -map [aout]" in joined
    assert "-pix_fmt yuv420p" in joined and "-movflags +faststart" in joined


def test_join_args_hard_cut_without_transition_uses_concat_filter(tmp_path):
    clips = [_clip(id="a"), _clip(id="b"), _clip(id="c")]
    args, list_file = render.build_join_args(
        [Path("s0.mp4"), Path("s1.mp4"), Path("s2.mp4")],
        clips,
        [4.0, 5.0, 6.0],
        tmp_path / "joined.mp4",
        encoder_args=["-c:v", "libx264"],
    )
    # No transition anywhere → concat-demuxer stream copy, no filter graph.
    joined = _join(args)
    assert "-f concat -safe 0 -i" in joined and "-c copy" in joined
    assert "filter_complex" not in joined
    assert list_file == tmp_path / "concat.txt"
    assert list_file.read_text(encoding="utf-8").count("file '") == 3


def test_join_args_mixed_chain_concat_on_plain_joins():
    clips = [_clip(id="a"), _clip(id="b"), _clip(id="c", transitionIn="slideleft")]
    args, list_file = render.build_join_args(
        [Path("s0.mp4"), Path("s1.mp4"), Path("s2.mp4")], clips, [4.0, 5.0, 6.0], Path("joined.mp4"),
        encoder_args=["-c:v", "libx264"],
    )
    assert list_file is None
    joined = _join(args)
    assert "[0:v][1:v]concat=n=2:v=1:a=0[vx1]" in joined
    assert "[vx1][2:v]xfade=transition=slideleft:duration=0.500:offset=8.500[vout]" in joined


def test_join_args_transition_that_cannot_fit_falls_back_to_cut():
    # 0.08 s outgoing (2 frames): even a one-frame transition needs 0.05 s of
    # clearance on both sides, so the join is a hard cut.
    clips = [_clip(id="a", durationSec=0.08), _clip(id="b", transitionIn="fade")]
    args, list_file = render.build_join_args(
        [Path("s0.mp4"), Path("s1.mp4")], clips, [0.08, 5.0], Path("joined.mp4"),
        encoder_args=["-c:v", "libx264"],
    )
    assert list_file is None
    assert "concat=n=2:v=1:a=0[vout]" in _join(args)


def test_join_args_shrinks_transition_to_the_shorter_side():
    # 45 % of 0.3 s = 0.135 s, snapped to 3 whole frames (0.125 s).
    clips = [_clip(id="a", durationSec=0.3), _clip(id="b", transitionIn="fade")]
    args, _ = render.build_join_args(
        [Path("s0.mp4"), Path("s1.mp4")], clips, [0.3, 5.0], Path("joined.mp4"),
        encoder_args=["-c:v", "libx264"],
    )
    assert "xfade=transition=fade:duration=0.125:offset=0.175[vout]" in _join(args)


def test_segments_and_join_end_on_whole_frames():
    """Frame-exact pipeline: a clip of 6.292 s at 24 fps is 151.008 frames, and
    an input-side -t alone kept the partial 152nd frame — one extra frame per
    clip, which drifted long films against the editor (observed live: 3 clips
    exported 408 frames for a 405-frame cut)."""
    assert render.frame_count(6.292, 24) == 151
    assert render.frame_count(5.293, 24) == 127
    assert render.frame_count(0.01, 24) == 1  # never zero frames
    # Frame N starts at N/fps: the cap sits 1 ms below that boundary.
    assert render.frame_cap(151, 24) == ["-t", "6.290667"]

    probe = {"hasVideo": True, "hasAudio": True, "durationSec": 6.292, "videoDurationSec": 6.292}
    seg = render.plan_segment_args(
        _clip(durationSec=6.292, trimEndSec=6.292), Path("a.mp4"), Path("seg.mp4"),
        width=1280, height=720, fps=24, keep_clip_audio=True, probe=probe,
        encoder_args=["-c:v", "libx264"],
    )
    assert _join(seg).endswith("-ar 48000 -ac 2 -t 6.290667 seg.mp4")

    clips = [_clip(id="a"), _clip(id="b", transitionIn="fade"), _clip(id="c", transitionIn="dissolve")]
    seg_durations = [151 / 24, 127 / 24, 151 / 24]
    # 151 + 127 + 151 frames, less two 12-frame crossfades = 405 frames.
    assert render.join_total_sec(clips, seg_durations) == 405 / 24
    args, _ = render.build_join_args(
        [Path("s0.mp4"), Path("s1.mp4"), Path("s2.mp4")], clips, seg_durations,
        Path("joined.mp4"), encoder_args=["-c:v", "libx264"],
    )
    joined = _join(args)
    assert "-t 16.874 joined.mp4" in joined
    # Offsets land on frame boundaries: (151 - 12) / 24 and (266 - 12) / 24.
    assert "xfade=transition=fade:duration=0.500:offset=5.792[vx1]" in joined
    assert "xfade=transition=dissolve:duration=0.500:offset=10.583[vout]" in joined


def test_join_args_concat_list_escapes_quotes(tmp_path):
    clips = [_clip(id="a"), _clip(id="b")]
    odd = tmp_path / "it's.mp4"
    odd.write_bytes(b"")
    args, list_file = render.build_join_args(
        [odd, odd], clips, [1.0, 1.0], tmp_path / "joined.mp4", encoder_args=[]
    )
    assert "file '" + str(odd).replace("'", "'\\''") + "'" in list_file.read_text(encoding="utf-8")


# ── stage 3: mix ────────────────────────────────────────────────────────────


def test_mix_args_delays_volumes_and_normalizes_loudness():
    tracks = [
        {"path": "vo.mp3", "role": "voiceover", "startSec": 1.5, "volume": 0.9, "trimStartSec": 0.5, "durationSec": 3},
        {"path": "bgm.mp3", "role": "bgm", "startSec": 0, "volume": None, "loop": True},
    ]
    joined = _join(render.build_mix_args(Path("joined.mp4"), tracks, 12.34, Path("mixed.mp4")))
    assert joined.startswith("-y -i joined.mp4 -i vo.mp3 -stream_loop -1 -i bgm.mp3")
    assert (
        "[1:a]aformat=sample_rates=48000:channel_layouts=stereo,"
        "atrim=start=0.5:duration=3,asetpts=PTS-STARTPTS,volume=0.9,adelay=1500|1500[a1]"
    ) in joined
    # BGM defaults to a quarter volume and a looping bed is cut to the picture.
    assert (
        "[2:a]aformat=sample_rates=48000:channel_layouts=stereo,volume=0.25,atrim=0:12.34[a2]"
    ) in joined
    assert "[0:a][a1][a2]amix=inputs=3:duration=first:dropout_transition=2:normalize=0" in joined
    assert ",atrim=end=12.34,loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000[aout]" in joined
    assert "-map 0:v:0 -map [aout] -c:v copy" in joined


def test_mix_args_without_tracks_only_normalizes():
    joined = _join(render.build_mix_args(Path("joined.mp4"), [], 7.5, Path("mixed.mp4")))
    assert "[0:a]atrim=end=7.5,loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000[aout]" in joined
    assert "amix" not in joined


def test_audio_tracks_for_skips_video_and_muted_clips():
    doc = _doc(
        [
            _clip(id="v"),
            _clip(id="vo", track="audio-vo", kind="audio", muted=False),
            _clip(id="mute", track="audio-bgm", kind="audio", muted=True),
            _clip(id="sfx", track="audio-sfx", kind="audio"),
        ]
    )
    tracks = render.audio_tracks_for(doc)
    assert [t["id"] for t in tracks] == ["vo", "sfx"]
    assert [t["role"] for t in tracks] == ["voiceover", "sfx"]


# ── stage 4: captions ───────────────────────────────────────────────────────


def test_subtitle_mode_and_export_cues():
    cue = {"id": "s1", "startSec": 0.5, "endSec": 2, "text": "Hi"}
    blank = {"id": "s2", "startSec": 3, "endSec": 4, "text": "   "}
    assert _doc([], subtitles=[]).subtitle_mode() == "off"
    # opentv default: burn when cues exist.
    assert _doc([], subtitles=[cue]).subtitle_mode() == "burn"
    assert _doc([], subtitles=[cue], burnSubtitles=False).subtitle_mode() == "off"
    assert _doc([], subtitles=[cue], burnSubtitles=False, softSubtitles=True).subtitle_mode() == "soft"
    assert _doc([], subtitles=[cue], burnSubtitles=True, softSubtitles=True).subtitle_mode() == "burn"
    assert _doc([], subtitles=[blank], burnSubtitles=True).subtitle_mode() == "off"

    cues = render.export_cues(
        _doc(
            [],
            subtitles=[
                {**blank, "id": "b", "startSec": 0},
                {**cue, "style": "vivid", "id": "z"},
                {"id": "a", "startSec": 0.1, "endSec": 0.4, "text": "First"},
            ],
            defaultSubtitleStyle="cinema",
        )
    )
    # Blank cues dropped, sorted in time, style resolved from the default.
    assert [c["text"] for c in cues] == ["First", "Hi"]
    assert [c["style"] for c in cues] == ["cinema", "vivid"]


def test_soft_subtitle_args_copy_streams_and_add_mov_text():
    joined = _join(render.build_soft_subtitle_args(Path("in.mp4"), Path("s.srt"), Path("out.mp4")))
    assert "-map 0:v:0 -map 0:a:0 -map 1:0 -c:v copy -c:a copy -c:s mov_text" in joined


def test_burn_args_use_relative_names_and_force_style():
    args = render.build_burn_args(
        Path("out.mp4"), ass_file=None, srt_file="burn.srt",
        force_style="FontName=X,FontSize=10", encoder_args=["-c:v", "libx264"],
    )
    joined = _join(args)
    assert "-i captions-in.mp4 -vf subtitles=filename=burn.srt:force_style='FontName=X,FontSize=10'" in joined
    ass = render.build_burn_args(Path("out.mp4"), ass_file="editor.ass", srt_file=None, force_style=None, encoder_args=[])
    assert "-vf subtitles=filename=editor.ass" in _join(ass)


def test_caption_layout_and_srt_force_style():
    size, max_units = render.caption_layout(1920, 1080)
    assert size == 59 and max_units == 27
    style = render.srt_force_style(59, 1080, "Microsoft YaHei")
    assert style.startswith("FontName=Microsoft YaHei,FontSize=20.45,Bold=1,Alignment=2,MarginV=20")


def test_srt_build_limit_wrap_and_ass():
    cues = [
        {"startSec": 0, "endSec": 0.2, "text": "short"},  # stretched to 0.5 s
        {"startSec": 1, "endSec": 2.5, "text": "  "},  # blank → skipped
        {"startSec": 3, "endSec": 9, "text": "long one"},
    ]
    srt_text = srt.build_srt_from_cues(cues)
    assert srt_text == (
        "1\n00:00:00,000 --> 00:00:00,500\nshort\n\n2\n00:00:03,000 --> 00:00:09,000\nlong one\n"
    )
    limited = srt.limit_srt_to_video(srt_text, 5.0)
    assert "00:00:05,000" in limited and "00:00:09,000" not in limited
    assert srt.limit_srt_to_video(srt_text, 2.0) == "1\n00:00:00,000 --> 00:00:00,500\nshort"

    # ASCII counts 0.6: this line is 12 units, so two balanced lines.
    assert srt.wrap_caption("hello world foo", 6).count("\n") == 1
    # CJK: 10 full-width chars at 5 units → two lines, never mid-word for latin.
    wrapped = srt.wrap_caption("你好世界你好世界你好", 5)
    assert wrapped.count("\n") == 1 and len(wrapped.replace("\n", "")) == 10

    ass = srt.editor_ass(
        [{"start": 0, "end": 1500, "text": "Hi", "style": "vivid"}, {"start": 2000, "end": 3000, "text": "a{b}\\c", "style": "classic"}],
        1920, 1080, 59, "Microsoft YaHei",
    )
    # ASS colors are AABBGGRR, taken from the lowercase ink hex.
    assert "Style: classic,Microsoft YaHei,77,&H00ffffff,&H00ffffff,&H29000000" in ass
    assert "Style: vivid,Microsoft YaHei,77,&H0032dcff" in ass  # BGR of #ffdc32
    assert "Dialogue: 0,0:00:00.00,0:00:01.50,vivid,,0,0,0,,Hi" in ass
    # User text is neutralized before it reaches the filter graph: "{" is
    # escaped and a literal backslash is followed by a zero-width space.
    assert "Dialogue: 0,0:00:02.00,0:00:03.00,classic,,0,0,0,,a\\{b}\\" + "\u200b" + "c" in ass


# ── real render ─────────────────────────────────────────────────────────────


def _ffmpeg(*args: str) -> None:
    subprocess.run(
        ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", *args],
        check=True, capture_output=True, timeout=60,
    )


def _streams(path: Path) -> list[dict]:
    out = subprocess.run(
        [
            "ffprobe", "-v", "error", "-show_entries",
            "stream=codec_type,codec_name,width,height,duration,nb_frames", "-of", "json", str(path),
        ],
        check=True, capture_output=True, text=True, timeout=30,
    ).stdout
    return json.loads(out)["streams"]


@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg/ffprobe not on PATH")
def test_render_timeline_join_mix_and_both_subtitle_modes(tmp_path):
    a, b, bgm = tmp_path / "a.mp4", tmp_path / "b.mp4", tmp_path / "bgm.wav"
    _ffmpeg("-f", "lavfi", "-i", "testsrc=size=320x240:rate=24",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
            "-t", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(a))
    _ffmpeg("-f", "lavfi", "-i", "testsrc=size=320x240:rate=30",
            "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=48000",
            "-t", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(b))
    _ffmpeg("-f", "lavfi", "-i", "sine=frequency=110:sample_rate=48000", "-t", "2", str(bgm))

    def clips():
        return [
            _clip(id="a", assetPath=str(a), durationSec=2, trimEndSec=2),
            _clip(id="b", assetPath=str(b), durationSec=2, trimEndSec=2, startSec=2, transitionIn="fade"),
            _clip(id="bgm", label="BGM", track="audio-bgm", kind="audio", assetPath=str(bgm), startSec=0, durationSec=2, trimEndSec=2),
        ]

    doc = _doc(
        clips(), resolution="720p",
        subtitles=[{"id": "s1", "startSec": 0.1, "endSec": 1.2, "text": "Hello there."}],
        burnSubtitles=False, softSubtitles=True,
    )
    progress: list[float] = []
    dest = tmp_path / "out" / "cut.mp4"

    async def report(percent: float, message: str) -> None:
        progress.append(percent)

    outputs = asyncio.run(render.render_timeline(doc, dest, fps=24, on_progress=report))

    assert outputs[0] == str(dest) and dest.is_file()
    assert Path(outputs[1]).name == "cut.srt" and "Hello there." in Path(outputs[1]).read_text(encoding="utf-8")
    assert progress and progress == sorted(progress) and progress[-1] <= 99
    # The temporary staging directory never outlives the render.
    assert not list(dest.parent.glob(".timeline-*"))

    info = asyncio.run(render.probe_media(dest))
    video = next(s for s in _streams(dest) if s["codec_type"] == "video")
    types = [s["codec_type"] for s in _streams(dest)]
    assert (video["width"], video["height"]) == (1280, 720)
    assert info["hasAudio"] and info["hasVideo"]
    assert round(info["fps"]) == 24  # a 24 fps + 30 fps pair follows the stated fps
    assert types.count("subtitle") == 1 and types.count("audio") == 1
    # 2 s + 2 s with a 0.5 s crossfade = 48 + 48 - 12 frames, to the frame
    # (the audio stream may run one AAC frame — 21 ms — past the picture).
    assert int(video["nb_frames"]) == 84
    assert abs(float(video["duration"]) - 3.5) < 1e-3
    # The sound ends with the picture: the joined audio runs a few AAC frames
    # long (encoder priming), and the mix must not carry that tail.
    stream_seconds = {
        s["codec_type"]: float(s["duration"]) for s in _streams(dest) if s.get("duration")
    }
    assert stream_seconds["audio"] <= stream_seconds["video"] + 0.03, stream_seconds

    burned = _doc(clips(), resolution="720p",
                  subtitles=[{"id": "s1", "startSec": 0.1, "endSec": 1.2, "text": "Hello there."}],
                  burnSubtitles=True)
    burn_dest = tmp_path / "out" / "burn.mp4"

    async def has_libass() -> bool:
        return await render._has_libass()

    if asyncio.run(has_libass()):
        asyncio.run(render.render_timeline(burned, burn_dest, fps=24))
        assert "subtitle" not in [s["codec_type"] for s in _streams(burn_dest)]
        assert burn_dest.is_file()


@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg/ffprobe not on PATH")
def test_cancel_kills_the_running_pass(tmp_path):
    src = tmp_path / "long.mp4"
    _ffmpeg("-f", "lavfi", "-i", "testsrc=size=1280x720:rate=30",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
            "-t", "60", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", str(src))
    doc = _doc([_clip(id="a", assetPath=str(src), durationSec=60, trimEndSec=60)], resolution="720p")

    async def scenario() -> None:
        job_id = 424242
        task = asyncio.create_task(render.render_timeline(doc, tmp_path / "killed.mp4", job_id=job_id))
        deadline = time.monotonic() + 15
        while job_id not in export_runner._running and time.monotonic() < deadline:
            await asyncio.sleep(0.05)
        killed = export_runner.kill_running(job_id)
        try:
            await asyncio.wait_for(task, timeout=30)
            finished_cleanly = True
        except RuntimeError:
            finished_cleanly = False
        assert not (killed and finished_cleanly), "a killed ffmpeg pass must fail the render"
        assert job_id not in export_runner._running

    asyncio.run(scenario())
    assert not list(tmp_path.glob(".timeline-*"))
