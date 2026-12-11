#!/usr/bin/env python3
"""
Threads Timeline Builder — XMEML v5 Compatibility Prototype.

Generates Final Cut Pro 7 XML (XMEML version="5") from a manifest JSON,
settings.json, and optional NLE reference XML, using FFprobe for accurate
media duration, stream, and metadata inspection.

No UI, no paid APIs, no Premiere/Resolve proprietary APIs.
"""

from __future__ import annotations

import argparse
import json
import math
import ntpath
import random
import re
import subprocess
import uuid
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path, PureWindowsPath
from typing import Any
from urllib.parse import quote


DEFAULT_DTD_PATH = Path(__file__).resolve().parent / "xmeml_v5.dtd"


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RateSpec:
    timebase: int
    ntsc: bool
    fps_numerator: int
    fps_denominator: int

    @property
    def exact_fps(self) -> float:
        return self.fps_numerator / self.fps_denominator


@dataclass(frozen=True)
class MediaProbe:
    path: Path
    duration_seconds: float
    has_video: bool
    has_audio: bool
    is_still: bool
    width: int | None = None
    height: int | None = None
    video_fps_num: int | None = None
    video_fps_den: int | None = None
    audio_sample_rate: int | None = None
    audio_channels: int | None = None
    audio_stream_index: int | None = None
    audio_codec: str | None = None
    audio_duration_seconds: float | None = None
    format_name: str = ""
    video_duration_seconds: float | None = None


VALID_MEME_AUDIO_MODES: tuple[str, ...] = ("embedded", "wav_fallback")
VALID_MUSIC_SELECTION_MODES: tuple[str, ...] = ("manual", "random")
MIN_MUSIC_GAIN_DB: float = -96.0
MAX_MUSIC_GAIN_DB: float = 20.0
DEFAULT_BACKGROUND_HANDLE_SECONDS: float = 10.0
DEFAULT_BACKGROUND_EXTENSIONS: tuple[str, ...] = (
    ".mp4",
    ".mov",
    ".m4v",
    ".mkv",
    ".avi",
    ".webm",
)


@dataclass(frozen=True)
class TimelineInputItem:
    item_id: str
    image_path: Path
    voiceover_path: Path
    meme_path: Path | None = None
    meme_enabled: bool = False
    meme_duration_seconds: float = 0.0
    meme_audio_enabled: bool = True


@dataclass(frozen=True)
class ClipPlacement:
    clip_id: str
    name: str
    media_path: Path
    media_type: str  # "video" | "audio"
    track_index: int  # 1-based track index
    start_frame: int
    end_frame: int
    in_frame: int
    out_frame: int
    probe: MediaProbe
    link_group_id: str | None = None
    source_track_index: int = 1
    transform_scale: float | None = None
    transform_center_horiz: float = 0.0
    transform_center_vert: float = 0.0
    audio_gain_db: float = 0.0


@dataclass(frozen=True)
class BackgroundSelection:
    source_path: Path
    probe: MediaProbe
    content_duration_frames: int
    handle_frames: int
    required_window_frames: int
    source_total_frames: int
    window_start_frame: int
    window_end_frame: int
    source_in_frame: int
    source_out_frame: int
    handle_before_frames: int
    handle_after_frames: int
    seed: int | None
    candidate_count: int
    eligible_count: int
    rejected_candidates: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class MusicTrackInfo:
    path: Path
    relative_path: str
    filename: str
    category: str
    valid: bool
    duration_seconds: float | None = None
    source_total_frames: int | None = None
    eligible_for_duration: bool | None = None
    audio_codec: str | None = None
    audio_sample_rate: int | None = None
    audio_channels: int | None = None
    probe: MediaProbe | None = None
    rejection_reason: str | None = None


@dataclass(frozen=True)
class MusicCategoryScan:
    name: str
    path: Path
    tracks: list[MusicTrackInfo]
    valid_count: int
    eligible_count: int
    invalid_count: int
    too_short_count: int


@dataclass(frozen=True)
class MusicSelection:
    source_path: Path
    category: str
    selection_mode: str
    probe: MediaProbe
    sequence_duration_frames: int
    source_total_frames: int
    source_in_frame: int
    source_out_frame: int
    seed: int | None
    gain_db: float
    category_total_files: int
    category_valid_count: int
    category_eligible_count: int
    rejected_candidates: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class TimelinePlan:
    sequence_name: str
    rate: RateSpec
    width: int
    height: int
    audio_sample_rate: int
    audio_depth: int
    audio_channels: int
    pixel_aspect_ratio: str
    anamorphic: bool
    field_dominance: str
    color_depth: int
    start_timecode: str
    start_frame: int
    drop_frame: bool
    video_track_count: int
    audio_track_count: int
    keep_empty_tracks: bool
    default_still_duration_frames: int
    total_frames: int
    video_clips: list[ClipPlacement] = field(default_factory=list)
    audio_clips: list[ClipPlacement] = field(default_factory=list)
    item_summaries: list[dict[str, Any]] = field(default_factory=list)
    background_selection: BackgroundSelection | None = None
    music_selection: MusicSelection | None = None


# ---------------------------------------------------------------------------
# Rate, Frame, and URI helpers
# ---------------------------------------------------------------------------


def compute_rate_spec(fps_numerator: int, fps_denominator: int) -> RateSpec:
    if fps_numerator <= 0 or fps_denominator <= 0:
        raise ValueError(f"Invalid frame rate: {fps_numerator}/{fps_denominator}")

    ratio = Fraction(fps_numerator, fps_denominator)
    ntsc_map = {
        Fraction(24000, 1001): 24,
        Fraction(30000, 1001): 30,
        Fraction(60000, 1001): 60,
        Fraction(120000, 1001): 120,
    }
    if ratio in ntsc_map:
        return RateSpec(
            timebase=ntsc_map[ratio],
            ntsc=True,
            fps_numerator=fps_numerator,
            fps_denominator=fps_denominator,
        )

    if ratio.denominator == 1:
        return RateSpec(
            timebase=int(ratio.numerator),
            ntsc=False,
            fps_numerator=fps_numerator,
            fps_denominator=fps_denominator,
        )

    rounded = round(float(ratio))
    return RateSpec(
        timebase=max(1, rounded),
        ntsc=False,
        fps_numerator=fps_numerator,
        fps_denominator=fps_denominator,
    )


def seconds_to_exact_frames(
    seconds: float, fps_numerator: int, fps_denominator: int
) -> Fraction:
    if fps_numerator <= 0 or fps_denominator <= 0:
        raise ValueError(f"Invalid frame rate: {fps_numerator}/{fps_denominator}")
    return Fraction(str(seconds)) * Fraction(fps_numerator, fps_denominator)


def seconds_to_frames_ceil(
    seconds: float,
    fps_numerator: int,
    fps_denominator: int,
    min_positive_frames: int = 1,
) -> int:
    """Round UP to integer frames so audio/gaps are never truncated."""
    if seconds <= 0:
        return 0
    exact = seconds_to_exact_frames(seconds, fps_numerator, fps_denominator)
    return max(min_positive_frames, math.ceil(exact))


def seconds_to_frames_floor(
    seconds: float, fps_numerator: int, fps_denominator: int
) -> int:
    """Round DOWN to integer frames so used frames never exceed target duration."""
    if seconds <= 0:
        return 0
    exact = seconds_to_exact_frames(seconds, fps_numerator, fps_denominator)
    return max(0, math.floor(exact))


DEFAULT_VO_MEME_TAIL_TRIM_SECONDS = 0.50


def voiceover_seconds_to_frames(seconds: float, rate: RateSpec) -> int:
    """Voiceover policy: always round UP to avoid cutting voiceover audio."""
    return seconds_to_frames_ceil(
        seconds, rate.fps_numerator, rate.fps_denominator, min_positive_frames=1
    )


def voiceover_meme_tail_trim_frames(
    rate: RateSpec, trim_seconds: float = DEFAULT_VO_MEME_TAIL_TRIM_SECONDS
) -> int:
    """
    Convert the 0.50s Voiceover tail-trim duration into integer sequence frames
    using half-up rounding against the exact sequence FPS.
    """
    if trim_seconds <= 0:
        return 0
    exact = seconds_to_exact_frames(
        trim_seconds, rate.fps_numerator, rate.fps_denominator
    )
    return max(0, int(exact + Fraction(1, 2)))


def pop_seconds_to_frames(seconds: float, rate: RateSpec) -> int:
    """Pop SFX policy: always round UP to guarantee full playback."""
    return seconds_to_frames_ceil(
        seconds, rate.fps_numerator, rate.fps_denominator, min_positive_frames=1
    )


def gap_seconds_to_frames(seconds: float, rate: RateSpec) -> int:
    """Default gap policy: always round UP."""
    return seconds_to_frames_ceil(
        seconds, rate.fps_numerator, rate.fps_denominator, min_positive_frames=1
    )


def meme_seconds_to_frames(
    source_seconds: float, configured_seconds: float, rate: RateSpec
) -> int:
    """
    Meme policy: round DOWN (floor) so used frames NEVER exceed source frames
    and NEVER exceed configured meme duration.
    """
    source_frames = seconds_to_frames_floor(
        source_seconds, rate.fps_numerator, rate.fps_denominator
    )
    if configured_seconds > 0:
        configured_frames = seconds_to_frames_floor(
            configured_seconds, rate.fps_numerator, rate.fps_denominator
        )
        return min(source_frames, configured_frames)
    return source_frames


def background_handle_frames(
    rate: RateSpec, handle_seconds: float = DEFAULT_BACKGROUND_HANDLE_SECONDS
) -> int:
    """
    Background handle policy: convert seconds to integer sequence frames via the
    project's rational FPS helper, rounding UP for positive values so both before
    and after handles provide at least `handle_seconds` of usable source media.
    """
    if handle_seconds < 0:
        raise ValueError(f"Background handle_seconds must be >= 0, got {handle_seconds}.")
    if handle_seconds == 0:
        return 0
    return seconds_to_frames_ceil(
        handle_seconds, rate.fps_numerator, rate.fps_denominator, min_positive_frames=1
    )


def background_source_total_frames(probe: MediaProbe, rate: RateSpec) -> int:
    """
    Conservative integer frame length of a candidate background video at sequence FPS.
    Uses floor rounding on the minimum positive container/video-stream duration so
    chosen source_in/source_out never exceed real source frames.
    """
    durations = [
        d
        for d in (probe.duration_seconds, probe.video_duration_seconds)
        if d is not None and d > 0
    ]
    if not durations:
        return 0
    return seconds_to_frames_floor(
        min(durations), rate.fps_numerator, rate.fps_denominator
    )


def frames_to_seconds_rational(frames: int, rate: RateSpec) -> float:
    return float(Fraction(frames * rate.fps_denominator, rate.fps_numerator))


def music_source_total_frames(probe: MediaProbe, rate: RateSpec) -> int:
    """
    Conservative integer frame length of a candidate music track at sequence FPS.
    Uses floor rounding on the minimum positive container/audio-stream duration so
    A6 out_frame (= D) never exceeds real source audio frames.
    """
    durations = [
        d
        for d in (probe.duration_seconds, probe.audio_duration_seconds)
        if d is not None and d > 0
    ]
    if not durations:
        return 0
    return seconds_to_frames_floor(
        min(durations), rate.fps_numerator, rate.fps_denominator
    )


def path_to_file_url(path: str | Path, host: str = "localhost") -> str:
    """
    Convert a local POSIX or Windows path into a valid XMEML file:// pathurl.

    Safely percent-encodes Unicode characters, spaces, '#', '?', '%', etc.,
    while preserving '/', Windows drive colons (e.g. C:/), and literal '&'
    (serialized as '&amp;' by the XML writer, as required by Premiere Pro).
    """
    raw = str(path)
    is_windows_drive = len(raw) >= 2 and raw[1] == ":" and raw[0].isalpha()
    is_unc = raw.startswith("\\\\")

    if is_windows_drive or is_unc:
        win_path = PureWindowsPath(ntpath.normpath(raw))
        posix_like = win_path.as_posix()
        if is_unc and posix_like.startswith("//"):
            posix_like = posix_like.lstrip("/")
            encoded = quote(posix_like, safe="/:&")
            return f"file://{encoded}"
        if not posix_like.startswith("/"):
            posix_like = "/" + posix_like
        encoded = quote(posix_like, safe="/:&")
        return f"file://{host}{encoded}" if host else f"file://{encoded}"

    resolved = Path(raw).resolve()
    posix_str = resolved.as_posix()
    if not posix_str.startswith("/"):
        posix_str = "/" + posix_str
    encoded = quote(posix_str, safe="/:&")
    return f"file://{host}{encoded}" if host else f"file://{encoded}"


# ---------------------------------------------------------------------------
# FFprobe media inspection
# ---------------------------------------------------------------------------


def _parse_fraction(raw: str | None) -> tuple[int | None, int | None]:
    if not raw or raw in {"0/0", "N/A"}:
        return None, None
    if "/" in raw:
        num_s, den_s = raw.split("/", 1)
        try:
            num, den = int(num_s), int(den_s)
            if num > 0 and den > 0:
                return num, den
        except ValueError:
            return None, None
    try:
        val = float(raw)
        if val > 0:
            frac = Fraction(val).limit_denominator(1001)
            return frac.numerator, frac.denominator
    except ValueError:
        pass
    return None, None


def probe_media(media_path: Path) -> MediaProbe:
    if not media_path.exists():
        raise FileNotFoundError(f"Media file not found: {media_path}")

    cmd = [
        "ffprobe",
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(media_path),
    ]
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"ffprobe failed for '{media_path}': {(result.stderr or '').strip()}"
        )
    if not result.stdout:
        raise RuntimeError(f"ffprobe returned empty output for '{media_path}'")

    data = json.loads(result.stdout)
    streams = data.get("streams", [])
    fmt = data.get("format", {})
    format_name = str(fmt.get("format_name", ""))

    video_stream = next(
        (
            s
            for s in streams
            if s.get("codec_type") == "video"
            and not (
                isinstance(s.get("disposition"), dict)
                and int(s["disposition"].get("attached_pic", 0)) == 1
            )
        ),
        None,
    )
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    has_video = video_stream is not None
    has_audio = audio_stream is not None

    ext = media_path.suffix.lower()
    still_exts = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}
    is_still = (
        ext in still_exts
        or format_name in {"image2", "png_pipe", "jpeg_pipe", "webp_pipe"}
    ) and not has_audio

    duration_sec = 0.0
    if not is_still:
        raw_dur = fmt.get("duration")
        if raw_dur is None and video_stream:
            raw_dur = video_stream.get("duration")
        if raw_dur is None and audio_stream:
            raw_dur = audio_stream.get("duration")
        if raw_dur is not None:
            duration_sec = float(raw_dur)

    width = int(video_stream["width"]) if video_stream and "width" in video_stream else None
    height = int(video_stream["height"]) if video_stream and "height" in video_stream else None

    v_num, v_den = (None, None)
    if video_stream and not is_still:
        v_num, v_den = _parse_fraction(
            video_stream.get("avg_frame_rate") or video_stream.get("r_frame_rate")
        )

    a_sr = (
        int(audio_stream["sample_rate"])
        if audio_stream and audio_stream.get("sample_rate")
        else None
    )
    a_ch = (
        int(audio_stream["channels"])
        if audio_stream and audio_stream.get("channels")
        else None
    )
    a_idx = (
        int(audio_stream["index"])
        if audio_stream and audio_stream.get("index") is not None
        else None
    )
    a_codec = (
        str(audio_stream["codec_name"])
        if audio_stream and audio_stream.get("codec_name")
        else None
    )
    a_dur: float | None = None
    if audio_stream:
        raw_a_dur = audio_stream.get("duration")
        if raw_a_dur is not None:
            a_dur = float(raw_a_dur)
        elif duration_sec > 0:
            a_dur = duration_sec

    v_dur: float | None = None
    if video_stream and not is_still:
        raw_v_dur = video_stream.get("duration")
        if raw_v_dur is not None:
            v_dur = float(raw_v_dur)
        elif duration_sec > 0:
            v_dur = duration_sec

    return MediaProbe(
        path=media_path.resolve(),
        duration_seconds=duration_sec,
        has_video=has_video,
        has_audio=has_audio,
        is_still=is_still,
        width=width,
        height=height,
        video_fps_num=v_num,
        video_fps_den=v_den,
        audio_sample_rate=a_sr,
        audio_channels=a_ch,
        audio_stream_index=a_idx,
        audio_codec=a_codec,
        audio_duration_seconds=a_dur,
        format_name=format_name,
        video_duration_seconds=v_dur,
    )


def inspect_ffprobe_raw(media_path: Path) -> dict[str, Any]:
    """Run FFprobe and return parsed format + streams JSON for diagnostic logging."""
    if not media_path.exists():
        raise FileNotFoundError(f"Media file not found: {media_path}")
    cmd = [
        "ffprobe",
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(media_path),
    ]
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"ffprobe failed for '{media_path}': {(result.stderr or '').strip()}"
        )
    return json.loads(result.stdout or "{}")


def extract_meme_audio_to_wav(
    meme_path: Path,
    output_wav_path: Path,
    duration_frames: int,
    rate: RateSpec,
    sample_rate: int,
    channels: int,
) -> MediaProbe:
    """
    Fallback helper: extract audio stream from a meme MP4 into an independent PCM WAV,
    trimmed strictly to `duration_frames` without modifying the original MP4.
    """
    if duration_frames <= 0:
        raise ValueError("Extracted WAV duration_frames must be positive.")

    output_wav_path.parent.mkdir(parents=True, exist_ok=True)
    exact_seconds = Fraction(duration_frames * rate.fps_denominator, rate.fps_numerator)
    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(meme_path),
        "-vn",
        "-t",
        f"{float(exact_seconds):.6f}",
        "-acodec",
        "pcm_s16le",
        "-ar",
        str(sample_rate),
        "-ac",
        str(channels),
        str(output_wav_path),
    ]
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"FFmpeg WAV extraction failed for '{meme_path}': {(result.stderr or '').strip()}"
        )
    wav_probe = probe_media(output_wav_path)
    if not wav_probe.has_audio:
        raise RuntimeError(f"Extracted WAV has no audio stream: {output_wav_path}")
    return wav_probe


# ---------------------------------------------------------------------------
# Reference XML inspection and settings extraction
# ---------------------------------------------------------------------------


def inspect_reference_xml(xml_path: Path) -> dict[str, Any]:
    """
    Analyze an exported XMEML v5 reference file from Premiere Pro or DaVinci Resolve.

    Reports sequence, rate, timecode, video format, audio format, track ordering,
    clipitem, file/pathurl, and source track structure.
    """
    tree = ET.parse(xml_path)
    root = tree.getroot()
    seq = root.find("sequence")
    if seq is None:
        seq = root.find(".//sequence")
    if seq is None:
        raise ValueError(f"No <sequence> element found in reference XML: {xml_path}")

    def _text(el: ET.Element | None, path: str, default: str | None = None) -> str | None:
        if el is None:
            return default
        found = el.find(path)
        return found.text.strip() if found is not None and found.text else default

    seq_rate = seq.find("rate")
    tc = seq.find("timecode")
    v_sc = seq.find("./media/video/format/samplecharacteristics")
    a_sc = seq.find("./media/audio/format/samplecharacteristics")
    v_tracks = seq.findall("./media/video/track")
    a_tracks = seq.findall("./media/audio/track")

    sample_clipitems: list[dict[str, Any]] = []
    for media_kind, tracks in (("video", v_tracks), ("audio", a_tracks)):
        for t_idx, tr in enumerate(tracks, start=1):
            for ci in tr.findall("clipitem")[:2]:
                f_el = ci.find("file")
                st_el = ci.find("sourcetrack")
                links = [
                    {
                        "linkclipref": _text(lk, "linkclipref"),
                        "mediatype": _text(lk, "mediatype"),
                        "trackindex": _text(lk, "trackindex"),
                        "clipindex": _text(lk, "clipindex"),
                    }
                    for lk in ci.findall("link")
                ]
                sample_clipitems.append(
                    {
                        "media_kind": media_kind,
                        "track_index": t_idx,
                        "clipitem_id": ci.get("id"),
                        "name": _text(ci, "name"),
                        "start": _text(ci, "start"),
                        "end": _text(ci, "end"),
                        "in": _text(ci, "in"),
                        "out": _text(ci, "out"),
                        "file_id": f_el.get("id") if f_el is not None else None,
                        "pathurl": _text(f_el, "pathurl"),
                        "sourcetrack": {
                            "mediatype": _text(st_el, "mediatype"),
                            "trackindex": _text(st_el, "trackindex"),
                        }
                        if st_el is not None
                        else None,
                        "links": links,
                    }
                )

    return {
        "root_tag": root.tag,
        "xmeml_version": root.get("version"),
        "sequence": {
            "id": seq.get("id"),
            "name": _text(seq, "name"),
            "duration": _text(seq, "duration"),
        },
        "rate": {
            "timebase": _text(seq_rate, "timebase"),
            "ntsc": _text(seq_rate, "ntsc"),
        },
        "timecode": {
            "string": _text(tc, "string"),
            "frame": _text(tc, "frame"),
            "displayformat": _text(tc, "displayformat"),
            "timebase": _text(tc, "rate/timebase"),
            "ntsc": _text(tc, "rate/ntsc"),
        },
        "video_format": {
            "width": _text(v_sc, "width"),
            "height": _text(v_sc, "height"),
            "pixelaspectratio": _text(v_sc, "pixelaspectratio"),
            "anamorphic": _text(v_sc, "anamorphic"),
            "fielddominance": _text(v_sc, "fielddominance"),
            "colordepth": _text(v_sc, "colordepth"),
        },
        "audio_format": {
            "samplerate": _text(a_sc, "samplerate"),
            "depth": _text(a_sc, "depth"),
            "channelcount": (
                _text(seq.find("./media/audio"), "channelcount")
                or _text(seq.find("./media/audio/outputs/group"), "numchannels")
                or _text(seq.find("./media/audio"), "numOutputChannels")
            ),
        },
        "track_ordering": {
            "video_tracks": [
                {
                    "index": idx,
                    "clipitem_count": len(tr.findall("clipitem")),
                    "enabled": _text(tr, "enabled"),
                    "locked": _text(tr, "locked"),
                }
                for idx, tr in enumerate(v_tracks, start=1)
            ],
            "audio_tracks": [
                {
                    "index": idx,
                    "clipitem_count": len(tr.findall("clipitem")),
                    "outputchannelindex": _text(tr, "outputchannelindex"),
                    "enabled": _text(tr, "enabled"),
                    "locked": _text(tr, "locked"),
                }
                for idx, tr in enumerate(a_tracks, start=1)
            ],
        },
        "sample_clipitems": sample_clipitems,
    }


def merge_reference_into_settings(
    settings: dict[str, Any], reference_xml: Path
) -> dict[str, Any]:
    """Overlay sequence format settings extracted from a reference XML onto settings."""
    info = inspect_reference_xml(reference_xml)
    merged = json.loads(json.dumps(settings))
    seq = merged["sequence"]

    tb_str = info["rate"].get("timebase")
    ntsc_str = (info["rate"].get("ntsc") or "FALSE").upper()
    if tb_str:
        tb = int(tb_str)
        if ntsc_str == "TRUE":
            seq["fps_numerator"] = tb * 1000
            seq["fps_denominator"] = 1001
        else:
            seq["fps_numerator"] = tb
            seq["fps_denominator"] = 1

    vf = info["video_format"]
    if vf.get("width"):
        seq["width"] = int(vf["width"])
    if vf.get("height"):
        seq["height"] = int(vf["height"])
    if vf.get("pixelaspectratio"):
        seq["pixel_aspect_ratio"] = vf["pixelaspectratio"]
    if vf.get("anamorphic"):
        seq["anamorphic"] = vf["anamorphic"].upper() == "TRUE"
    if vf.get("fielddominance"):
        seq["field_dominance"] = vf["fielddominance"]
    if vf.get("colordepth"):
        seq["color_depth"] = int(vf["colordepth"])

    af = info["audio_format"]
    if af.get("samplerate"):
        seq["audio_sample_rate"] = int(float(af["samplerate"]))
    if af.get("depth"):
        seq["audio_depth"] = int(af["depth"])
    if af.get("channelcount"):
        seq["audio_channels"] = int(af["channelcount"])

    tc = info["timecode"]
    if tc.get("string"):
        seq["start_timecode"] = tc["string"]
    if tc.get("frame"):
        seq["start_frame"] = int(tc["frame"])
    if tc.get("displayformat"):
        seq["drop_frame"] = tc["displayformat"].upper() == "DF"

    return merged


# ---------------------------------------------------------------------------
# Pure timeline planning logic (decoupled from FFprobe & XML serialization)
# ---------------------------------------------------------------------------


def _track_index_for_role(
    track_map: dict[str, str], expected_role: str, fallback: int
) -> int:
    for key, role in track_map.items():
        if role == expected_role:
            return int(key)
    return fallback


def select_background_segment(
    background_dir: Path,
    content_duration_frames: int,
    rate: RateSpec,
    handle_seconds: float = DEFAULT_BACKGROUND_HANDLE_SECONDS,
    seed: int | None = None,
    supported_extensions: tuple[str, ...] | list[str] = DEFAULT_BACKGROUND_EXTENSIONS,
    probe_fn: Callable[[Path], MediaProbe] = probe_media,
) -> BackgroundSelection:
    """
    Select a random gameplay background file and source window [in, out) of length
    `content_duration_frames` (D) with at least `handle_frames` (H) hidden source
    handles both before `source_in` and after `source_out`.

    Required source window length = D + 2 * H.
    """
    if content_duration_frames <= 0:
        raise ValueError(
            f"Content timeline duration must be positive, got {content_duration_frames} frames."
        )
    if not background_dir.exists():
        raise FileNotFoundError(
            f"Background gameplay directory not found: {background_dir}"
        )
    if not background_dir.is_dir():
        raise NotADirectoryError(
            f"Background gameplay path is not a directory: {background_dir}"
        )

    ext_set = {
        (e.lower() if e.startswith(".") else f".{e.lower()}")
        for e in supported_extensions
    }
    if not ext_set:
        ext_set = set(DEFAULT_BACKGROUND_EXTENSIONS)

    all_files = sorted(
        (
            p
            for p in background_dir.iterdir()
            if p.is_file() and not p.name.startswith(".")
        ),
        key=lambda p: p.name.casefold(),
    )
    if not all_files:
        raise ValueError(
            f"Background gameplay directory is empty (no candidate files): {background_dir}"
        )

    handle_frames = background_handle_frames(rate, handle_seconds)
    required_window = content_duration_frames + 2 * handle_frames

    eligible: list[tuple[Path, MediaProbe, int]] = []
    rejected: list[dict[str, Any]] = []
    video_candidate_count = 0

    for candidate in all_files:
        if candidate.suffix.lower() not in ext_set:
            # Inspect non-video media extensions if possible so audio+cover-art files
            # produce a clear diagnostic reason rather than being silently ignored.
            try:
                probe = probe_fn(candidate)
                if not probe.has_video or probe.is_still:
                    rejected.append(
                        {
                            "file": str(candidate),
                            "reason": "no_gameplay_video_stream (audio/still only)",
                        }
                    )
                else:
                    rejected.append(
                        {
                            "file": str(candidate),
                            "reason": f"unsupported_extension ({candidate.suffix.lower()})",
                        }
                    )
            except Exception:
                rejected.append(
                    {
                        "file": str(candidate),
                        "reason": f"unsupported_extension ({candidate.suffix.lower() or 'none'})",
                    }
                )
            continue

        video_candidate_count += 1
        try:
            probe = probe_fn(candidate)
        except Exception as exc:
            rejected.append(
                {
                    "file": str(candidate),
                    "reason": f"corrupt_or_unreadable_video: {exc}",
                }
            )
            continue

        if probe.is_still or not probe.has_video:
            rejected.append(
                {
                    "file": str(candidate),
                    "reason": "no_gameplay_video_stream (audio/attached_pic/still only)",
                }
            )
            continue

        source_total_frames = background_source_total_frames(probe, rate)
        if source_total_frames < required_window:
            rejected.append(
                {
                    "file": str(candidate),
                    "reason": (
                        f"too_short: source_frames={source_total_frames} "
                        f"< required={required_window} "
                        f"(D={content_duration_frames} + 2*H={2 * handle_frames})"
                    ),
                }
            )
            continue

        eligible.append((candidate.resolve(), probe, source_total_frames))

    if not eligible:
        reasons_preview = "\n".join(
            f"- {Path(r['file']).name}: {r['reason']}" for r in rejected
        )
        raise ValueError(
            f"No eligible background gameplay video found in '{background_dir}' "
            f"(required >= {required_window} frames = D({content_duration_frames}) + 2*H({handle_frames}) "
            f"at {rate.fps_numerator}/{rate.fps_denominator} fps).\n"
            f"Inspected {len(all_files)} file(s) ({video_candidate_count} video extension(s)):\n"
            f"{reasons_preview}"
        )

    rng = random.Random(seed)
    chosen_path, chosen_probe, source_total_frames = rng.choice(eligible)
    max_window_start = source_total_frames - required_window
    window_start = 0 if max_window_start == 0 else rng.randint(0, max_window_start)
    window_end = window_start + required_window
    source_in = window_start + handle_frames
    source_out = source_in + content_duration_frames

    return BackgroundSelection(
        source_path=chosen_path,
        probe=chosen_probe,
        content_duration_frames=content_duration_frames,
        handle_frames=handle_frames,
        required_window_frames=required_window,
        source_total_frames=source_total_frames,
        window_start_frame=window_start,
        window_end_frame=window_end,
        source_in_frame=source_in,
        source_out_frame=source_out,
        handle_before_frames=source_in,
        handle_after_frames=source_total_frames - source_out,
        seed=seed,
        candidate_count=len(all_files),
        eligible_count=len(eligible),
        rejected_candidates=rejected,
    )


def attach_background_to_plan(
    plan: TimelinePlan,
    background_selection: BackgroundSelection,
    settings: dict[str, Any],
) -> TimelinePlan:
    """
    Place the selected Background gameplay segment onto V1 [0, D) with source
    [source_in, source_out) without modifying any Content Timeline clip, sequence
    duration, or audio track.
    """
    if background_selection.content_duration_frames != plan.total_frames:
        raise ValueError(
            f"Background content_duration_frames ({background_selection.content_duration_frames}) "
            f"does not match sequence total_frames ({plan.total_frames})."
        )
    if (
        background_selection.source_out_frame - background_selection.source_in_frame
        != plan.total_frames
    ):
        raise ValueError(
            "Background active source duration must equal Content Timeline duration D."
        )
    if background_selection.source_in_frame < background_selection.handle_frames:
        raise ValueError("Background source_in violates required before-handle H.")
    if (
        background_selection.source_total_frames - background_selection.source_out_frame
        < background_selection.handle_frames
    ):
        raise ValueError("Background source_out violates required after-handle H.")

    layout_cfg = settings.get("track_layout", {})
    v_tracks = layout_cfg.get("video_tracks", {})
    v_bg_track = _track_index_for_role(v_tracks, "background", 1)
    v_threads_track = _track_index_for_role(v_tracks, "threads_images", 2)
    v_meme_track = _track_index_for_role(v_tracks, "memes", 3)
    if v_bg_track in {v_threads_track, v_meme_track}:
        raise ValueError(
            f"Background track V{v_bg_track} collides with Content Timeline track."
        )
    if any(c.track_index == v_bg_track for c in plan.video_clips):
        raise ValueError(
            f"Background track V{v_bg_track} already contains video clip(s)."
        )

    plan.video_clips.append(
        ClipPlacement(
            clip_id=f"clipitem-v{v_bg_track}-1",
            name=background_selection.source_path.name,
            media_path=background_selection.source_path.resolve(),
            media_type="video",
            track_index=v_bg_track,
            start_frame=0,
            end_frame=plan.total_frames,
            in_frame=background_selection.source_in_frame,
            out_frame=background_selection.source_out_frame,
            probe=background_selection.probe,
            link_group_id=None,
            source_track_index=1,
            transform_scale=None,
        )
    )
    plan.background_selection = background_selection
    return plan


def background_selection_to_dict(plan: TimelinePlan) -> dict[str, Any] | None:
    sel = plan.background_selection
    if sel is None:
        return None
    return {
        "source_file": str(sel.source_path),
        "source_total_frames": sel.source_total_frames,
        "source_total_seconds": frames_to_seconds_rational(sel.source_total_frames, plan.rate),
        "window_start_frame": sel.window_start_frame,
        "window_end_frame": sel.window_end_frame,
        "active_source_in_frame": sel.source_in_frame,
        "active_source_out_frame": sel.source_out_frame,
        "handle_frames_required": sel.handle_frames,
        "handle_before_frames": sel.handle_before_frames,
        "handle_before_seconds": frames_to_seconds_rational(sel.handle_before_frames, plan.rate),
        "handle_after_frames": sel.handle_after_frames,
        "handle_after_seconds": frames_to_seconds_rational(sel.handle_after_frames, plan.rate),
        "background_timeline_duration_frames": sel.content_duration_frames,
        "background_timeline_duration_seconds": frames_to_seconds_rational(sel.content_duration_frames, plan.rate),
        "sequence_duration_frames": plan.total_frames,
        "sequence_duration_seconds": frames_to_seconds_rational(plan.total_frames, plan.rate),
        "sequence_fps": f"{plan.rate.fps_numerator}/{plan.rate.fps_denominator}",
        "sequence_fps_float": plan.rate.exact_fps,
        "seed": sel.seed,
        "candidate_count": sel.candidate_count,
        "eligible_count": sel.eligible_count,
        "source_has_audio_ignored": sel.probe.has_audio,
    }


def format_background_report(plan: TimelinePlan) -> str:
    info = background_selection_to_dict(plan)
    if info is None:
        return "BACKGROUND SELECTION REPORT: disabled (V1 empty)"
    lines = [
        "BACKGROUND SELECTION REPORT",
        "-" * 88,
        f"Source file               : {info['source_file']}",
        f"Source total duration     : {info['source_total_frames']}f ({info['source_total_seconds']:.3f}s)",
        f"Random window [start,end) : [{info['window_start_frame']}, {info['window_end_frame']}) frames",
        f"Active source [in, out)   : [{info['active_source_in_frame']}, {info['active_source_out_frame']}) frames",
        (
            f"Handle before (min {info['handle_frames_required']}f) : "
            f"{info['handle_before_frames']}f ({info['handle_before_seconds']:.3f}s)"
        ),
        (
            f"Handle after  (min {info['handle_frames_required']}f) : "
            f"{info['handle_after_frames']}f ({info['handle_after_seconds']:.3f}s)"
        ),
        (
            f"Background V1 duration    : "
            f"{info['background_timeline_duration_frames']}f ({info['background_timeline_duration_seconds']:.3f}s)"
        ),
        (
            f"Sequence duration         : "
            f"{info['sequence_duration_frames']}f ({info['sequence_duration_seconds']:.3f}s)"
        ),
        f"Sequence FPS              : {info['sequence_fps']} ({info['sequence_fps_float']:.3f} fps)",
        f"Seed                      : {info['seed']}",
        f"Candidates / Eligible     : {info['eligible_count']} / {info['candidate_count']}",
        f"Background audio clips    : 0 (source_has_audio={info['source_has_audio_ignored']}, muted/omitted)",
    ]
    return "\n".join(lines)


def _music_effective_duration_seconds(probe: MediaProbe) -> float:
    durations = [
        d
        for d in (probe.duration_seconds, probe.audio_duration_seconds)
        if d is not None and d > 0
    ]
    return min(durations) if durations else 0.0


def discover_music_categories(library_root: Path) -> list[Path]:
    """
    Dynamically discover category folders inside `library_root` (direct non-hidden
    subdirectories sorted case-insensitively). Never hardcodes category names.
    """
    if not library_root.exists():
        raise FileNotFoundError(f"Music Library folder not found: {library_root}")
    if not library_root.is_dir():
        raise NotADirectoryError(f"Music Library path is not a directory: {library_root}")

    return sorted(
        (
            d
            for d in library_root.iterdir()
            if d.is_dir() and not d.name.startswith(".")
        ),
        key=lambda d: d.name.casefold(),
    )


def scan_music_category(
    category_dir: Path,
    required_frames: int | None = None,
    rate: RateSpec | None = None,
    probe_fn: Callable[[Path], MediaProbe] = probe_media,
) -> MusicCategoryScan:
    """
    Scan all non-hidden files inside `category_dir` (including nested subdirectories),
    verifying actual audio streams & durations via FFprobe (`probe_fn`).
    """
    if not category_dir.exists():
        raise FileNotFoundError(f"Music category directory not found: {category_dir}")
    if not category_dir.is_dir():
        raise NotADirectoryError(f"Music category path is not a directory: {category_dir}")

    cat_resolved = category_dir.resolve()
    cat_name = category_dir.name

    candidate_files: list[Path] = []
    for p in cat_resolved.rglob("*"):
        if not p.is_file():
            continue
        rel_parts = p.relative_to(cat_resolved).parts
        if any(part.startswith(".") for part in rel_parts):
            continue
        candidate_files.append(p)
    candidate_files.sort(key=lambda p: p.relative_to(cat_resolved).as_posix().casefold())

    tracks: list[MusicTrackInfo] = []
    valid_count = 0
    eligible_count = 0
    invalid_count = 0
    too_short_count = 0

    for file_path in candidate_files:
        rel_posix = file_path.relative_to(cat_resolved).as_posix()
        try:
            probe = probe_fn(file_path)
        except Exception as exc:
            invalid_count += 1
            tracks.append(
                MusicTrackInfo(
                    path=file_path,
                    relative_path=rel_posix,
                    filename=file_path.name,
                    category=cat_name,
                    valid=False,
                    eligible_for_duration=False if required_frames is not None else None,
                    rejection_reason=f"corrupt_or_unreadable_audio: {exc}",
                )
            )
            continue

        if not probe.has_audio:
            invalid_count += 1
            tracks.append(
                MusicTrackInfo(
                    path=file_path,
                    relative_path=rel_posix,
                    filename=file_path.name,
                    category=cat_name,
                    valid=False,
                    eligible_for_duration=False if required_frames is not None else None,
                    probe=probe,
                    rejection_reason="no_audio_stream",
                )
            )
            continue

        eff_dur = _music_effective_duration_seconds(probe)
        if eff_dur <= 0:
            invalid_count += 1
            tracks.append(
                MusicTrackInfo(
                    path=file_path,
                    relative_path=rel_posix,
                    filename=file_path.name,
                    category=cat_name,
                    valid=False,
                    duration_seconds=eff_dur,
                    eligible_for_duration=False if required_frames is not None else None,
                    audio_codec=probe.audio_codec,
                    audio_sample_rate=probe.audio_sample_rate,
                    audio_channels=probe.audio_channels,
                    probe=probe,
                    rejection_reason="non_positive_duration",
                )
            )
            continue

        src_frames: int | None = None
        eligible: bool | None = None
        reason: str | None = None

        if rate is not None:
            src_frames = music_source_total_frames(probe, rate)
            if src_frames <= 0:
                invalid_count += 1
                tracks.append(
                    MusicTrackInfo(
                        path=file_path,
                        relative_path=rel_posix,
                        filename=file_path.name,
                        category=cat_name,
                        valid=False,
                        duration_seconds=eff_dur,
                        source_total_frames=src_frames,
                        eligible_for_duration=False if required_frames is not None else None,
                        audio_codec=probe.audio_codec,
                        audio_sample_rate=probe.audio_sample_rate,
                        audio_channels=probe.audio_channels,
                        probe=probe,
                        rejection_reason="zero_audio_frames",
                    )
                )
                continue

        valid_count += 1
        if required_frames is not None and rate is not None and src_frames is not None:
            eligible = src_frames >= required_frames
            if eligible:
                eligible_count += 1
            else:
                too_short_count += 1
                req_sec = frames_to_seconds_rational(required_frames, rate)
                reason = (
                    f"too_short: duration={eff_dur:.3f}s ({src_frames}f) "
                    f"< required={req_sec:.3f}s ({required_frames}f)"
                )

        tracks.append(
            MusicTrackInfo(
                path=file_path,
                relative_path=rel_posix,
                filename=file_path.name,
                category=cat_name,
                valid=True,
                duration_seconds=eff_dur,
                source_total_frames=src_frames,
                eligible_for_duration=eligible,
                audio_codec=probe.audio_codec,
                audio_sample_rate=probe.audio_sample_rate,
                audio_channels=probe.audio_channels,
                probe=probe,
                rejection_reason=reason,
            )
        )

    return MusicCategoryScan(
        name=cat_name,
        path=cat_resolved,
        tracks=tracks,
        valid_count=valid_count,
        eligible_count=eligible_count,
        invalid_count=invalid_count,
        too_short_count=too_short_count,
    )


def scan_music_library(
    library_root: Path,
    category: str | None = None,
    required_frames: int | None = None,
    rate: RateSpec | None = None,
    probe_fn: Callable[[Path], MediaProbe] = probe_media,
) -> dict[str, Any]:
    """
    Discover dynamic category folders and optionally scan songs in a chosen category
    (or all categories when category is None).
    """
    categories = discover_music_categories(library_root)
    cat_names = [c.name for c in categories]

    scanned_categories: list[dict[str, Any]] = []
    targets = (
        [c for c in categories if c.name == category]
        if category is not None
        else categories
    )
    if category is not None and not targets:
        raise ValueError(
            f"Music category '{category}' not found in '{library_root}'. "
            f"Available categories: {cat_names or ['<none>']}"
        )

    for cat_dir in targets:
        scan = scan_music_category(
            cat_dir,
            required_frames=required_frames,
            rate=rate,
            probe_fn=probe_fn,
        )
        scanned_categories.append(
            {
                "name": scan.name,
                "path": str(scan.path),
                "total_files": len(scan.tracks),
                "valid_count": scan.valid_count,
                "eligible_count": scan.eligible_count,
                "invalid_count": scan.invalid_count,
                "too_short_count": scan.too_short_count,
                "tracks": [
                    {
                        "filename": t.filename,
                        "relative_path": t.relative_path,
                        "path": str(t.path),
                        "category": t.category,
                        "valid": t.valid,
                        "duration_seconds": t.duration_seconds,
                        "source_total_frames": t.source_total_frames,
                        "eligible_for_duration": t.eligible_for_duration,
                        "audio_codec": t.audio_codec,
                        "audio_sample_rate": t.audio_sample_rate,
                        "audio_channels": t.audio_channels,
                        "rejection_reason": t.rejection_reason,
                    }
                    for t in scan.tracks
                ],
            }
        )

    return {
        "library_root": str(library_root.resolve()),
        "categories": cat_names,
        "required_frames": required_frames,
        "scanned": scanned_categories,
    }


def _resolve_category_dir(library_root: Path, category: str) -> Path:
    cat_clean = str(category or "").strip()
    if not cat_clean:
        raise ValueError("Music category must be specified and non-empty.")
    if "/" in cat_clean or "\\" in cat_clean or Path(cat_clean).name != cat_clean or cat_clean in {".", ".."}:
        raise ValueError(
            f"Invalid music category name {category!r}: must be a direct folder name inside '{library_root}'."
        )
    available = discover_music_categories(library_root)
    if not available:
        raise ValueError(f"Music Library '{library_root}' contains no category subdirectories.")
    for cand in available:
        if cand.name == cat_clean:
            return cand
    avail_names = [c.name for c in available]
    raise ValueError(
        f"Music category '{cat_clean}' does not exist in '{library_root}'. "
        f"Available categories: {', '.join(avail_names)}"
    )


def select_music_track(
    library_root: Path,
    category: str,
    sequence_duration_frames: int,
    rate: RateSpec,
    selection_mode: str = "manual",
    song: str | Path | None = None,
    seed: int | None = None,
    gain_db: float = 0.0,
    probe_fn: Callable[[Path], MediaProbe] = probe_media,
) -> MusicSelection:
    """
    Select a single background music track strictly within `category` under
    `library_root` for an A6 clip spanning [0, D) where D = sequence_duration_frames.

    Rules:
      - Never silently switch categories on invalid/empty/too-short categories.
      - Never pick or emit a track shorter than D (no loop, stretch, or short tail).
      - Manual mode checks the chosen file explicitly and fails with clear duration diagnostics.
      - Random mode chooses uniformly from eligible (>= D) valid tracks inside `category` only.
    """
    if sequence_duration_frames <= 0:
        raise ValueError(
            f"Sequence duration frames D must be positive, got {sequence_duration_frames}."
        )
    if selection_mode not in VALID_MUSIC_SELECTION_MODES:
        raise ValueError(
            f"Unsupported music selection_mode {selection_mode!r}; expected one of {VALID_MUSIC_SELECTION_MODES}."
        )
    gain_val = float(gain_db)
    if not math.isfinite(gain_val) or gain_val < MIN_MUSIC_GAIN_DB or gain_val > MAX_MUSIC_GAIN_DB:
        raise ValueError(
            f"music gain_db must be finite and within [{MIN_MUSIC_GAIN_DB}, {MAX_MUSIC_GAIN_DB}], got {gain_db!r}."
        )

    category_dir = _resolve_category_dir(library_root, category)
    scan = scan_music_category(
        category_dir,
        required_frames=sequence_duration_frames,
        rate=rate,
        probe_fn=probe_fn,
    )
    if not scan.tracks:
        raise ValueError(
            f"Music category '{category}' in '{library_root}' is empty (0 files found)."
        )

    rejected: list[dict[str, Any]] = [
        {"file": str(t.path), "reason": t.rejection_reason}
        for t in scan.tracks
        if not t.valid or not t.eligible_for_duration
    ]
    req_sec = frames_to_seconds_rational(sequence_duration_frames, rate)

    if selection_mode == "manual":
        if song is None or not str(song).strip():
            raise ValueError(
                f"Music selection_mode='manual' requires a song filename or path inside category '{category}'."
            )
        raw_song = str(song).strip()
        raw_p = Path(raw_song)
        matched: MusicTrackInfo | None = None

        if raw_p.is_absolute() or "/" in raw_song or "\\" in raw_song:
            candidate_path = raw_p.resolve() if raw_p.is_absolute() else (category_dir / raw_p).resolve()
            cat_resolved = category_dir.resolve()
            if not candidate_path.is_relative_to(cat_resolved):
                # Allow workspace/library-relative path ONLY if it still points inside category_dir
                lib_cand = (library_root.resolve() / raw_p).resolve()
                if lib_cand.is_relative_to(cat_resolved):
                    candidate_path = lib_cand
                else:
                    raise ValueError(
                        f"Selected music file '{raw_song}' is outside chosen category '{category}' ({cat_resolved})."
                    )
            for t in scan.tracks:
                if t.path.resolve() == candidate_path:
                    matched = t
                    break
            if matched is None:
                raise FileNotFoundError(
                    f"Music file '{raw_song}' not found in category '{category}' ({cat_resolved})."
                )
        else:
            rel_matches = [t for t in scan.tracks if t.relative_path == raw_song]
            if len(rel_matches) == 1:
                matched = rel_matches[0]
            else:
                name_matches = [t for t in scan.tracks if t.filename == raw_song]
                if len(name_matches) == 1:
                    matched = name_matches[0]
                elif len(name_matches) > 1:
                    raise ValueError(
                        f"Ambiguous song filename '{raw_song}' in category '{category}'; "
                        f"specify relative path ({[t.relative_path for t in name_matches]})."
                    )
                else:
                    raise FileNotFoundError(
                        f"Music file '{raw_song}' not found in category '{category}'. "
                        f"Discovered files: {[t.relative_path for t in scan.tracks]}"
                    )

        if not matched.valid or matched.probe is None or matched.source_total_frames is None:
            raise ValueError(
                f"Selected music file '{matched.filename}' in category '{category}' is invalid: "
                f"{matched.rejection_reason}"
            )
        if matched.source_total_frames < sequence_duration_frames:
            actual_sec = matched.duration_seconds or 0.0
            raise ValueError(
                f"Selected music file '{matched.filename}' in category '{category}' is shorter than "
                f"timeline duration D: actual={actual_sec:.3f}s ({matched.source_total_frames}f) < "
                f"required={req_sec:.3f}s ({sequence_duration_frames}f). "
                f"Auto-looping, time-stretching, and short music clips are disallowed."
            )
        chosen = matched
    else:
        eligible = [t for t in scan.tracks if t.valid and t.eligible_for_duration and t.probe is not None and t.source_total_frames is not None]
        if not eligible:
            reasons_preview = "\n".join(
                f"- {t.relative_path}: {t.rejection_reason}" for t in scan.tracks
            )
            raise ValueError(
                f"No eligible music track in category '{category}' meets required duration "
                f"D={sequence_duration_frames}f ({req_sec:.3f}s at {rate.fps_numerator}/{rate.fps_denominator} fps). "
                f"Inspected {len(scan.tracks)} file(s): valid={scan.valid_count}, "
                f"too_short={scan.too_short_count}, invalid={scan.invalid_count}.\n"
                f"{reasons_preview}"
            )
        rng = random.Random(seed)
        chosen = rng.choice(eligible)

    assert chosen.probe is not None and chosen.source_total_frames is not None
    return MusicSelection(
        source_path=chosen.path.resolve(),
        category=category_dir.name,
        selection_mode=selection_mode,
        probe=chosen.probe,
        sequence_duration_frames=sequence_duration_frames,
        source_total_frames=chosen.source_total_frames,
        source_in_frame=0,
        source_out_frame=sequence_duration_frames,
        seed=seed if selection_mode == "random" else None,
        gain_db=gain_val,
        category_total_files=len(scan.tracks),
        category_valid_count=scan.valid_count,
        category_eligible_count=scan.eligible_count,
        rejected_candidates=rejected,
    )


def attach_music_to_plan(
    plan: TimelinePlan,
    music_selection: MusicSelection,
    settings: dict[str, Any],
) -> TimelinePlan:
    """
    Place the selected Music track onto A6 [0, D) with source [0, D) without
    modifying sequence duration, V1/V2/V3, or A1/A2/A3.
    """
    if music_selection.sequence_duration_frames != plan.total_frames:
        raise ValueError(
            f"Music sequence_duration_frames ({music_selection.sequence_duration_frames}) "
            f"does not match sequence total_frames ({plan.total_frames})."
        )
    if music_selection.source_in_frame != 0:
        raise ValueError(
            f"Music source_in_frame must be 0, got {music_selection.source_in_frame}."
        )
    if music_selection.source_out_frame != plan.total_frames:
        raise ValueError(
            f"Music source_out_frame ({music_selection.source_out_frame}) must equal D ({plan.total_frames})."
        )
    if music_selection.source_total_frames < plan.total_frames:
        raise ValueError(
            f"Music source_total_frames ({music_selection.source_total_frames}) is shorter than D ({plan.total_frames})."
        )

    layout_cfg = settings.get("track_layout", {})
    a_tracks = layout_cfg.get("audio_tracks", {})
    a_music_track = _track_index_for_role(a_tracks, "music", 6)
    a_vo_track = _track_index_for_role(a_tracks, "voiceover", 1)
    a_pop_track = _track_index_for_role(a_tracks, "pop", 2)
    a_meme_track = _track_index_for_role(a_tracks, "meme_audio", 3)

    if a_music_track in {a_vo_track, a_pop_track, a_meme_track}:
        raise ValueError(
            f"Music track A{a_music_track} collides with Content Timeline audio track."
        )
    if any(c.track_index == a_music_track for c in plan.audio_clips):
        raise ValueError(
            f"Music track A{a_music_track} already contains audio clip(s)."
        )

    plan.audio_clips.append(
        ClipPlacement(
            clip_id=f"clipitem-a{a_music_track}-1",
            name=music_selection.source_path.name,
            media_path=music_selection.source_path.resolve(),
            media_type="audio",
            track_index=a_music_track,
            start_frame=0,
            end_frame=plan.total_frames,
            in_frame=0,
            out_frame=plan.total_frames,
            probe=music_selection.probe,
            link_group_id=None,
            source_track_index=1,
            audio_gain_db=music_selection.gain_db,
        )
    )
    plan.music_selection = music_selection
    return plan


def music_selection_to_dict(plan: TimelinePlan) -> dict[str, Any] | None:
    sel = plan.music_selection
    if sel is None:
        return None
    return {
        "source_file": str(sel.source_path),
        "category": sel.category,
        "selection_mode": sel.selection_mode,
        "source_total_frames": sel.source_total_frames,
        "source_total_seconds": frames_to_seconds_rational(sel.source_total_frames, plan.rate),
        "music_timeline_start_frame": 0,
        "music_timeline_end_frame": plan.total_frames,
        "source_in_frame": sel.source_in_frame,
        "source_out_frame": sel.source_out_frame,
        "music_duration_frames": plan.total_frames,
        "music_duration_seconds": frames_to_seconds_rational(plan.total_frames, plan.rate),
        "sequence_duration_frames": plan.total_frames,
        "sequence_duration_seconds": frames_to_seconds_rational(plan.total_frames, plan.rate),
        "sequence_fps": f"{plan.rate.fps_numerator}/{plan.rate.fps_denominator}",
        "sequence_fps_float": plan.rate.exact_fps,
        "seed": sel.seed,
        "gain_db": sel.gain_db,
        "gain_filter_emitted": abs(sel.gain_db) > 1e-9,
        "category_total_files": sel.category_total_files,
        "category_valid_count": sel.category_valid_count,
        "category_eligible_count": sel.category_eligible_count,
    }


def format_music_report(plan: TimelinePlan) -> str:
    info = music_selection_to_dict(plan)
    if info is None:
        return "MUSIC A6 SELECTION REPORT: disabled (A6 empty)"
    lines = [
        "MUSIC A6 SELECTION REPORT",
        "-" * 88,
        f"Category                  : {info['category']}",
        f"Selection mode            : {info['selection_mode']} (seed={info['seed']})",
        f"Source file               : {info['source_file']}",
        f"Source total duration     : {info['source_total_frames']}f ({info['source_total_seconds']:.3f}s)",
        f"A6 timeline [start, end)  : [{info['music_timeline_start_frame']}, {info['music_timeline_end_frame']}) frames",
        f"A6 source [in, out)       : [{info['source_in_frame']}, {info['source_out_frame']}) frames",
        (
            f"Sequence duration         : "
            f"{info['sequence_duration_frames']}f ({info['sequence_duration_seconds']:.3f}s)"
        ),
        f"Sequence FPS              : {info['sequence_fps']} ({info['sequence_fps_float']:.3f} fps)",
        f"Gain (dB)                 : {info['gain_db']:+.2f} dB (filter_emitted={info['gain_filter_emitted']})",
        (
            f"Category pool             : eligible={info['category_eligible_count']} / "
            f"valid={info['category_valid_count']} / total={info['category_total_files']}"
        ),
    ]
    return "\n".join(lines)


def compute_timeline_plan(
    items: list[TimelineInputItem],
    probes: dict[Path, MediaProbe],
    settings: dict[str, Any],
    pop_path: Path | None = None,
    meme_audio_mode: str = "wav_fallback",
    extracted_audio_map: dict[str, tuple[Path, MediaProbe]] | None = None,
    background_selection: BackgroundSelection | None = None,
    music_selection: MusicSelection | None = None,
) -> TimelinePlan:
    if not items:
        raise ValueError("Timeline requires at least one content item.")
    if meme_audio_mode not in VALID_MEME_AUDIO_MODES:
        raise ValueError(
            f"Unsupported meme_audio_mode {meme_audio_mode!r}; expected one of {VALID_MEME_AUDIO_MODES}."
        )

    seq_cfg = settings["sequence"]
    tl_cfg = settings["timeline"]
    layout_cfg = settings["track_layout"]

    rate = compute_rate_spec(
        int(seq_cfg["fps_numerator"]), int(seq_cfg["fps_denominator"])
    )

    v_threads_track = _track_index_for_role(
        layout_cfg.get("video_tracks", {}), "threads_images", 2
    )
    v_meme_track = _track_index_for_role(
        layout_cfg.get("video_tracks", {}), "memes", 3
    )
    a_vo_track = _track_index_for_role(
        layout_cfg.get("audio_tracks", {}), "voiceover", 1
    )
    a_pop_track = _track_index_for_role(
        layout_cfg.get("audio_tracks", {}), "pop", 2
    )
    a_meme_track = _track_index_for_role(
        layout_cfg.get("audio_tracks", {}), "meme_audio", 3
    )

    threads_image_scale = float(tl_cfg.get("threads_image_scale_percent", 120.0))
    needs_pop = len(items) > 1
    pop_probe: MediaProbe | None = None
    pop_frames = 0

    if needs_pop:
        if pop_path is None:
            raise ValueError(
                "Pop SFX file is required for timelines with 2 or more items."
            )
        resolved_pop = pop_path.resolve()
        if resolved_pop not in probes:
            raise KeyError(f"Missing probe data for Pop SFX: {resolved_pop}")
        pop_probe = probes[resolved_pop]
        if not pop_probe.has_audio:
            raise ValueError(f"Pop SFX has no audio stream: {resolved_pop}")
        pop_frames = pop_seconds_to_frames(pop_probe.duration_seconds, rate)
        if pop_frames <= 0:
            raise ValueError(f"Pop SFX has invalid non-positive duration: {resolved_pop}")
    elif pop_path is not None:
        resolved_pop = pop_path.resolve()
        if resolved_pop in probes and not probes[resolved_pop].has_audio:
            raise ValueError(f"Pop SFX has no audio stream: {resolved_pop}")

    plan = TimelinePlan(
        sequence_name=str(seq_cfg.get("name", "Threads_Timeline")),
        rate=rate,
        width=int(seq_cfg["width"]),
        height=int(seq_cfg["height"]),
        audio_sample_rate=int(seq_cfg["audio_sample_rate"]),
        audio_depth=int(seq_cfg.get("audio_depth", 16)),
        audio_channels=int(seq_cfg.get("audio_channels", 2)),
        pixel_aspect_ratio=str(seq_cfg.get("pixel_aspect_ratio", "square")),
        anamorphic=bool(seq_cfg.get("anamorphic", False)),
        field_dominance=str(seq_cfg.get("field_dominance", "none")),
        color_depth=int(seq_cfg.get("color_depth", 24)),
        start_timecode=str(seq_cfg.get("start_timecode", "00:00:00:00")),
        start_frame=int(seq_cfg.get("start_frame", 0)),
        drop_frame=bool(seq_cfg.get("drop_frame", False)),
        video_track_count=int(layout_cfg.get("video_track_count", 7)),
        audio_track_count=int(layout_cfg.get("audio_track_count", 6)),
        keep_empty_tracks=bool(tl_cfg.get("keep_empty_tracks", True)),
        default_still_duration_frames=int(
            tl_cfg.get("default_still_duration_frames", 3600)
        ),
        total_frames=0,
    )

    cursor = 0

    for idx, item in enumerate(items):
        img_key = item.image_path.resolve()
        vo_key = item.voiceover_path.resolve()
        img_probe = probes[img_key]
        vo_probe = probes[vo_key]

        if not img_probe.has_video:
            raise ValueError(f"Image has no video stream: {item.image_path}")
        if not vo_probe.has_audio:
            raise ValueError(f"Voiceover has no audio stream: {item.voiceover_path}")

        # Determine whether item has a valid Meme BEFORE finalizing VO clip length
        # M = min(configured_meme_duration, source_meme_duration), or 0 if no meme
        meme_frames = 0
        meme_key: Path | None = None
        meme_probe: MediaProbe | None = None
        if item.meme_enabled and item.meme_path is not None:
            meme_key = item.meme_path.resolve()
            meme_probe = probes[meme_key]
            if not meme_probe.has_video:
                raise ValueError(f"Meme has no video stream: {item.meme_path}")

            meme_frames = meme_seconds_to_frames(
                meme_probe.duration_seconds,
                item.meme_duration_seconds,
                rate,
            )

        has_valid_meme = meme_frames > 0 and meme_key is not None and meme_probe is not None

        # A = voiceover duration; when item has a valid Meme and VO > 0.50s,
        # trim 0.50s from the end of Voiceover on timeline XML (never touch source MP3).
        vo_raw_frames = voiceover_seconds_to_frames(vo_probe.duration_seconds, rate)
        vo_trim_target = voiceover_meme_tail_trim_frames(rate)
        if (
            has_valid_meme
            and vo_probe.duration_seconds > DEFAULT_VO_MEME_TAIL_TRIM_SECONDS
            and vo_raw_frames > vo_trim_target
        ):
            vo_trimmed_frames = vo_trim_target
            vo_frames = vo_raw_frames - vo_trim_target
        else:
            vo_trimmed_frames = 0
            vo_frames = vo_raw_frames

        item_start = cursor
        vo_start = item_start
        vo_end = vo_start + vo_frames

        # Voiceover on A1: [S, S + A_trimmed)
        plan.audio_clips.append(
            ClipPlacement(
                clip_id=f"clipitem-a{a_vo_track}-{idx + 1}",
                name=item.voiceover_path.name,
                media_path=vo_key,
                media_type="audio",
                track_index=a_vo_track,
                start_frame=vo_start,
                end_frame=vo_end,
                in_frame=0,
                out_frame=vo_frames,
                probe=vo_probe,
            )
        )

        meme_audio_included = False
        meme_audio_frames = 0
        meme_audio_source_mode = "none"
        meme_audio_path_str: str | None = None
        if has_valid_meme and meme_key is not None and meme_probe is not None and item.meme_path is not None:
            # Meme V3 starts immediately after trimmed Voiceover: [S + A_trimmed, S + A_trimmed + M)
            meme_start = vo_end
            meme_end = meme_start + meme_frames
            has_meme_audio = bool(item.meme_audio_enabled and meme_probe.has_audio)

            a3_frames = 0
            a3_media_path: Path | None = None
            a3_probe: MediaProbe | None = None
            a3_name = item.meme_path.name

            if has_meme_audio:
                # Guarantee A3 never exceeds actual source audio duration or meme video frames
                if (
                    meme_probe.audio_duration_seconds is not None
                    and meme_probe.audio_duration_seconds > 0
                ):
                    audio_source_frames = seconds_to_frames_floor(
                        meme_probe.audio_duration_seconds,
                        rate.fps_numerator,
                        rate.fps_denominator,
                    )
                    a3_frames = min(meme_frames, audio_source_frames)
                else:
                    a3_frames = meme_frames

                if a3_frames > 0:
                    if meme_audio_mode == "wav_fallback":
                        if not extracted_audio_map or item.item_id not in extracted_audio_map:
                            raise KeyError(
                                f"Missing extracted fallback WAV for meme item '{item.item_id}'."
                            )
                        wav_path, wav_probe = extracted_audio_map[item.item_id]
                        if not wav_probe.has_audio:
                            raise ValueError(
                                f"Fallback WAV has no audio stream for item '{item.item_id}': {wav_path}"
                            )
                        a3_media_path = wav_path.resolve()
                        a3_probe = wav_probe
                        a3_name = wav_path.name
                        meme_audio_source_mode = "wav_fallback"
                    else:
                        a3_media_path = meme_key
                        a3_probe = meme_probe
                        a3_name = item.meme_path.name
                        meme_audio_source_mode = "embedded"

            meme_audio_included = a3_frames > 0 and a3_media_path is not None and a3_probe is not None
            meme_audio_frames = a3_frames if meme_audio_included else 0
            meme_audio_path_str = str(a3_media_path) if meme_audio_included else None
            link_group = f"meme-link-{idx + 1}" if meme_audio_included else None

            plan.video_clips.append(
                ClipPlacement(
                    clip_id=f"clipitem-v{v_meme_track}-{idx + 1}",
                    name=item.meme_path.name,
                    media_path=meme_key,
                    media_type="video",
                    track_index=v_meme_track,
                    start_frame=meme_start,
                    end_frame=meme_end,
                    in_frame=0,
                    out_frame=meme_frames,
                    probe=meme_probe,
                    link_group_id=link_group,
                )
            )

            if meme_audio_included and a3_media_path is not None and a3_probe is not None:
                plan.audio_clips.append(
                    ClipPlacement(
                        clip_id=f"clipitem-a{a_meme_track}-{idx + 1}",
                        name=a3_name,
                        media_path=a3_media_path,
                        media_type="audio",
                        track_index=a_meme_track,
                        start_frame=meme_start,
                        end_frame=meme_start + a3_frames,
                        in_frame=0,
                        out_frame=a3_frames,
                        probe=a3_probe,
                        link_group_id=link_group,
                    )
                )

        # Updated Timeline Planner formula:
        #   Start_VO_i     = Start_Image_i (= cursor)
        #   Start_Meme_i   = Start_VO_i + T_vo_i  (after optional 0.50s tail trim when Meme exists)
        #   T_image_i      = T_vo_i + T_meme_i    (T_meme_i = 0 when no meme)
        #   End_Image_i    = Start_Image_i + T_image_i
        #   Pop SFX (A2)   : ONLY between item i and i+1 (idx < len(items) - 1),
        #                    starts at End_Image_i == Start_Image_(i+1) with full pop_frames,
        #                    does NOT shift next image or next VO.
        image_frames = vo_frames + meme_frames
        item_end = item_start + image_frames

        has_pop_transition = idx < len(items) - 1
        pop_start: int | None = None
        pop_end: int | None = None
        item_pop_frames = 0
        if has_pop_transition and pop_probe is not None:
            pop_start = item_end
            pop_end = pop_start + pop_frames
            item_pop_frames = pop_frames
            plan.audio_clips.append(
                ClipPlacement(
                    clip_id=f"clipitem-a{a_pop_track}-{idx + 1}",
                    name=pop_probe.path.name,
                    media_path=pop_probe.path,
                    media_type="audio",
                    track_index=a_pop_track,
                    start_frame=pop_start,
                    end_frame=pop_end,
                    in_frame=0,
                    out_frame=pop_frames,
                    probe=pop_probe,
                )
            )

        # Image on V2 spans [Start_Image_i, Start_Image_i + T_vo_i + T_meme_i)
        # with default Transform Scale = 120%, centered (0, 0).
        plan.video_clips.append(
            ClipPlacement(
                clip_id=f"clipitem-v{v_threads_track}-{idx + 1}",
                name=item.image_path.name,
                media_path=img_key,
                media_type="video",
                track_index=v_threads_track,
                start_frame=item_start,
                end_frame=item_end,
                in_frame=0,
                out_frame=image_frames,
                probe=img_probe,
                transform_scale=threads_image_scale,
                transform_center_horiz=0.0,
                transform_center_vert=0.0,
            )
        )

        plan.item_summaries.append(
            {
                "id": item.item_id,
                "start_frame": item_start,
                "end_frame": item_end,
                "vo_raw_frames": vo_raw_frames,
                "vo_trimmed_frames": vo_trimmed_frames,
                "vo_frames": vo_frames,
                "meme_frames": meme_frames,
                "meme_audio_included": meme_audio_included,
                "meme_audio_frames": meme_audio_frames,
                "meme_audio_mode": meme_audio_source_mode,
                "meme_audio_path": meme_audio_path_str,
                "pop_placed": has_pop_transition,
                "pop_frames": item_pop_frames,
                "pop_start_frame": pop_start,
                "pop_end_frame": pop_end,
                "image_frames": image_frames,
                "threads_image_scale": threads_image_scale,
                "threads_image_centered": True,
            }
        )

        cursor = item_end

    plan.total_frames = max([cursor, *(c.end_frame for c in plan.audio_clips)])
    if background_selection is not None:
        attach_background_to_plan(plan, background_selection, settings)
    if music_selection is not None:
        attach_music_to_plan(plan, music_selection, settings)
    return plan


# ---------------------------------------------------------------------------
# XMEML v5 XML serialization
# ---------------------------------------------------------------------------


def _sub(parent: ET.Element, tag: str, text: Any = None, **attrib: str) -> ET.Element:
    el = ET.SubElement(parent, tag, attrib)
    if text is not None:
        el.text = str(text)
    return el


def _format_param_number(val: float) -> str:
    if float(val).is_integer():
        return str(int(round(val)))
    return f"{val:.6f}".rstrip("0").rstrip(".")


def _append_basic_motion_filter(
    clipitem_el: ET.Element,
    scale: float,
    horiz: float = 0.0,
    vert: float = 0.0,
) -> ET.Element:
    """
    Append DTD-valid XMEML v5 Basic Motion transform filter (Premiere-compatible).
    Uniform `scale` preserves aspect ratio; `center` (0, 0) keeps clip centered.
    """
    flt = _sub(clipitem_el, "filter")
    _sub(flt, "enabled", "TRUE")
    eff = _sub(flt, "effect")
    _sub(eff, "name", "Basic Motion")
    _sub(eff, "effectid", "basic")
    _sub(eff, "effectcategory", "motion")
    _sub(eff, "effecttype", "motion")
    _sub(eff, "mediatype", "video")

    p_scale = _sub(eff, "parameter")
    _sub(p_scale, "parameterid", "scale")
    _sub(p_scale, "name", "Scale")
    _sub(p_scale, "valuemin", "0")
    _sub(p_scale, "valuemax", "1000")
    _sub(p_scale, "value", _format_param_number(scale))

    p_rot = _sub(eff, "parameter")
    _sub(p_rot, "parameterid", "rotation")
    _sub(p_rot, "name", "Rotation")
    _sub(p_rot, "valuemin", "-8640")
    _sub(p_rot, "valuemax", "8640")
    _sub(p_rot, "value", "0")

    p_center = _sub(eff, "parameter")
    _sub(p_center, "parameterid", "center")
    _sub(p_center, "name", "Center")
    val_center = _sub(p_center, "value")
    _sub(val_center, "horiz", _format_param_number(horiz))
    _sub(val_center, "vert", _format_param_number(vert))

    p_anchor = _sub(eff, "parameter")
    _sub(p_anchor, "parameterid", "centerOffset")
    _sub(p_anchor, "name", "Anchor Point")
    val_anchor = _sub(p_anchor, "value")
    _sub(val_anchor, "horiz", "0")
    _sub(val_anchor, "vert", "0")

    return flt


def _append_audio_levels_filter(clipitem_el: ET.Element, gain_db: float) -> ET.Element:
    """
    Append DTD-valid XMEML v5 Audio Levels filter representing linear gain
    10^(gain_db / 20). Emitted only when gain_db != 0.0.
    """
    linear_level = 10.0 ** (gain_db / 20.0)
    max_linear = max(3.98107, linear_level)
    flt = _sub(clipitem_el, "filter")
    _sub(flt, "enabled", "TRUE")
    eff = _sub(flt, "effect")
    _sub(eff, "name", "Audio Levels")
    _sub(eff, "effectid", "audiolevels")
    _sub(eff, "effectcategory", "audiolevels")
    _sub(eff, "effecttype", "audiolevels")
    _sub(eff, "mediatype", "audio")

    p_lvl = _sub(eff, "parameter")
    _sub(p_lvl, "name", "Level")
    _sub(p_lvl, "parameterid", "level")
    _sub(p_lvl, "valuemin", "1e-05")
    _sub(p_lvl, "valuemax", _format_param_number(max_linear))
    _sub(p_lvl, "value", _format_param_number(linear_level))
    return flt


def _append_rate(parent: ET.Element, rate: RateSpec) -> ET.Element:
    r = _sub(parent, "rate")
    _sub(r, "timebase", rate.timebase)
    _sub(r, "ntsc", "TRUE" if rate.ntsc else "FALSE")
    return r


def _append_samplecharacteristics_video(
    parent: ET.Element,
    rate: RateSpec,
    width: int,
    height: int,
    pixel_aspect_ratio: str,
    anamorphic: bool,
    field_dominance: str,
    color_depth: int,
) -> None:
    sc = _sub(parent, "samplecharacteristics")
    _append_rate(sc, rate)
    _sub(sc, "width", width)
    _sub(sc, "height", height)
    _sub(sc, "anamorphic", "TRUE" if anamorphic else "FALSE")
    _sub(sc, "pixelaspectratio", pixel_aspect_ratio)
    _sub(sc, "fielddominance", field_dominance)
    _sub(sc, "colordepth", color_depth)


def _build_file_element(
    parent: ET.Element,
    file_id: str,
    probe: MediaProbe,
    plan: TimelinePlan,
    max_used_frames: int,
    defined_file_ids: set[str],
    url_host: str,
    include_audio_media: bool = True,
    include_video_media: bool = True,
) -> None:
    """
    Emit full <file id="..."> on first occurrence, and <file id="..."/> reference
    on all subsequent occurrences.
    """
    if file_id in defined_file_ids:
        ET.SubElement(parent, "file", {"id": file_id})
        return

    defined_file_ids.add(file_id)
    file_el = _sub(parent, "file", id=file_id)
    _sub(file_el, "name", probe.path.name)
    _sub(file_el, "pathurl", path_to_file_url(probe.path, host=url_host))
    _append_rate(file_el, plan.rate)

    if probe.is_still:
        file_duration = max(plan.default_still_duration_frames, max_used_frames)
    else:
        file_duration = max(
            max_used_frames,
            seconds_to_frames_ceil(
                probe.duration_seconds,
                plan.rate.fps_numerator,
                plan.rate.fps_denominator,
            ),
        )
    _sub(file_el, "duration", file_duration)

    media_el = _sub(file_el, "media")
    if probe.has_video and include_video_media:
        v_el = _sub(media_el, "video")
        sc_el = _sub(v_el, "samplecharacteristics")
        _append_rate(sc_el, plan.rate)
        _sub(sc_el, "width", probe.width or plan.width)
        _sub(sc_el, "height", probe.height or plan.height)
        _sub(sc_el, "anamorphic", "TRUE" if plan.anamorphic else "FALSE")
        _sub(sc_el, "pixelaspectratio", plan.pixel_aspect_ratio)
        _sub(sc_el, "fielddominance", plan.field_dominance)
        if probe.is_still:
            _sub(v_el, "stillframe", "TRUE")

    if probe.has_audio and include_audio_media:
        a_el = _sub(media_el, "audio")
        sc_el = _sub(a_el, "samplecharacteristics")
        _sub(sc_el, "depth", plan.audio_depth)
        _sub(sc_el, "samplerate", probe.audio_sample_rate or plan.audio_sample_rate)
        _sub(a_el, "channelcount", probe.audio_channels or plan.audio_channels)


def build_xmeml(plan: TimelinePlan, url_host: str = "localhost") -> ET.Element:
    root = ET.Element("xmeml", {"version": "5"})
    seq = _sub(root, "sequence", id="sequence-1")
    _sub(seq, "uuid", str(uuid.uuid4()))
    _sub(seq, "name", plan.sequence_name)
    _sub(seq, "duration", plan.total_frames)
    _append_rate(seq, plan.rate)

    tc = _sub(seq, "timecode")
    _append_rate(tc, plan.rate)
    _sub(tc, "string", plan.start_timecode)
    _sub(tc, "frame", plan.start_frame)
    _sub(tc, "displayformat", "DF" if plan.drop_frame else "NDF")

    media = _sub(seq, "media")

    # Assign deterministic file IDs and compute max used duration per file
    file_id_map: dict[Path, str] = {}
    max_used_map: dict[Path, int] = {}
    video_media_paths: set[Path] = {clip.media_path for clip in plan.video_clips}
    audio_media_paths: set[Path] = {clip.media_path for clip in plan.audio_clips}
    for clip in [*plan.video_clips, *plan.audio_clips]:
        if clip.media_path not in file_id_map:
            file_id_map[clip.media_path] = f"file-{len(file_id_map) + 1}"
        prev_max = max_used_map.get(clip.media_path, 0)
        max_used_map[clip.media_path] = max(prev_max, clip.out_frame)

    # Index clips per track and assign 1-based clipindex within each track
    v_by_track: dict[int, list[ClipPlacement]] = {
        i: [] for i in range(1, plan.video_track_count + 1)
    }
    for clip in plan.video_clips:
        v_by_track.setdefault(clip.track_index, []).append(clip)

    a_by_track: dict[int, list[ClipPlacement]] = {
        i: [] for i in range(1, plan.audio_track_count + 1)
    }
    for clip in plan.audio_clips:
        a_by_track.setdefault(clip.track_index, []).append(clip)

    # Determine emitted track indices (1-based position in <video> / <audio>)
    emitted_v_tracks: list[tuple[int, list[ClipPlacement]]] = []
    emitted_v_index: dict[int, int] = {}
    for track_idx in range(1, plan.video_track_count + 1):
        clips = v_by_track.get(track_idx, [])
        if not clips and not plan.keep_empty_tracks:
            continue
        emitted_v_index[track_idx] = len(emitted_v_tracks) + 1
        emitted_v_tracks.append((track_idx, clips))

    emitted_a_tracks: list[tuple[int, list[ClipPlacement]]] = []
    emitted_a_index: dict[int, int] = {}
    for track_idx in range(1, plan.audio_track_count + 1):
        clips = a_by_track.get(track_idx, [])
        if not clips and not plan.keep_empty_tracks:
            continue
        emitted_a_index[track_idx] = len(emitted_a_tracks) + 1
        emitted_a_tracks.append((track_idx, clips))

    # Build lookup for linked clip groups (e.g. V3 meme video <-> A3 meme audio)
    link_groups: dict[str, list[tuple[ClipPlacement, int, int]]] = {}
    for t_idx, clips in emitted_v_tracks:
        xml_t_idx = emitted_v_index[t_idx]
        for c_idx, clip in enumerate(clips, start=1):
            if clip.link_group_id:
                link_groups.setdefault(clip.link_group_id, []).append(
                    (clip, xml_t_idx, c_idx)
                )
    for t_idx, clips in emitted_a_tracks:
        xml_t_idx = emitted_a_index[t_idx]
        for c_idx, clip in enumerate(clips, start=1):
            if clip.link_group_id:
                link_groups.setdefault(clip.link_group_id, []).append(
                    (clip, xml_t_idx, c_idx)
                )

    defined_file_ids: set[str] = set()

    # ---------------- VIDEO SECTION ----------------
    video_el = _sub(media, "video")
    v_format = _sub(video_el, "format")
    _append_samplecharacteristics_video(
        v_format,
        plan.rate,
        plan.width,
        plan.height,
        plan.pixel_aspect_ratio,
        plan.anamorphic,
        plan.field_dominance,
        plan.color_depth,
    )

    for _orig_idx, clips in emitted_v_tracks:
        track_el = _sub(video_el, "track")
        for clip in clips:
            ci = _sub(track_el, "clipitem", id=clip.clip_id)
            _sub(ci, "name", clip.name)
            _sub(ci, "enabled", "TRUE")
            _sub(ci, "duration", clip.out_frame - clip.in_frame)
            _append_rate(ci, plan.rate)
            _sub(ci, "start", clip.start_frame)
            _sub(ci, "end", clip.end_frame)
            _sub(ci, "in", clip.in_frame)
            _sub(ci, "out", clip.out_frame)
            if clip.probe.is_still:
                _sub(ci, "stillframe", "TRUE")
            _build_file_element(
                ci,
                file_id_map[clip.media_path],
                clip.probe,
                plan,
                max_used_map[clip.media_path],
                defined_file_ids,
                url_host,
                include_audio_media=(clip.media_path in audio_media_paths),
            )
            st = _sub(ci, "sourcetrack")
            _sub(st, "mediatype", "video")
            _sub(st, "trackindex", clip.source_track_index)

            if clip.link_group_id and clip.link_group_id in link_groups:
                for linked_clip, linked_t_idx, linked_c_idx in link_groups[
                    clip.link_group_id
                ]:
                    lk = _sub(ci, "link")
                    _sub(lk, "linkclipref", linked_clip.clip_id)
                    _sub(lk, "mediatype", linked_clip.media_type)
                    _sub(lk, "trackindex", linked_t_idx)
                    _sub(lk, "clipindex", linked_c_idx)

            if clip.transform_scale is not None:
                _append_basic_motion_filter(
                    ci,
                    scale=clip.transform_scale,
                    horiz=clip.transform_center_horiz,
                    vert=clip.transform_center_vert,
                )

        _sub(track_el, "enabled", "TRUE")
        _sub(track_el, "locked", "FALSE")

    # ---------------- AUDIO SECTION ----------------
    audio_el = _sub(media, "audio")
    _sub(audio_el, "channelcount", plan.audio_channels)
    a_format = _sub(audio_el, "format")
    a_sc = _sub(a_format, "samplecharacteristics")
    _sub(a_sc, "depth", plan.audio_depth)
    _sub(a_sc, "samplerate", plan.audio_sample_rate)

    outputs = _sub(audio_el, "outputs")
    grp = _sub(outputs, "group")
    _sub(grp, "index", 1)
    _sub(grp, "numchannels", plan.audio_channels)
    _sub(grp, "downmix", 0)
    for ch_idx in range(1, plan.audio_channels + 1):
        ch_el = _sub(grp, "channel")
        _sub(ch_el, "index", ch_idx)

    for _orig_idx, clips in emitted_a_tracks:
        track_el = _sub(audio_el, "track")
        for clip in clips:
            ci = _sub(track_el, "clipitem", id=clip.clip_id)
            _sub(ci, "name", clip.name)
            _sub(ci, "enabled", "TRUE")
            _sub(ci, "duration", clip.out_frame - clip.in_frame)
            _append_rate(ci, plan.rate)
            _sub(ci, "start", clip.start_frame)
            _sub(ci, "end", clip.end_frame)
            _sub(ci, "in", clip.in_frame)
            _sub(ci, "out", clip.out_frame)
            _build_file_element(
                ci,
                file_id_map[clip.media_path],
                clip.probe,
                plan,
                max_used_map[clip.media_path],
                defined_file_ids,
                url_host,
                include_video_media=(clip.media_path in video_media_paths),
            )
            st = _sub(ci, "sourcetrack")
            _sub(st, "mediatype", "audio")
            _sub(st, "trackindex", clip.source_track_index)

            if clip.link_group_id and clip.link_group_id in link_groups:
                for linked_clip, linked_t_idx, linked_c_idx in link_groups[
                    clip.link_group_id
                ]:
                    lk = _sub(ci, "link")
                    _sub(lk, "linkclipref", linked_clip.clip_id)
                    _sub(lk, "mediatype", linked_clip.media_type)
                    _sub(lk, "trackindex", linked_t_idx)
                    _sub(lk, "clipindex", linked_c_idx)

            if abs(clip.audio_gain_db) > 1e-9:
                _append_audio_levels_filter(ci, clip.audio_gain_db)

        _sub(track_el, "enabled", "TRUE")
        _sub(track_el, "locked", "FALSE")
        _sub(track_el, "outputchannelindex", 1)

    return root


# ---------------------------------------------------------------------------
# 1. Official Apple XMEML v5 DTD Validator (parses local xmeml_v5.dtd)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DTDElementRule:
    name: str
    allow_pcdata: bool
    allowed_children: frozenset[str]
    required_sequence: tuple[str, ...] | None = None
    is_repeatable: bool = True


@dataclass(frozen=True)
class DTDAttributeRule:
    name: str
    attr_type: str
    required: bool


@dataclass(frozen=True)
class ParsedDTD:
    elements: dict[str, DTDElementRule]
    attributes: dict[str, dict[str, DTDAttributeRule]]


_DTD_CACHE: dict[Path, ParsedDTD] = {}
_NMTOKEN_RE = re.compile(r"^[A-Za-z0-9._:-]+$")


def parse_xmeml_dtd(dtd_path: Path = DEFAULT_DTD_PATH) -> ParsedDTD:
    """
    Parse Apple's official Final Cut Pro XML v5 DTD from a local file.
    Raises FileNotFoundError if the DTD file is missing.
    """
    resolved = dtd_path.resolve()
    if resolved in _DTD_CACHE:
        return _DTD_CACHE[resolved]
    if not resolved.is_file():
        raise FileNotFoundError(
            f"Official XMEML v5 DTD file not found at: {resolved}"
        )

    raw_dtd = resolved.read_text(encoding="utf-8")
    no_comments = re.sub(r"<!--.*?-->", " ", raw_dtd, flags=re.DOTALL)

    elements: dict[str, DTDElementRule] = {}
    for match in re.finditer(
        r"<!ELEMENT\s+([A-Za-z0-9_:-]+)\s+(.+?)>",
        no_comments,
        flags=re.DOTALL,
    ):
        elem_name = match.group(1).strip()
        spec = " ".join(match.group(2).split())

        if spec == "EMPTY":
            elements[elem_name] = DTDElementRule(
                name=elem_name,
                allow_pcdata=False,
                allowed_children=frozenset(),
                required_sequence=(),
                is_repeatable=False,
            )
            continue

        if spec == "ANY":
            elements[elem_name] = DTDElementRule(
                name=elem_name,
                allow_pcdata=True,
                allowed_children=frozenset(),
                required_sequence=None,
                is_repeatable=True,
            )
            continue

        outer_match = re.fullmatch(r"\((.*)\)([*+?]?)", spec)
        if not outer_match:
            raise ValueError(
                f"Unsupported DTD content model for <{elem_name}>: {spec!r}"
            )
        inner = outer_match.group(1).strip()
        quantifier = outer_match.group(2)

        if "|" in inner:
            tokens = [tok.strip() for tok in inner.split("|") if tok.strip()]
            allow_pcdata = "#PCDATA" in tokens
            children = frozenset(tok for tok in tokens if tok != "#PCDATA")
            elements[elem_name] = DTDElementRule(
                name=elem_name,
                allow_pcdata=allow_pcdata,
                allowed_children=children,
                required_sequence=None,
                is_repeatable=(quantifier in {"*", "+"}),
            )
        elif inner == "#PCDATA":
            elements[elem_name] = DTDElementRule(
                name=elem_name,
                allow_pcdata=True,
                allowed_children=frozenset(),
                required_sequence=None,
                is_repeatable=(quantifier in {"*", "+"}),
            )
        else:
            seq_tokens = tuple(
                tok.strip() for tok in inner.split(",") if tok.strip()
            )
            elements[elem_name] = DTDElementRule(
                name=elem_name,
                allow_pcdata=False,
                allowed_children=frozenset(seq_tokens),
                required_sequence=seq_tokens if quantifier == "" else None,
                is_repeatable=(quantifier in {"*", "+"}),
            )

    attributes: dict[str, dict[str, DTDAttributeRule]] = {}
    for match in re.finditer(
        r"<!ATTLIST\s+([A-Za-z0-9_:-]+)\s+(.+?)>",
        no_comments,
        flags=re.DOTALL,
    ):
        elem_name = match.group(1).strip()
        body_tokens = match.group(2).split()
        elem_attrs = attributes.setdefault(elem_name, {})
        idx = 0
        while idx + 2 < len(body_tokens):
            attr_name = body_tokens[idx]
            attr_type = body_tokens[idx + 1]
            default_decl = body_tokens[idx + 2]
            if default_decl == "#FIXED" and idx + 3 < len(body_tokens):
                idx += 4
                required = False
            else:
                idx += 3
                required = default_decl == "#REQUIRED"
            elem_attrs[attr_name] = DTDAttributeRule(
                name=attr_name, attr_type=attr_type, required=required
            )

    parsed = ParsedDTD(elements=elements, attributes=attributes)
    _DTD_CACHE[resolved] = parsed
    return parsed


def validate_xmeml_official_dtd(
    root: ET.Element, dtd_path: Path = DEFAULT_DTD_PATH
) -> list[str]:
    """
    Validate an XMEML ElementTree document against Apple's official XMEML v5 DTD
    loaded from the local `xmeml_v5.dtd` file.

    Returns a list of DTD error strings (empty list means DTD-valid).
    """
    dtd = parse_xmeml_dtd(dtd_path)
    errors: list[str] = []

    if root.tag not in dtd.elements:
        errors.append(
            f"Root element <{root.tag}> is not declared in official DTD ({dtd_path.name})."
        )
        return errors

    def _walk(el: ET.Element, path_str: str) -> None:
        tag = el.tag
        if tag not in dtd.elements:
            errors.append(
                f"Element <{tag}> at {path_str} is not declared in official XMEML v5 DTD."
            )
            return

        rule = dtd.elements[tag]
        declared_attrs = dtd.attributes.get(tag, {})

        # Attribute validation against <!ATTLIST>
        for attr_name, attr_val in el.attrib.items():
            if attr_name not in declared_attrs:
                errors.append(
                    f"Undeclared DTD attribute '{attr_name}' on <{tag}> at {path_str}."
                )
            else:
                a_rule = declared_attrs[attr_name]
                if a_rule.attr_type in {"NMTOKEN", "NMTOKENS"}:
                    tokens = attr_val.split()
                    if not tokens or (
                        a_rule.attr_type == "NMTOKEN" and len(tokens) != 1
                    ):
                        errors.append(
                            f"Invalid {a_rule.attr_type} value {attr_val!r} for @{attr_name} on <{tag}>."
                        )
                    elif any(not _NMTOKEN_RE.match(tok) for tok in tokens):
                        errors.append(
                            f"Invalid {a_rule.attr_type} token in @{attr_name}={attr_val!r} on <{tag}>."
                        )

        for req_attr, a_rule in declared_attrs.items():
            if a_rule.required and req_attr not in el.attrib:
                errors.append(
                    f"Missing #REQUIRED DTD attribute '{req_attr}' on <{tag}> at {path_str}."
                )

        # Element content model validation against <!ELEMENT>
        children = list(el)
        if not rule.allow_pcdata:
            if el.text and el.text.strip():
                errors.append(
                    f"Element <{tag}> at {path_str} does not allow #PCDATA text content in DTD."
                )
            for child in children:
                if child.tail and child.tail.strip():
                    errors.append(
                        f"Element <{tag}> at {path_str} contains disallowed character data after <{child.tag}>."
                    )

        if rule.required_sequence is not None:
            actual_tags = tuple(c.tag for c in children)
            if actual_tags != rule.required_sequence:
                expected = ", ".join(rule.required_sequence) or "EMPTY"
                errors.append(
                    f"Element <{tag}> at {path_str} requires child sequence ({expected}), got {actual_tags}."
                )

        for idx, child in enumerate(children, start=1):
            if child.tag not in rule.allowed_children:
                errors.append(
                    f"Child element <{child.tag}> is not allowed under <{tag}> at {path_str} in official XMEML v5 DTD."
                )
            _walk(child, f"{path_str}/{child.tag}[{idx}]")

    _walk(root, f"/{root.tag}")
    return errors


# ---------------------------------------------------------------------------
# 2. Structural & Referential Timeline Validation
# ---------------------------------------------------------------------------


def validate_xmeml_structural(
    root: ET.Element, check_local_paths_exist: bool = False
) -> list[str]:
    """
    Validate structural, referential, pathurl, stillframe, and timing invariants
    of an XMEML v5 timeline document (separate from official DTD validation).

    Returns a list of error strings (empty list means structurally valid).
    """
    errors: list[str] = []

    if root.tag != "xmeml":
        errors.append(f"Root element must be <xmeml>, got <{root.tag}>.")
        return errors
    if root.get("version") != "5":
        errors.append(f"<xmeml> version must be '5', got {root.get('version')!r}.")

    seq = root.find("sequence")
    if seq is None:
        errors.append("Missing <sequence> under <xmeml>.")
        return errors
    if not seq.get("id"):
        errors.append("<sequence> missing required 'id' attribute.")
    for req_tag in ("name", "duration", "rate", "timecode", "media"):
        if seq.find(req_tag) is None:
            errors.append(f"<sequence> missing required <{req_tag}> element.")

    seq_dur_text = seq.findtext("duration")
    if seq_dur_text is None or not seq_dur_text.isdigit():
        errors.append(f"Invalid <sequence>/<duration>: {seq_dur_text!r}")
        seq_dur = 0
    else:
        seq_dur = int(seq_dur_text)

    # Validate tracks, clipitems, files, pathurls, stillframe, and cross-links
    clip_registry: dict[str, tuple[str, int, int, ET.Element]] = {}
    file_definitions: dict[str, ET.Element] = {}
    file_references: list[str] = []
    max_clip_end = 0

    for media_kind in ("video", "audio"):
        media_container = seq.find(f"./media/{media_kind}")
        if media_container is None:
            errors.append(f"<sequence>/<media> missing <{media_kind}>.")
            continue

        tracks = media_container.findall("track")
        for t_idx, tr in enumerate(tracks, start=1):
            for c_idx, ci in enumerate(tr.findall("clipitem"), start=1):
                cid = ci.get("id")
                if not cid:
                    errors.append(f"{media_kind} track {t_idx} clip {c_idx} missing id.")
                    continue
                if cid in clip_registry:
                    errors.append(f"Duplicate clipitem id: {cid}")
                clip_registry[cid] = (media_kind, t_idx, c_idx, ci)

                try:
                    start = int(ci.findtext("start") or "")
                    end = int(ci.findtext("end") or "")
                    in_f = int(ci.findtext("in") or "")
                    out_f = int(ci.findtext("out") or "")
                    dur = int(ci.findtext("duration") or "")
                except ValueError:
                    errors.append(f"Clipitem {cid} has non-integer timing fields.")
                    continue

                if end <= start:
                    errors.append(f"Clipitem {cid} has end ({end}) <= start ({start}).")
                if end - start != out_f - in_f:
                    errors.append(
                        f"Clipitem {cid} duration mismatch: end-start={end - start} != out-in={out_f - in_f}."
                    )
                if dur != end - start:
                    errors.append(
                        f"Clipitem {cid} <duration>={dur} != end-start={end - start}."
                    )
                max_clip_end = max(max_clip_end, end)

                f_el = ci.find("file")
                if f_el is None:
                    errors.append(f"Clipitem {cid} missing <file> element.")
                else:
                    fid = f_el.get("id")
                    if not fid:
                        errors.append(f"Clipitem {cid} <file> missing 'id' attribute.")
                    else:
                        file_references.append(fid)
                        if len(list(f_el)) > 0:
                            if fid in file_definitions:
                                errors.append(
                                    f"Duplicate full <file id={fid!r}> definition; expected reference <file id={fid!r}/>."
                                )
                            else:
                                file_definitions[fid] = f_el
                                pathurl = f_el.findtext("pathurl") or ""
                                if not pathurl.startswith("file://"):
                                    errors.append(
                                        f"File {fid} <pathurl> must start with 'file://': {pathurl!r}"
                                    )
                                # Premiere requires literal '&' (&amp; in XML) rather than %26; keep rejecting space, '#', '?'.
                                if any(ch in pathurl for ch in (" ", "#", "?")):
                                    errors.append(
                                        f"File {fid} <pathurl> contains unencoded reserved char: {pathurl!r}"
                                    )
                                if any(ord(ch) > 127 for ch in pathurl):
                                    errors.append(
                                        f"File {fid} <pathurl> contains unencoded non-ASCII char: {pathurl!r}"
                                    )
                                if f_el.find("media") is None:
                                    errors.append(f"File {fid} missing <media>.")
                                if check_local_paths_exist and pathurl.startswith("file://"):
                                    from urllib.parse import unquote

                                    local_p = pathurl.removeprefix("file://localhost").removeprefix("file://")
                                    if len(local_p) >= 3 and local_p[0] == "/" and local_p[2] == ":":
                                        local_p = local_p[1:]
                                    disk_path = Path(unquote(local_p))
                                    if not disk_path.is_file():
                                        errors.append(
                                            f"File {fid} path does not exist on disk: {disk_path}"
                                        )

                # Still image check: if clipitem or its file has stillframe, verify consistency
                ci_still = ci.findtext("stillframe")
                if ci_still is not None and ci_still != "TRUE":
                    errors.append(f"Clipitem {cid} <stillframe> must be 'TRUE', got {ci_still!r}.")
                if f_el is not None and f_el.get("id") in file_definitions:
                    def_file = file_definitions[f_el.get("id")]  # type: ignore[index]
                    f_still = def_file.findtext("./media/video/stillframe")
                    if ci_still == "TRUE" and f_still != "TRUE":
                        errors.append(
                            f"Still clipitem {cid} file {f_el.get('id')} missing <media><video><stillframe>TRUE</stillframe>."
                        )
                    f_dur_txt = def_file.findtext("duration")
                    if f_still == "TRUE":
                        if not f_dur_txt or int(f_dur_txt) < out_f:
                            errors.append(
                                f"Still file {f_el.get('id')} duration ({f_dur_txt}) < clipitem out ({out_f})."
                            )
                    elif f_dur_txt and f_dur_txt.isdigit() and int(f_dur_txt) < out_f:
                        errors.append(
                            f"File {f_el.get('id')} duration ({f_dur_txt}) < clipitem out ({out_f})."
                        )

    for fid in file_references:
        if fid not in file_definitions:
            errors.append(f"<file id={fid!r}/> referenced without a full <file> definition.")

    if seq_dur < max_clip_end:
        errors.append(
            f"<sequence>/<duration> ({seq_dur}) is less than max clip end ({max_clip_end})."
        )

    # 3. Link target, trackindex, clipindex, and symmetry validation
    for cid, (media_kind, t_idx, c_idx, ci) in clip_registry.items():
        for lk in ci.findall("link"):
            ref_id = lk.findtext("linkclipref")
            lk_media = lk.findtext("mediatype")
            lk_t = lk.findtext("trackindex")
            lk_c = lk.findtext("clipindex")
            if not ref_id or ref_id not in clip_registry:
                errors.append(f"Clipitem {cid} <linkclipref>{ref_id}</linkclipref> not found.")
                continue
            target_kind, target_t, target_c, target_ci = clip_registry[ref_id]
            if lk_media != target_kind:
                errors.append(
                    f"Clipitem {cid} link to {ref_id} has mediatype={lk_media!r}, expected {target_kind!r}."
                )
            if lk_t != str(target_t) or lk_c != str(target_c):
                errors.append(
                    f"Clipitem {cid} link to {ref_id} has track/clip ({lk_t},{lk_c}), expected ({target_t},{target_c})."
                )
            # Symmetry check: target clipitem must also link back to cid
            back_refs = {b.findtext("linkclipref") for b in target_ci.findall("link")}
            if cid not in back_refs:
                errors.append(
                    f"Asymmetric link: {cid} links to {ref_id}, but {ref_id} does not link back to {cid}."
                )

    return errors


def assert_valid_xmeml(
    root: ET.Element,
    check_local_paths_exist: bool = False,
    dtd_path: Path = DEFAULT_DTD_PATH,
) -> None:
    dtd_errors = validate_xmeml_official_dtd(root, dtd_path=dtd_path)
    structural_errors = validate_xmeml_structural(
        root, check_local_paths_exist=check_local_paths_exist
    )
    if dtd_errors or structural_errors:
        parts: list[str] = []
        if dtd_errors:
            parts.append("Official XMEML v5 DTD Validation errors:\n- " + "\n- ".join(dtd_errors))
        if structural_errors:
            parts.append("Structural Validation errors:\n- " + "\n- ".join(structural_errors))
        raise ValueError("\n".join(parts))


def write_xmeml(root: ET.Element, output_path: Path) -> None:
    ET.indent(root, space="  ")
    xml_bytes = ET.tostring(root, encoding="utf-8", xml_declaration=False)
    content = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<!DOCTYPE xmeml>\n"
        + xml_bytes.decode("utf-8")
        + "\n"
    )
    output_path.write_text(content, encoding="utf-8")


# ---------------------------------------------------------------------------
# Manifest loading & end-to-end runner
# ---------------------------------------------------------------------------


def _decode_pathurl_to_local_path(pathurl: str) -> Path:
    from urllib.parse import unquote

    local_p = pathurl.removeprefix("file://localhost").removeprefix("file://")
    if len(local_p) >= 3 and local_p[0] == "/" and local_p[2] == ":":
        local_p = local_p[1:]
    return Path(unquote(local_p))


def generate_media_report(root: ET.Element) -> list[dict[str, Any]]:
    """
    Inspect all unique <file id="..."> definitions in an XMEML document and report:
    - whether the decoded local file exists on disk
    - the exact <pathurl> emitted in the XML
    - whether the path contains Unicode, spaces, or special characters (#, &, ?, %, etc.)
    """
    entries: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for f_el in root.findall(".//clipitem/file"):
        fid = f_el.get("id") or ""
        if not fid or fid in seen_ids or len(list(f_el)) == 0:
            continue
        seen_ids.add(fid)
        name = f_el.findtext("name") or ""
        pathurl = f_el.findtext("pathurl") or ""
        disk_path = _decode_pathurl_to_local_path(pathurl) if pathurl.startswith("file://") else Path(pathurl)
        decoded_str = str(disk_path)
        special_chars = sorted(
            {ch for ch in decoded_str if ch in {"#", "&", "?", "%", "+", ";", "="}}
        )
        entries.append(
            {
                "file_id": fid,
                "name": name,
                "decoded_path": decoded_str,
                "pathurl": pathurl,
                "exists_on_disk": disk_path.is_file(),
                "has_unicode": any(ord(ch) > 127 for ch in decoded_str),
                "has_space": " " in decoded_str,
                "has_special_chars": bool(special_chars),
                "special_chars_found": special_chars,
            }
        )
    return entries


def format_media_report(entries: list[dict[str, Any]]) -> str:
    lines = [
        f"MEDIA DIAGNOSTIC REPORT ({len(entries)} unique files)",
        "-" * 88,
    ]
    for e in entries:
        flags: list[str] = []
        if e["has_unicode"]:
            flags.append("UNICODE")
        if e["has_space"]:
            flags.append("SPACE")
        if e["has_special_chars"]:
            flags.append(f"SPECIAL({''.join(e['special_chars_found'])})")
        flag_str = ", ".join(flags) if flags else "ASCII_CLEAN"
        status = "EXISTS" if e["exists_on_disk"] else "MISSING_ON_DISK"
        lines.append(f"[{status}] {e['file_id']} | {e['name']} | flags={flag_str}")
        lines.append(f"  disk   : {e['decoded_path']}")
        lines.append(f"  pathurl: {e['pathurl']}")
    return "\n".join(lines)


def load_manifest_items(
    manifest_data: dict[str, Any],
    base_dir: Path,
    settings: dict[str, Any] | None = None,
    settings_base_dir: Path | None = None,
    pop_audio_override: str | Path | None = None,
    require_pop: bool = True,
) -> tuple[list[TimelineInputItem], Path | None]:
    def _resolve(raw_p: str | Path | None, root_dir: Path) -> Path | None:
        if not raw_p:
            return None
        p = Path(raw_p)
        return p if p.is_absolute() else (root_dir / p).resolve()

    items: list[TimelineInputItem] = []
    for idx, entry in enumerate(manifest_data.get("items", []), start=1):
        items.append(
            TimelineInputItem(
                item_id=str(entry.get("id", f"item_{idx:02d}")),
                image_path=_resolve(entry["image"], base_dir),  # type: ignore[arg-type]
                voiceover_path=_resolve(entry["voiceover"], base_dir),  # type: ignore[arg-type]
                meme_path=_resolve(entry.get("meme"), base_dir),
                meme_enabled=bool(entry.get("meme_enabled", False)),
                meme_duration_seconds=float(entry.get("meme_duration_seconds", 0.0)),
                meme_audio_enabled=bool(entry.get("meme_audio_enabled", True)),
            )
        )

    pop_path: Path | None = None
    if pop_audio_override:
        p = Path(pop_audio_override)
        pop_path = p if p.is_absolute() else p.resolve()
    elif manifest_data.get("pop_audio"):
        pop_path = _resolve(manifest_data.get("pop_audio"), base_dir)
    elif settings:
        default_pop = settings.get("timeline", {}).get("default_pop_audio")
        if default_pop:
            pop_root = settings_base_dir if settings_base_dir is not None else base_dir
            pop_path = _resolve(default_pop, pop_root)

    if require_pop and len(items) > 1 and pop_path is None:
        raise ValueError(
            "Pop SFX file is required when timeline has 2 or more items "
            "(specify --pop-audio, manifest 'pop_audio', or settings 'timeline.default_pop_audio')."
        )

    return items, pop_path


def diagnose_meme_audio_a3(
    root: ET.Element,
    manifest_path: Path | None = None,
    check_disk: bool = True,
) -> list[dict[str, Any]]:
    """
    Step 1 Meme Audio A3 Diagnostic:
    Checks FFprobe audio stream metadata, A3 clipitem generation, file ID matching,
    <sourcetrack><mediatype>audio</mediatype>, V3/A3 link symmetry, and distinguishes:
      - NO_AUDIO_STREAM (source MP4 has no audio)
      - MUTED_BY_CONFIG (meme_audio_enabled=False)
      - A3_MISSING_UNEXPECTEDLY (has audio + enabled, but A3 missing)
      - A3_MEDIA_OFFLINE (A3 clip exists, but target file missing on disk)
      - A3_ONLINE_EMBEDDED / A3_ONLINE_WAV_FALLBACK (healthy A3)
    """
    file_defs: dict[str, ET.Element] = {}
    clip_registry: dict[str, tuple[str, int, int, ET.Element]] = {}
    for media_kind in ("video", "audio"):
        for t_idx, tr in enumerate(root.findall(f"./sequence/media/{media_kind}/track"), start=1):
            for c_idx, ci in enumerate(tr.findall("clipitem"), start=1):
                cid = ci.get("id")
                if cid:
                    clip_registry[cid] = (media_kind, t_idx, c_idx, ci)
                f_el = ci.find("file")
                if f_el is not None and f_el.get("id") and len(list(f_el)) > 0:
                    file_defs[f_el.get("id")] = f_el  # type: ignore[index]

    v3_clips = root.findall("./sequence/media/video/track[3]/clipitem")
    a3_clips = root.findall("./sequence/media/audio/track[3]/clipitem")

    a3_by_id = {ci.get("id"): ci for ci in a3_clips if ci.get("id")}
    a3_by_start: dict[int, ET.Element] = {}
    for ci in a3_clips:
        st_txt = ci.findtext("start")
        if st_txt and st_txt.isdigit():
            a3_by_start[int(st_txt)] = ci

    def _check_v3_a3_links(v_ci: ET.Element, a_ci: ET.Element) -> bool:
        vid = v_ci.get("id")
        aid = a_ci.get("id")
        if not vid or not aid:
            return False
        v_links = v_ci.findall("link")
        a_links = a_ci.findall("link")
        v_refs = {lk.findtext("linkclipref"): lk for lk in v_links}
        a_refs = {lk.findtext("linkclipref"): lk for lk in a_links}
        if vid not in v_refs or aid not in v_refs:
            return False
        if vid not in a_refs or aid not in a_refs:
            return False
        for lk in [*v_links, *a_links]:
            ref_id = lk.findtext("linkclipref") or ""
            if ref_id not in clip_registry:
                return False
            t_kind, t_idx, c_idx, _ = clip_registry[ref_id]
            if (
                lk.findtext("mediatype") != t_kind
                or lk.findtext("trackindex") != str(t_idx)
                or lk.findtext("clipindex") != str(c_idx)
            ):
                return False
        return True

    manifest_items: list[TimelineInputItem] = []
    if manifest_path is not None and manifest_path.is_file():
        m_data = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest_items, _ = load_manifest_items(
            m_data, manifest_path.parent, require_pop=False
        )

    v3_by_name_and_order = list(v3_clips)
    v3_cursor = 0
    results: list[dict[str, Any]] = []

    if manifest_items:
        work_items: list[tuple[str, bool, Path | None, ET.Element | None]] = []
        for item in manifest_items:
            if not item.meme_enabled or item.meme_path is None:
                continue
            matched_v3: ET.Element | None = None
            if v3_cursor < len(v3_by_name_and_order):
                cand = v3_by_name_and_order[v3_cursor]
                if cand.findtext("name") == item.meme_path.name:
                    matched_v3 = cand
                    v3_cursor += 1
            work_items.append((item.item_id, item.meme_audio_enabled, item.meme_path.resolve(), matched_v3))
    else:
        work_items = []
        for idx, v_ci in enumerate(v3_clips, start=1):
            v_fid = v_ci.find("file").get("id") if v_ci.find("file") is not None else None
            v_pathurl = file_defs[v_fid].findtext("pathurl") if v_fid in file_defs else None
            disk_mp4 = (
                _decode_pathurl_to_local_path(v_pathurl)
                if v_pathurl and v_pathurl.startswith("file://")
                else None
            )
            work_items.append((v_ci.get("id") or f"v3_{idx}", True, disk_mp4, v_ci))

    for item_id, meme_audio_enabled, mp4_path, v_ci in work_items:
        v3_cid = v_ci.get("id") if v_ci is not None else None
        v3_fid = (
            v_ci.find("file").get("id")
            if v_ci is not None and v_ci.find("file") is not None
            else None
        )
        v3_start = int(v_ci.findtext("start")) if v_ci is not None and v_ci.findtext("start") else None
        v3_end = int(v_ci.findtext("end")) if v_ci is not None and v_ci.findtext("end") else None

        # Match A3 via link or start frame
        a_ci: ET.Element | None = None
        if v_ci is not None:
            for lk in v_ci.findall("link"):
                if lk.findtext("mediatype") == "audio":
                    ref = lk.findtext("linkclipref")
                    if ref and ref in a3_by_id:
                        a_ci = a3_by_id[ref]
                        break
        if a_ci is None and v3_start is not None and v3_start in a3_by_start:
            a_ci = a3_by_start[v3_start]

        # FFprobe inspection of source MP4
        ffprobe_checked = False
        mp4_has_audio = False
        audio_stream_index: int | None = None
        audio_codec: str | None = None
        audio_sr: int | None = None
        audio_ch: int | None = None
        audio_dur: float | None = None
        if check_disk and mp4_path is not None and mp4_path.is_file():
            probe = probe_media(mp4_path)
            ffprobe_checked = True
            mp4_has_audio = probe.has_audio
            audio_stream_index = probe.audio_stream_index
            audio_codec = probe.audio_codec
            audio_sr = probe.audio_sample_rate
            audio_ch = probe.audio_channels
            audio_dur = probe.audio_duration_seconds

        a3_generated = a_ci is not None
        a3_cid = a_ci.get("id") if a_ci is not None else None
        a3_fid = (
            a_ci.find("file").get("id")
            if a_ci is not None and a_ci.find("file") is not None
            else None
        )
        same_file_id = bool(a3_generated and v3_fid and a3_fid == v3_fid)
        a3_pathurl = (
            file_defs[a3_fid].findtext("pathurl")
            if a3_fid and a3_fid in file_defs
            else None
        )
        a3_disk_exists: bool | None = None
        if check_disk and a3_pathurl and a3_pathurl.startswith("file://"):
            a3_disk_exists = _decode_pathurl_to_local_path(a3_pathurl).is_file()

        a3_st_mediatype = a_ci.findtext("./sourcetrack/mediatype") if a_ci is not None else None
        a3_st_trackindex = a_ci.findtext("./sourcetrack/trackindex") if a_ci is not None else None
        a3_st_valid = a3_st_mediatype == "audio"
        links_valid = _check_v3_a3_links(v_ci, a_ci) if (v_ci is not None and a_ci is not None) else False

        a3_start = int(a_ci.findtext("start")) if a_ci is not None and a_ci.findtext("start") else None
        a3_end = int(a_ci.findtext("end")) if a_ci is not None and a_ci.findtext("end") else None
        a3_synced = bool(a3_generated and v3_start is not None and a3_start == v3_start and v3_end is not None and a3_end is not None and a3_end <= v3_end)

        if a3_generated:
            if check_disk and a3_disk_exists is False:
                status = "A3_MEDIA_OFFLINE"
            elif not a3_st_valid or not links_valid or not a3_synced:
                status = "A3_XML_STRUCTURE_INVALID"
            elif same_file_id:
                status = "A3_ONLINE_EMBEDDED"
            else:
                status = "A3_ONLINE_WAV_FALLBACK"
        else:
            if not meme_audio_enabled:
                status = "MUTED_BY_CONFIG"
            elif ffprobe_checked and not mp4_has_audio:
                status = "NO_AUDIO_STREAM"
            elif ffprobe_checked and mp4_has_audio:
                status = "A3_MISSING_UNEXPECTEDLY"
            else:
                status = "A3_NOT_GENERATED"

        results.append(
            {
                "item_id": item_id,
                "mp4_name": mp4_path.name if mp4_path else None,
                "ffprobe_checked": ffprobe_checked,
                "mp4_has_audio_stream": mp4_has_audio,
                "audio_stream_index": audio_stream_index,
                "audio_codec": audio_codec,
                "audio_sample_rate": audio_sr,
                "audio_channels": audio_ch,
                "audio_duration_seconds": audio_dur,
                "v3_clipitem_id": v3_cid,
                "v3_file_id": v3_fid,
                "a3_generated": a3_generated,
                "a3_clipitem_id": a3_cid,
                "a3_file_id": a3_fid,
                "same_file_id_as_v3": same_file_id,
                "a3_mode": ("embedded_mp4" if same_file_id else "extracted_wav") if a3_generated else "none",
                "a3_pathurl": a3_pathurl,
                "a3_file_exists_on_disk": a3_disk_exists,
                "a3_sourcetrack_mediatype": a3_st_mediatype,
                "a3_sourcetrack_trackindex": a3_st_trackindex,
                "a3_sourcetrack_valid": a3_st_valid,
                "v3_a3_links_valid": links_valid,
                "a3_synced_with_v3": a3_synced,
                "status": status,
            }
        )

    return results


def format_meme_audio_report(entries: list[dict[str, Any]]) -> str:
    lines = [
        f"MEME AUDIO A3 DIAGNOSTIC REPORT ({len(entries)} meme entries)",
        "-" * 88,
    ]
    for e in entries:
        lines.append(
            f"[{e['status']}] {e['item_id']} | mp4={e['mp4_name']} | "
            f"ffprobe_audio={e['mp4_has_audio_stream']} "
            f"(idx={e['audio_stream_index']}, codec={e['audio_codec']}, "
            f"sr={e['audio_sample_rate']}, ch={e['audio_channels']}, dur={e['audio_duration_seconds']})"
        )
        lines.append(
            f"  V3={e['v3_clipitem_id']} (file={e['v3_file_id']}) | "
            f"A3={e['a3_clipitem_id']} (file={e['a3_file_id']}, same_file_id={e['same_file_id_as_v3']}, mode={e['a3_mode']})"
        )
        lines.append(
            f"  sourcetrack(mediatype={e['a3_sourcetrack_mediatype']}, trackindex={e['a3_sourcetrack_trackindex']}) | "
            f"links_valid={e['v3_a3_links_valid']} | synced={e['a3_synced_with_v3']} | disk_ok={e['a3_file_exists_on_disk']}"
        )
    return "\n".join(lines)


def generate_timeline_xml(
    manifest_path: Path,
    settings_path: Path,
    output_path: Path,
    reference_xml_path: Path | None = None,
    url_host: str = "localhost",
    meme_audio_mode: str = "wav_fallback",
    derived_audio_dir: Path | None = None,
    ffprobe_log_path: Path | None = None,
    pop_audio_override: Path | None = None,
    background_enabled: bool | None = None,
    background_dir: Path | None = None,
    background_handle_seconds: float | None = None,
    background_seed: int | None = None,
    music_enabled: bool | None = None,
    music_dir: Path | None = None,
    music_category: str | None = None,
    music_file: str | Path | None = None,
    music_random: bool = False,
    music_seed: int | None = None,
    music_gain_db: float | None = None,
) -> TimelinePlan:
    if not settings_path.is_file():
        raise FileNotFoundError(f"Settings file not found: {settings_path}")
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Manifest file not found: {manifest_path}")
    if meme_audio_mode not in VALID_MEME_AUDIO_MODES:
        raise ValueError(
            f"Unsupported meme_audio_mode {meme_audio_mode!r}; expected one of {VALID_MEME_AUDIO_MODES}."
        )

    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    if reference_xml_path is not None:
        settings = merge_reference_into_settings(settings, reference_xml_path)

    manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
    items, pop_path = load_manifest_items(
        manifest_data,
        manifest_path.parent,
        settings=settings,
        settings_base_dir=settings_path.resolve().parent,
        pop_audio_override=pop_audio_override,
        require_pop=True,
    )

    paths_to_probe: set[Path] = set()
    if pop_path is not None:
        paths_to_probe.add(pop_path.resolve())
    for item in items:
        paths_to_probe.add(item.image_path.resolve())
        paths_to_probe.add(item.voiceover_path.resolve())
        if item.meme_enabled and item.meme_path is not None:
            paths_to_probe.add(item.meme_path.resolve())

    # Verify all media files exist on disk before probing or emitting XML
    missing = [str(p) for p in sorted(paths_to_probe) if not p.is_file()]
    if missing:
        raise FileNotFoundError(
            "Missing media files before XML generation:\n- " + "\n- ".join(missing)
        )

    probes: dict[Path, MediaProbe] = {p: probe_media(p) for p in sorted(paths_to_probe)}

    # Automatic FFmpeg WAV extraction into derived_audio/<run>/ for memes with active audio
    extracted_audio_map: dict[str, tuple[Path, MediaProbe]] = {}
    if meme_audio_mode == "wav_fallback":
        seq_cfg = settings["sequence"]
        rate = compute_rate_spec(
            int(seq_cfg["fps_numerator"]), int(seq_cfg["fps_denominator"])
        )
        sample_rate = int(seq_cfg["audio_sample_rate"])
        channels = int(seq_cfg.get("audio_channels", 2))
        run_derived_dir = (
            derived_audio_dir
            if derived_audio_dir is not None
            else (output_path.parent / "derived_audio" / output_path.stem)
        )
        if derived_audio_dir is None and run_derived_dir.exists():
            for old_wav in run_derived_dir.glob("*.wav"):
                old_wav.unlink()
        for idx, item in enumerate(items, start=1):
            if not (item.meme_enabled and item.meme_path is not None and item.meme_audio_enabled):
                continue
            meme_key = item.meme_path.resolve()
            meme_probe = probes[meme_key]
            if not meme_probe.has_audio:
                continue
            meme_frames = meme_seconds_to_frames(
                meme_probe.duration_seconds,
                item.meme_duration_seconds,
                rate,
            )
            if meme_frames <= 0:
                continue
            if (
                meme_probe.audio_duration_seconds is not None
                and meme_probe.audio_duration_seconds > 0
            ):
                audio_source_frames = seconds_to_frames_floor(
                    meme_probe.audio_duration_seconds,
                    rate.fps_numerator,
                    rate.fps_denominator,
                )
                a3_frames = min(meme_frames, audio_source_frames)
            else:
                a3_frames = meme_frames
            if a3_frames <= 0:
                continue

            safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", f"{idx:02d}_{item.item_id}_{item.meme_path.stem}")
            wav_path = run_derived_dir / f"{safe_stem}_{a3_frames}f.wav"
            wav_probe = extract_meme_audio_to_wav(
                meme_path=meme_key,
                output_wav_path=wav_path,
                duration_frames=a3_frames,
                rate=rate,
                sample_rate=sample_rate,
                channels=channels,
            )
            extracted_audio_map[item.item_id] = (wav_path.resolve(), wav_probe)

    plan = compute_timeline_plan(
        items,
        probes,
        settings,
        pop_path=pop_path,
        meme_audio_mode=meme_audio_mode,
        extracted_audio_map=extracted_audio_map,
    )

    # Phase 1: Auto Background V1 (strictly post-plan so Content Timeline v1.0 stays invariant)
    bg_cfg = settings.get("background", {})
    if background_enabled is not None:
        effective_bg_enabled = bool(background_enabled)
    elif background_dir is not None:
        effective_bg_enabled = True
    else:
        effective_bg_enabled = bool(bg_cfg.get("enabled", False))

    if effective_bg_enabled:
        raw_bg_dir = (
            background_dir
            if background_dir is not None
            else bg_cfg.get("folder")
        )
        if not raw_bg_dir:
            raise ValueError(
                "Background is enabled, but no gameplay folder was specified "
                "(set 'background.folder' in settings.json or pass --background-dir)."
            )
        bg_dir_path = Path(raw_bg_dir)
        if not bg_dir_path.is_absolute():
            if background_dir is not None:
                bg_dir_path = bg_dir_path.resolve()
            else:
                bg_dir_path = (settings_path.resolve().parent / bg_dir_path).resolve()

        eff_handle_sec = (
            float(background_handle_seconds)
            if background_handle_seconds is not None
            else float(bg_cfg.get("handle_seconds", DEFAULT_BACKGROUND_HANDLE_SECONDS))
        )
        eff_seed = (
            background_seed
            if background_seed is not None
            else bg_cfg.get("seed")
        )
        if eff_seed is not None:
            eff_seed = int(eff_seed)
        eff_exts = tuple(
            bg_cfg.get("supported_extensions", DEFAULT_BACKGROUND_EXTENSIONS)
        )

        bg_selection = select_background_segment(
            background_dir=bg_dir_path,
            content_duration_frames=plan.total_frames,
            rate=plan.rate,
            handle_seconds=eff_handle_sec,
            seed=eff_seed,
            supported_extensions=eff_exts,
        )
        attach_background_to_plan(plan, bg_selection, settings)

    # Phase 2: Music Library & Auto Music Track A6 (strictly post-plan)
    music_cfg = settings.get("music", {})
    if music_file is not None and music_random:
        raise ValueError("Cannot combine --music-file with --music-random.")

    if music_enabled is not None:
        effective_music_enabled = bool(music_enabled)
    elif (
        music_dir is not None
        or music_category is not None
        or music_file is not None
        or music_random
    ):
        effective_music_enabled = True
    else:
        effective_music_enabled = bool(music_cfg.get("enabled", False))

    if effective_music_enabled:
        raw_music_dir = (
            music_dir
            if music_dir is not None
            else music_cfg.get("library_folder", "Music_Library")
        )
        if not raw_music_dir:
            raise ValueError(
                "Music A6 is enabled, but no Music Library folder was specified "
                "(set 'music.library_folder' in settings.json or pass --music-dir)."
            )
        music_dir_path = Path(raw_music_dir)
        if not music_dir_path.is_absolute():
            if music_dir is not None:
                music_dir_path = music_dir_path.resolve()
            else:
                music_dir_path = (settings_path.resolve().parent / music_dir_path).resolve()

        eff_category = (
            music_category
            if music_category is not None
            else music_cfg.get("category")
        )
        if not eff_category:
            raise ValueError(
                "Music A6 is enabled, but no category was specified "
                "(set 'music.category' in settings.json or pass --music-category)."
            )

        if music_random:
            eff_mode = "random"
        elif music_file is not None:
            eff_mode = "manual"
        else:
            eff_mode = str(music_cfg.get("selection_mode", "manual"))

        eff_song = music_file if music_file is not None else music_cfg.get("song")
        eff_music_seed = (
            music_seed
            if music_seed is not None
            else music_cfg.get("seed")
        )
        if eff_music_seed is not None:
            eff_music_seed = int(eff_music_seed)

        eff_gain_db = (
            float(music_gain_db)
            if music_gain_db is not None
            else float(music_cfg.get("gain_db", 0.0))
        )

        m_selection = select_music_track(
            library_root=music_dir_path,
            category=str(eff_category),
            sequence_duration_frames=plan.total_frames,
            rate=plan.rate,
            selection_mode=eff_mode,
            song=eff_song,
            seed=eff_music_seed,
            gain_db=eff_gain_db,
        )
        attach_music_to_plan(plan, m_selection, settings)

    xml_root = build_xmeml(plan, url_host=url_host)
    assert_valid_xmeml(xml_root, check_local_paths_exist=True)
    write_xmeml(xml_root, output_path)

    if ffprobe_log_path is not None:
        all_probed_paths = sorted(
            {
                *paths_to_probe,
                *(wav_p for wav_p, _ in extracted_audio_map.values()),
                *(
                    [plan.background_selection.source_path]
                    if plan.background_selection is not None
                    else []
                ),
                *(
                    [plan.music_selection.source_path]
                    if plan.music_selection is not None
                    else []
                ),
            }
        )
        raw_logs = [inspect_ffprobe_raw(p) for p in all_probed_paths]
        ffprobe_log_path.parent.mkdir(parents=True, exist_ok=True)
        ffprobe_log_path.write_text(
            json.dumps(raw_logs, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    return plan


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build XMEML v5 timeline XML for Premiere Pro and DaVinci Resolve."
    )
    parser.add_argument(
        "--manifest",
        default="test_manifest.json",
        help="Path to timeline input manifest JSON.",
    )
    parser.add_argument(
        "--settings",
        default="settings.json",
        help="Path to settings.json.",
    )
    parser.add_argument(
        "--output",
        default="Threads_Timeline_Local.xml",
        help="Output XMEML v5 XML file path.",
    )
    parser.add_argument(
        "--reference",
        default=None,
        help="Optional Master Template XMEML reference XML to pull sequence settings from.",
    )
    parser.add_argument(
        "--inspect-reference",
        default=None,
        help="Inspect an NLE-exported reference XML and print its structure as JSON.",
    )
    parser.add_argument(
        "--validate",
        default=None,
        help="Validate an existing XMEML v5 XML file against Official DTD and Structural rules.",
    )
    parser.add_argument(
        "--media-report",
        default=None,
        help="Print disk-existence, pathurl, and Unicode/space/special-character diagnostics for an XML file.",
    )
    parser.add_argument(
        "--meme-audio-report",
        default=None,
        help="Print Step 1 Meme Audio A3 diagnostics (FFprobe stream, file ID, sourcetrack, V3/A3 links).",
    )
    parser.add_argument(
        "--meme-audio-mode",
        choices=VALID_MEME_AUDIO_MODES,
        default="wav_fallback",
        help="A3 meme audio source mode: 'wav_fallback' (default: extract trimmed WAV into derived_audio/) or 'embedded' (same MP4 <file>).",
    )
    parser.add_argument(
        "--derived-audio-dir",
        default=None,
        help="Optional directory for extracted WAVs when --meme-audio-mode=wav_fallback.",
    )
    parser.add_argument(
        "--ffprobe-log",
        default=None,
        help="Optional path to save raw FFprobe JSON inspection logs when generating XML.",
    )
    parser.add_argument(
        "--dtd",
        default=str(DEFAULT_DTD_PATH),
        help="Path to local Apple XMEML v5 DTD file (default: xmeml_v5.dtd).",
    )
    parser.add_argument(
        "--pop-audio",
        default=None,
        help="Optional Pop SFX audio file path (overrides manifest 'pop_audio' and settings default).",
    )
    parser.add_argument(
        "--url-host",
        default="localhost",
        help="Host portion in file:// pathurl ('localhost' -> file://localhost/..., '' -> file:///...).",
    )
    parser.add_argument(
        "--background",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Enable or disable Auto Background on V1 (--background / --no-background).",
    )
    parser.add_argument(
        "--background-dir",
        default=None,
        help="Gameplay folder for Auto Background V1 (implies --background unless --no-background).",
    )
    parser.add_argument(
        "--background-handle-seconds",
        type=float,
        default=None,
        help="Hidden source handle duration in seconds before and after active V1 segment (default: 10.0).",
    )
    parser.add_argument(
        "--background-seed",
        type=int,
        default=None,
        help="Optional integer RNG seed for reproducible Auto Background file & window selection.",
    )
    parser.add_argument(
        "--background-report",
        action="store_true",
        help="Print detailed Auto Background selection report (source, window, in/out, handles, FPS).",
    )
    parser.add_argument(
        "--music",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Enable or disable Music Library track on A6 (--music / --no-music).",
    )
    parser.add_argument(
        "--music-dir",
        default=None,
        help="Music Library root directory containing dynamic category subfolders.",
    )
    parser.add_argument(
        "--music-category",
        default=None,
        help="Music category subfolder inside --music-dir.",
    )
    parser.add_argument(
        "--music-file",
        default=None,
        help="Music filename or path within --music-category for manual selection.",
    )
    parser.add_argument(
        "--music-random",
        action="store_true",
        help="Randomly choose an eligible (>= D) music track inside --music-category.",
    )
    parser.add_argument(
        "--music-seed",
        type=int,
        default=None,
        help="Optional integer RNG seed for reproducible random music selection.",
    )
    parser.add_argument(
        "--music-gain-db",
        type=float,
        default=None,
        help="Optional gain in dB for A6 Music track (default: 0.0).",
    )
    parser.add_argument(
        "--music-report",
        action="store_true",
        help="Print detailed Music A6 selection report.",
    )
    parser.add_argument(
        "--music-scan",
        default=None,
        help="Scan a Music Library directory with FFprobe and print discovered categories/tracks as JSON.",
    )
    parser.add_argument(
        "--music-required-frames",
        type=int,
        default=None,
        help="Optional required sequence frame count D when running --music-scan.",
    )
    args = parser.parse_args()

    if args.inspect_reference:
        report = inspect_reference_xml(Path(args.inspect_reference))
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return

    if args.music_scan:
        scan_rate: RateSpec | None = None
        settings_p = Path(args.settings)
        if settings_p.is_file():
            s_cfg = json.loads(settings_p.read_text(encoding="utf-8"))
            seq_c = s_cfg.get("sequence", {})
            scan_rate = compute_rate_spec(
                int(seq_c.get("fps_numerator", 30)),
                int(seq_c.get("fps_denominator", 1)),
            )
        else:
            scan_rate = compute_rate_spec(30, 1)
        result = scan_music_library(
            library_root=Path(args.music_scan),
            category=args.music_category,
            required_frames=args.music_required_frames,
            rate=scan_rate,
        )
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return

    if args.validate:
        xml_path = Path(args.validate)
        tree = ET.parse(xml_path)
        dtd_path = Path(args.dtd)
        assert_valid_xmeml(tree.getroot(), check_local_paths_exist=False, dtd_path=dtd_path)
        print(f"[PASS] Well-formed XML: '{xml_path}'")
        print(f"[PASS] Official XMEML v5 DTD Validation ({dtd_path.name}): '{xml_path}'")
        print(f"[PASS] Structural & Referential Validation: '{xml_path}'")
        return

    if args.media_report:
        xml_path = Path(args.media_report)
        tree = ET.parse(xml_path)
        entries = generate_media_report(tree.getroot())
        print(format_media_report(entries))
        return

    if args.meme_audio_report:
        xml_path = Path(args.meme_audio_report)
        tree = ET.parse(xml_path)
        m_path = Path(args.manifest) if args.manifest and Path(args.manifest).is_file() else None
        entries = diagnose_meme_audio_a3(tree.getroot(), manifest_path=m_path, check_disk=True)
        print(format_meme_audio_report(entries))
        return

    plan = generate_timeline_xml(
        manifest_path=Path(args.manifest),
        settings_path=Path(args.settings),
        output_path=Path(args.output),
        reference_xml_path=Path(args.reference) if args.reference else None,
        url_host=args.url_host,
        meme_audio_mode=args.meme_audio_mode,
        derived_audio_dir=Path(args.derived_audio_dir) if args.derived_audio_dir else None,
        ffprobe_log_path=Path(args.ffprobe_log) if args.ffprobe_log else None,
        pop_audio_override=Path(args.pop_audio) if args.pop_audio else None,
        background_enabled=args.background,
        background_dir=Path(args.background_dir) if args.background_dir else None,
        background_handle_seconds=args.background_handle_seconds,
        background_seed=args.background_seed,
        music_enabled=args.music,
        music_dir=Path(args.music_dir) if args.music_dir else None,
        music_category=args.music_category,
        music_file=args.music_file,
        music_random=args.music_random,
        music_seed=args.music_seed,
        music_gain_db=args.music_gain_db,
    )
    print(
        f"Generated '{args.output}' | sequence='{plan.sequence_name}' | "
        f"frames={plan.total_frames} ({plan.total_frames / plan.rate.exact_fps:.3f}s) | "
        f"V clips={len(plan.video_clips)} | A clips={len(plan.audio_clips)} | "
        f"meme_audio_mode={args.meme_audio_mode}"
    )
    if args.background_report or plan.background_selection is not None:
        print(format_background_report(plan))
    if args.music_report or plan.music_selection is not None:
        print(format_music_report(plan))


if __name__ == "__main__":
    main()
