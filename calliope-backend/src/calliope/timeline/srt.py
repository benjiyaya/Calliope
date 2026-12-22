"""Subtitles: SRT building, clamping, CJK-aware wrapping, and the editor's ASS styles.

Ported from nexu-io/opentv ``server/media/ffmpeg.ts`` and
``server/media/editor-captions.ts`` (Apache-2.0).
"""

from __future__ import annotations

import math
import re
import sys
from typing import Any

# Media colors are independent of the application's light or dark theme
# (opentv shared/editor-subtitle.ts).
SUBTITLE_INK = {"white": "#ffffff", "black": "#000000", "yellow": "#ffdc32"}

_SRT_TIMING = re.compile(r"(\d+:\d\d:\d\d[,.]\d+)\s*-->\s*(\d+:\d\d:\d\d[,.]\d+)")
_TAG = re.compile(r"</?(?:i|b|u|font)\b[^>]*>", re.IGNORECASE)
_ASCII = re.compile(r"[\x00-\x7f]")
_ALNUM = re.compile(r"[a-zA-Z0-9]")
_BAD_NEXT = re.compile(r"^[，。！？、：；”’）,.!?]")
_BAD_PREV = re.compile(r"[“‘（]")
_PAUSE = re.compile(r"[，。！？、：；,.!?\s]")

Cue = dict[str, Any]


def subtitle_font() -> str:
    """opentv's per-platform CJK-capable face for burned captions."""
    if sys.platform == "darwin":
        return "PingFang SC"
    if sys.platform == "win32":
        return "Microsoft YaHei"
    return "Noto Sans CJK SC"


def format_srt_timestamp(seconds: float) -> str:
    total_ms = round(max(0.0, seconds) * 1000)
    ms = total_ms % 1000
    total_sec = total_ms // 1000
    return (
        f"{total_sec // 3600:02d}:{(total_sec // 60) % 60:02d}:{total_sec % 60:02d},{ms:03d}"
    )


def build_srt_from_cues(cues: list[Cue]) -> str:
    """Numbered SRT from editor cues; blank-text cues are skipped."""
    blocks = []
    for cue in (c for c in cues if (c.get("text") or "").strip()):
        start = format_srt_timestamp(float(cue["startSec"]))
        end = format_srt_timestamp(max(float(cue["startSec"]) + 0.5, float(cue["endSec"])))
        blocks.append(f"{len(blocks) + 1}\n{start} --> {end}\n{cue['text'].strip()}\n")
    return "\n".join(blocks)


def _millis(stamp: str) -> int:
    h, m, s = (float(part) for part in stamp.replace(",", ".").split(":"))
    return round((h * 3600 + m * 60 + s) * 1000)


def _srt_blocks(srt: str) -> list[tuple[list[str], int, re.Match[str] | None]]:
    blocks = re.split(r"\n(?:[ \t]*\n)+", srt.strip().replace("\r\n", "\n").replace("\r", "\n"))
    out = []
    for block in blocks:
        lines = block.strip().split("\n")
        index = 1 if lines and lines[0].strip().isdigit() else 0
        timing_line = lines[index].strip() if index < len(lines) else ""
        out.append((lines, index, _SRT_TIMING.match(timing_line)))
    return out


def limit_srt_to_video(srt: str, duration_sec: float) -> str:
    """Clamp after cue minimums and transitions, before writing either the
    sidecar or the movie. Keeps supplied SRT styling instead of re-wrapping."""
    limit = int(duration_sec * 1000)
    if limit <= 0:
        raise RuntimeError("Cannot determine video duration for subtitles")
    kept: list[str] = []
    for lines, index, timing in _srt_blocks(srt):
        if timing:
            if _millis(timing.group(1)) >= limit:
                continue
            if _millis(timing.group(2)) > limit:
                lines[index] = lines[index].replace(
                    timing.group(2), format_srt_timestamp(limit / 1000)
                )
        kept.append("\n".join(lines))
    return "\n\n".join(kept)


def wrap_caption(line: str, max_units: float) -> str:
    """Balance the lines and prefer a natural pause. Older libass builds cannot
    wrap CJK text without spaces; ASCII counts 0.6 so mixed lines wrap evenly."""
    chars = list(line)
    units = [0.6 if _ASCII.match(c) else 1.0 for c in chars]
    remaining = sum(units)
    out: list[str] = []
    start = 0
    while remaining > max_units:
        target = remaining / math.ceil(remaining / max_units)
        end = start + 1
        best = float("inf")
        used = 0.0
        for i in range(start, len(chars)):
            used += units[i]
            if used > max_units:
                break
            nxt = chars[i + 1] if i + 1 < len(chars) else ""
            splits_word = bool(_ALNUM.match(chars[i])) and bool(_ALNUM.match(nxt))
            bad_break = (
                splits_word or bool(_BAD_NEXT.match(nxt)) or bool(_BAD_PREV.match(chars[i]))
            )
            pause = bool(_PAUSE.match(chars[i]))
            score = abs(used - target) + (max_units if bad_break else (-2 if pause else 0))
            if score < best:
                best = score
                end = i + 1
        out.append("".join(chars[start:end]).strip())
        while start < end:
            remaining -= units[start]
            start += 1
    out.append("".join(chars[start:]).strip())
    return "\n".join(out)


def caption_cues(
    srt: str, max_units: float, source: list[Cue] | None = None
) -> list[Cue]:
    """Burn-ready cues: wrapped text plus the editor style, in ms."""
    cues: list[Cue] = []
    for lines, index, timing in _srt_blocks(srt):
        text = "\n".join(
            wrap_caption(_TAG.sub("", line).strip(), max_units)
            for line in lines[index + 1 :]
        ).strip()
        if not timing or not text:
            raise RuntimeError("Invalid SRT subtitle cue")
        start = _millis(timing.group(1))
        end = _millis(timing.group(2))
        if end <= start:
            raise RuntimeError("Invalid SRT subtitle time")
        # SRT sequence numbers survive duration clipping, even for out-of-order cues.
        style = None
        if source and lines and lines[0].strip().isdigit():
            n = int(lines[0].strip()) - 1
            if 0 <= n < len(source):
                style = source[n].get("style")
        cues.append({"start": start, "end": end, "text": text, "style": style})
    return cues


def _ass_ink(hex_color: str) -> str:
    # ASS encodes opaque colors in BGR order.
    return "&H00" + hex_color[5:7] + hex_color[3:5] + hex_color[1:3]


def _ass_time(ms: int) -> str:
    cs = round(ms / 10)
    return (
        f"{cs // 360000}:{(cs // 6000) % 60:02d}:{(cs // 100) % 60:02d}.{cs % 100:02d}"
    )


def editor_ass(cues: list[Cue], width: int, height: int, size: float, font: str) -> str:
    """The three editor styles (classic bar / cinema scope / vivid yellow) as an
    ASS stylesheet. No user text is interpolated into FFmpeg filter syntax."""
    margin = round(height * 0.08)
    side = round(width * 0.06)
    box = round(size * 0.15)

    def style(name: str, foreground: str, background: str, cinema: bool = False) -> str:
        return ",".join(
            str(part)
            for part in (
                f"Style: {name}",
                font,
                round(size * 1.3),
                foreground,
                foreground,
                background,
                background,
                -1,
                0,
                0,
                0,
                100,
                100,
                size * 0.04 if cinema else 0,
                0,
                1 if cinema else 3,
                0 if cinema else box,
                size * 0.06 if cinema else 0,
                2,
                side,
                side,
                margin,
                1,
            )
        )

    events = []
    for cue in cues:
        name = cue.get("style") if cue.get("style") in ("vivid", "cinema") else "classic"
        text = (
            cue["text"].replace("\\", "\\\u200b").replace("{", "\\{").replace("\n", "\\N")
        )
        events.append(
            f"Dialogue: 0,{_ass_time(cue['start'])},{_ass_time(cue['end'])},{name},,0,0,0,,{text}"
        )
    return "\n".join(
        [
            "[Script Info]",
            "ScriptType: v4.00+",
            "ScaledBorderAndShadow: yes",
            f"PlayResX: {width}",
            f"PlayResY: {height}",
            "",
            "[V4+ Styles]",
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
            "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, "
            "ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
            "MarginR, MarginV, Encoding",
            style("classic", _ass_ink(SUBTITLE_INK["white"]), "&H29000000"),
            style("cinema", _ass_ink(SUBTITLE_INK["white"]), "&H40000000", True),
            style("vivid", _ass_ink(SUBTITLE_INK["yellow"]), "&H5C000000"),
            "",
            "[Events]",
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
            *events,
            "",
        ]
    )
