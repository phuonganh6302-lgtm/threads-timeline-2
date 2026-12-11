#!/usr/bin/env python3
"""
Controlled Diagnostic XML Builder for Adobe Premiere Pro Import Failure.

Generates isolated diagnostic variants in diagnostics/ without modifying the
Production Generator (prototype.py):
  00_original_generated.xml
  01_generated_v4.xml
  02_premiere_reference_control.xml
  03_reference_single_png.xml
  04_generated_single_png.xml
  05_generated_png_plus_mp3.xml
  06_generated_png_plus_meme.xml
  07_generated_png_plus_audio_unlinked.xml
  07_generated_png_plus_audio_link.xml

Each variant isolates strictly one logical group and reports separate checks:
  - Well-formed XML
  - DTD v4 validation (if official xmeml_v4.dtd is supplied) + v5-only tag check
  - DTD v5 validation (against local xmeml_v5.dtd)
  - Structural & referential validation
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from prototype import (  # noqa: E402
    DEFAULT_DTD_PATH,
    path_to_file_url,
    validate_xmeml_official_dtd,
    validate_xmeml_structural,
)

# Elements introduced in Apple XMEML v5.0 over XMEML v4.0
XMEML_V5_ONLY_ELEMENTS = frozenset(
    {
        "subclipmasterid",
        "parameterspecifier",
        "color",
        "anchoroffset",
        "updatebehavior",
        "metadata",
        "storage",
        "key",
        "size",
        "type",
    }
)


def _sub(parent: ET.Element, tag: str, text: Any = None, **attrib: str) -> ET.Element:
    el = ET.SubElement(parent, tag, attrib)
    if text is not None:
        el.text = str(text)
    return el


def _set_text(parent: ET.Element | None, path: str, value: Any) -> None:
    if parent is None:
        return
    el = parent.find(path)
    if el is not None:
        el.text = str(value)


def _write_xml(root: ET.Element, output_path: Path) -> None:
    ET.indent(root, space="  ")
    xml_bytes = ET.tostring(root, encoding="utf-8", xml_declaration=False)
    content = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<!DOCTYPE xmeml>\n"
        + xml_bytes.decode("utf-8")
        + "\n"
    )
    output_path.write_text(content, encoding="utf-8")


def _media_url(media_base: str, rel_posix: str) -> str:
    base = media_base.rstrip("/\\")
    if len(base) >= 2 and base[1] == ":" and base[0].isalpha():
        return path_to_file_url(f"{base}/{rel_posix}")
    return path_to_file_url(Path(base) / rel_posix)


def build_01_generated_v4(generated_xml_text: str) -> str:
    """Test 1: Change ONLY <xmeml version="5"> -> <xmeml version="4">."""
    if '<xmeml version="5">' not in generated_xml_text:
        raise ValueError('Expected <xmeml version="5"> in generated XML.')
    return generated_xml_text.replace('<xmeml version="5">', '<xmeml version="4">', 1)


def build_03_reference_single_png(ref_text: str, png_url: str) -> str:
    """Test 3: Exact copy of Premiere Reference with ONLY file <pathurl> changed to test PNG."""
    import re

    pattern = re.compile(r"(<pathurl>)(.*?)(</pathurl>)", flags=re.DOTALL)
    matches = list(pattern.finditer(ref_text))
    if len(matches) != 1:
        raise ValueError(f"Expected exactly 1 <pathurl> in Reference XML, found {len(matches)}.")
    return pattern.sub(lambda m: f"{m.group(1)}{png_url}{m.group(3)}", ref_text, count=1)


def build_04_generated_single_png(
    ref_root: ET.Element,
    png_url: str,
    png_name: str = "thread_04.png",
    duration_frames: int = 145,
    width: int = 1080,
    height: int = 1920,
) -> ET.Element:
    """
    Test 4: Single sequence (1080x1920 @ 30fps NDF) + 1 PNG on V2 (V1 & V3 empty,
    audio tracks empty), inheriting sequence & still clip structure from Premiere Reference.
    """
    root = copy.deepcopy(ref_root)
    seq = root.find("sequence")
    if seq is None:
        raise ValueError("Reference XML missing <sequence>.")

    seq.set("MZ.Sequence.PreviewFrameSizeWidth", str(width))
    seq.set("MZ.Sequence.PreviewFrameSizeHeight", str(height))
    _set_text(seq, "name", "Threads_Diag_04_SinglePNG")
    _set_text(seq, "duration", duration_frames)
    _set_text(seq, "./rate/timebase", 30)
    _set_text(seq, "./rate/ntsc", "FALSE")

    _set_text(seq, "./timecode/rate/timebase", 30)
    _set_text(seq, "./timecode/rate/ntsc", "FALSE")
    _set_text(seq, "./timecode/string", "00:00:00:00")
    _set_text(seq, "./timecode/frame", 0)
    _set_text(seq, "./timecode/displayformat", "NDF")

    v_sc = seq.find("./media/video/format/samplecharacteristics")
    _set_text(v_sc, "./rate/timebase", 30)
    _set_text(v_sc, "./rate/ntsc", "FALSE")
    _set_text(v_sc, "width", width)
    _set_text(v_sc, "height", height)

    v_tracks = seq.findall("./media/video/track")
    if len(v_tracks) < 3:
        raise ValueError("Expected at least 3 video tracks in reference XML.")

    v1_track, v2_track = v_tracks[0], v_tracks[1]
    clip = v1_track.find("clipitem")
    if clip is None:
        raise ValueError("Reference XML missing still clipitem on V1.")

    # Move still clipitem to V2 (leaving V1 and V3 empty)
    v1_track.remove(clip)
    v2_track.insert(0, clip)
    # Match track targeting attribute to V2
    v1_track.set("MZ.TrackTargeted", "0")
    v2_track.set("MZ.TrackTargeted", "1")

    # 1 frame at 30fps NDF = 254,016,000,000 / 30 = 8,467,200,000 ticks
    ticks_per_frame = 8467200000
    in_frame = 108000
    out_frame = in_frame + duration_frames

    clip.set("id", "clipitem-v2-1")
    _set_text(clip, "name", png_name)
    _set_text(clip, "./rate/timebase", 30)
    _set_text(clip, "./rate/ntsc", "FALSE")
    _set_text(clip, "start", 0)
    _set_text(clip, "end", duration_frames)
    _set_text(clip, "in", in_frame)
    _set_text(clip, "out", out_frame)
    _set_text(clip, "pproTicksIn", in_frame * ticks_per_frame)
    _set_text(clip, "pproTicksOut", out_frame * ticks_per_frame)

    f_el = clip.find("file")
    if f_el is None:
        raise ValueError("Reference clipitem missing <file>.")
    _set_text(f_el, "name", png_name)
    _set_text(f_el, "pathurl", png_url)
    _set_text(f_el, "./rate/timebase", 30)
    _set_text(f_el, "./rate/ntsc", "FALSE")
    _set_text(f_el, "./timecode/rate/timebase", 30)
    _set_text(f_el, "./timecode/rate/ntsc", "FALSE")
    _set_text(f_el, "./timecode/string", "00:00:00:00")
    _set_text(f_el, "./timecode/frame", 0)
    _set_text(f_el, "./timecode/displayformat", "NDF")
    _set_text(f_el, "./media/video/samplecharacteristics/rate/timebase", 30)
    _set_text(f_el, "./media/video/samplecharacteristics/rate/ntsc", "FALSE")
    _set_text(f_el, "./media/video/samplecharacteristics/width", width)
    _set_text(f_el, "./media/video/samplecharacteristics/height", height)

    return root


def _make_audio_clipitem(
    clip_id: str,
    file_id: str,
    name: str,
    url: str,
    start: int,
    end: int,
    duration_frames: int,
    sample_rate: int = 48000,
    channels: int = 2,
) -> ET.Element:
    ci = ET.Element("clipitem", {"id": clip_id})
    _sub(ci, "name", name)
    _sub(ci, "enabled", "TRUE")
    _sub(ci, "duration", duration_frames)
    r = _sub(ci, "rate")
    _sub(r, "timebase", 30)
    _sub(r, "ntsc", "FALSE")
    _sub(ci, "start", start)
    _sub(ci, "end", end)
    _sub(ci, "in", 0)
    _sub(ci, "out", end - start)

    f_el = _sub(ci, "file", id=file_id)
    _sub(f_el, "name", name)
    _sub(f_el, "pathurl", url)
    fr = _sub(f_el, "rate")
    _sub(fr, "timebase", 30)
    _sub(fr, "ntsc", "FALSE")
    _sub(f_el, "duration", duration_frames)
    m_el = _sub(f_el, "media")
    a_el = _sub(m_el, "audio")
    sc = _sub(a_el, "samplecharacteristics")
    _sub(sc, "depth", 16)
    _sub(sc, "samplerate", sample_rate)
    _sub(a_el, "channelcount", channels)

    st = _sub(ci, "sourcetrack")
    _sub(st, "mediatype", "audio")
    _sub(st, "trackindex", 1)
    return ci


def build_05_png_plus_mp3(
    base_04: ET.Element,
    mp3_url: str,
    mp3_name: str = "vo_04.mp3",
    vo_frames: int = 85,
) -> ET.Element:
    """Test 5: Start from Test 4 and ONLY add one MP3 clipitem on A1."""
    root = copy.deepcopy(base_04)
    _set_text(root, "./sequence/name", "Threads_Diag_05_PNG_Plus_MP3")
    a1 = root.find("./sequence/media/audio/track[1]")
    if a1 is None:
        raise ValueError("Missing A1 track.")
    a1.insert(
        0,
        _make_audio_clipitem(
            clip_id="clipitem-a1-1",
            file_id="file-2",
            name=mp3_name,
            url=mp3_url,
            start=0,
            end=vo_frames,
            duration_frames=vo_frames,
            sample_rate=48000,
            channels=2,
        ),
    )
    return root


def build_06_png_plus_meme(
    base_05: ET.Element,
    meme_url: str,
    meme_name: str = "meme_01_long_with_audio.mp4",
    start_frame: int = 85,
    meme_frames: int = 60,
    source_frames: int = 150,
    width: int = 1080,
    height: int = 1920,
) -> ET.Element:
    """Test 6: Start from Test 5 and ONLY add one MP4 meme video clipitem on V3."""
    root = copy.deepcopy(base_05)
    _set_text(root, "./sequence/name", "Threads_Diag_06_PNG_Plus_Meme")
    v3 = root.find("./sequence/media/video/track[3]")
    if v3 is None:
        raise ValueError("Missing V3 track.")

    ci = ET.Element("clipitem", {"id": "clipitem-v3-1"})
    _sub(ci, "name", meme_name)
    _sub(ci, "enabled", "TRUE")
    _sub(ci, "duration", meme_frames)
    r = _sub(ci, "rate")
    _sub(r, "timebase", 30)
    _sub(r, "ntsc", "FALSE")
    _sub(ci, "start", start_frame)
    _sub(ci, "end", start_frame + meme_frames)
    _sub(ci, "in", 0)
    _sub(ci, "out", meme_frames)

    f_el = _sub(ci, "file", id="file-3")
    _sub(f_el, "name", meme_name)
    _sub(f_el, "pathurl", meme_url)
    fr = _sub(f_el, "rate")
    _sub(fr, "timebase", 30)
    _sub(fr, "ntsc", "FALSE")
    _sub(f_el, "duration", source_frames)
    m_el = _sub(f_el, "media")
    v_el = _sub(m_el, "video")
    sc = _sub(v_el, "samplecharacteristics")
    scr = _sub(sc, "rate")
    _sub(scr, "timebase", 30)
    _sub(scr, "ntsc", "FALSE")
    _sub(sc, "width", width)
    _sub(sc, "height", height)
    _sub(sc, "anamorphic", "FALSE")
    _sub(sc, "pixelaspectratio", "square")
    _sub(sc, "fielddominance", "none")

    st = _sub(ci, "sourcetrack")
    _sub(st, "mediatype", "video")
    _sub(st, "trackindex", 1)

    v3.insert(0, ci)
    return root


def build_07a_png_plus_audio_unlinked(
    base_06: ET.Element,
    wav_url: str,
    wav_name: str = "01_item_01_meme_01_long_with_audio_60f.wav",
    start_frame: int = 85,
    meme_frames: int = 60,
) -> ET.Element:
    """Test 7A: Start from Test 6 and ONLY add extracted WAV on A3 (NO <link>)."""
    root = copy.deepcopy(base_06)
    _set_text(root, "./sequence/name", "Threads_Diag_07A_Audio_Unlinked")
    a3 = root.find("./sequence/media/audio/track[3]")
    if a3 is None:
        raise ValueError("Missing A3 track.")
    a3.insert(
        0,
        _make_audio_clipitem(
            clip_id="clipitem-a3-1",
            file_id="file-4",
            name=wav_name,
            url=wav_url,
            start=start_frame,
            end=start_frame + meme_frames,
            duration_frames=meme_frames,
            sample_rate=48000,
            channels=2,
        ),
    )
    return root


def build_07b_png_plus_audio_linked(base_07a: ET.Element) -> ET.Element:
    """Test 7B: Start from Test 7A and ONLY add symmetric <link> elements between V3 & A3."""
    root = copy.deepcopy(base_07a)
    _set_text(root, "./sequence/name", "Threads_Diag_07B_Audio_Linked")
    v3_ci = root.find("./sequence/media/video/track[3]/clipitem[@id='clipitem-v3-1']")
    a3_ci = root.find("./sequence/media/audio/track[3]/clipitem[@id='clipitem-a3-1']")
    if v3_ci is None or a3_ci is None:
        raise ValueError("Missing V3 or A3 clipitem for Test 7B.")

    for target in (v3_ci, a3_ci):
        lk_v = _sub(target, "link")
        _sub(lk_v, "linkclipref", "clipitem-v3-1")
        _sub(lk_v, "mediatype", "video")
        _sub(lk_v, "trackindex", 3)
        _sub(lk_v, "clipindex", 1)

        lk_a = _sub(target, "link")
        _sub(lk_a, "linkclipref", "clipitem-a3-1")
        _sub(lk_a, "mediatype", "audio")
        _sub(lk_a, "trackindex", 3)
        _sub(lk_a, "clipindex", 1)

    return root


def _append_clipitem_to_track(track_el: ET.Element, clipitem_el: ET.Element) -> None:
    """Insert clipitem before <enabled>/<locked>/<outputchannelindex>."""
    insert_idx = 0
    for idx, child in enumerate(list(track_el)):
        if child.tag == "clipitem":
            insert_idx = idx + 1
    track_el.insert(insert_idx, clipitem_el)


def _make_still_clipitem(
    template_clip: ET.Element,
    clip_id: str,
    file_id: str,
    masterclip_id: str,
    name: str,
    url: str,
    start: int,
    end: int,
    width: int = 1080,
    height: int = 1920,
    reuse_file: bool = False,
) -> ET.Element:
    ci = copy.deepcopy(template_clip)
    duration_frames = end - start
    ticks_per_frame = 8467200000
    in_frame = 108000
    out_frame = in_frame + duration_frames

    ci.set("id", clip_id)
    _set_text(ci, "masterclipid", masterclip_id)
    _set_text(ci, "name", name)
    _set_text(ci, "start", start)
    _set_text(ci, "end", end)
    _set_text(ci, "in", in_frame)
    _set_text(ci, "out", out_frame)
    _set_text(ci, "pproTicksIn", in_frame * ticks_per_frame)
    _set_text(ci, "pproTicksOut", out_frame * ticks_per_frame)

    old_file = ci.find("file")
    if old_file is None:
        raise ValueError("Template still clipitem missing <file>.")
    if reuse_file:
        idx = list(ci).index(old_file)
        ci.remove(old_file)
        ci.insert(idx, ET.Element("file", {"id": file_id}))
    else:
        old_file.set("id", file_id)
        _set_text(old_file, "name", name)
        _set_text(old_file, "pathurl", url)
        _set_text(old_file, "./media/video/samplecharacteristics/width", width)
        _set_text(old_file, "./media/video/samplecharacteristics/height", height)
    return ci


def _make_video_clipitem(
    clip_id: str,
    file_id: str,
    name: str,
    url: str,
    start: int,
    end: int,
    source_frames: int,
    width: int = 1080,
    height: int = 1920,
    reuse_file: bool = False,
) -> ET.Element:
    duration_frames = end - start
    ci = ET.Element("clipitem", {"id": clip_id})
    _sub(ci, "name", name)
    _sub(ci, "enabled", "TRUE")
    _sub(ci, "duration", duration_frames)
    r = _sub(ci, "rate")
    _sub(r, "timebase", 30)
    _sub(r, "ntsc", "FALSE")
    _sub(ci, "start", start)
    _sub(ci, "end", end)
    _sub(ci, "in", 0)
    _sub(ci, "out", duration_frames)

    if reuse_file:
        _sub(ci, "file", id=file_id)
    else:
        f_el = _sub(ci, "file", id=file_id)
        _sub(f_el, "name", name)
        _sub(f_el, "pathurl", url)
        fr = _sub(f_el, "rate")
        _sub(fr, "timebase", 30)
        _sub(fr, "ntsc", "FALSE")
        _sub(f_el, "duration", source_frames)
        m_el = _sub(f_el, "media")
        v_el = _sub(m_el, "video")
        sc = _sub(v_el, "samplecharacteristics")
        scr = _sub(sc, "rate")
        _sub(scr, "timebase", 30)
        _sub(scr, "ntsc", "FALSE")
        _sub(sc, "width", width)
        _sub(sc, "height", height)
        _sub(sc, "anamorphic", "FALSE")
        _sub(sc, "pixelaspectratio", "square")
        _sub(sc, "fielddominance", "none")

    st = _sub(ci, "sourcetrack")
    _sub(st, "mediatype", "video")
    _sub(st, "trackindex", 1)
    return ci


def _make_audio_clipitem_ext(
    clip_id: str,
    file_id: str,
    name: str,
    url: str,
    start: int,
    end: int,
    file_duration_frames: int,
    sample_rate: int = 48000,
    channels: int = 2,
    reuse_file: bool = False,
) -> ET.Element:
    duration_frames = end - start
    ci = ET.Element("clipitem", {"id": clip_id})
    _sub(ci, "name", name)
    _sub(ci, "enabled", "TRUE")
    _sub(ci, "duration", duration_frames)
    r = _sub(ci, "rate")
    _sub(r, "timebase", 30)
    _sub(r, "ntsc", "FALSE")
    _sub(ci, "start", start)
    _sub(ci, "end", end)
    _sub(ci, "in", 0)
    _sub(ci, "out", duration_frames)

    if reuse_file:
        _sub(ci, "file", id=file_id)
    else:
        f_el = _sub(ci, "file", id=file_id)
        _sub(f_el, "name", name)
        _sub(f_el, "pathurl", url)
        fr = _sub(f_el, "rate")
        _sub(fr, "timebase", 30)
        _sub(fr, "ntsc", "FALSE")
        _sub(f_el, "duration", file_duration_frames)
        m_el = _sub(f_el, "media")
        a_el = _sub(m_el, "audio")
        sc = _sub(a_el, "samplecharacteristics")
        _sub(sc, "depth", 16)
        _sub(sc, "samplerate", sample_rate)
        _sub(a_el, "channelcount", channels)

    st = _sub(ci, "sourcetrack")
    _sub(st, "mediatype", "audio")
    _sub(st, "trackindex", 1)
    return ci


def _add_symmetric_link(
    v_ci: ET.Element,
    a_ci: ET.Element,
    v_trackindex: int,
    v_clipindex: int,
    a_trackindex: int,
    a_clipindex: int,
) -> None:
    v_id = v_ci.get("id", "")
    a_id = a_ci.get("id", "")
    for target in (v_ci, a_ci):
        lk_v = _sub(target, "link")
        _sub(lk_v, "linkclipref", v_id)
        _sub(lk_v, "mediatype", "video")
        _sub(lk_v, "trackindex", v_trackindex)
        _sub(lk_v, "clipindex", v_clipindex)

        lk_a = _sub(target, "link")
        _sub(lk_a, "linkclipref", a_id)
        _sub(lk_a, "mediatype", "audio")
        _sub(lk_a, "trackindex", a_trackindex)
        _sub(lk_a, "clipindex", a_clipindex)


def _populate_items_on_3v_3a(
    base_04: ET.Element,
    media_base: str,
    seq_name: str,
    items: list[dict[str, Any]],
) -> ET.Element:
    """Populate items cleanly onto 3V/3A shell derived from Test 04 (no Pop yet)."""
    root = copy.deepcopy(base_04)
    _set_text(root, "./sequence/name", seq_name)

    v2 = root.find("./sequence/media/video/track[2]")
    v3 = root.find("./sequence/media/video/track[3]")
    a1 = root.find("./sequence/media/audio/track[1]")
    a3 = root.find("./sequence/media/audio/track[3]")
    if v2 is None or v3 is None or a1 is None or a3 is None:
        raise ValueError("Missing V2/V3/A1/A3 tracks.")

    template_still = v2.find("clipitem")
    if template_still is None:
        raise ValueError("Missing template still clipitem on V2.")
    v2.remove(template_still)

    defined_files: dict[str, str] = {}
    masterclips: dict[str, str] = {}
    next_file_num = 1
    next_mc_num = 1
    cursor = 0
    v3_idx = 0
    a3_idx = 0

    def get_file_ref(rel_path: str) -> tuple[str, bool]:
        nonlocal next_file_num
        if rel_path in defined_files:
            return defined_files[rel_path], True
        fid = f"file-{next_file_num}"
        next_file_num += 1
        defined_files[rel_path] = fid
        return fid, False

    def get_masterclip_id(rel_path: str) -> str:
        nonlocal next_mc_num
        if rel_path in masterclips:
            return masterclips[rel_path]
        mcid = f"masterclip-{next_mc_num}"
        next_mc_num += 1
        masterclips[rel_path] = mcid
        return mcid

    for idx, item in enumerate(items, start=1):
        img_rel = item["image"]
        vo_rel = item["voiceover"]
        vo_frames = int(item["vo_frames"])
        meme_rel = item.get("meme")
        meme_frames = int(item.get("meme_frames", 0))
        meme_source_frames = int(item.get("meme_source_frames", meme_frames))
        wav_rel = item.get("wav")
        gap_frames = int(item.get("gap_frames", 0))

        item_start = cursor
        vo_end = item_start + vo_frames
        if meme_rel:
            item_end = vo_end + meme_frames
        else:
            item_end = vo_end + gap_frames

        img_fid, img_reuse = get_file_ref(img_rel)
        img_mcid = get_masterclip_id(img_rel)
        v2_ci = _make_still_clipitem(
            template_clip=template_still,
            clip_id=f"clipitem-v2-{idx}",
            file_id=img_fid,
            masterclip_id=img_mcid,
            name=Path(img_rel).name,
            url=_media_url(media_base, img_rel),
            start=item_start,
            end=item_end,
            reuse_file=img_reuse,
        )
        _append_clipitem_to_track(v2, v2_ci)

        vo_fid, vo_reuse = get_file_ref(vo_rel)
        a1_ci = _make_audio_clipitem_ext(
            clip_id=f"clipitem-a1-{idx}",
            file_id=vo_fid,
            name=Path(vo_rel).name,
            url=_media_url(media_base, vo_rel),
            start=item_start,
            end=vo_end,
            file_duration_frames=vo_frames,
            reuse_file=vo_reuse,
        )
        _append_clipitem_to_track(a1, a1_ci)

        if meme_rel:
            v3_idx += 1
            meme_fid, meme_reuse = get_file_ref(meme_rel)
            v3_ci = _make_video_clipitem(
                clip_id=f"clipitem-v3-{idx}",
                file_id=meme_fid,
                name=Path(meme_rel).name,
                url=_media_url(media_base, meme_rel),
                start=vo_end,
                end=item_end,
                source_frames=meme_source_frames,
                reuse_file=meme_reuse,
            )
            _append_clipitem_to_track(v3, v3_ci)

            if wav_rel:
                a3_idx += 1
                wav_fid, wav_reuse = get_file_ref(wav_rel)
                a3_ci = _make_audio_clipitem_ext(
                    clip_id=f"clipitem-a3-{idx}",
                    file_id=wav_fid,
                    name=Path(wav_rel).name,
                    url=_media_url(media_base, wav_rel),
                    start=vo_end,
                    end=item_end,
                    file_duration_frames=meme_frames,
                    reuse_file=wav_reuse,
                )
                _append_clipitem_to_track(a3, a3_ci)
                _add_symmetric_link(
                    v_ci=v3_ci,
                    a_ci=a3_ci,
                    v_trackindex=3,
                    v_clipindex=v3_idx,
                    a_trackindex=3,
                    a_clipindex=a3_idx,
                )

        cursor = item_end

    _set_text(root, "./sequence/duration", cursor)
    return root


def build_08_two_items(base_04: ET.Element, media_base: str) -> ET.Element:
    """
    Test 08: Based on Test 07 (V3+A3 linked), add a 2nd complete item with its
    own distinct ASCII PNG, MP3, MP4 meme, and extracted WAV (no shared file reuse).
    """
    items = [
        {
            "image": "test_assets/thread_04.png",
            "voiceover": "test_assets/vo_04.mp3",
            "vo_frames": 85,
            "meme": "test_assets/meme_01_long_with_audio.mp4",
            "meme_frames": 60,
            "meme_source_frames": 150,
            "wav": "derived_audio/Threads_Timeline_Sample/01_item_01_meme_01_long_with_audio_60f.wav",
        },
        {
            "image": "test_assets/thread_06.png",
            "voiceover": "test_assets/vo_06.mp3",
            "vo_frames": 106,
            "meme": "test_assets/meme_02_short_with_audio.mp4",
            "meme_frames": 36,
            "meme_source_frames": 36,
            "wav": "derived_audio/Threads_Timeline_Sample/06_item_06_meme_02_short_with_audio_36f.wav",
        },
    ]
    return _populate_items_on_3v_3a(
        base_04, media_base, "Threads_Diag_08_Two_Items", items
    )


def _ascii_six_items() -> list[dict[str, Any]]:
    """Manifest's 6-item timeline structure using pure ASCII filenames (isolating Unicode/special chars for Test 12)."""
    return [
        {
            "image": "test_assets/thread_04.png",
            "voiceover": "test_assets/vo_04.mp3",
            "vo_frames": 85,
            "meme": "test_assets/meme_01_long_with_audio.mp4",
            "meme_frames": 60,
            "meme_source_frames": 150,
            "wav": "derived_audio/Threads_Timeline_Sample/01_item_01_meme_01_long_with_audio_60f.wav",
        },
        {
            "image": "test_assets/thread_05.png",
            "voiceover": "test_assets/vo_05.mp3",
            "vo_frames": 67,
            "meme": "test_assets/meme_02_short_with_audio.mp4",
            "meme_frames": 36,
            "meme_source_frames": 36,
            "wav": "derived_audio/Threads_Timeline_Sample/02_item_02_meme_02_short_with_audio_36f.wav",
        },
        {
            "image": "test_assets/thread_06.png",
            "voiceover": "test_assets/vo_03.mp3",
            "vo_frames": 62,
            "meme": "test_assets/meme_03_no_audio.mp4",
            "meme_frames": 45,
            "meme_source_frames": 60,
            "wav": None,
        },
        {
            "image": "test_assets/thread_04.png",
            "voiceover": "test_assets/vo_04.mp3",
            "vo_frames": 85,
            "meme": None,
            "gap_frames": 24,
            "wav": None,
        },
        {
            "image": "test_assets/thread_05.png",
            "voiceover": "test_assets/vo_05.mp3",
            "vo_frames": 67,
            "meme": "test_assets/meme_01_long_with_audio.mp4",
            "meme_frames": 54,
            "meme_source_frames": 150,
            "wav": None,
        },
        {
            "image": "test_assets/thread_06.png",
            "voiceover": "test_assets/vo_06.mp3",
            "vo_frames": 106,
            "meme": "test_assets/meme_02_short_with_audio.mp4",
            "meme_frames": 36,
            "meme_source_frames": 36,
            "wav": "derived_audio/Threads_Timeline_Sample/06_item_06_meme_02_short_with_audio_36f.wav",
        },
    ]


def _manifest_six_items() -> list[dict[str, Any]]:
    """Exact 6 items from test_manifest.json (with Unicode, spaces, #, &)."""
    return [
        {
            "image": "test_assets/thread_01_bài đăng đầu.png",
            "voiceover": "test_assets/vo_01_bài đọc.mp3",
            "vo_frames": 77,
            "meme": "test_assets/meme_01_long_with_audio.mp4",
            "meme_frames": 60,
            "meme_source_frames": 150,
            "wav": "derived_audio/Threads_Timeline_Sample/01_item_01_meme_01_long_with_audio_60f.wav",
        },
        {
            "image": "test_assets/thread_02_space test.png",
            "voiceover": "test_assets/vo_02_space test.mp3",
            "vo_frames": 91,
            "meme": "test_assets/meme_02_short_with_audio.mp4",
            "meme_frames": 36,
            "meme_source_frames": 36,
            "wav": "derived_audio/Threads_Timeline_Sample/02_item_02_meme_02_short_with_audio_36f.wav",
        },
        {
            "image": "test_assets/thread_03_special#&char.png",
            "voiceover": "test_assets/vo_03.mp3",
            "vo_frames": 62,
            "meme": "test_assets/meme_03_no_audio.mp4",
            "meme_frames": 45,
            "meme_source_frames": 60,
            "wav": None,
        },
        {
            "image": "test_assets/thread_04.png",
            "voiceover": "test_assets/vo_04.mp3",
            "vo_frames": 85,
            "meme": None,
            "gap_frames": 24,
            "wav": None,
        },
        {
            "image": "test_assets/thread_05.png",
            "voiceover": "test_assets/vo_05.mp3",
            "vo_frames": 67,
            "meme": "test_assets/meme_01_long_with_audio.mp4",
            "meme_frames": 54,
            "meme_source_frames": 150,
            "wav": None,
        },
        {
            "image": "test_assets/thread_06.png",
            "voiceover": "test_assets/vo_06.mp3",
            "vo_frames": 106,
            "meme": "test_assets/meme_02_short_with_audio.mp4",
            "meme_frames": 36,
            "meme_source_frames": 36,
            "wav": "derived_audio/Threads_Timeline_Sample/06_item_06_meme_02_short_with_audio_36f.wav",
        },
    ]


def build_09_six_items_no_pop(base_04: ET.Element, media_base: str) -> ET.Element:
    """Test 09: 6 items matching manifest structure (ASCII filenames), NO Pop on A2."""
    return _populate_items_on_3v_3a(
        base_04, media_base, "Threads_Diag_09_Six_Items_No_Pop", _ascii_six_items()
    )


def _add_pop_to_a2(
    root: ET.Element,
    media_base: str,
    pop_frames: int = 24,
    reuse_pop_file: bool = True,
) -> None:
    v2 = root.find("./sequence/media/video/track[2]")
    a2 = root.find("./sequence/media/audio/track[2]")
    if v2 is None or a2 is None:
        raise ValueError("Missing V2 or A2 track.")
    pop_rel = "test_assets/pop_sfx.wav"
    pop_url = _media_url(media_base, pop_rel)
    pop_name = "pop_sfx.wav"

    for idx, v2_ci in enumerate(v2.findall("clipitem"), start=1):
        end_text = v2_ci.findtext("end")
        if end_text is None:
            raise ValueError("V2 clipitem missing <end>.")
        item_end = int(end_text)
        pop_start = item_end - pop_frames
        if reuse_pop_file:
            fid = "file-pop"
            reuse = idx > 1
        else:
            fid = f"file-pop-{idx}"
            reuse = False
        a2_ci = _make_audio_clipitem_ext(
            clip_id=f"clipitem-a2-{idx}",
            file_id=fid,
            name=pop_name,
            url=pop_url,
            start=pop_start,
            end=item_end,
            file_duration_frames=pop_frames,
            reuse_file=reuse,
        )
        _append_clipitem_to_track(a2, a2_ci)


def build_10_six_items_with_pop(base_09: ET.Element, media_base: str) -> ET.Element:
    """Test 10: Test 09 + ONLY shared pop_sfx.wav (file-pop) referenced 6x on A2."""
    root = copy.deepcopy(base_09)
    _set_text(root, "./sequence/name", "Threads_Diag_10_Six_Items_With_Pop")
    _add_pop_to_a2(root, media_base, reuse_pop_file=True)
    return root


def build_10b_pop_no_file_reuse(base_09: ET.Element, media_base: str) -> ET.Element:
    """Test 10B: Same as Test 10 except each Pop clipitem has a unique <file id> (isolating file-id reuse)."""
    root = copy.deepcopy(base_09)
    _set_text(root, "./sequence/name", "Threads_Diag_10B_Pop_Unique_Files")
    _add_pop_to_a2(root, media_base, reuse_pop_file=False)
    return root


def _expand_to_7v_6a_tracks(root: ET.Element) -> None:
    video_el = root.find("./sequence/media/video")
    audio_el = root.find("./sequence/media/audio")
    if video_el is None or audio_el is None:
        raise ValueError("Missing <video> or <audio> under <media>.")

    v_tracks = video_el.findall("track")
    a_tracks = audio_el.findall("track")
    v_template = copy.deepcopy(v_tracks[0])
    for ci in list(v_template.findall("clipitem")):
        v_template.remove(ci)
    v_template.set("MZ.TrackTargeted", "0")

    a_template = copy.deepcopy(a_tracks[-1])
    for ci in list(a_template.findall("clipitem")):
        a_template.remove(ci)
    a_template.set("MZ.TrackTargeted", "0")

    while len(video_el.findall("track")) < 7:
        video_el.append(copy.deepcopy(v_template))
    while len(audio_el.findall("track")) < 6:
        new_a = copy.deepcopy(a_template)
        _set_text(new_a, "outputchannelindex", 1)
        audio_el.append(new_a)


def build_11_full_tracks_7v_6a(base_10: ET.Element) -> ET.Element:
    """Test 11: Test 10 + ONLY expand empty video/audio tracks to 7V and 6A."""
    root = copy.deepcopy(base_10)
    _set_text(root, "./sequence/name", "Threads_Diag_11_Full_Tracks_7V_6A")
    _expand_to_7v_6a_tracks(root)
    return root


def build_12_full_timeline_special_chars(
    base_04: ET.Element, media_base: str
) -> ET.Element:
    """
    Test 12: Full 6-item manifest timeline (including Unicode, spaces, #, &),
    shared Pop on A2, V3<->A3 links, and 7V/6A tracks (inside Test 04 Premiere shell).
    """
    root = _populate_items_on_3v_3a(
        base_04,
        media_base,
        "Threads_Diag_12_Full_Timeline_Special_Chars",
        _manifest_six_items(),
    )
    _add_pop_to_a2(root, media_base, reuse_pop_file=True)
    _expand_to_7v_6a_tracks(root)
    return root


def validate_diagnostic_integrity(root: ET.Element) -> dict[str, Any]:
    """
    Explicitly verify:
      - clipitem@id uniqueness
      - file@id consistency (definitions vs back-references, duplicate defs, path conflicts)
      - link consistency (linkclipref, mediatype, trackindex, clipindex, symmetry)
      - sequence duration >= max clip end and no same-track overlaps
    """
    clipitem_id_counts: dict[str, int] = {}
    clip_registry: dict[str, dict[str, Any]] = {}
    all_clips: list[tuple[str, int, int, ET.Element]] = []
    overlap_errors: list[str] = []

    seq = root.find("sequence")
    if seq is None:
        return {"error": "Missing <sequence>"}

    seq_dur_text = seq.findtext("duration")
    seq_dur = int(seq_dur_text) if seq_dur_text and seq_dur_text.isdigit() else 0
    max_end = 0

    for mediatype in ("video", "audio"):
        tracks = seq.findall(f"./media/{mediatype}/track")
        for t_idx, track in enumerate(tracks, start=1):
            prev_end = 0
            for c_idx, ci in enumerate(track.findall("clipitem"), start=1):
                cid = ci.get("id") or ""
                clipitem_id_counts[cid] = clipitem_id_counts.get(cid, 0) + 1
                start_val = int(ci.findtext("start") or 0)
                end_val = int(ci.findtext("end") or 0)
                max_end = max(max_end, end_val)
                if start_val < prev_end:
                    overlap_errors.append(
                        f"{mediatype} track {t_idx} clip {cid}: start={start_val} < prev_end={prev_end}"
                    )
                prev_end = max(prev_end, end_val)
                clip_registry[cid] = {
                    "mediatype": mediatype,
                    "trackindex": t_idx,
                    "clipindex": c_idx,
                    "element": ci,
                }
                all_clips.append((mediatype, t_idx, c_idx, ci))

    duplicate_clipitem_ids = sorted(
        cid for cid, cnt in clipitem_id_counts.items() if cnt > 1 or not cid
    )

    file_defs: dict[str, str] = {}
    file_ref_counts: dict[str, int] = {}
    file_errors: list[str] = []
    url_to_file_ids: dict[str, set[str]] = {}

    for f_el in root.iter("file"):
        fid = f_el.get("id")
        if not fid:
            file_errors.append("<file> element missing id attribute.")
            continue
        pathurl = f_el.findtext("pathurl")
        if pathurl is not None:
            if fid in file_defs:
                file_errors.append(f"Duplicate full <file id='{fid}'> definition.")
            else:
                file_defs[fid] = pathurl
            url_to_file_ids.setdefault(pathurl, set()).add(fid)
            file_ref_counts[fid] = file_ref_counts.get(fid, 0) + 1
        else:
            if fid not in file_defs:
                file_errors.append(f"Back-reference <file id='{fid}'/> appears before definition.")
            file_ref_counts[fid] = file_ref_counts.get(fid, 0) + 1

    duplicate_url_ids = {
        url: sorted(fids) for url, fids in url_to_file_ids.items() if len(fids) > 1
    }
    reused_file_refs = {
        fid: {
            "total_clipitem_uses": cnt,
            "pathurl": file_defs.get(fid, ""),
        }
        for fid, cnt in sorted(file_ref_counts.items())
        if cnt > 1
    }

    link_errors: list[str] = []
    for mediatype, t_idx, c_idx, ci in all_clips:
        src_id = ci.get("id") or ""
        links = ci.findall("link")
        if not links:
            continue
        referenced_ids: set[str] = set()
        for lk in links:
            ref_id = lk.findtext("linkclipref") or ""
            lk_type = lk.findtext("mediatype") or ""
            lk_tidx = lk.findtext("trackindex") or ""
            lk_cidx = lk.findtext("clipindex") or ""
            referenced_ids.add(ref_id)

            target = clip_registry.get(ref_id)
            if target is None:
                link_errors.append(f"{src_id}: linkclipref='{ref_id}' does not exist.")
                continue
            if lk_type != target["mediatype"]:
                link_errors.append(
                    f"{src_id} -> {ref_id}: mediatype={lk_type} != {target['mediatype']}"
                )
            if lk_tidx != str(target["trackindex"]):
                link_errors.append(
                    f"{src_id} -> {ref_id}: trackindex={lk_tidx} != {target['trackindex']}"
                )
            if lk_cidx != str(target["clipindex"]):
                link_errors.append(
                    f"{src_id} -> {ref_id}: clipindex={lk_cidx} != {target['clipindex']}"
                )
            target_refs = {x.findtext("linkclipref") or "" for x in target["element"].findall("link")}
            if src_id not in target_refs:
                link_errors.append(
                    f"{src_id} links to {ref_id}, but {ref_id} does not link back to {src_id}."
                )
        if src_id not in referenced_ids:
            link_errors.append(f"{src_id} has <link> entries but omits self-link.")

    if seq_dur < max_end:
        overlap_errors.append(f"sequence/duration={seq_dur} < max_clip_end={max_end}")

    return {
        "video_tracks": len(seq.findall("./media/video/track")),
        "audio_tracks": len(seq.findall("./media/audio/track")),
        "sequence_duration": seq_dur,
        "max_clip_end": max_end,
        "total_clipitems": len(all_clips),
        "unique_file_defs": len(file_defs),
        "duplicate_clipitem_ids": duplicate_clipitem_ids,
        "file_id_errors": file_errors,
        "duplicate_url_different_file_ids": duplicate_url_ids,
        "reused_file_refs": reused_file_refs,
        "link_consistency_errors": link_errors,
        "timing_errors": overlap_errors,
    }


def inspect_variant(
    xml_path: Path, dtd_v5_path: Path, dtd_v4_path: Path | None = None
) -> dict[str, Any]:
    raw_text = xml_path.read_text(encoding="utf-8")
    try:
        root = ET.parse(xml_path).getroot()
        well_formed = True
    except ET.ParseError as exc:
        return {
            "file": xml_path.name,
            "well_formed": False,
            "parse_error": str(exc),
        }

    version = root.get("version")
    used_tags = {el.tag for el in root.iter()}
    v5_only_used = sorted(used_tags & XMEML_V5_ONLY_ELEMENTS)

    dtd_v5_errors = validate_xmeml_official_dtd(root, dtd_path=dtd_v5_path)
    dtd_v4_status: str
    dtd_v4_errors: list[str] = []
    if dtd_v4_path is not None and dtd_v4_path.is_file():
        dtd_v4_errors = validate_xmeml_official_dtd(root, dtd_path=dtd_v4_path)
        dtd_v4_status = "PASS" if not dtd_v4_errors else f"FAIL ({len(dtd_v4_errors)} errors)"
    else:
        dtd_v4_status = (
            f"NOT_RUN (no official xmeml_v4.dtd; 0 v5-only elements used)"
            if not v5_only_used
            else f"NOT_RUN (uses v5-only elements: {v5_only_used})"
        )

    structural_errors = validate_xmeml_structural(root, check_local_paths_exist=False)
    integrity = validate_diagnostic_integrity(root)

    return {
        "file": xml_path.name,
        "xmeml_version": version,
        "well_formed": well_formed,
        "dtd_v4": dtd_v4_status,
        "dtd_v4_error_count": len(dtd_v4_errors) if dtd_v4_path else None,
        "dtd_v5_error_count": len(dtd_v5_errors),
        "dtd_v5_sample_errors": dtd_v5_errors[:5],
        "v5_only_elements_used": v5_only_used,
        "structural_error_count": len(structural_errors),
        "structural_errors": structural_errors,
        "integrity": integrity,
        "bytes": len(raw_text.encode("utf-8")),
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate controlled Premiere XML diagnostic variants."
    )
    parser.add_argument(
        "--generated",
        default=str(REPO_ROOT / "Threads_Timeline_Sample.xml"),
        help="Path to 02_Threads_Generated.xml (default: Threads_Timeline_Sample.xml).",
    )
    parser.add_argument(
        "--reference",
        default=str(REPO_ROOT / "public" / "assets" / "aistudio" / "Petit_Planet_Icon__91a39188.xml"),
        help="Path to 01_Premiere_Reference.xml.",
    )
    parser.add_argument(
        "--out-dir",
        default=str(Path(__file__).resolve().parent),
        help="Diagnostics output folder (default: diagnostics/).",
    )
    parser.add_argument(
        "--dtd-v5",
        default=str(DEFAULT_DTD_PATH),
        help="Path to official Apple xmeml_v5.dtd.",
    )
    parser.add_argument(
        "--dtd-v4",
        default=None,
        help="Optional path to official Apple xmeml_v4.dtd if provided.",
    )
    parser.add_argument(
        "--media-base",
        default="C:/Threads_Timeline_Sample",
        help="Base folder for test_assets/ and derived_audio/ URLs in Tests 3-12.",
    )
    parser.add_argument(
        "--use-local-paths",
        action="store_true",
        help="Use actual local repo root directory for media URLs in Tests 3-12 (for Windows NLE testing).",
    )
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    gen_path = Path(args.generated)
    ref_path = Path(args.reference)
    dtd_v5_path = Path(args.dtd_v5)
    dtd_v4_path = Path(args.dtd_v4) if args.dtd_v4 else None

    if not gen_path.is_file():
        raise FileNotFoundError(f"Generated XML not found: {gen_path}")
    if not ref_path.is_file():
        raise FileNotFoundError(f"Reference XML not found: {ref_path}")

    media_base = str(REPO_ROOT) if args.use_local_paths else args.media_base
    png_url = _media_url(media_base, "test_assets/thread_04.png")
    mp3_url = _media_url(media_base, "test_assets/vo_04.mp3")
    meme_url = _media_url(media_base, "test_assets/meme_01_long_with_audio.mp4")
    wav_url = _media_url(
        media_base,
        "derived_audio/Threads_Timeline_Sample/01_item_01_meme_01_long_with_audio_60f.wav",
    )

    gen_text = gen_path.read_text(encoding="utf-8")
    ref_text = ref_path.read_text(encoding="utf-8")
    ref_root = ET.parse(ref_path).getroot()

    # 00: Exact Generated XML
    p00 = out_dir / "00_original_generated.xml"
    p00.write_text(gen_text, encoding="utf-8")

    # 01: Only version="5" -> version="4"
    p01 = out_dir / "01_generated_v4.xml"
    p01.write_text(build_01_generated_v4(gen_text), encoding="utf-8")

    # 02: Exact Premiere Reference Control
    p02 = out_dir / "02_premiere_reference_control.xml"
    p02.write_text(ref_text, encoding="utf-8")

    # 03: Premiere Reference with ONLY <pathurl> swapped to thread_04.png
    p03 = out_dir / "03_reference_single_png.xml"
    p03.write_text(build_03_reference_single_png(ref_text, png_url), encoding="utf-8")

    # 04: Single PNG on V2 (V1/V3 & A1-A3 empty), Reference sequence/still pattern
    p04 = out_dir / "04_generated_single_png.xml"
    r04 = build_04_generated_single_png(ref_root, png_url)
    _write_xml(r04, p04)

    # 05: Test 4 + ONLY 1 MP3 on A1
    p05 = out_dir / "05_generated_png_plus_mp3.xml"
    r05 = build_05_png_plus_mp3(r04, mp3_url)
    _write_xml(r05, p05)

    # 06: Test 5 + ONLY 1 MP4 meme video on V3
    p06 = out_dir / "06_generated_png_plus_meme.xml"
    r06 = build_06_png_plus_meme(r05, meme_url)
    _write_xml(r06, p06)

    # 07A: Test 6 + ONLY 1 extracted WAV on A3 (no link)
    p07a = out_dir / "07_generated_png_plus_audio_unlinked.xml"
    r07a = build_07a_png_plus_audio_unlinked(r06, wav_url)
    _write_xml(r07a, p07a)

    # 07B: Test 7A + ONLY symmetric <link> elements between V3 and A3
    p07b = out_dir / "07_generated_png_plus_audio_link.xml"
    r07b = build_07b_png_plus_audio_linked(r07a)
    _write_xml(r07b, p07b)

    # 08: Two complete items (each with distinct ASCII PNG, MP3, MP4 meme, WAV + V3/A3 link)
    p08 = out_dir / "08_two_items.xml"
    r08 = build_08_two_items(r04, media_base)
    _write_xml(r08, p08)

    # 09: Six items matching manifest timeline structure (ASCII filenames, NO Pop on A2)
    p09 = out_dir / "09_six_items_no_pop.xml"
    r09 = build_09_six_items_no_pop(r04, media_base)
    _write_xml(r09, p09)

    # 10: Test 09 + ONLY shared pop_sfx.wav reused 6x on A2
    p10 = out_dir / "10_six_items_with_pop.xml"
    r10 = build_10_six_items_with_pop(r09, media_base)
    _write_xml(r10, p10)

    # 10B: Sub-variant isolating <file id="file-pop"/> reuse vs unique file IDs on A2
    p10b = out_dir / "10b_pop_no_file_reuse.xml"
    r10b = build_10b_pop_no_file_reuse(r09, media_base)
    _write_xml(r10b, p10b)

    # 11: Test 10 + ONLY expand empty tracks to 7V and 6A
    p11 = out_dir / "11_full_tracks_7v_6a.xml"
    r11 = build_11_full_tracks_7v_6a(r10)
    _write_xml(r11, p11)

    # 12: Full 6-item manifest timeline with Unicode, spaces, #, & filenames + Pop + 7V/6A
    p12 = out_dir / "12_full_timeline_special_chars.xml"
    r12 = build_12_full_timeline_special_chars(r04, media_base)
    _write_xml(r12, p12)

    variants = [
        p00, p01, p02, p03, p04, p05, p06, p07a, p07b,
        p08, p09, p10, p10b, p11, p12,
    ]
    results = [inspect_variant(p, dtd_v5_path, dtd_v4_path) for p in variants]
    (out_dir / "validation_results.json").write_text(
        json.dumps(results, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(results, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
