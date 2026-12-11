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
import re
import subprocess
import uuid
import xml.etree.ElementTree as ET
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


VALID_MEME_AUDIO_MODES: tuple[str, ...] = ("embedded", "wav_fallback")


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


def compute_timeline_plan(
    items: list[TimelineInputItem],
    probes: dict[Path, MediaProbe],
    settings: dict[str, Any],
    pop_path: Path | None = None,
    meme_audio_mode: str = "wav_fallback",
    extracted_audio_map: dict[str, tuple[Path, MediaProbe]] | None = None,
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
    if probe.has_video:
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
                    if f_still == "TRUE":
                        f_dur_txt = def_file.findtext("duration")
                        if not f_dur_txt or int(f_dur_txt) < out_f:
                            errors.append(
                                f"Still file {f_el.get('id')} duration ({f_dur_txt}) < clipitem out ({out_f})."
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
    xml_root = build_xmeml(plan, url_host=url_host)
    assert_valid_xmeml(xml_root, check_local_paths_exist=True)
    write_xmeml(xml_root, output_path)

    if ffprobe_log_path is not None:
        all_probed_paths = sorted(
            {
                *paths_to_probe,
                *(wav_p for wav_p, _ in extracted_audio_map.values()),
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
    args = parser.parse_args()

    if args.inspect_reference:
        report = inspect_reference_xml(Path(args.inspect_reference))
        print(json.dumps(report, indent=2, ensure_ascii=False))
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
    )
    print(
        f"Generated '{args.output}' | sequence='{plan.sequence_name}' | "
        f"frames={plan.total_frames} ({plan.total_frames / plan.rate.exact_fps:.3f}s) | "
        f"V clips={len(plan.video_clips)} | A clips={len(plan.audio_clips)} | "
        f"meme_audio_mode={args.meme_audio_mode}"
    )


if __name__ == "__main__":
    main()
