#!/usr/bin/env python3
"""
Unit & integration tests for the Threads Timeline Builder XMEML v5 prototype.

Covers all 10 required test cases, frame/off-by-one invariants, Unicode & special
character pathurl encoding, file ID deduplication, bidirectional video/audio link
symmetry, non-hardcoded settings, reference XML parsing, and real FFprobe assets.
"""

from __future__ import annotations

import copy
import json
import os
import re
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import unquote

PROJECT_ROOT = Path(__file__).resolve().parent
PROTOTYPE_SCRIPT = PROJECT_ROOT / "prototype.py"

from diagnostics.path_audit import audit_xml_file, decode_file_uri_to_local_path

from generate_test_assets import generate_all
from prototype import (
    DEFAULT_BACKGROUND_HANDLE_SECONDS,
    DEFAULT_DTD_PATH,
    DEFAULT_VO_MEME_TAIL_TRIM_SECONDS,
    VALID_MEME_AUDIO_MODES,
    VALID_MUSIC_SELECTION_MODES,
    MediaProbe,
    TimelineInputItem,
    assert_valid_xmeml,
    attach_background_to_plan,
    attach_music_to_plan,
    background_handle_frames,
    background_selection_to_dict,
    background_source_total_frames,
    build_xmeml,
    compute_rate_spec,
    compute_timeline_plan,
    diagnose_meme_audio_a3,
    discover_music_categories,
    extract_meme_audio_to_wav,
    format_background_report,
    format_media_report,
    format_meme_audio_report,
    format_music_report,
    gap_seconds_to_frames,
    generate_media_report,
    generate_timeline_xml,
    inspect_ffprobe_raw,
    inspect_reference_xml,
    load_manifest_items,
    meme_seconds_to_frames,
    merge_reference_into_settings,
    music_selection_to_dict,
    music_source_total_frames,
    parse_xmeml_dtd,
    path_to_file_url,
    pop_seconds_to_frames,
    probe_media,
    scan_music_category,
    scan_music_library,
    seconds_to_frames_floor,
    select_background_segment,
    select_music_track,
    validate_xmeml_official_dtd,
    validate_xmeml_structural,
    voiceover_meme_tail_trim_frames,
    voiceover_seconds_to_frames,
    write_xmeml,
)


def make_base_settings(
    width: int = 1080,
    height: int = 1920,
    fps_num: int = 30,
    fps_den: int = 1,
    sample_rate: int = 48000,
) -> dict:
    return {
        "sequence": {
            "name": "Threads_Timeline",
            "width": width,
            "height": height,
            "fps_numerator": fps_num,
            "fps_denominator": fps_den,
            "drop_frame": False,
            "audio_sample_rate": sample_rate,
            "audio_depth": 16,
            "audio_channels": 2,
            "pixel_aspect_ratio": "square",
            "anamorphic": False,
            "field_dominance": "none",
            "color_depth": 24,
            "start_timecode": "00:00:00:00",
            "start_frame": 0,
        },
        "timeline": {
            "default_gap_seconds": 0.5,
            "default_still_duration_frames": 3600,
            "keep_empty_tracks": True,
        },
        "track_layout": {
            "video_track_count": 7,
            "audio_track_count": 6,
            "video_tracks": {
                "1": "empty",
                "2": "threads_images",
                "3": "memes",
                "4": "empty",
                "5": "empty",
                "6": "empty",
                "7": "empty",
            },
            "audio_tracks": {
                "1": "voiceover",
                "2": "pop",
                "3": "meme_audio",
                "4": "empty",
                "5": "empty",
                "6": "empty",
            },
        },
    }


def mock_probe_png(path: Path, w: int = 1080, h: int = 1920) -> MediaProbe:
    return MediaProbe(
        path=path.resolve(),
        duration_seconds=0.0,
        has_video=True,
        has_audio=False,
        is_still=True,
        width=w,
        height=h,
        format_name="png_pipe",
    )


def mock_probe_audio(path: Path, dur: float, sr: int = 48000) -> MediaProbe:
    return MediaProbe(
        path=path.resolve(),
        duration_seconds=dur,
        has_video=False,
        has_audio=True,
        is_still=False,
        audio_sample_rate=sr,
        audio_channels=2,
        format_name="mp3",
    )


def mock_probe_mp4(
    path: Path, dur: float, has_audio: bool = True, w: int = 1080, h: int = 1920
) -> MediaProbe:
    return MediaProbe(
        path=path.resolve(),
        duration_seconds=dur,
        has_video=True,
        has_audio=has_audio,
        is_still=False,
        width=w,
        height=h,
        video_fps_num=30,
        video_fps_den=1,
        audio_sample_rate=48000 if has_audio else None,
        audio_channels=2 if has_audio else None,
        format_name="mov,mp4,m4a,3gp,3g2,mj2",
    )


class TestPureTimelineLogic(unittest.TestCase):
    def test_rate_and_ntsc_mapping(self) -> None:
        r30 = compute_rate_spec(30, 1)
        self.assertEqual((r30.timebase, r30.ntsc), (30, False))

        r2997 = compute_rate_spec(30000, 1001)
        self.assertEqual((r2997.timebase, r2997.ntsc), (30, True))

        r23976 = compute_rate_spec(24000, 1001)
        self.assertEqual((r23976.timebase, r23976.ntsc), (24, True))

        r25 = compute_rate_spec(25, 1)
        self.assertEqual((r25.timebase, r25.ntsc), (25, False))

    def test_pathurl_unicode_spaces_special_chars(self) -> None:
        p = Path("/tmp/thư mục/thread #1 & test 100%.png")
        url = path_to_file_url(p)
        self.assertTrue(url.startswith("file://localhost/"))
        self.assertNotIn(" ", url)
        self.assertNotIn("#", url)
        self.assertIn("&", url)
        self.assertNotIn("%26", url)
        self.assertIn("%23", url)
        self.assertIn("%25", url)
        expected_posix = "/" + p.resolve().as_posix().lstrip("/")
        self.assertEqual(unquote(url.replace("file://localhost", "")), expected_posix)

        win_url = path_to_file_url(r"C:\Users\Minh Anh\thread #1 & bài.png")
        self.assertEqual(
            win_url,
            "file://localhost/C:/Users/Minh%20Anh/thread%20%231%20&%20b%C3%A0i.png",
        )
        for sample_win in (
            r"C:\Users\AD\Downloads\thread-timeline (5)\Chủ đề #1 & 2\ảnh (test).png",
            r"D:\Video Projects (2026)\Gameplay & Nhạc #2\track.mp3",
            r"E:\Assets\Hollow Pop (01) & SFX #3.wav",
        ):
            encoded = path_to_file_url(sample_win)
            self.assertTrue(encoded.startswith("file://localhost/"))
            self.assertIn("&", encoded)
            self.assertNotIn("%26", encoded)
            self.assertEqual(decode_file_uri_to_local_path(encoded), sample_win)

    def test_windows_ampersand_path_premiere_compatibility(self) -> None:
        """
        Regression test for Premiere Pro XMEML '&' compatibility (13A-2 verified):
          - Windows path C:\\VideoProjects\\char_test_assets_amp&folder\\diag_12a_ascii.png
          - URI keeps literal '&' (no %26)
          - Serialized XML escapes '&' as '&amp;' inside <pathurl>
          - Re-parsed XML <pathurl> yields literal '&' (no %26)
          - Round-tripped filesystem path matches original exact path
          - Existing ASCII, spaces, '#', Unicode, file://localhost/, Windows drive, and path_audit remain intact
        """
        win_original = r"C:\VideoProjects\char_test_assets_amp&folder\diag_12a_ascii.png"

        # 1. Generated URI has literal '&' and NO '%26'
        win_uri = path_to_file_url(win_original)
        self.assertEqual(
            win_uri,
            "file://localhost/C:/VideoProjects/char_test_assets_amp&folder/diag_12a_ascii.png",
        )
        self.assertIn("&", win_uri)
        self.assertNotIn("%26", win_uri)

        # Verify ASCII, spaces, Windows drive, and file://localhost/ remain unchanged
        self.assertEqual(
            path_to_file_url(r"C:\VideoProjects\ascii_folder\diag_12a_ascii.png"),
            "file://localhost/C:/VideoProjects/ascii_folder/diag_12a_ascii.png",
        )
        self.assertEqual(
            path_to_file_url(r"D:\My Projects\space test.png"),
            "file://localhost/D:/My%20Projects/space%20test.png",
        )
        self.assertEqual(
            path_to_file_url(r"C:\Projects\hash#file.png"),
            "file://localhost/C:/Projects/hash%23file.png",
        )

        # Build XML element containing the Windows ampersand pathurl, serialize & re-parse
        win_probe = MediaProbe(
            path=Path("diag_12a_ascii.png"),
            duration_seconds=0.0,
            has_video=True,
            has_audio=False,
            is_still=True,
            width=1080,
            height=1920,
            format_name="png_pipe",
        )
        vo_probe = mock_probe_audio(Path("/tmp/vo_win.mp3"), 1.0)
        pop_probe = mock_probe_audio(Path("/tmp/pop_win.wav"), 0.8)
        plan = compute_timeline_plan(
            [TimelineInputItem("win_amp", Path("diag_12a_ascii.png"), Path("/tmp/vo_win.mp3"))],
            {
                Path("diag_12a_ascii.png").resolve(): win_probe,
                Path("/tmp/vo_win.mp3").resolve(): vo_probe,
                Path("/tmp/pop_win.wav").resolve(): pop_probe,
            },
            make_base_settings(),
            pop_path=Path("/tmp/pop_win.wav"),
            meme_audio_mode="embedded",
        )
        root = build_xmeml(plan)
        first_pathurl = root.find("./sequence/media/video/track[2]/clipitem[1]/file/pathurl")
        self.assertIsNotNone(first_pathurl)
        first_pathurl.text = win_uri

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            win_xml_path = tmp / "win_amp_test.xml"
            write_xmeml(root, win_xml_path)
            raw_xml = win_xml_path.read_text(encoding="utf-8")

            # 2. Output XML <pathurl> contains &amp; and NO %26
            raw_pathurls = re.findall(r"<pathurl>(.*?)</pathurl>", raw_xml)
            self.assertIn(
                "file://localhost/C:/VideoProjects/char_test_assets_amp&amp;folder/diag_12a_ascii.png",
                raw_pathurls,
            )
            self.assertFalse(any("%26" in pu for pu in raw_pathurls))

            # 3. XML parses cleanly & passes DTD + structural validation
            reparsed_root = ET.parse(win_xml_path).getroot()
            assert_valid_xmeml(reparsed_root, check_local_paths_exist=False)

            # 4. After parsing, <pathurl> text contains literal '&', NOT '%26'
            reparsed_pu = reparsed_root.findtext(
                "./sequence/media/video/track[2]/clipitem[1]/file/pathurl"
            )
            self.assertEqual(reparsed_pu, win_uri)
            self.assertIn("&", reparsed_pu or "")
            self.assertNotIn("%26", reparsed_pu or "")

            # 5. Decoded filesystem path matches original Windows path identically
            decoded_win = decode_file_uri_to_local_path(reparsed_pu or "")
            self.assertEqual(decoded_win, win_original)

            # 6. End-to-end real disk file with '&' in directory name via generate_timeline_xml + path_audit
            settings_path = Path("settings.json")
            amp_dir = tmp / "char_test_assets_amp&folder"
            assets_dir = tmp / "test_assets"
            manifest_path = tmp / "amp_manifest.json"
            generate_all(settings_path, assets_dir, manifest_path, force=True)
            amp_dir.mkdir(parents=True, exist_ok=True)
            real_amp_png = amp_dir / "diag_12a_ascii.png"
            real_amp_png.write_bytes((assets_dir / "thread_04.png").read_bytes())
            self.assertTrue(real_amp_png.is_file())

            m_data = json.loads(manifest_path.read_text(encoding="utf-8"))
            m_data["items"][0]["image"] = str(real_amp_png)
            manifest_path.write_text(json.dumps(m_data, indent=2), encoding="utf-8")

            prod_xml = tmp / "Prod_Amp_Test.xml"
            generate_timeline_xml(manifest_path, settings_path, prod_xml)
            self.assertTrue(prod_xml.is_file())

            prod_raw = prod_xml.read_text(encoding="utf-8")
            self.assertIn("char_test_assets_amp&amp;folder/diag_12a_ascii.png", prod_raw)
            self.assertNotIn("%26", prod_raw)

            prod_root = ET.parse(prod_xml).getroot()
            assert_valid_xmeml(prod_root, check_local_paths_exist=True)
            media_entries = generate_media_report(prod_root)
            self.assertTrue(all(e["exists_on_disk"] for e in media_entries))
            amp_entries = [e for e in media_entries if "diag_12a_ascii.png" in e["decoded_path"]]
            self.assertEqual(len(amp_entries), 1)
            self.assertEqual(Path(amp_entries[0]["decoded_path"]), real_amp_png.resolve())
            self.assertTrue(amp_entries[0]["exists_on_disk"])

            # Existing path_audit runs cleanly, confirms well-formedness, zero double-encoding, and file exists
            audit = audit_xml_file(prod_xml, workspace_root=tmp)
            self.assertTrue(audit["well_formed"])
            self.assertEqual(audit["double_encoded_count"], 0)
            self.assertEqual(audit["file_exists_count"], audit["total_clip_file_refs"])
            amp_audit_entries = [e for e in audit["entries"] if "diag_12a_ascii.png" in e["decoded_path"]]
            self.assertTrue(len(amp_audit_entries) >= 1)
            self.assertTrue(amp_audit_entries[0]["file_exists"])
            self.assertEqual(Path(amp_audit_entries[0]["decoded_path"]), real_amp_png.resolve())

    def test_all_10_cases_pure_math_and_xml_invariants(self) -> None:
        settings = make_base_settings(fps_num=30, fps_den=1)
        base = Path("/tmp/virtual_assets")

        pop = base / "pop.wav"
        meme_long = base / "meme_long.mp4"
        meme_short = base / "meme_short.mp4"
        meme_silent = base / "meme_silent.mp4"

        probes: dict[Path, MediaProbe] = {
            pop.resolve(): mock_probe_audio(pop, 0.8),  # 24 frames (> 15 frames = 0.5s)
            meme_long.resolve(): mock_probe_mp4(meme_long, 5.0, has_audio=True),
            meme_short.resolve(): mock_probe_mp4(meme_short, 1.2, has_audio=True),
            meme_silent.resolve(): mock_probe_mp4(meme_silent, 2.0, has_audio=False),
        }

        items: list[TimelineInputItem] = []
        for i in range(1, 7):
            img = base / f"img_{i}.png"
            vo = base / f"vo_{i}.mp3"
            probes[img.resolve()] = mock_probe_png(img)
            probes[vo.resolve()] = mock_probe_audio(vo, 2.0 + 0.2 * i)

        # 1: PNG+MP3, meme longer than 2.0s config with audio, Pop 0.8s overlaps last 0.8s
        items.append(
            TimelineInputItem(
                "item_1",
                base / "img_1.png",
                base / "vo_1.mp3",
                meme_long,
                meme_enabled=True,
                meme_duration_seconds=2.0,
                meme_audio_enabled=True,
            )
        )
        # 2: meme shorter (1.2s=36f) than 2.5s config -> full 1.2s; Pop 0.8s overlaps last 0.8s
        items.append(
            TimelineInputItem(
                "item_2",
                base / "img_2.png",
                base / "vo_2.mp3",
                meme_short,
                meme_enabled=True,
                meme_duration_seconds=2.5,
                meme_audio_enabled=True,
            )
        )
        # 3: meme WITHOUT audio stream (even with meme_audio_enabled=True)
        items.append(
            TimelineInputItem(
                "item_3",
                base / "img_3.png",
                base / "vo_3.mp3",
                meme_silent,
                meme_enabled=True,
                meme_duration_seconds=1.5,
                meme_audio_enabled=True,
            )
        )
        # 4: PNG + MP3 only (no meme), Pop 0.8s on A2 while V2 holds
        items.append(
            TimelineInputItem(
                "item_4",
                base / "img_4.png",
                base / "vo_4.mp3",
                None,
                meme_enabled=False,
                meme_duration_seconds=0.0,
                meme_audio_enabled=False,
            )
        )
        # 5: Muted meme audio (meme_audio_enabled=False), Pop 0.8s overlaps last 0.8s
        items.append(
            TimelineInputItem(
                "item_5",
                base / "img_5.png",
                base / "vo_5.mp3",
                meme_long,
                meme_enabled=True,
                meme_duration_seconds=1.8,
                meme_audio_enabled=False,
            )
        )
        # 6: Last item -> Pop is STILL mandatory and overlaps last 0.8s of 1.2s meme
        items.append(
            TimelineInputItem(
                "item_6",
                base / "img_6.png",
                base / "vo_6.mp3",
                meme_short,
                meme_enabled=True,
                meme_duration_seconds=2.0,
                meme_audio_enabled=True,
            )
        )

        plan = compute_timeline_plan(
            items, probes, settings, pop_path=pop, meme_audio_mode="embedded"
        )
        self.assertEqual(len(plan.item_summaries), 6)

        # Item 1: vo=2.2s (66f raw - 15f trim = 51f), meme=2.0s (60f) -> image=111f, pop=[111, 135)
        s1 = plan.item_summaries[0]
        self.assertEqual(s1["start_frame"], 0)
        self.assertEqual(s1["vo_raw_frames"], 66)
        self.assertEqual(s1["vo_trimmed_frames"], 15)
        self.assertEqual(s1["vo_frames"], 51)
        self.assertEqual(s1["meme_frames"], 60)
        self.assertTrue(s1["meme_audio_included"])
        self.assertTrue(s1["pop_placed"])
        self.assertEqual(s1["pop_frames"], 24)
        self.assertEqual(s1["pop_start_frame"], 111)
        self.assertEqual(s1["pop_end_frame"], 135)
        self.assertEqual(s1["image_frames"], 51 + 60)
        self.assertEqual(s1["end_frame"], 111)

        # Item 2: vo=2.4s (72f raw - 15f trim = 57f), meme=1.2s (36f) -> image=93f, starts at 111 (NOT shifted by Pop!)
        s2 = plan.item_summaries[1]
        self.assertEqual(s2["start_frame"], s1["end_frame"])
        self.assertEqual(s2["vo_raw_frames"], 72)
        self.assertEqual(s2["vo_trimmed_frames"], 15)
        self.assertEqual(s2["vo_frames"], 57)
        self.assertEqual(s2["meme_frames"], 36)
        self.assertEqual(s2["image_frames"], 57 + 36)
        self.assertEqual(s2["pop_start_frame"], s2["end_frame"])
        self.assertEqual(s2["pop_end_frame"], s2["end_frame"] + 24)

        # Item 3: silent meme -> vo=2.6s (78f raw - 15f = 63f), meme_audio_included=False, M=45f, pop=[s3.end, s3.end+24)
        s3 = plan.item_summaries[2]
        self.assertEqual(s3["start_frame"], s2["end_frame"])
        self.assertEqual(s3["vo_frames"], 63)
        self.assertEqual(s3["meme_frames"], 45)
        self.assertFalse(s3["meme_audio_included"])
        self.assertEqual(s3["image_frames"], 63 + 45)
        self.assertEqual(s3["pop_start_frame"], s3["end_frame"])
        self.assertEqual(s3["pop_end_frame"], s3["end_frame"] + 24)

        # Item 4: no meme -> NO VO trim (84f preserved), M=0, image spans ONLY VO, Pop at Start_Image_5
        s4 = plan.item_summaries[3]
        self.assertEqual(s4["vo_raw_frames"], 84)
        self.assertEqual(s4["vo_trimmed_frames"], 0)
        self.assertEqual(s4["vo_frames"], 84)
        self.assertEqual(s4["meme_frames"], 0)
        self.assertEqual(s4["image_frames"], 84)
        self.assertEqual(s4["pop_start_frame"], s4["end_frame"])
        self.assertEqual(s4["pop_end_frame"], s4["end_frame"] + 24)

        # Item 5: meme_audio_enabled=False -> vo=90f-15f=75f, meme_audio_included=False, M=54f, Pop at Start_Image_6
        s5 = plan.item_summaries[4]
        self.assertEqual(s5["vo_frames"], 75)
        self.assertEqual(s5["meme_frames"], 54)
        self.assertFalse(s5["meme_audio_included"])
        self.assertEqual(s5["image_frames"], 75 + 54)
        self.assertEqual(s5["pop_start_frame"], s5["end_frame"])
        self.assertEqual(s5["pop_end_frame"], s5["end_frame"] + 24)

        # Item 6 (last item): vo=96f-15f=81f, NO Pop SFX placed after last item! Image = 81 + 36
        s6 = plan.item_summaries[5]
        self.assertEqual(s6["start_frame"], s5["end_frame"])
        self.assertEqual(s6["vo_frames"], 81)
        self.assertEqual(s6["meme_frames"], 36)
        self.assertFalse(s6["pop_placed"])
        self.assertEqual(s6["pop_frames"], 0)
        self.assertIsNone(s6["pop_start_frame"])
        self.assertIsNone(s6["pop_end_frame"])
        self.assertEqual(s6["image_frames"], 81 + 36)
        self.assertEqual(plan.total_frames, s6["end_frame"])

        # Serialize to XML and check XMEML structure invariants
        root = build_xmeml(plan)
        self.assertEqual(root.tag, "xmeml")
        self.assertEqual(root.get("version"), "5")

        v_tracks = root.findall("./sequence/media/video/track")
        a_tracks = root.findall("./sequence/media/audio/track")
        self.assertEqual(len(v_tracks), 7)
        self.assertEqual(len(a_tracks), 6)

        # V1, V4-V7 empty; V2 has 6 PNGs; V3 has 5 memes
        self.assertEqual(len(v_tracks[0].findall("clipitem")), 0)
        self.assertEqual(len(v_tracks[1].findall("clipitem")), 6)
        self.assertEqual(len(v_tracks[2].findall("clipitem")), 5)
        for idx in (3, 4, 5, 6):
            self.assertEqual(len(v_tracks[idx].findall("clipitem")), 0)

        # A1 has 6 VOs; A2 has N-1 = 5 Pops; A3 has 3 meme audios (items 1, 2, 6)
        self.assertEqual(len(a_tracks[0].findall("clipitem")), 6)
        self.assertEqual(len(a_tracks[1].findall("clipitem")), 5)
        self.assertEqual(len(a_tracks[2].findall("clipitem")), 3)
        for idx in (3, 4, 5):
            self.assertEqual(len(a_tracks[idx].findall("clipitem")), 0)

        # Every V2 Threads Image clip has Basic Motion Scale=120% centered; V3 Meme has NO filter
        for v2_ci in v_tracks[1].findall("clipitem"):
            eff = v2_ci.find("./filter/effect")
            self.assertIsNotNone(eff)
            self.assertEqual(eff.findtext("effectid"), "basic")
            params = {p.findtext("parameterid"): p for p in eff.findall("parameter")}
            self.assertEqual(params["scale"].findtext("value"), "120")
            self.assertEqual(params["center"].findtext("./value/horiz"), "0")
            self.assertEqual(params["center"].findtext("./value/vert"), "0")
        for v3_ci in v_tracks[2].findall("clipitem"):
            self.assertIsNone(v3_ci.find("filter"))

        # Check off-by-one invariants on every clipitem
        for tr in [*v_tracks, *a_tracks]:
            prev_end = 0
            for ci in tr.findall("clipitem"):
                start = int(ci.findtext("start"))
                end = int(ci.findtext("end"))
                in_f = int(ci.findtext("in"))
                out_f = int(ci.findtext("out"))
                dur = int(ci.findtext("duration"))
                self.assertGreater(end, start)
                self.assertGreaterEqual(start, prev_end)
                self.assertEqual(end - start, out_f - in_f)
                self.assertEqual(dur, end - start)
                prev_end = end

        # Check file ID deduplication (at most one full <file> definition per id)
        full_defs: dict[str, int] = {}
        for f_el in root.findall(".//clipitem/file"):
            fid = f_el.get("id")
            self.assertIsNotNone(fid)
            if len(list(f_el)) > 0:
                full_defs[fid] = full_defs.get(fid, 0) + 1
                self.assertIsNotNone(f_el.find("pathurl"))
        self.assertTrue(all(count == 1 for count in full_defs.values()))

        # Check symmetric links on V3 clips with audio vs silent/muted V3 clips
        v3_clips = v_tracks[2].findall("clipitem")
        a3_clips = a_tracks[2].findall("clipitem")
        a3_by_id = {c.get("id"): c for c in a3_clips}
        for v_ci in v3_clips:
            links = v_ci.findall("link")
            if v_ci.get("id") in {"clipitem-v3-1", "clipitem-v3-2", "clipitem-v3-6"}:
                self.assertEqual(len(links), 2)
                audio_link = next(
                    lk for lk in links if lk.findtext("mediatype") == "audio"
                )
                a_ref = audio_link.findtext("linkclipref")
                self.assertIn(a_ref, a3_by_id)
                self.assertEqual(audio_link.findtext("trackindex"), "3")
            else:
                self.assertEqual(len(links), 0)

    def test_new_timeline_planner_timing_and_pop_placement(self) -> None:
        """
        Verify exact new Timeline Planner rules across single-item, short/long meme,
        no-meme, and multi-item Pop transition cases:
          - Start_VO_i == Start_Image_i
          - Start_Meme_i == Start_VO_i + T_vo_i
          - T_image_i == T_vo_i + T_meme_i (0 padding when no meme)
          - Meme and Image end at exact same frame (no freeze/loop/spillover)
          - Pop SFX ONLY between item i and i+1 (none on 1-item or after last item)
          - Pop starts at Start_Image_(i+1), plays full duration, does NOT shift next item
        """
        settings = make_base_settings(fps_num=30, fps_den=1)
        base = Path("/tmp/virtual_new_formula")
        img1 = base / "img1.png"
        img2 = base / "img2.png"
        vo1 = base / "vo1.mp3"
        vo2 = base / "vo2.mp3"
        meme_2s = base / "m20.mp4"
        meme_12s = base / "m12.mp4"
        meme_04s = base / "m04.mp4"
        pop_08 = base / "pop_08.wav"
        pop_2f = base / "pop_2f.wav"

        probes = {
            img1.resolve(): mock_probe_png(img1),
            img2.resolve(): mock_probe_png(img2),
            vo1.resolve(): mock_probe_audio(vo1, 1.0),    # A = 30f
            vo2.resolve(): mock_probe_audio(vo2, 1.5),    # A = 45f
            meme_2s.resolve(): mock_probe_mp4(meme_2s, 3.0, has_audio=True),
            meme_12s.resolve(): mock_probe_mp4(meme_12s, 1.2, has_audio=True),
            meme_04s.resolve(): mock_probe_mp4(meme_04s, 0.4, has_audio=True),  # 12f
            pop_08.resolve(): mock_probe_audio(pop_08, 0.8),     # 24f
            pop_2f.resolve(): mock_probe_audio(pop_2f, 0.057),   # ceil = 2f (not 1f)
        }

        # Case 1: Single item, PNG + VO only (no meme) -> T_image = VO, 0 Pop SFX
        plan_single = compute_timeline_plan(
            [TimelineInputItem("only_no_meme", img1, vo1, None, meme_enabled=False)],
            probes,
            settings,
            pop_path=None,
        )
        s_only = plan_single.item_summaries[0]
        self.assertEqual(s_only["vo_frames"], 30)
        self.assertEqual(s_only["meme_frames"], 0)
        self.assertEqual(s_only["image_frames"], 30)
        self.assertEqual(s_only["end_frame"], 30)
        self.assertFalse(s_only["pop_placed"])
        self.assertEqual([c for c in plan_single.audio_clips if c.track_index == 2], [])

        # Case 2: Two items with memes -> VO trimmed by 15f; 1 Pop at exact Start_Image_2, continues past Start_Image_2 without shifting
        plan_two = compute_timeline_plan(
            [
                TimelineInputItem("i1", img1, vo1, meme_04s, meme_enabled=True, meme_duration_seconds=2.0),
                TimelineInputItem("i2", img2, vo2, meme_2s, meme_enabled=True, meme_duration_seconds=2.0),
            ],
            probes,
            settings,
            pop_path=pop_08,
            meme_audio_mode="embedded",
        )
        t1, t2 = plan_two.item_summaries
        # Item 1: VO=30f-15f=15f, short meme=12f (no freeze/loop) -> Image=[0,27), Meme=[15,27)
        self.assertEqual((t1["start_frame"], t1["end_frame"]), (0, 27))
        self.assertEqual((t1["vo_frames"], t1["meme_frames"], t1["image_frames"]), (15, 12, 27))
        # Pop starts at Start_Image_2 (27) and runs full 24f -> [27, 51), while Item 2 starts at 27
        self.assertTrue(t1["pop_placed"])
        self.assertEqual((t1["pop_start_frame"], t1["pop_end_frame"]), (27, 51))
        # Item 2: VO=45f-15f=30f [27,57), long meme capped at 60f [57,117), Image=[27,117), NO Pop
        self.assertEqual((t2["start_frame"], t2["end_frame"]), (27, 117))
        self.assertEqual((t2["vo_frames"], t2["meme_frames"], t2["image_frames"]), (30, 60, 90))
        self.assertFalse(t2["pop_placed"])
        a2_two = [c for c in plan_two.audio_clips if c.track_index == 2]
        self.assertEqual(len(a2_two), 1)
        self.assertEqual((a2_two[0].start_frame, a2_two[0].end_frame, a2_two[0].out_frame), (27, 51, 24))
        a1_two = [c for c in plan_two.audio_clips if c.track_index == 1]
        self.assertEqual((a1_two[1].start_frame, a1_two[1].end_frame), (27, 57))

        # Case 3: Short real-style Pop (0.057s -> 2 frames) uses full 2 frames (never cut to 1f)
        plan_short_pop = compute_timeline_plan(
            [
                TimelineInputItem("p1", img1, vo1, meme_12s, meme_enabled=True, meme_duration_seconds=2.5),
                TimelineInputItem("p2", img2, vo2, None, meme_enabled=False),
            ],
            probes,
            settings,
            pop_path=pop_2f,
            meme_audio_mode="embedded",
        )
        a2_sp = [c for c in plan_short_pop.audio_clips if c.track_index == 2]
        self.assertEqual(len(a2_sp), 1)
        self.assertEqual((a2_sp[0].start_frame, a2_sp[0].end_frame), (51, 53))
        self.assertEqual(a2_sp[0].out_frame - a2_sp[0].in_frame, 2)

    def test_pop_selection_default_fallback_and_validation_errors(self) -> None:
        settings = make_base_settings(fps_num=30, fps_den=1)
        base = Path("/tmp/virtual_pop_req")
        img = base / "img.png"
        vo = base / "vo.mp3"
        img_no_audio = base / "not_audio.png"
        probes = {
            img.resolve(): mock_probe_png(img),
            vo.resolve(): mock_probe_audio(vo, 1.0),
            img_no_audio.resolve(): mock_probe_png(img_no_audio),
        }
        one_item = [TimelineInputItem("x1", img, vo)]
        two_items = [TimelineInputItem("x1", img, vo), TimelineInputItem("x2", img, vo)]

        # 1 item without Pop succeeds with 0 Pop clips
        p1 = compute_timeline_plan(one_item, probes, settings, pop_path=None)
        self.assertEqual(p1.total_frames, 30)

        # >= 2 items without Pop raises ValueError
        with self.assertRaises(ValueError):
            compute_timeline_plan(two_items, probes, settings, pop_path=None)

        # >= 2 items with non-audio Pop raises ValueError
        with self.assertRaises(ValueError):
            compute_timeline_plan(two_items, probes, settings, pop_path=img_no_audio)

        # load_manifest_items: 2 items without pop_audio & without settings default raises ValueError
        with self.assertRaises(ValueError):
            load_manifest_items(
                {
                    "pop_audio": None,
                    "items": [
                        {"image": "a.png", "voiceover": "a.mp3"},
                        {"image": "b.png", "voiceover": "b.mp3"},
                    ],
                },
                base,
            )

        # load_manifest_items: falls back to settings.timeline.default_pop_audio when pop_audio omitted
        settings_with_default = copy.deepcopy(settings)
        settings_with_default["timeline"]["default_pop_audio"] = "default_pop.wav"
        _, resolved_default = load_manifest_items(
            {
                "items": [
                    {"image": "a.png", "voiceover": "a.mp3"},
                    {"image": "b.png", "voiceover": "b.mp3"},
                ]
            },
            base,
            settings=settings_with_default,
            settings_base_dir=base,
        )
        self.assertEqual(resolved_default, (base / "default_pop.wav").resolve())

        # pop_audio_override (--pop-audio) overrides both manifest and settings default
        override_pop = base / "custom_pop.wav"
        _, resolved_override = load_manifest_items(
            {
                "pop_audio": "manifest_pop.wav",
                "items": [
                    {"image": "a.png", "voiceover": "a.mp3"},
                    {"image": "b.png", "voiceover": "b.mp3"},
                ],
            },
            base,
            settings=settings_with_default,
            settings_base_dir=base,
            pop_audio_override=override_pop,
        )
        self.assertEqual(resolved_override, override_pop.resolve())

        # Missing Pop file on disk raises FileNotFoundError before XML generation
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            img_real = tmp / "a.png"
            vo_real = tmp / "a.mp3"
            img_real.write_bytes(b"stub")
            vo_real.write_bytes(b"stub")
            manifest_path = tmp / "manifest.json"
            manifest_path.write_text(
                json.dumps(
                    {
                        "pop_audio": str(tmp / "missing_pop.wav"),
                        "items": [
                            {"image": str(img_real), "voiceover": str(vo_real)},
                            {"image": str(img_real), "voiceover": str(vo_real)},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaises(FileNotFoundError):
                generate_timeline_xml(
                    manifest_path, Path("settings.json"), tmp / "out.xml"
                )

    def test_non_hardcoded_settings_and_reference_xml(self) -> None:
        # Verify 24fps & 1920x1080 settings work with zero hardcoded values
        settings = make_base_settings(
            width=1920, height=1080, fps_num=24000, fps_den=1001, sample_rate=44100
        )
        base = Path("/tmp/virtual_ref")
        img = base / "frame.png"
        vo = base / "vo.mp3"
        pop = base / "pop.wav"
        probes = {
            img.resolve(): mock_probe_png(img, 1920, 1080),
            vo.resolve(): mock_probe_audio(vo, 1.0, 44100),
            pop.resolve(): mock_probe_audio(pop, 0.5, 44100),
        }
        items = [TimelineInputItem("only", img, vo)]
        plan = compute_timeline_plan(items, probes, settings, pop_path=pop)
        root = build_xmeml(plan)

        with tempfile.TemporaryDirectory() as tmpdir:
            ref_path = Path(tmpdir) / "ref.xml"
            write_xmeml(root, ref_path)
            info = inspect_reference_xml(ref_path)
            self.assertEqual(info["rate"]["timebase"], "24")
            self.assertEqual(info["rate"]["ntsc"], "TRUE")
            self.assertEqual(info["video_format"]["width"], "1920")
            self.assertEqual(info["video_format"]["height"], "1080")
            self.assertEqual(info["audio_format"]["samplerate"], "44100")

            # Merge reference into default 1080x1920@30fps settings
            default_settings = make_base_settings()
            merged = merge_reference_into_settings(default_settings, ref_path)
            self.assertEqual(merged["sequence"]["width"], 1920)
            self.assertEqual(merged["sequence"]["height"], 1080)
            self.assertEqual(merged["sequence"]["fps_numerator"], 24000)
            self.assertEqual(merged["sequence"]["fps_denominator"], 1001)
            self.assertEqual(merged["sequence"]["audio_sample_rate"], 44100)

    def test_duration_rounding_policies_at_30fps(self) -> None:
        rate30 = compute_rate_spec(30, 1)

        # Voiceover: round UP (ceil) so audio is never cut
        self.assertEqual(voiceover_seconds_to_frames(1.01, rate30), 31)
        self.assertEqual(voiceover_seconds_to_frames(1.0, rate30), 30)

        # Pop SFX: round UP (ceil) so Pop always plays completely
        self.assertEqual(pop_seconds_to_frames(0.51, rate30), 16)
        self.assertEqual(pop_seconds_to_frames(0.5, rate30), 15)

        # Default gap: round UP (ceil)
        self.assertEqual(gap_seconds_to_frames(0.501, rate30), 16)
        self.assertEqual(gap_seconds_to_frames(0.5, rate30), 15)

        # Meme: round DOWN (floor), never exceeding source frames or configured frames
        self.assertEqual(meme_seconds_to_frames(1.2, 2.5, rate30), 36)
        self.assertEqual(meme_seconds_to_frames(1.29, 2.5, rate30), 38)  # 38.7f -> 38f
        self.assertEqual(meme_seconds_to_frames(5.0, 1.01, rate30), 30)  # 30.3f -> 30f
        # Exact decimal handling (1.4 * 30 == 42, not 41 from binary float inaccuracy)
        self.assertEqual(meme_seconds_to_frames(1.4, 0.0, rate30), 42)

        # End-to-end TimelinePlan with non-integer durations at 30 FPS
        settings = make_base_settings(fps_num=30, fps_den=1)
        settings["timeline"]["default_gap_seconds"] = 0.501  # ceil -> 16 frames
        base = Path("/tmp/virtual_rounding")
        img1, img2, img3 = base / "i1.png", base / "i2.png", base / "i3.png"
        vo1, vo2, vo3 = base / "v1.mp3", base / "v2.mp3", base / "v3.mp3"
        meme_src = base / "meme_129.mp4"
        pop = base / "pop_051.wav"

        probes = {
            img1.resolve(): mock_probe_png(img1),
            img2.resolve(): mock_probe_png(img2),
            img3.resolve(): mock_probe_png(img3),
            vo1.resolve(): mock_probe_audio(vo1, 1.01),  # ceil -> 31f
            vo2.resolve(): mock_probe_audio(vo2, 1.01),  # ceil -> 31f
            vo3.resolve(): mock_probe_audio(vo3, 1.01),  # ceil -> 31f
            meme_src.resolve(): mock_probe_mp4(meme_src, 1.29, has_audio=True),  # floor -> 38f
            pop.resolve(): mock_probe_audio(pop, 0.51),  # ceil -> 16f
        }
        items = [
            # Item 1: VO=31f, Meme=38f, Pop=16f, G=16f -> B=38f, T=69f, Pop=[53, 69)
            TimelineInputItem(
                "r1", img1, vo1, meme_src,
                meme_enabled=True, meme_duration_seconds=2.5,
                meme_audio_enabled=True,
            ),
            # Item 2: No meme -> VO=31f, M=0, G=16f -> B=16f, T=47f, Pop=[69+31, 69+47)
            TimelineInputItem(
                "r2", img2, vo2, None,
                meme_enabled=False,
            ),
            # Item 3 (last): VO=31f, Meme=30f (config 1.01s -> floor 30f), Pop=16f -> B=30f, T=61f
            TimelineInputItem(
                "r3", img3, vo3, meme_src,
                meme_enabled=True, meme_duration_seconds=1.01,
                meme_audio_enabled=True,
            ),
        ]

        plan = compute_timeline_plan(
            items, probes, settings, pop_path=pop, meme_audio_mode="embedded"
        )
        s1, s2, s3 = plan.item_summaries
        self.assertEqual(s1["vo_raw_frames"], 31)
        self.assertEqual(s1["vo_trimmed_frames"], 15)
        self.assertEqual(s1["vo_frames"], 16)
        self.assertEqual(s1["meme_frames"], 38)
        self.assertTrue(s1["pop_placed"])
        self.assertEqual(s1["pop_frames"], 16)
        self.assertEqual(s1["image_frames"], 16 + 38)
        self.assertEqual(s1["end_frame"] - s1["start_frame"], s1["image_frames"])
        self.assertEqual(s1["pop_start_frame"], s1["end_frame"])
        self.assertEqual(s1["pop_end_frame"], s1["end_frame"] + 16)

        self.assertEqual(s2["vo_raw_frames"], 31)
        self.assertEqual(s2["vo_trimmed_frames"], 0)
        self.assertEqual(s2["vo_frames"], 31)
        self.assertEqual(s2["meme_frames"], 0)
        self.assertEqual(s2["image_frames"], 31)
        self.assertEqual(s2["start_frame"], s1["end_frame"])
        self.assertEqual(s2["pop_start_frame"], s2["end_frame"])
        self.assertEqual(s2["pop_end_frame"], s2["end_frame"] + 16)

        self.assertEqual(s3["vo_raw_frames"], 31)
        self.assertEqual(s3["vo_trimmed_frames"], 15)
        self.assertEqual(s3["vo_frames"], 16)
        self.assertEqual(s3["meme_frames"], 30)  # config 1.01s -> floor 30f
        self.assertEqual(s3["image_frames"], 16 + 30)
        self.assertFalse(s3["pop_placed"])
        self.assertEqual(s3["pop_frames"], 0)
        self.assertIsNone(s3["pop_start_frame"])
        self.assertIsNone(s3["pop_end_frame"])
        self.assertEqual(plan.total_frames, s3["end_frame"])

        root = build_xmeml(plan)
        self.assertEqual(validate_xmeml_official_dtd(root), [])
        self.assertEqual(validate_xmeml_structural(root, check_local_paths_exist=False), [])

    def test_vo_meme_tail_trim_rules_and_edge_cases(self) -> None:
        """
        Regression tests for trimming 0.50s from the tail of Voiceover when Meme exists:
          1. Valid Meme -> trim 0.50s from VO end, Meme starts at trimmed VO end
          2. No Meme / disabled Meme / 0-frame Meme -> full VO kept (0 trim)
          3. VO < 0.50s (including 0.49s whose ceil is 15f at 30fps) with Meme -> NO trim
          4. VO == 0.50s exact with Meme -> NO trim (prevents 0 or negative duration)
          5. Threads Image V2 = trimmed VO + Meme; Meme V3 & A3 end at exact Image end
          6. Pop SFX A2 obeys Start_Image_(i+1) rule unchanged
          7. XML clipitem <end>/<out>/<duration> trimmed while <file><duration> keeps full MP3 length
          8. Sequence FPS frame conversion check across 30, 24, 60, 29.97, 23.976, 25 fps
        """
        self.assertEqual(DEFAULT_VO_MEME_TAIL_TRIM_SECONDS, 0.50)
        self.assertEqual(voiceover_meme_tail_trim_frames(compute_rate_spec(30, 1)), 15)
        self.assertEqual(voiceover_meme_tail_trim_frames(compute_rate_spec(24, 1)), 12)
        self.assertEqual(voiceover_meme_tail_trim_frames(compute_rate_spec(60, 1)), 30)
        self.assertEqual(voiceover_meme_tail_trim_frames(compute_rate_spec(30000, 1001)), 15)
        self.assertEqual(voiceover_meme_tail_trim_frames(compute_rate_spec(24000, 1001)), 12)
        self.assertEqual(voiceover_meme_tail_trim_frames(compute_rate_spec(25, 1)), 13)

        settings = make_base_settings(fps_num=30, fps_den=1)
        base = Path("/tmp/virtual_vo_trim")
        img = base / "img.png"
        meme = base / "meme.mp4"
        pop = base / "pop.wav"

        vo_200 = base / "vo_200.mp3"   # 2.00s -> 60f raw
        vo_030 = base / "vo_030.mp3"   # 0.30s -> 9f raw (< 0.50s)
        vo_049 = base / "vo_049.mp3"   # 0.49s -> 15f raw (< 0.50s edge)
        vo_050 = base / "vo_050.mp3"   # 0.50s -> 15f raw (== 0.50s edge)
        vo_051 = base / "vo_051.mp3"   # 0.51s -> 16f raw (> 0.50s -> trims to 1f)
        vo_150 = base / "vo_150.mp3"   # 1.50s -> 45f raw (no meme)

        probes = {
            img.resolve(): mock_probe_png(img),
            meme.resolve(): mock_probe_mp4(meme, 2.0, has_audio=True),
            pop.resolve(): mock_probe_audio(pop, 0.4),  # 12f
            vo_200.resolve(): mock_probe_audio(vo_200, 2.0),
            vo_030.resolve(): mock_probe_audio(vo_030, 0.30),
            vo_049.resolve(): mock_probe_audio(vo_049, 0.49),
            vo_050.resolve(): mock_probe_audio(vo_050, 0.50),
            vo_051.resolve(): mock_probe_audio(vo_051, 0.51),
            vo_150.resolve(): mock_probe_audio(vo_150, 1.50),
        }

        items = [
            TimelineInputItem("has_meme", img, vo_200, meme, True, 1.2, True),          # 60-15=45f, M=36f
            TimelineInputItem("no_meme", img, vo_150, None, False, 0.0, False),         # 45f, M=0
            TimelineInputItem("disabled_meme", img, vo_200, meme, False, 1.2, True),    # 60f, M=0
            TimelineInputItem("zero_dur_meme", img, vo_200, meme, True, 0.01, True),    # floor(0.3f)=0 -> no valid meme -> 60f
            TimelineInputItem("vo_under_030", img, vo_030, meme, True, 1.0, True),      # 9f kept
            TimelineInputItem("vo_under_049", img, vo_049, meme, True, 1.0, True),      # 15f kept (0.49 <= 0.50)
            TimelineInputItem("vo_exact_050", img, vo_050, meme, True, 1.0, True),      # 15f kept (0.50 <= 0.50)
            TimelineInputItem("vo_just_over_051", img, vo_051, meme, True, 1.0, True),  # 16-15=1f, M=30f
        ]

        plan = compute_timeline_plan(
            items, probes, settings, pop_path=pop, meme_audio_mode="embedded"
        )
        by_id = {s["id"]: s for s in plan.item_summaries}

        # 1. Valid Meme trims 15f (0.50s), Meme starts right at trimmed VO end, Image = VO + Meme
        s1 = by_id["has_meme"]
        self.assertEqual((s1["vo_raw_frames"], s1["vo_trimmed_frames"], s1["vo_frames"]), (60, 15, 45))
        self.assertEqual((s1["meme_frames"], s1["image_frames"]), (36, 81))
        self.assertEqual((s1["start_frame"], s1["end_frame"]), (0, 81))
        self.assertEqual((s1["pop_start_frame"], s1["pop_end_frame"]), (81, 93))

        # 2. No meme / disabled meme / 0-frame meme -> full VO preserved
        self.assertEqual((by_id["no_meme"]["vo_trimmed_frames"], by_id["no_meme"]["vo_frames"]), (0, 45))
        self.assertEqual(by_id["no_meme"]["start_frame"], s1["end_frame"])
        self.assertEqual(by_id["no_meme"]["image_frames"], 45)
        self.assertEqual((by_id["disabled_meme"]["vo_trimmed_frames"], by_id["disabled_meme"]["vo_frames"]), (0, 60))
        self.assertEqual((by_id["zero_dur_meme"]["vo_trimmed_frames"], by_id["zero_dur_meme"]["vo_frames"]), (0, 60))

        # 3 & 4. VO <= 0.50s with valid Meme -> NEVER trimmed
        self.assertEqual((by_id["vo_under_030"]["vo_trimmed_frames"], by_id["vo_under_030"]["vo_frames"]), (0, 9))
        self.assertEqual((by_id["vo_under_049"]["vo_trimmed_frames"], by_id["vo_under_049"]["vo_frames"]), (0, 15))
        self.assertEqual((by_id["vo_exact_050"]["vo_trimmed_frames"], by_id["vo_exact_050"]["vo_frames"]), (0, 15))

        # 5. VO = 0.51s (16f raw) with Meme -> trims to 1f, Meme starts at start+1 and ends at Image end
        s_over = by_id["vo_just_over_051"]
        self.assertEqual((s_over["vo_raw_frames"], s_over["vo_trimmed_frames"], s_over["vo_frames"]), (16, 15, 1))
        self.assertEqual((s_over["meme_frames"], s_over["image_frames"]), (30, 31))
        self.assertFalse(s_over["pop_placed"])

        # Inspect generated XML clips: VO clip trimmed while <file><duration> retains full source duration
        root = build_xmeml(plan)
        assert_valid_xmeml(root, check_local_paths_exist=False)
        v2_clips = root.findall("./sequence/media/video/track[2]/clipitem")
        v3_clips = root.findall("./sequence/media/video/track[3]/clipitem")
        a1_clips = root.findall("./sequence/media/audio/track[1]/clipitem")
        a2_clips = root.findall("./sequence/media/audio/track[2]/clipitem")
        a3_clips = root.findall("./sequence/media/audio/track[3]/clipitem")

        # Item 1 A1 clipitem trimmed to 45f ([0,45), in=0, out=45) while <file><duration> keeps full 60f
        a1_1 = a1_clips[0]
        self.assertEqual(
            (int(a1_1.findtext("start")), int(a1_1.findtext("end")), int(a1_1.findtext("in")), int(a1_1.findtext("out")), int(a1_1.findtext("duration"))),
            (0, 45, 0, 45, 45),
        )
        vo_200_file_defs = [
            f for f in root.findall(".//file")
            if f.findtext("name") == "vo_200.mp3" and f.find("duration") is not None
        ]
        self.assertEqual(len(vo_200_file_defs), 1)
        self.assertEqual(int(vo_200_file_defs[0].findtext("duration")), 60)

        # Item 1 V3 & A3 start right after trimmed VO (frame 45) and end at exact V2 end (frame 81)
        self.assertEqual((int(v2_clips[0].findtext("start")), int(v2_clips[0].findtext("end"))), (0, 81))
        self.assertEqual((int(v3_clips[0].findtext("start")), int(v3_clips[0].findtext("end"))), (45, 81))
        self.assertEqual((int(a3_clips[0].findtext("start")), int(a3_clips[0].findtext("end"))), (45, 81))

        # Pop SFX count == N-1 == 7, first Pop starts at Start_Image_2 == 81
        self.assertEqual(len(a2_clips), len(items) - 1)
        self.assertEqual((int(a2_clips[0].findtext("start")), int(a2_clips[0].findtext("end"))), (81, 93))

        # Check non-30fps sequence (24fps -> 12f trim)
        settings_24 = make_base_settings(fps_num=24, fps_den=1)
        plan_24 = compute_timeline_plan(
            [TimelineInputItem("f24", img, vo_200, meme, True, 1.0, True)],
            probes,
            settings_24,
            pop_path=None,
            meme_audio_mode="embedded",
        )
        s24 = plan_24.item_summaries[0]
        self.assertEqual((s24["vo_raw_frames"], s24["vo_trimmed_frames"], s24["vo_frames"]), (48, 12, 36))
        self.assertEqual((s24["meme_frames"], s24["image_frames"]), (24, 60))


class TestXMEML5DTDAndStructuralValidation(unittest.TestCase):
    def _build_sample_xml(self) -> ET.Element:
        settings = make_base_settings(fps_num=30, fps_den=1)
        base = Path("/tmp/virtual_dtd")
        img = base / "still #1.png"
        vo = base / "vo.mp3"
        meme = base / "meme.mp4"
        pop = base / "pop.wav"
        probes = {
            img.resolve(): mock_probe_png(img),
            vo.resolve(): mock_probe_audio(vo, 2.0),
            meme.resolve(): mock_probe_mp4(meme, 1.5, has_audio=True),
            pop.resolve(): mock_probe_audio(pop, 0.8),
        }
        items = [
            TimelineInputItem(
                "item_1",
                img,
                vo,
                meme,
                meme_enabled=True,
                meme_duration_seconds=2.0,
                meme_audio_enabled=True,
            ),
            TimelineInputItem("item_2", img, vo),
        ]
        plan = compute_timeline_plan(
            items, probes, settings, pop_path=pop, meme_audio_mode="embedded"
        )
        return build_xmeml(plan)

    def test_official_dtd_file_loads_and_validates_separately_from_structural(self) -> None:
        self.assertTrue(DEFAULT_DTD_PATH.is_file())
        dtd = parse_xmeml_dtd(DEFAULT_DTD_PATH)
        self.assertIn("xmeml", dtd.elements)
        self.assertIn("stillframe", dtd.elements)
        self.assertNotIn("still", dtd.elements)
        self.assertNotIn("numOutputChannels", dtd.elements)
        self.assertEqual(dtd.elements["channel"].required_sequence, ("index",))
        self.assertTrue(dtd.attributes["xmeml"]["version"].required)

        root = self._build_sample_xml()
        self.assertEqual(validate_xmeml_official_dtd(root), [])
        self.assertEqual(validate_xmeml_structural(root, check_local_paths_exist=False), [])

        # Must NOT emit non-DTD tags <still> or <numOutputChannels>
        self.assertEqual(root.findall(".//still"), [])
        self.assertEqual(root.findall(".//numOutputChannels"), [])

        # Audio section must use DTD-valid <channelcount> and <outputs>
        seq_audio = root.find("./sequence/media/audio")
        self.assertIsNotNone(seq_audio)
        self.assertEqual(seq_audio.findtext("channelcount"), "2")
        self.assertIsNotNone(seq_audio.find("outputs/group/numchannels"))

        # Still PNG clipitems and file/media/video must use <stillframe>TRUE</stillframe>
        v2_clips = root.findall("./sequence/media/video/track[2]/clipitem")
        self.assertEqual(len(v2_clips), 2)
        for ci in v2_clips:
            self.assertEqual(ci.findtext("stillframe"), "TRUE")
        v2_first_file = v2_clips[0].find("file")
        self.assertIsNotNone(v2_first_file)
        self.assertEqual(v2_first_file.findtext("./media/video/stillframe"), "TRUE")

        # Non-still MP4 meme clipitem must NOT have <stillframe>
        v3_clip = root.find("./sequence/media/video/track[3]/clipitem")
        self.assertIsNotNone(v3_clip)
        self.assertIsNone(v3_clip.find("stillframe"))

    def test_official_dtd_rejects_invalid_tags_attributes_and_sequences(self) -> None:
        base_root = self._build_sample_xml()

        # 1. Invalid <still> tag under file/media/video (official DTD catches)
        bad_still = copy.deepcopy(base_root)
        f_vid = bad_still.find("./sequence/media/video/track[2]/clipitem[1]/file/media/video")
        self.assertIsNotNone(f_vid)
        ET.SubElement(f_vid, "still").text = "TRUE"
        self.assertTrue(
            any("still" in err for err in validate_xmeml_official_dtd(bad_still))
        )

        # 2. Invalid <numOutputChannels> tag under sequence/media/audio (official DTD catches)
        bad_audio = copy.deepcopy(base_root)
        seq_audio = bad_audio.find("./sequence/media/audio")
        self.assertIsNotNone(seq_audio)
        ET.SubElement(seq_audio, "numOutputChannels").text = "2"
        self.assertTrue(
            any("numOutputChannels" in err for err in validate_xmeml_official_dtd(bad_audio))
        )

        # 3. Missing #REQUIRED version attribute on <xmeml>
        missing_ver = copy.deepcopy(base_root)
        del missing_ver.attrib["version"]
        self.assertTrue(
            any("version" in err for err in validate_xmeml_official_dtd(missing_ver))
        )

        # 4. Undeclared attribute on <sequence>
        bad_attr = copy.deepcopy(base_root)
        bad_seq = bad_attr.find("sequence")
        self.assertIsNotNone(bad_seq)
        bad_seq.set("nonexistent_attr", "123")
        self.assertTrue(
            any("nonexistent_attr" in err for err in validate_xmeml_official_dtd(bad_attr))
        )

        # 5. Empty <channel/> violates <!ELEMENT channel (index)>
        bad_channel = copy.deepcopy(base_root)
        ch = bad_channel.find("./sequence/media/audio/outputs/group/channel[1]")
        self.assertIsNotNone(ch)
        ch.clear()
        self.assertTrue(
            any("requires child sequence (index)" in err for err in validate_xmeml_official_dtd(bad_channel))
        )

    def test_structural_validator_rejects_broken_links_durations_and_urls(self) -> None:
        base_root = self._build_sample_xml()

        # 1. Broken linkclipref
        bad_link_ref = copy.deepcopy(base_root)
        lk_ref = bad_link_ref.find("./sequence/media/video/track[3]/clipitem[1]/link[2]/linkclipref")
        self.assertIsNotNone(lk_ref)
        lk_ref.text = "clipitem-nonexistent"
        self.assertTrue(
            any("not found" in err for err in validate_xmeml_structural(bad_link_ref))
        )

        # 2. Wrong trackindex in link
        bad_link_idx = copy.deepcopy(base_root)
        lk_t = bad_link_idx.find("./sequence/media/video/track[3]/clipitem[1]/link[2]/trackindex")
        self.assertIsNotNone(lk_t)
        lk_t.text = "5"
        self.assertTrue(
            any("track/clip" in err for err in validate_xmeml_structural(bad_link_idx))
        )

        # 3. Asymmetric link (remove link on A3 side)
        bad_sym = copy.deepcopy(base_root)
        a3_ci = bad_sym.find("./sequence/media/audio/track[3]/clipitem[1]")
        self.assertIsNotNone(a3_ci)
        for lk in list(a3_ci.findall("link")):
            a3_ci.remove(lk)
        self.assertTrue(
            any("Asymmetric link" in err for err in validate_xmeml_structural(bad_sym))
        )

        # 4. Sequence duration shorter than clip end
        bad_dur = copy.deepcopy(base_root)
        seq_dur = bad_dur.find("./sequence/duration")
        self.assertIsNotNone(seq_dur)
        seq_dur.text = "10"
        self.assertTrue(
            any("less than max clip end" in err for err in validate_xmeml_structural(bad_dur))
        )

        # 5. Unencoded '#' in pathurl
        bad_url = copy.deepcopy(base_root)
        pu = bad_url.find(".//file/pathurl")
        self.assertIsNotNone(pu)
        pu.text = "file://localhost/tmp/bad #file.png"
        self.assertTrue(
            any("reserved char" in err for err in validate_xmeml_structural(bad_url))
        )

    def test_missing_media_file_raises_before_xml_generation(self) -> None:
        settings_path = Path("settings.json")
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            pop_real = tmp / "pop.wav"
            pop_real.write_bytes(b"stub")
            manifest_path = tmp / "manifest.json"
            manifest_path.write_text(
                json.dumps(
                    {
                        "pop_audio": str(pop_real),
                        "items": [
                            {
                                "id": "missing_item",
                                "image": str(tmp / "does_not_exist.png"),
                                "voiceover": str(tmp / "does_not_exist.mp3"),
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaises(FileNotFoundError):
                generate_timeline_xml(
                    manifest_path, settings_path, tmp / "Threads_Timeline_Local.xml"
                )


class TestEndToEndFFmpegAndFFprobe(unittest.TestCase):
    def test_generate_assets_and_build_xmeml_end_to_end_and_media_report(self) -> None:
        settings_path = Path("settings.json")
        self.assertTrue(settings_path.exists())

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            assets_dir = tmp / "test_assets"
            manifest_path = tmp / "test_manifest.json"
            xml_out = tmp / "Threads_Timeline_Local.xml"

            generate_all(settings_path, assets_dir, manifest_path, force=True)
            plan = generate_timeline_xml(manifest_path, settings_path, xml_out)

            self.assertTrue(xml_out.exists())
            tree = ET.parse(xml_out)
            root = tree.getroot()
            self.assertEqual(root.tag, "xmeml")
            self.assertEqual(root.get("version"), "5")
            assert_valid_xmeml(root, check_local_paths_exist=True)
            self.assertEqual(len(plan.item_summaries), 6)

            # Check Unicode & special character pathurl encoding in generated XML
            raw_xml_text = xml_out.read_text(encoding="utf-8")
            self.assertIn("thread_03_special%23&amp;char.png", raw_xml_text)
            self.assertNotIn("%26", raw_xml_text)
            pathurls = [el.text or "" for el in root.findall(".//file/pathurl")]
            self.assertTrue(any("%23" in u and "&" in u and "%26" not in u for u in pathurls))
            self.assertTrue(any("b%C3%A0i" in u for u in pathurls))

            # Check Pop SFX (0.8s = 24f) placed ONLY between items (N-1 = 5 clips),
            # starting at exact Start_Image_(i+1), NO Pop after last item (item 6)
            a2_clips = root.findall("./sequence/media/audio/track[2]/clipitem")
            self.assertEqual(len(a2_clips), 5)
            for idx, summary in enumerate(plan.item_summaries):
                if idx < len(plan.item_summaries) - 1:
                    next_summary = plan.item_summaries[idx + 1]
                    self.assertTrue(summary["pop_placed"])
                    self.assertEqual(summary["pop_frames"], 24)
                    self.assertEqual(summary["pop_start_frame"], next_summary["start_frame"])
                    self.assertEqual(summary["pop_end_frame"], next_summary["start_frame"] + 24)
                else:
                    self.assertFalse(summary["pop_placed"])
                    self.assertEqual(summary["pop_frames"], 0)
                    self.assertIsNone(summary["pop_start_frame"])

            # Item 4 (no meme): V2 spans ONLY VO (no extra padding)
            s4 = plan.item_summaries[3]
            self.assertEqual(s4["meme_frames"], 0)
            self.assertEqual(s4["image_frames"], s4["vo_frames"])

            # Item 6 (last item): V2 = VO + 36f meme, NO Pop
            s6 = plan.item_summaries[-1]
            self.assertEqual(s6["meme_frames"], 36)
            self.assertEqual(s6["image_frames"], s6["vo_frames"] + 36)
            self.assertFalse(s6["pop_placed"])

            # Verify Transform Scale=120% & centered applied ONLY to V2 Threads Images (not V3 Memes)
            v2_clips = root.findall("./sequence/media/video/track[2]/clipitem")
            self.assertEqual(len(v2_clips), 6)
            for v2_ci in v2_clips:
                eff = v2_ci.find("./filter/effect")
                self.assertIsNotNone(eff)
                self.assertEqual(eff.findtext("effectid"), "basic")
                params = {p.findtext("parameterid"): p for p in eff.findall("parameter")}
                self.assertEqual(params["scale"].findtext("value"), "120")
                self.assertEqual(params["center"].findtext("./value/horiz"), "0")
                self.assertEqual(params["center"].findtext("./value/vert"), "0")

            # Check bidirectional V3/A3 link symmetry for items 1, 2, 6
            v3_clips = root.findall("./sequence/media/video/track[3]/clipitem")
            a3_clips = root.findall("./sequence/media/audio/track[3]/clipitem")
            self.assertEqual(len(v3_clips), 5)
            self.assertEqual(len(a3_clips), 3)
            for v_ci in v3_clips:
                self.assertIsNone(v_ci.find("filter"))
                links = v_ci.findall("link")
                if v_ci.get("id") in {"clipitem-v3-1", "clipitem-v3-2", "clipitem-v3-6"}:
                    self.assertEqual(len(links), 2)
                else:
                    self.assertEqual(len(links), 0)

            # Media diagnostic report checks disk existence, pathurl, Unicode/space/special flags
            # Default mode automatically extracts 3 trimmed WAVs into derived_audio/Threads_Timeline_Local/
            report = generate_media_report(root)
            self.assertEqual(len(report), 19)  # 6 PNG + 6 MP3 + 3 MP4 + 1 Pop + 3 derived WAVs
            self.assertTrue(all(entry["exists_on_disk"] for entry in report))
            self.assertTrue(any(entry["has_unicode"] for entry in report))
            self.assertTrue(any(entry["has_space"] for entry in report))
            self.assertTrue(any(entry["has_special_chars"] for entry in report))
            formatted = format_media_report(report)
            self.assertIn("MEDIA DIAGNOSTIC REPORT", formatted)
            self.assertIn("SPECIAL(#&)", formatted)

            # Verify V3 MP4 <file> elements omit <media><audio> so embedded MP4 audio cannot play twice
            for v_ci in v3_clips:
                f_el = v_ci.find("file")
                self.assertIsNotNone(f_el)
                if len(list(f_el)) > 0:
                    self.assertIsNone(f_el.find("./media/audio"))

    def test_hollow_pop_default_trailing_vo_silence_and_transform_scope(self) -> None:
        """
        Verify real FFprobe/FFmpeg behavior for:
          - settings.json default_pop_audio (Hollow_Pop_01_50ce5666.wav with attached_pic cover art)
          - attached_pic is ignored so Pop WAV is audio-only (no <media><video>)
          - Pop keeps full duration (2 frames at 30fps, NOT cut to 1 frame)
          - Voiceover with trailing silence preserves full duration (no auto-trim)
          - Transform Basic Motion (Scale=120, Center=0,0) applies ONLY to V2 (NOT V1, V3, V7, A1..A3)
        """
        import subprocess
        from prototype import ClipPlacement, TimelinePlan

        settings_path = Path("settings.json")
        hollow_pop = Path("public/assets/aistudio/Hollow_Pop_01_50ce5666.wav")
        self.assertTrue(hollow_pop.is_file())

        # Probe Hollow Pop: must have audio=True, video=False (attached_pic ignored), 2f at 30fps
        pop_probe = probe_media(hollow_pop)
        self.assertFalse(pop_probe.has_video)
        self.assertTrue(pop_probe.has_audio)
        self.assertEqual(pop_probe.audio_channels, 1)
        rate30 = compute_rate_spec(30, 1)
        self.assertEqual(pop_seconds_to_frames(pop_probe.duration_seconds, rate30), 2)

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            assets_dir = tmp / "test_assets"
            manifest_path = tmp / "test_manifest.json"
            generate_all(settings_path, assets_dir, manifest_path, force=True)

            # Create VO with 1.0s tone + 1.0s trailing silence = 2.0s (60f)
            vo_silence = assets_dir / "vo_trailing_silence.mp3"
            subprocess.run(
                [
                    "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1.0",
                    "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=1.0",
                    "-filter_complex", "[0:a][1:a]concat=n=2:v=0:a=1[out]",
                    "-map", "[out]", "-c:a", "libmp3lame", "-b:a", "192k",
                    str(vo_silence),
                ],
                check=True,
                capture_output=True,
                text=True,
            )

            # Manifest omits pop_audio -> must fall back to settings.json default_pop_audio
            m_data = json.loads(manifest_path.read_text(encoding="utf-8"))
            del m_data["pop_audio"]
            m_data["items"][0]["voiceover"] = "test_assets/vo_trailing_silence.mp3"
            manifest_path.write_text(json.dumps(m_data, indent=2), encoding="utf-8")

            xml_out = tmp / "Default_Pop_Test.xml"
            plan = generate_timeline_xml(manifest_path, settings_path, xml_out)
            root = ET.parse(xml_out).getroot()
            assert_valid_xmeml(root, check_local_paths_exist=True)

            # Trailing silence preserved in raw probe (>= 60f), and 0.50s (15f) tail trimmed because item 0 has Meme
            s0 = plan.item_summaries[0]
            self.assertGreaterEqual(s0["vo_raw_frames"], 60)
            self.assertEqual(s0["vo_trimmed_frames"], 15)
            self.assertEqual(s0["vo_frames"], s0["vo_raw_frames"] - 15)
            self.assertGreaterEqual(s0["vo_frames"], 45)

            # Pop uses Hollow_Pop_01_50ce5666.wav at full 2f (not 1f), N-1 = 5 clips
            a2_clips = root.findall("./sequence/media/audio/track[2]/clipitem")
            self.assertEqual(len(a2_clips), 5)
            for ci in a2_clips:
                self.assertEqual(ci.findtext("name"), hollow_pop.name)
                self.assertEqual(int(ci.findtext("duration")), 2)
                f_el = ci.find("file")
                if f_el is not None and len(list(f_el)) > 0:
                    self.assertIsNone(f_el.find("./media/video"))
                    self.assertEqual(f_el.findtext("./media/audio/channelcount"), "1")

            # Verify V1 (background) & V7 (watermark) do NOT receive Transform 120% when present
            img_probe = probe_media(assets_dir / "thread_04.png")
            bg_plan = TimelinePlan(
                sequence_name="Track_Scope_Test",
                rate=rate30,
                width=1080,
                height=1920,
                audio_sample_rate=48000,
                audio_depth=16,
                audio_channels=2,
                pixel_aspect_ratio="square",
                anamorphic=False,
                field_dominance="none",
                color_depth=24,
                start_timecode="00:00:00:00",
                start_frame=0,
                drop_frame=False,
                video_track_count=7,
                audio_track_count=6,
                keep_empty_tracks=True,
                default_still_duration_frames=3600,
                total_frames=60,
                video_clips=[
                    ClipPlacement("clipitem-v1-1", "bg.png", img_probe.path, "video", 1, 0, 60, 0, 60, img_probe),
                    ClipPlacement("clipitem-v2-1", "thread.png", img_probe.path, "video", 2, 0, 60, 0, 60, img_probe, transform_scale=120.0),
                    ClipPlacement("clipitem-v7-1", "wm.png", img_probe.path, "video", 7, 0, 60, 0, 60, img_probe),
                ],
                audio_clips=[],
            )
            scope_root = build_xmeml(bg_plan)
            assert_valid_xmeml(scope_root, check_local_paths_exist=True)
            v_tracks = scope_root.findall("./sequence/media/video/track")
            self.assertIsNone(v_tracks[0].find("./clipitem/filter"))
            self.assertIsNotNone(v_tracks[1].find("./clipitem/filter"))
            self.assertIsNone(v_tracks[6].find("./clipitem/filter"))


class TestMemeAudioA3AndFallback(unittest.TestCase):
    def test_pure_9_scenarios_embedded_vs_wav_fallback_and_shorter_audio(self) -> None:
        self.assertEqual(VALID_MEME_AUDIO_MODES, ("embedded", "wav_fallback"))
        settings = make_base_settings(fps_num=30, fps_den=1)
        base = Path("/tmp/virtual_a3")
        img = base / "img.png"
        vo = base / "vo.mp3"
        pop = base / "pop.wav"
        m_long = base / "m_long.mp4"
        m_short = base / "m_short.mp4"
        m_silent = base / "m_silent.mp4"
        m_short_aud = base / "m_short_aud.mp4"

        probes = {
            img.resolve(): mock_probe_png(img),
            vo.resolve(): mock_probe_audio(vo, 1.0),
            pop.resolve(): mock_probe_audio(pop, 0.8),
            m_long.resolve(): mock_probe_mp4(m_long, 5.0, has_audio=True),
            m_short.resolve(): mock_probe_mp4(m_short, 1.2, has_audio=True),
            m_silent.resolve(): mock_probe_mp4(m_silent, 2.0, has_audio=False),
            # Video 2.0s, but audio stream ends at 1.0s
            m_short_aud.resolve(): MediaProbe(
                path=m_short_aud.resolve(),
                duration_seconds=2.0,
                has_video=True,
                has_audio=True,
                is_still=False,
                width=1080,
                height=1920,
                video_fps_num=30,
                video_fps_den=1,
                audio_sample_rate=48000,
                audio_channels=2,
                audio_stream_index=1,
                audio_codec="aac",
                audio_duration_seconds=1.0,
                format_name="mov,mp4,m4a,3gp,3g2,mj2",
            ),
        }

        items = [
            TimelineInputItem("it_1_audio_on", img, vo, m_long, True, 2.0, True),       # 60f V3, 60f A3
            TimelineInputItem("it_2_muted", img, vo, m_long, True, 2.0, False),         # 60f V3, 0f A3
            TimelineInputItem("it_3_no_audio", img, vo, m_silent, True, 1.5, True),     # 45f V3, 0f A3
            TimelineInputItem("it_4_short_meme", img, vo, m_short, True, 2.5, True),    # 36f V3, 36f A3
            TimelineInputItem("it_5_short_aud", img, vo, m_short_aud, True, 2.0, True), # 60f V3, 30f A3
        ]

        # Embedded mode
        emb_plan = compute_timeline_plan(
            items, probes, settings, pop_path=pop, meme_audio_mode="embedded"
        )
        emb_root = build_xmeml(emb_plan)
        assert_valid_xmeml(emb_root, check_local_paths_exist=False)
        emb_a3 = emb_root.findall("./sequence/media/audio/track[3]/clipitem")
        self.assertEqual(len(emb_a3), 3)  # only items 1, 4, 5
        self.assertEqual([c.get("id") for c in emb_a3], ["clipitem-a3-1", "clipitem-a3-4", "clipitem-a3-5"])

        # Same file@id as V3 in embedded mode
        emb_v3 = {c.get("id"): c for c in emb_root.findall("./sequence/media/video/track[3]/clipitem")}
        self.assertEqual(emb_a3[0].find("file").get("id"), emb_v3["clipitem-v3-1"].find("file").get("id"))
        self.assertEqual(emb_a3[1].find("file").get("id"), emb_v3["clipitem-v3-4"].find("file").get("id"))
        self.assertEqual(emb_a3[2].find("file").get("id"), emb_v3["clipitem-v3-5"].find("file").get("id"))
        # Item 5: A3 trimmed to source audio 30f while V3 stays 60f
        s5 = emb_plan.item_summaries[4]
        self.assertEqual(s5["meme_frames"], 60)
        self.assertEqual(s5["meme_audio_frames"], 30)
        self.assertEqual(int(emb_a3[2].findtext("start")), int(emb_v3["clipitem-v3-5"].findtext("start")))
        self.assertEqual(int(emb_a3[2].findtext("end")), int(emb_v3["clipitem-v3-5"].findtext("start")) + 30)

        # Fallback mode: independent WAVs, mutually exclusive (never duplicates A3)
        wav1 = base / "derived" / "it_1_60f.wav"
        wav4 = base / "derived" / "it_4_36f.wav"
        wav5 = base / "derived" / "it_5_30f.wav"
        extracted_map = {
            "it_1_audio_on": (wav1.resolve(), mock_probe_audio(wav1, 2.0, 48000)),
            "it_4_short_meme": (wav4.resolve(), mock_probe_audio(wav4, 1.2, 48000)),
            "it_5_short_aud": (wav5.resolve(), mock_probe_audio(wav5, 1.0, 48000)),
        }
        fb_plan = compute_timeline_plan(
            items,
            probes,
            settings,
            pop_path=pop,
            meme_audio_mode="wav_fallback",
            extracted_audio_map=extracted_map,
        )
        fb_root = build_xmeml(fb_plan)
        assert_valid_xmeml(fb_root, check_local_paths_exist=False)
        fb_a3 = fb_root.findall("./sequence/media/audio/track[3]/clipitem")
        fb_v3 = {c.get("id"): c for c in fb_root.findall("./sequence/media/video/track[3]/clipitem")}
        self.assertEqual(len(fb_a3), 3)
        self.assertNotEqual(fb_a3[0].find("file").get("id"), fb_v3["clipitem-v3-1"].find("file").get("id"))
        self.assertNotEqual(fb_a3[1].find("file").get("id"), fb_v3["clipitem-v3-4"].find("file").get("id"))
        self.assertNotEqual(fb_a3[2].find("file").get("id"), fb_v3["clipitem-v3-5"].find("file").get("id"))
        for ci in fb_a3:
            self.assertEqual(ci.findtext("./sourcetrack/mediatype"), "audio")
        # In wav_fallback mode, V3 MP4 <file> definitions omit <media><audio> so MP4 audio cannot play twice
        for v_ci in fb_v3.values():
            f_el = v_ci.find("file")
            if f_el is not None and len(list(f_el)) > 0:
                self.assertIsNone(f_el.find("./media/audio"))

    def test_end_to_end_9_scenarios_embedded_wav_fallback_ffprobe_and_offline_detection(self) -> None:
        import subprocess

        settings_path = Path("settings.json")
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            assets_dir = tmp / "test_assets"
            manifest_path = tmp / "test_manifest.json"
            generate_all(settings_path, assets_dir, manifest_path, force=True)

            # Create an extra MP4 whose video is 2.0s but audio stream is only 1.0s (Scenario 9)
            short_aud_mp4 = assets_dir / "meme_04_video2s_audio1s.mp4"
            subprocess.run(
                [
                    "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                    "-f", "lavfi", "-i", "color=c=#223344:s=1080x1920:r=30:d=2.0",
                    "-f", "lavfi", "-i", "sine=frequency=520:sample_rate=48000:duration=1.0",
                    "-ac", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
                    str(short_aud_mp4),
                ],
                check=True,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            m_data = json.loads(manifest_path.read_text(encoding="utf-8"))
            m_data["items"].append(
                {
                    "id": "item_07_short_audio_stream",
                    "image": "test_assets/thread_06.png",
                    "voiceover": "test_assets/vo_06.mp3",
                    "meme": "test_assets/meme_04_video2s_audio1s.mp4",
                    "meme_enabled": True,
                    "meme_duration_seconds": 2.0,
                    "meme_audio_enabled": True,
                }
            )
            manifest_path.write_text(json.dumps(m_data, indent=2), encoding="utf-8")

            # Record original MP4 sizes & mtimes to ensure fallback never modifies source MP4s
            mp4_stats_before = {
                p.name: (p.stat().st_size, p.stat().st_mtime_ns)
                for p in assets_dir.glob("*.mp4")
            }

            # --- 1) Embedded mode ---
            emb_xml = tmp / "Threads_Timeline_Embedded.xml"
            emb_plan = generate_timeline_xml(
                manifest_path, settings_path, emb_xml, meme_audio_mode="embedded"
            )
            emb_root = ET.parse(emb_xml).getroot()
            assert_valid_xmeml(emb_root, check_local_paths_exist=True)
            emb_diag = diagnose_meme_audio_a3(emb_root, manifest_path=manifest_path, check_disk=True)
            emb_by_id = {d["item_id"]: d for d in emb_diag}
            self.assertEqual(emb_by_id["item_01"]["status"], "A3_ONLINE_EMBEDDED")
            self.assertEqual(emb_by_id["item_02"]["status"], "A3_ONLINE_EMBEDDED")
            self.assertEqual(emb_by_id["item_03"]["status"], "NO_AUDIO_STREAM")
            self.assertEqual(emb_by_id["item_05"]["status"], "MUTED_BY_CONFIG")
            self.assertEqual(emb_by_id["item_06"]["status"], "A3_ONLINE_EMBEDDED")
            self.assertEqual(emb_by_id["item_07_short_audio_stream"]["status"], "A3_ONLINE_EMBEDDED")
            self.assertTrue(emb_by_id["item_01"]["same_file_id_as_v3"])
            self.assertEqual(emb_by_id["item_01"]["a3_sourcetrack_mediatype"], "audio")
            self.assertTrue(emb_by_id["item_01"]["v3_a3_links_valid"])

            # --- 2) WAV fallback mode ---
            fb_xml = tmp / "Threads_Timeline_Fallback.xml"
            derived_dir = tmp / "derived_audio" / "run_1"
            ffprobe_log = tmp / "ffprobe_log.json"
            fb_plan = generate_timeline_xml(
                manifest_path,
                settings_path,
                fb_xml,
                meme_audio_mode="wav_fallback",
                derived_audio_dir=derived_dir,
                ffprobe_log_path=ffprobe_log,
            )
            self.assertTrue(ffprobe_log.is_file())
            log_entries = json.loads(ffprobe_log.read_text(encoding="utf-8"))
            self.assertGreaterEqual(len(log_entries), 1)

            fb_root = ET.parse(fb_xml).getroot()
            assert_valid_xmeml(fb_root, check_local_paths_exist=True)

            # Only items 01 (60f), 02 (36f), 06 (36f), 07 (30f) produce derived WAVs
            # Items 03 (no audio) & 05 (muted) MUST NOT produce any WAV files
            wav_files = sorted(derived_dir.glob("*.wav"))
            self.assertEqual(len(wav_files), 4)
            wav_names = [w.name for w in wav_files]
            self.assertFalse(any("item_03" in n or "item_05" in n for n in wav_names))

            # Probe every extracted WAV via FFprobe for exact duration & PCM format
            wav_probes = {w.name: probe_media(w) for w in wav_files}
            expected_wav_frames = {
                "item_01": 60,
                "item_02": 36,
                "item_06": 36,
                "item_07_short_audio_stream": 30,
            }
            for item_key, exp_frames in expected_wav_frames.items():
                matched = [w for name, w in wav_probes.items() if item_key in name]
                self.assertEqual(len(matched), 1)
                wp = matched[0]
                self.assertEqual(wp.audio_codec, "pcm_s16le")
                self.assertEqual(wp.audio_sample_rate, 48000)
                self.assertEqual(wp.audio_channels, 2)
                actual_frames = seconds_to_frames_floor(wp.duration_seconds, 30, 1)
                # Allow exact frame match (or 1-frame tolerance if AAC priming truncated 1ms)
                self.assertGreaterEqual(actual_frames, exp_frames - 1)
                self.assertLessEqual(actual_frames, exp_frames)

            # Verify A3 is NOT duplicated / never plays twice
            fb_a3_clips = fb_root.findall("./sequence/media/audio/track[3]/clipitem")
            self.assertEqual(len(fb_a3_clips), 4)
            self.assertEqual(len({c.get("id") for c in fb_a3_clips}), 4)

            # Verify A3 ends properly on item 07 (30f <= 60f V3) and matches WAV file on disk
            fb_summaries = {s["id"]: s for s in fb_plan.item_summaries}
            self.assertEqual(fb_summaries["item_01"]["meme_audio_frames"], 60)
            self.assertEqual(fb_summaries["item_02"]["meme_audio_frames"], 36)
            self.assertEqual(fb_summaries["item_03"]["meme_audio_frames"], 0)
            self.assertEqual(fb_summaries["item_05"]["meme_audio_frames"], 0)
            self.assertEqual(fb_summaries["item_06"]["meme_audio_frames"], 36)
            self.assertEqual(fb_summaries["item_07_short_audio_stream"]["meme_frames"], 60)
            self.assertLessEqual(fb_summaries["item_07_short_audio_stream"]["meme_audio_frames"], 31)
            self.assertGreater(fb_summaries["item_07_short_audio_stream"]["meme_audio_frames"], 0)

            # Verify media report & meme audio diagnostic report for wav_fallback
            fb_media_report = generate_media_report(fb_root)
            self.assertTrue(all(e["exists_on_disk"] for e in fb_media_report))
            self.assertTrue(all(e["pathurl"].startswith("file://") for e in fb_media_report))

            fb_diag = diagnose_meme_audio_a3(fb_root, manifest_path=manifest_path, check_disk=True)
            fb_by_id = {d["item_id"]: d for d in fb_diag}
            self.assertEqual(fb_by_id["item_01"]["status"], "A3_ONLINE_WAV_FALLBACK")
            self.assertEqual(fb_by_id["item_02"]["status"], "A3_ONLINE_WAV_FALLBACK")
            self.assertEqual(fb_by_id["item_03"]["status"], "NO_AUDIO_STREAM")
            self.assertEqual(fb_by_id["item_05"]["status"], "MUTED_BY_CONFIG")
            self.assertEqual(fb_by_id["item_06"]["status"], "A3_ONLINE_WAV_FALLBACK")
            self.assertEqual(fb_by_id["item_07_short_audio_stream"]["status"], "A3_ONLINE_WAV_FALLBACK")
            self.assertFalse(fb_by_id["item_01"]["same_file_id_as_v3"])
            self.assertTrue(fb_by_id["item_01"]["a3_file_exists_on_disk"])
            self.assertIn("A3_ONLINE_WAV_FALLBACK", format_meme_audio_report(fb_diag))

            # Verify original MP4 files were NEVER modified
            mp4_stats_after = {
                p.name: (p.stat().st_size, p.stat().st_mtime_ns)
                for p in assets_dir.glob("*.mp4")
            }
            self.assertEqual(mp4_stats_before, mp4_stats_after)

            # Scenario: Deleting a fallback WAV causes diagnose_meme_audio_a3 to report A3_MEDIA_OFFLINE
            wav_files[0].unlink()
            offline_diag = diagnose_meme_audio_a3(fb_root, manifest_path=manifest_path, check_disk=True)
            self.assertEqual(offline_diag[0]["status"], "A3_MEDIA_OFFLINE")
            self.assertFalse(offline_diag[0]["a3_file_exists_on_disk"])

    def test_vo_meme_tail_trim_preserves_source_mp3_and_validates_xml(self) -> None:
        """End-to-end FFmpeg verification that 0.50s VO tail trim modifies XML clips ONLY, never source MP3s."""
        import hashlib
        import subprocess

        settings_path = Path("settings.json")
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            assets_dir = tmp / "test_assets"
            manifest_path = tmp / "test_manifest.json"
            generate_all(settings_path, assets_dir, manifest_path, force=True)

            # Generate a short VO MP3 (< 0.50s = 0.40s) with a meme to verify no-trim guard with real FFprobe
            vo_short_mp3 = assets_dir / "vo_short_040.mp3"
            subprocess.run(
                [
                    "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                    "-f", "lavfi", "-i", "sine=frequency=660:sample_rate=48000:duration=0.40",
                    "-ac", "2", "-c:a", "libmp3lame", "-b:a", "192k",
                    str(vo_short_mp3),
                ],
                check=True,
                capture_output=True,
                text=True,
            )

            custom_manifest = tmp / "custom_manifest.json"
            m_data = json.loads(manifest_path.read_text(encoding="utf-8"))
            custom_data = {
                "pop_audio": m_data["pop_audio"],
                "items": [
                    m_data["items"][0],  # item_01: VO ~2.0s + meme 2.0s -> trims 15f
                    {
                        "id": "item_short_vo_with_meme",
                        "image": m_data["items"][1]["image"],
                        "voiceover": "test_assets/vo_short_040.mp3",
                        "meme": m_data["items"][1]["meme"],
                        "meme_enabled": True,
                        "meme_duration_seconds": 1.2,
                        "meme_audio_enabled": True,
                    },
                    m_data["items"][3],  # item_04: no meme -> 0 trim
                ],
            }
            custom_manifest.write_text(json.dumps(custom_data, indent=2), encoding="utf-8")

            mp3_before = {
                p.name: (p.stat().st_size, p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest())
                for p in assets_dir.glob("*.mp3")
            }

            xml_out = tmp / "VO_Trim_E2E.xml"
            plan = generate_timeline_xml(
                custom_manifest, settings_path, xml_out, meme_audio_mode="embedded"
            )
            root = ET.parse(xml_out).getroot()
            assert_valid_xmeml(root, check_local_paths_exist=True)

            # Verify source MP3 files on disk are completely untouched
            mp3_after = {
                p.name: (p.stat().st_size, p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest())
                for p in assets_dir.glob("*.mp3")
            }
            self.assertEqual(mp3_before, mp3_after)

            s_meme, s_short, s_nomeme = plan.item_summaries
            self.assertEqual(s_meme["vo_trimmed_frames"], 15)
            self.assertEqual(s_meme["vo_frames"], s_meme["vo_raw_frames"] - 15)
            self.assertEqual(s_meme["image_frames"], s_meme["vo_frames"] + s_meme["meme_frames"])
            self.assertEqual(s_meme["pop_start_frame"], s_short["start_frame"])

            self.assertEqual(s_short["vo_trimmed_frames"], 0)
            self.assertEqual(s_short["vo_frames"], s_short["vo_raw_frames"])
            self.assertEqual(s_short["pop_start_frame"], s_nomeme["start_frame"])

            self.assertEqual(s_nomeme["vo_trimmed_frames"], 0)
            self.assertEqual(s_nomeme["vo_frames"], s_nomeme["vo_raw_frames"])
            self.assertFalse(s_nomeme["pop_placed"])


class TestAutoBackgroundV1(unittest.TestCase):
    def _build_content_plan_fixtures(self, fps_num: int = 30, fps_den: int = 1):
        settings = make_base_settings(fps_num=fps_num, fps_den=fps_den)
        settings["background"] = {
            "enabled": False,
            "folder": "background_gameplay",
            "handle_seconds": 10.0,
            "seed": None,
        }
        settings["track_layout"]["video_tracks"]["1"] = "background"

        base = Path("/tmp/virtual_bg_content")
        img1 = base / "thread #1 & ok.png"
        img2 = base / "thread 2.png"
        vo1 = base / "vo1.mp3"
        vo2 = base / "vo2.mp3"
        meme1 = base / "meme1.mp4"
        pop = base / "pop.wav"

        probes = {
            img1.resolve(): mock_probe_png(img1),
            img2.resolve(): mock_probe_png(img2),
            vo1.resolve(): mock_probe_audio(vo1, 2.5),
            vo2.resolve(): mock_probe_audio(vo2, 2.0),
            meme1.resolve(): mock_probe_mp4(meme1, 1.5, has_audio=True),
            pop.resolve(): mock_probe_audio(pop, 0.4),
        }
        items = [
            TimelineInputItem("item_1", img1, vo1, meme1, True, 1.5, True),
            TimelineInputItem("item_2", img2, vo2, None, False, 0.0, False),
        ]
        return settings, items, probes, pop

    def test_handle_frames_across_all_required_fps(self) -> None:
        self.assertEqual(DEFAULT_BACKGROUND_HANDLE_SECONDS, 10.0)
        expected = [
            (24, 1, 240),
            (25, 1, 250),
            (30, 1, 300),
            (30000, 1001, 300),
            (24000, 1001, 240),
            (60, 1, 600),
        ]
        for num, den, exp_h in expected:
            rate = compute_rate_spec(num, den)
            h = background_handle_frames(rate, 10.0)
            self.assertEqual(h, exp_h, f"FPS {num}/{den} expected H={exp_h}, got {h}")

            # Verify exact boundary source length D + 2H across all 6 FPS
            d_frames = 10 * rate.timebase  # ~10s content
            exact_req = d_frames + 2 * h
            exact_seconds = float((exact_req * den) / num) if den == 1 else (exact_req * den) / num + 0.0001
            probe_exact = MediaProbe(
                path=Path(f"/tmp/bg_{num}_{den}.mp4"),
                duration_seconds=exact_seconds if den != 1 else float(exact_req // num),
                has_video=True,
                has_audio=True,
                is_still=False,
                width=1080,
                height=1920,
            )
            src_total = background_source_total_frames(probe_exact, rate)
            self.assertGreaterEqual(src_total, exact_req)

    def test_background_selection_12_scenarios_and_edge_cases(self) -> None:
        rate30 = compute_rate_spec(30, 1)
        d_frames = 150  # 5.0s
        h_frames = background_handle_frames(rate30, 10.0)  # 300f
        self.assertEqual(h_frames, 300)
        req = d_frames + 2 * h_frames  # 750f = 25.0s

        # 7. Non-existent directory
        with self.assertRaises(FileNotFoundError):
            select_background_segment(Path("/tmp/definitely_missing_bg_dir_xyz"), d_frames, rate30)

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)

            # 4. Empty directory
            empty_dir = tmp / "empty"
            empty_dir.mkdir()
            with self.assertRaises(ValueError) as ctx_empty:
                select_background_segment(empty_dir, d_frames, rate30)
            self.assertIn("empty", str(ctx_empty.exception).lower())

            # 3. Video shorter than D + 2H (24.0s = 720f < 750f)
            short_dir = tmp / "short"
            short_dir.mkdir()
            short_vid = short_dir / "too_short.mp4"
            short_vid.write_bytes(b"stub")
            with self.assertRaises(ValueError) as ctx_short:
                select_background_segment(
                    short_dir,
                    d_frames,
                    rate30,
                    probe_fn=lambda p: mock_probe_mp4(p, 24.0, has_audio=True),
                )
            self.assertIn("too_short", str(ctx_short.exception))

            # 5. Corrupt video file (ffprobe raises)
            corrupt_dir = tmp / "corrupt"
            corrupt_dir.mkdir()
            corrupt_vid = corrupt_dir / "corrupt.mp4"
            corrupt_vid.write_bytes(b"not_a_real_mp4")
            with self.assertRaises(ValueError) as ctx_corrupt:
                select_background_segment(corrupt_dir, d_frames, rate30)
            self.assertIn("corrupt", str(ctx_corrupt.exception).lower())

            # 6. Audio file with attached_pic cover art only (no gameplay video)
            audio_pic_dir = tmp / "audio_pic"
            audio_pic_dir.mkdir()
            audio_mp4 = audio_pic_dir / "cover_only.mp4"
            audio_mp4.write_bytes(b"stub")
            with self.assertRaises(ValueError) as ctx_apic:
                select_background_segment(
                    audio_pic_dir,
                    d_frames,
                    rate30,
                    probe_fn=lambda p: MediaProbe(
                        path=p.resolve(),
                        duration_seconds=60.0,
                        has_video=False,  # probe_media filters out attached_pic
                        has_audio=True,
                        is_still=False,
                        format_name="mp4",
                    ),
                )
            self.assertIn("no_gameplay_video_stream", str(ctx_apic.exception))

            # 1 & 8. Single video with EXACT duration D + 2H (750f = 25.0s)
            exact_dir = tmp / "exact"
            exact_dir.mkdir()
            exact_vid = exact_dir / "exact_25s.mp4"
            exact_vid.write_bytes(b"stub")
            sel_exact = select_background_segment(
                exact_dir,
                d_frames,
                rate30,
                seed=123,
                probe_fn=lambda p: mock_probe_mp4(p, 25.0, has_audio=True),
            )
            self.assertEqual(sel_exact.source_path, exact_vid.resolve())
            self.assertEqual(sel_exact.source_total_frames, req)
            self.assertEqual(sel_exact.window_start_frame, 0)
            self.assertEqual(sel_exact.window_end_frame, req)
            self.assertEqual(sel_exact.source_in_frame, h_frames)
            self.assertEqual(sel_exact.source_out_frame, h_frames + d_frames)
            self.assertEqual(sel_exact.handle_before_frames, h_frames)
            self.assertEqual(sel_exact.handle_after_frames, h_frames)

            # 2, 9, 10, 11, 12. Multiple videos (including longer than D+2H, plus short & corrupt skipped),
            # reproducible with seed, window strictly within source bounds, handles >= H
            multi_dir = tmp / "multi"
            multi_dir.mkdir()
            bg_a = multi_dir / "gameplay_a.mp4"
            bg_b = multi_dir / "gameplay_b.mov"
            bg_short = multi_dir / "short_ignored.mp4"
            bg_bad = multi_dir / "bad_ignored.mp4"
            bg_cover = multi_dir / "song_cover.mp3"
            for fp in (bg_a, bg_b, bg_short, bg_bad, bg_cover):
                fp.write_bytes(b"stub")

            def _multi_probe(p: Path) -> MediaProbe:
                if p.name == "gameplay_a.mp4":
                    return mock_probe_mp4(p, 60.0, has_audio=True)  # 1800f
                if p.name == "gameplay_b.mov":
                    return mock_probe_mp4(p, 40.0, has_audio=False)  # 1200f
                if p.name == "short_ignored.mp4":
                    return mock_probe_mp4(p, 15.0, has_audio=True)  # 450f < 750f
                if p.name == "song_cover.mp3":
                    return mock_probe_audio(p, 90.0)
                raise RuntimeError("corrupt stream")

            sel_1 = select_background_segment(
                multi_dir, d_frames, rate30, seed=99, probe_fn=_multi_probe
            )
            sel_2 = select_background_segment(
                multi_dir, d_frames, rate30, seed=99, probe_fn=_multi_probe
            )
            self.assertEqual(sel_1.eligible_count, 2)
            self.assertEqual(sel_1.candidate_count, 5)
            self.assertEqual(sel_1.source_path, sel_2.source_path)
            self.assertEqual(sel_1.window_start_frame, sel_2.window_start_frame)
            self.assertEqual(sel_1.source_in_frame, sel_2.source_in_frame)
            self.assertEqual(sel_1.source_out_frame, sel_2.source_out_frame)
            self.assertGreaterEqual(sel_1.window_start_frame, 0)
            self.assertLessEqual(sel_1.window_end_frame, sel_1.source_total_frames)
            self.assertEqual(sel_1.source_out_frame - sel_1.source_in_frame, d_frames)
            self.assertGreaterEqual(sel_1.handle_before_frames, h_frames)
            self.assertGreaterEqual(sel_1.handle_after_frames, h_frames)
            self.assertEqual(sel_1.seed, 99)

    def test_v1_background_preserves_content_timeline_v1_invariants(self) -> None:
        """
        Verify ALL 12 Timeline & XMEML invariants when Auto Background V1 is active vs OFF:
          - Background OFF keeps V1 completely empty
          - Background ON sets V1 [0, D), duration=D, sequence_duration=D (no 10s padding)
          - V2, V3, A1, A2, A3 clips keep exact same positions, durations, in/out, scale=120%
          - Zero background audio clips emitted; V1 <file> omits <media><audio>
          - No loop, freeze, or speed/filter on V1
          - Works across 24, 25, 30, 29.97, 23.976, 60 FPS
        """
        fps_cases = [
            (24, 1),
            (25, 1),
            (30, 1),
            (30000, 1001),
            (24000, 1001),
            (60, 1),
        ]
        for fps_num, fps_den in fps_cases:
            settings, items, probes, pop = self._build_content_plan_fixtures(fps_num, fps_den)
            # Baseline Content Timeline v1.0 (Background OFF)
            baseline = compute_timeline_plan(
                items, probes, settings, pop_path=pop, meme_audio_mode="embedded"
            )
            base_root = build_xmeml(baseline)
            assert_valid_xmeml(base_root, check_local_paths_exist=False)
            self.assertEqual(len(base_root.findall("./sequence/media/video/track[1]/clipitem")), 0)

            with tempfile.TemporaryDirectory() as tmpdir:
                bg_dir = Path(tmpdir) / "gameplay"
                bg_dir.mkdir()
                bg_file = bg_dir / "gameplay_60s.mp4"
                bg_file.write_bytes(b"stub")

                bg_sel = select_background_segment(
                    bg_dir,
                    content_duration_frames=baseline.total_frames,
                    rate=baseline.rate,
                    handle_seconds=10.0,
                    seed=7,
                    probe_fn=lambda p: mock_probe_mp4(p, 60.0, has_audio=True),
                )
                bg_plan = compute_timeline_plan(
                    items,
                    probes,
                    settings,
                    pop_path=pop,
                    meme_audio_mode="embedded",
                    background_selection=bg_sel,
                )

                # 4. Sequence duration unchanged vs v1.0
                self.assertEqual(bg_plan.total_frames, baseline.total_frames)
                # 6, 7, 8. Audio clips & content video clips (V2/V3) identical
                self.assertEqual(bg_plan.audio_clips, baseline.audio_clips)
                self.assertEqual(bg_plan.item_summaries, baseline.item_summaries)
                base_v2_v3 = [c for c in baseline.video_clips if c.track_index in (2, 3)]
                bg_v2_v3 = [c for c in bg_plan.video_clips if c.track_index in (2, 3)]
                self.assertEqual(bg_v2_v3, base_v2_v3)

                # 1, 2, 3, 5, 9, 10, 11, 12. V1 XML checks
                bg_root = build_xmeml(bg_plan)
                assert_valid_xmeml(bg_root, check_local_paths_exist=False)

                seq_dur = int(bg_root.findtext("./sequence/duration"))
                self.assertEqual(seq_dur, baseline.total_frames)

                v1_clips = bg_root.findall("./sequence/media/video/track[1]/clipitem")
                self.assertEqual(len(v1_clips), 1)
                v1_ci = v1_clips[0]
                self.assertEqual(int(v1_ci.findtext("start")), 0)
                self.assertEqual(int(v1_ci.findtext("end")), baseline.total_frames)
                self.assertEqual(int(v1_ci.findtext("duration")), baseline.total_frames)
                self.assertIsNone(v1_ci.find("filter"))
                self.assertEqual(v1_ci.findall("link"), [])

                v1_in = int(v1_ci.findtext("in"))
                v1_out = int(v1_ci.findtext("out"))
                self.assertEqual(v1_out - v1_in, baseline.total_frames)
                expected_h = background_handle_frames(baseline.rate, 10.0)
                self.assertGreaterEqual(v1_in, expected_h)
                v1_file = v1_ci.find("file")
                self.assertIsNotNone(v1_file)
                v1_file_dur = int(v1_file.findtext("duration"))
                self.assertGreaterEqual(v1_file_dur - v1_out, expected_h)
                self.assertIsNone(v1_file.find("./media/audio"))

                # V2 scale=120% still present
                v2_clips = bg_root.findall("./sequence/media/video/track[2]/clipitem")
                self.assertEqual(len(v2_clips), 2)
                for v2_ci in v2_clips:
                    self.assertEqual(
                        v2_ci.findtext("./filter/effect/parameter[parameterid='scale']/value"),
                        "120",
                    )

                # Report dict & text contain all required metrics
                info = background_selection_to_dict(bg_plan)
                self.assertIsNotNone(info)
                self.assertEqual(info["sequence_duration_frames"], baseline.total_frames)
                self.assertEqual(info["background_timeline_duration_frames"], baseline.total_frames)
                self.assertEqual(info["seed"], 7)
                rep = format_background_report(bg_plan)
                self.assertIn("BACKGROUND SELECTION REPORT", rep)
                self.assertIn("gameplay_60s.mp4", rep)

    def test_end_to_end_ffmpeg_auto_background_with_attached_pic_corrupt_short_and_untouched_media(self) -> None:
        """
        Real FFmpeg + FFprobe end-to-end test:
          - Folder contains: real audio+attached_pic MP4/MP3 (must be rejected),
            corrupt MP4 (must be skipped/rejected), too-short MP4 (must be rejected),
            and valid gameplay MP4 >= D + 2H WITH audio stream (must be selected, audio muted/omitted).
          - Special chars in content paths (#&) and VO 0.50s trim remain valid.
          - Background OFF preserves empty V1; Background ON matches D, keeps handles >= H,
            leaves source media SHA-256 untouched, and passes full XMEML validation.
        """
        import hashlib
        import subprocess
        from generate_test_assets import make_mp4_meme

        settings_path = Path("settings.json")
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            assets_dir = tmp / "test_assets"
            manifest_path = tmp / "test_manifest.json"
            generate_all(settings_path, assets_dir, manifest_path, force=True)

            # Use 2 items (~5-6s = ~160f) so a 30.0s (900f) gameplay video cleanly exceeds D + 2*300f (~760f)
            m_data = json.loads(manifest_path.read_text(encoding="utf-8"))
            short_manifest = tmp / "short_manifest.json"
            short_manifest.write_text(
                json.dumps(
                    {
                        "pop_audio": m_data["pop_audio"],
                        "items": [m_data["items"][2], m_data["items"][3]],  # #& item + no-meme item
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )

            # 1) Background OFF baseline run
            xml_off = tmp / "Timeline_BG_OFF.xml"
            plan_off = generate_timeline_xml(
                short_manifest, settings_path, xml_off, background_enabled=False
            )
            root_off = ET.parse(xml_off).getroot()
            assert_valid_xmeml(root_off, check_local_paths_exist=True)
            self.assertIsNone(plan_off.background_selection)
            self.assertEqual(len(root_off.findall("./sequence/media/video/track[1]/clipitem")), 0)

            # Prepare real mixed background folder
            bg_dir = tmp / "bg_pool"
            bg_dir.mkdir()

            # (a) Audio file with attached_pic cover art inside .mp4 container (no gameplay video!)
            cover_mp4 = bg_dir / "audio_with_cover.mp4"
            subprocess.run(
                [
                    "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=35.0",
                    "-i", str(assets_dir / "thread_04.png"),
                    "-map", "0:a", "-map", "1:v",
                    "-c:a", "aac", "-c:v", "mjpeg", "-disposition:v:0", "attached_pic",
                    str(cover_mp4),
                ],
                check=True, capture_output=True, text=True,
            )
            self.assertFalse(probe_media(cover_mp4).has_video)

            # (b) Corrupt .mp4
            (bg_dir / "broken_clip.mp4").write_bytes(b"corrupt_header_bytes")

            # (c) Too-short real MP4 (4.0s < D + 20s)
            make_mp4_meme(
                bg_dir / "too_short_4s.mp4", 1080, 1920, "30", 4.0,
                "#333333", "SHORT", None, True, 300, 48000, 2,
            )

            # (d) Valid long gameplay MP4 (32.0s = 960f > D(~140f) + 600f) WITH audio stream
            valid_bg = bg_dir / "valid_gameplay & 100%.mp4"
            make_mp4_meme(
                valid_bg, 1080, 1920, "30", 32.0,
                "#112233", "VALID GAMEPLAY", None, True, 220, 48000, 2,
            )

            source_stats_before = {
                p.name: (p.stat().st_size, p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest())
                for p in [*assets_dir.iterdir(), valid_bg] if p.is_file()
            }

            # 2) Background ON run via settings override / CLI params
            xml_on = tmp / "Timeline_BG_ON.xml"
            plan_on = generate_timeline_xml(
                short_manifest,
                settings_path,
                xml_on,
                background_enabled=True,
                background_dir=bg_dir,
                background_handle_seconds=10.0,
                background_seed=2026,
            )
            root_on = ET.parse(xml_on).getroot()
            assert_valid_xmeml(root_on, check_local_paths_exist=True)

            # Source media untouched on disk
            source_stats_after = {
                p.name: (p.stat().st_size, p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest())
                for p in [*assets_dir.iterdir(), valid_bg] if p.is_file()
            }
            self.assertEqual(source_stats_before, source_stats_after)

            # Content timeline invariants vs Background OFF
            self.assertEqual(plan_on.total_frames, plan_off.total_frames)
            self.assertEqual(plan_on.item_summaries, plan_off.item_summaries)
            self.assertEqual(int(root_on.findtext("./sequence/duration")), plan_off.total_frames)

            # Background selection picked ONLY valid_bg, handles >= 300f before & after, V1 [0, D)
            self.assertIsNotNone(plan_on.background_selection)
            sel = plan_on.background_selection
            self.assertEqual(sel.source_path, valid_bg.resolve())
            self.assertEqual(sel.eligible_count, 1)
            self.assertEqual(sel.candidate_count, 4)
            self.assertGreaterEqual(sel.handle_before_frames, 300)
            self.assertGreaterEqual(sel.handle_after_frames, 300)

            v1_clips = root_on.findall("./sequence/media/video/track[1]/clipitem")
            self.assertEqual(len(v1_clips), 1)
            v1_ci = v1_clips[0]
            self.assertEqual(int(v1_ci.findtext("start")), 0)
            self.assertEqual(int(v1_ci.findtext("end")), plan_off.total_frames)
            self.assertEqual(int(v1_ci.findtext("duration")), plan_off.total_frames)
            self.assertEqual(int(v1_ci.findtext("in")), sel.source_in_frame)
            self.assertEqual(int(v1_ci.findtext("out")), sel.source_out_frame)
            v1_file = v1_ci.find("file")
            self.assertIsNotNone(v1_file)
            self.assertIsNone(v1_file.find("./media/audio"))
            self.assertGreaterEqual(int(v1_file.findtext("duration")), sel.source_out_frame + 300)

            # No audio clip references valid_bg
            for a_ci in root_on.findall("./sequence/media/audio/track/clipitem"):
                self.assertNotEqual(a_ci.findtext("name"), valid_bg.name)


class TestMusicLibraryAndA6(unittest.TestCase):
    def _build_content_and_bg_fixtures(self, fps_num: int = 30, fps_den: int = 1):
        settings = make_base_settings(fps_num=fps_num, fps_den=fps_den)
        settings["background"] = {
            "enabled": False,
            "folder": "background_gameplay",
            "handle_seconds": 10.0,
            "seed": None,
        }
        settings["music"] = {
            "enabled": False,
            "library_folder": "Music_Library",
            "category": None,
            "song": None,
            "selection_mode": "manual",
            "seed": None,
            "gain_db": 0.0,
        }
        settings["track_layout"]["video_tracks"]["1"] = "background"
        settings["track_layout"]["audio_tracks"]["6"] = "music"

        base = Path("/tmp/virtual_music_content")
        img1 = base / "thread #1 & ok.png"
        img2 = base / "thread 2.png"
        vo1 = base / "vo1.mp3"
        vo2 = base / "vo2.mp3"
        meme1 = base / "meme1.mp4"
        pop = base / "pop.wav"

        probes = {
            img1.resolve(): mock_probe_png(img1),
            img2.resolve(): mock_probe_png(img2),
            vo1.resolve(): mock_probe_audio(vo1, 2.5),
            vo2.resolve(): mock_probe_audio(vo2, 2.0),
            meme1.resolve(): mock_probe_mp4(meme1, 1.5, has_audio=True),
            pop.resolve(): mock_probe_audio(pop, 0.4),
        }
        items = [
            TimelineInputItem("item_1", img1, vo1, meme1, True, 1.5, True),
            TimelineInputItem("item_2", img2, vo2, None, False, 0.0, False),
        ]
        return settings, items, probes, pop

    # ---- Section A: Music Library Discovery ----

    def test_music_library_discovery_dynamic_nested_hidden_corrupt_and_attached_pic(self) -> None:
        self.assertEqual(VALID_MUSIC_SELECTION_MODES, ("manual", "random"))
        rate30 = compute_rate_spec(30, 1)

        with self.assertRaises(FileNotFoundError):
            discover_music_categories(Path("/tmp/definitely_missing_music_lib_xyz"))

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)

            # Root path pointing to file raises NotADirectoryError
            not_dir = tmp / "not_a_dir.txt"
            not_dir.write_text("x", encoding="utf-8")
            with self.assertRaises(NotADirectoryError):
                discover_music_categories(not_dir)

            # Empty library has 0 categories
            empty_lib = tmp / "empty_lib"
            empty_lib.mkdir()
            self.assertEqual(discover_music_categories(empty_lib), [])

            lib = tmp / "Music_Library"
            lib.mkdir()
            # Hidden dirs & stray files at root are NOT categories
            (lib / ".hidden_cat").mkdir()
            (lib / "README.txt").write_text("ignored", encoding="utf-8")

            # Dynamic arbitrary & Vietnamese/special-char categories
            cat_vn = lib / "Chủ đề Kịch tính & Hài #1"
            cat_ambient = lib / "ambient"
            cat_empty = lib / "Empty_Category"
            (cat_vn / "nested" / "sub").mkdir(parents=True)
            cat_ambient.mkdir()
            cat_empty.mkdir()

            # Nested valid track, non-audio PNG, odd-extension audio (.dat), hidden file, corrupt file, attached_pic mp3
            t_nested = cat_vn / "nested" / "sub" / "nhạc nền #1 & test.mp3"
            t_odd_ext = cat_vn / "audio_no_ext_hint.dat"
            t_cover_mp3 = cat_vn / "cover_art_track.mp3"
            t_png = cat_vn / "cover.png"
            t_corrupt = cat_vn / "broken.mp3"
            t_hidden = cat_vn / ".DS_Store"
            t_amb = cat_ambient / "chill_loop.wav"

            for fp in (t_nested, t_odd_ext, t_cover_mp3, t_png, t_corrupt, t_hidden, t_amb):
                fp.write_bytes(b"stub")

            def _stub_probe(p: Path) -> MediaProbe:
                if p.name == "nhạc nền #1 & test.mp3":
                    return mock_probe_audio(p, 25.0)
                if p.name == "audio_no_ext_hint.dat":
                    # FFprobe identifies real audio even without .mp3/.wav suffix
                    return MediaProbe(
                        path=p.resolve(),
                        duration_seconds=18.0,
                        has_video=False,
                        has_audio=True,
                        is_still=False,
                        audio_sample_rate=44100,
                        audio_channels=2,
                        audio_codec="aac",
                        audio_duration_seconds=18.0,
                        format_name="aac",
                    )
                if p.name == "cover_art_track.mp3":
                    # attached_pic filtered out by probe_media -> has_video=False, has_audio=True
                    return MediaProbe(
                        path=p.resolve(),
                        duration_seconds=30.0,
                        has_video=False,
                        has_audio=True,
                        is_still=False,
                        audio_sample_rate=44100,
                        audio_channels=2,
                        audio_codec="mp3",
                        audio_duration_seconds=30.0,
                        format_name="mp3",
                    )
                if p.name == "cover.png":
                    return mock_probe_png(p)
                if p.name == "chill_loop.wav":
                    return mock_probe_audio(p, 40.0)
                raise RuntimeError("corrupt bitstream")

            cats = discover_music_categories(lib)
            self.assertEqual(
                [c.name for c in cats],
                ["ambient", "Chủ đề Kịch tính & Hài #1", "Empty_Category"],
            )

            scan_vn = scan_music_category(
                cat_vn, required_frames=600, rate=rate30, probe_fn=_stub_probe
            )
            # Hidden .DS_Store skipped; 5 non-hidden files scanned
            self.assertEqual(len(scan_vn.tracks), 5)
            self.assertEqual(scan_vn.valid_count, 3)       # nested mp3 (25s), .dat (18s), cover_art (30s)
            self.assertEqual(scan_vn.eligible_count, 2)    # >= 20.0s (600f): 25s and 30s
            self.assertEqual(scan_vn.too_short_count, 1)   # 18s < 20s
            self.assertEqual(scan_vn.invalid_count, 2)     # corrupt.mp3 + cover.png (no_audio_stream)

            by_rel = {t.relative_path: t for t in scan_vn.tracks}
            self.assertTrue(by_rel["nested/sub/nhạc nền #1 & test.mp3"].valid)
            self.assertTrue(by_rel["nested/sub/nhạc nền #1 & test.mp3"].eligible_for_duration)
            self.assertTrue(by_rel["audio_no_ext_hint.dat"].valid)
            self.assertFalse(by_rel["audio_no_ext_hint.dat"].eligible_for_duration)
            self.assertIn("too_short", by_rel["audio_no_ext_hint.dat"].rejection_reason or "")
            self.assertEqual(by_rel["cover.png"].rejection_reason, "no_audio_stream")
            self.assertIn("corrupt", by_rel["broken.mp3"].rejection_reason or "")

            lib_scan = scan_music_library(
                lib, category=None, required_frames=600, rate=rate30, probe_fn=_stub_probe
            )
            self.assertEqual(lib_scan["categories"], ["ambient", "Chủ đề Kịch tính & Hài #1", "Empty_Category"])
            self.assertEqual(len(lib_scan["scanned"]), 3)
            with self.assertRaises(ValueError):
                scan_music_library(lib, category="Missing_Cat", probe_fn=_stub_probe)

    # ---- Section B: Music Selection Logic ----

    def test_music_selection_manual_random_seed_errors_and_no_category_fallback(self) -> None:
        rate30 = compute_rate_spec(30, 1)
        d_frames = 600  # 20.0s at 30fps

        with tempfile.TemporaryDirectory() as tmpdir:
            lib = Path(tmpdir) / "Music_Library"
            cat_a = lib / "Action"
            cat_b = lib / "LoFi"
            cat_empty = lib / "Empty"
            (cat_a / "sub1").mkdir(parents=True)
            (cat_a / "sub2").mkdir(parents=True)
            cat_b.mkdir(parents=True)
            cat_empty.mkdir(parents=True)

            # Empty library error when selecting
            lib_no_cats = Path(tmpdir) / "No_Cats"
            lib_no_cats.mkdir()
            with self.assertRaises(ValueError):
                select_music_track(lib_no_cats, "Action", d_frames, rate30)

            s_long_1 = cat_a / "long_25s.mp3"
            s_long_2 = cat_a / "exact_20s.wav"
            s_short = cat_a / "short_12s.mp3"
            s_dup_1 = cat_a / "sub1" / "dup.mp3"
            s_dup_2 = cat_a / "sub2" / "dup.mp3"
            s_bad = cat_a / "corrupt.mp3"
            s_other_cat = cat_b / "lofi_45s.mp3"
            s_b_short = cat_b / "short_only.mp3"

            for fp in (s_long_1, s_long_2, s_short, s_dup_1, s_dup_2, s_bad, s_other_cat):
                fp.write_bytes(b"stub")

            def _probe(p: Path) -> MediaProbe:
                if p.name == "long_25s.mp3":
                    return mock_probe_audio(p, 25.0)
                if p.name == "exact_20s.wav":
                    return mock_probe_audio(p, 20.0)
                if p.name == "short_12s.mp3":
                    return mock_probe_audio(p, 12.0)
                if p.name == "dup.mp3":
                    return mock_probe_audio(p, 30.0)
                if p.name == "lofi_45s.mp3":
                    return mock_probe_audio(p, 45.0)
                raise RuntimeError("corrupt track")

            # 1. Manual valid exact-boundary & longer selection
            sel_ok = select_music_track(
                lib, "Action", d_frames, rate30, selection_mode="manual", song="exact_20s.wav", probe_fn=_probe
            )
            self.assertEqual(sel_ok.source_path, s_long_2.resolve())
            self.assertEqual((sel_ok.source_in_frame, sel_ok.source_out_frame), (0, d_frames))
            self.assertEqual(sel_ok.gain_db, 0.0)
            self.assertIsNone(sel_ok.seed)

            # 2. Ambiguous basename across nested subdirs fails cleanly, relative path succeeds
            with self.assertRaises(ValueError) as ctx_ambig:
                select_music_track(
                    lib, "Action", d_frames, rate30, selection_mode="manual", song="dup.mp3", probe_fn=_probe
                )
            self.assertIn("Ambiguous", str(ctx_ambig.exception))
            sel_rel = select_music_track(
                lib, "Action", d_frames, rate30, selection_mode="manual", song="sub2/dup.mp3", probe_fn=_probe
            )
            self.assertEqual(sel_rel.source_path, s_dup_2.resolve())

            # 3. Manual too-short fails clearly with actual + required durations (NO looping)
            with self.assertRaises(ValueError) as ctx_short:
                select_music_track(
                    lib, "Action", d_frames, rate30, selection_mode="manual", song="short_12s.mp3", probe_fn=_probe
                )
            msg_short = str(ctx_short.exception)
            self.assertIn("short_12s.mp3", msg_short)
            self.assertIn("12.000s", msg_short)
            self.assertIn("20.000s", msg_short)

            # 4. Manual missing file / corrupt file / empty category / missing category / cross-category file
            with self.assertRaises(FileNotFoundError):
                select_music_track(
                    lib, "Action", d_frames, rate30, selection_mode="manual", song="missing.mp3", probe_fn=_probe
                )
            with self.assertRaises(ValueError):
                select_music_track(
                    lib, "Action", d_frames, rate30, selection_mode="manual", song="corrupt.mp3", probe_fn=_probe
                )
            with self.assertRaises(ValueError):
                select_music_track(
                    lib, "Empty", d_frames, rate30, selection_mode="random", probe_fn=_probe
                )
            with self.assertRaises(ValueError):
                select_music_track(
                    lib, "NonExistentCategory", d_frames, rate30, selection_mode="random", probe_fn=_probe
                )
            with self.assertRaises(ValueError) as ctx_outside:
                select_music_track(
                    lib,
                    "Action",
                    d_frames,
                    rate30,
                    selection_mode="manual",
                    song=str(s_other_cat),
                    probe_fn=_probe,
                )
            self.assertIn("outside chosen category", str(ctx_outside.exception))

            # 5. Random mode chooses ONLY valid & eligible (>= D) tracks inside chosen category, reproducible by seed
            eligible_action_paths = {
                s_long_1.resolve(),
                s_long_2.resolve(),
                s_dup_1.resolve(),
                s_dup_2.resolve(),
            }
            rand_1 = select_music_track(
                lib, "Action", d_frames, rate30, selection_mode="random", seed=42, gain_db=-12.5, probe_fn=_probe
            )
            rand_2 = select_music_track(
                lib, "Action", d_frames, rate30, selection_mode="random", seed=42, gain_db=-12.5, probe_fn=_probe
            )
            self.assertEqual(rand_1.source_path, rand_2.source_path)
            self.assertIn(rand_1.source_path, eligible_action_paths)
            self.assertNotEqual(rand_1.source_path, s_other_cat.resolve())
            self.assertEqual(rand_1.category_eligible_count, 4)
            self.assertEqual(rand_1.category_valid_count, 5)
            self.assertEqual(rand_1.category_total_files, 6)
            self.assertEqual(rand_1.gain_db, -12.5)

            # 6. Random fails cleanly without silently switching categories when chosen category has only too-short songs
            cat_only_short = lib / "TooShortCat"
            cat_only_short.mkdir()
            s_b_short = cat_only_short / "tiny_5s.mp3"
            s_b_short.write_bytes(b"stub")
            with self.assertRaises(ValueError) as ctx_no_elig:
                select_music_track(
                    lib,
                    "TooShortCat",
                    d_frames,
                    rate30,
                    selection_mode="random",
                    probe_fn=lambda p: mock_probe_audio(p, 5.0),
                )
            self.assertIn("TooShortCat", str(ctx_no_elig.exception))
            self.assertIn("too_short=1", str(ctx_no_elig.exception))

            # 7. Invalid mode & out-of-range gain_db validation
            with self.assertRaises(ValueError):
                select_music_track(lib, "Action", d_frames, rate30, selection_mode="invalid_mode", probe_fn=_probe)
            with self.assertRaises(ValueError):
                select_music_track(lib, "Action", d_frames, rate30, selection_mode="random", gain_db=25.0, probe_fn=_probe)
            with self.assertRaises(ValueError):
                select_music_track(lib, "Action", d_frames, rate30, selection_mode="random", gain_db=-120.0, probe_fn=_probe)

    # ---- Section C + D: A6 Invariants Across Modes, Background V1 Combo & 6 FPS ----

    def test_a6_music_preserves_content_and_v1_invariants_across_6_fps_and_gain_filter(self) -> None:
        fps_cases = [
            (24, 1),
            (25, 1),
            (30, 1),
            (30000, 1001),
            (24000, 1001),
            (60, 1),
        ]
        for fps_num, fps_den in fps_cases:
            settings, items, probes, pop = self._build_content_and_bg_fixtures(fps_num, fps_den)
            baseline = compute_timeline_plan(
                items, probes, settings, pop_path=pop, meme_audio_mode="embedded"
            )
            base_root = build_xmeml(baseline)
            assert_valid_xmeml(base_root, check_local_paths_exist=False)
            self.assertEqual(len(base_root.findall("./sequence/media/audio/track[6]/clipitem")), 0)

            with tempfile.TemporaryDirectory() as tmpdir:
                tmp = Path(tmpdir)
                bg_dir = tmp / "bg"
                bg_dir.mkdir()
                (bg_dir / "gameplay.mp4").write_bytes(b"stub")

                lib = tmp / "Music_Library"
                cat = lib / "Game & Synth"
                cat.mkdir(parents=True)
                track_file = cat / "theme_30s.mp3"
                track_file.write_bytes(b"stub")

                # Verify conservative rational FPS duration floor for music
                rate = baseline.rate
                m_probe = mock_probe_audio(track_file, 30.0)
                m_frames = music_source_total_frames(m_probe, rate)
                self.assertGreater(m_frames, baseline.total_frames)

                bg_sel = select_background_segment(
                    bg_dir,
                    content_duration_frames=baseline.total_frames,
                    rate=rate,
                    handle_seconds=10.0,
                    seed=11,
                    probe_fn=lambda p: mock_probe_mp4(p, 40.0, has_audio=True),
                )

                for gain_db in (0.0, -14.0):
                    m_sel = select_music_track(
                        lib,
                        "Game & Synth",
                        sequence_duration_frames=baseline.total_frames,
                        rate=rate,
                        selection_mode="manual",
                        song="theme_30s.mp3",
                        gain_db=gain_db,
                        probe_fn=lambda p: mock_probe_audio(p, 30.0),
                    )

                    # Case 1: Content + Music (no Background V1) & Case 2: Content + V1 Background + Music A6
                    plan_combo = compute_timeline_plan(
                        items,
                        probes,
                        settings,
                        pop_path=pop,
                        meme_audio_mode="embedded",
                        background_selection=bg_sel,
                        music_selection=m_sel,
                    )

                    self.assertEqual(plan_combo.total_frames, baseline.total_frames)
                    self.assertEqual(plan_combo.item_summaries, baseline.item_summaries)
                    self.assertEqual(
                        [c for c in plan_combo.video_clips if c.track_index in (2, 3)],
                        [c for c in baseline.video_clips if c.track_index in (2, 3)],
                    )
                    self.assertEqual(
                        [c for c in plan_combo.audio_clips if c.track_index in (1, 2, 3)],
                        [c for c in baseline.audio_clips if c.track_index in (1, 2, 3)],
                    )

                    root = build_xmeml(plan_combo)
                    assert_valid_xmeml(root, check_local_paths_exist=False)

                    # Sequence duration unchanged
                    self.assertEqual(int(root.findtext("./sequence/duration")), baseline.total_frames)
                    # A4, A5 still empty
                    self.assertEqual(len(root.findall("./sequence/media/audio/track[4]/clipitem")), 0)
                    self.assertEqual(len(root.findall("./sequence/media/audio/track[5]/clipitem")), 0)

                    # A6 has exactly 1 clipitem [0, D), in=0, out=D, duration=D, unlinked, audio-only <file>
                    a6_clips = root.findall("./sequence/media/audio/track[6]/clipitem")
                    self.assertEqual(len(a6_clips), 1)
                    a6_ci = a6_clips[0]
                    self.assertEqual(int(a6_ci.findtext("start")), 0)
                    self.assertEqual(int(a6_ci.findtext("end")), baseline.total_frames)
                    self.assertEqual(int(a6_ci.findtext("in")), 0)
                    self.assertEqual(int(a6_ci.findtext("out")), baseline.total_frames)
                    self.assertEqual(int(a6_ci.findtext("duration")), baseline.total_frames)
                    self.assertEqual(a6_ci.findall("link"), [])
                    self.assertEqual(a6_ci.findtext("./sourcetrack/mediatype"), "audio")
                    a6_file = a6_ci.find("file")
                    self.assertIsNotNone(a6_file)
                    self.assertIsNone(a6_file.find("./media/video"))
                    self.assertIsNotNone(a6_file.find("./media/audio"))

                    # Gain filter check
                    if gain_db == 0.0:
                        self.assertIsNone(a6_ci.find("filter"))
                    else:
                        eff = a6_ci.find("./filter/effect")
                        self.assertIsNotNone(eff)
                        self.assertEqual(eff.findtext("effectid"), "audiolevels")
                        lvl_val = float(eff.findtext("./parameter[parameterid='level']/value"))
                        self.assertAlmostEqual(lvl_val, 10.0 ** (gain_db / 20.0), places=5)

                    # Report serialization check
                    m_dict = music_selection_to_dict(plan_combo)
                    self.assertIsNotNone(m_dict)
                    self.assertEqual(m_dict["music_duration_frames"], baseline.total_frames)
                    self.assertEqual(m_dict["gain_filter_emitted"], gain_db != 0.0)
                    self.assertIn("MUSIC A6 SELECTION REPORT", format_music_report(plan_combo))

                # Track collision guard: setting music on A1 collides cleanly
                bad_settings = copy.deepcopy(settings)
                bad_settings["track_layout"]["audio_tracks"]["1"] = "music"
                bad_settings["track_layout"]["audio_tracks"]["6"] = "empty"
                with self.assertRaises(ValueError):
                    attach_music_to_plan(
                        copy.deepcopy(baseline),
                        select_music_track(
                            lib, "Game & Synth", baseline.total_frames, baseline.rate,
                            selection_mode="manual", song="theme_30s.mp3",
                            probe_fn=lambda p: mock_probe_audio(p, 30.0),
                        ),
                        bad_settings,
                    )

    # ---- Section E: Real FFmpeg + FFprobe E2E Across Formats & Source Immutability ----

    def test_end_to_end_ffmpeg_music_library_formats_attached_pic_and_immutability(self) -> None:
        """
        Real FFmpeg + FFprobe end-to-end verification:
          - Generates real audio formats (.mp3, .wav, .m4a, .aac, .flac, .ogg),
            an .mp3 with attached_pic cover art, a corrupt .mp3, and a video-only .mp4.
          - Tests Vietnamese/spaces/'#'/'&' category & filename folders.
          - Verifies Content + Music (no BG) and Content + Background V1 + Music A6
            preserve V1, V2 (scale=120%), V3, A1 (with 0.50s VO tail trim), A2, A3 identically.
          - Verifies full XML validation (DTD + structural + path existence), CLI flags
            (--music-file + --music-random conflict, --music-scan), media report, and SHA-256 immutability.
        """
        import hashlib
        import subprocess
        from generate_test_assets import make_mp4_meme

        settings_path = Path("settings.json")
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            assets_dir = tmp / "test_assets"
            manifest_path = tmp / "test_manifest.json"
            generate_all(settings_path, assets_dir, manifest_path, force=True)

            # Use 2 items (~5s = ~150f) so 12s music tracks >= D and 30s gameplay >= D + 20s
            m_data = json.loads(manifest_path.read_text(encoding="utf-8"))
            short_manifest = tmp / "short_manifest.json"
            short_manifest.write_text(
                json.dumps(
                    {
                        "pop_audio": m_data["pop_audio"],
                        "items": [m_data["items"][0], m_data["items"][3]],  # item with meme (trimmed VO) + item without meme
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )

            # Background gameplay pool
            bg_dir = tmp / "bg_pool"
            bg_dir.mkdir()
            bg_vid = bg_dir / "gameplay_30s.mp4"
            make_mp4_meme(
                bg_vid, 1080, 1920, "30", 30.0,
                "#112233", "GAMEPLAY", None, True, 220, 48000, 2,
            )

            # Real Music Library with multi-format & special-char tracks
            lib_dir = tmp / "Music_Library"
            cat_special = lib_dir / "Hài & Kịch #1"
            cat_formats = lib_dir / "MultiFormat"
            cat_special.mkdir(parents=True)
            cat_formats.mkdir(parents=True)

            # 1) Real MP3 with attached_pic cover art + special chars in name (10s >= ~5s D)
            mp3_cover = cat_special / "nhạc nền #1 & test.mp3"
            subprocess.run(
                [
                    "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                    "-f", "lavfi", "-i", "sine=frequency=330:sample_rate=44100:duration=10.0",
                    "-i", str(assets_dir / "thread_04.png"),
                    "-map", "0:a", "-map", "1:v",
                    "-c:a", "libmp3lame", "-b:a", "192k",
                    "-c:v", "mjpeg", "-disposition:v:0", "attached_pic",
                    str(mp3_cover),
                ],
                check=True, capture_output=True, text=True,
            )
            cover_probe = probe_media(mp3_cover)
            self.assertTrue(cover_probe.has_audio)
            self.assertFalse(cover_probe.has_video)

            # 2) Corrupt .mp3 and video-only .mp4 inside same category
            (cat_special / "broken_song.mp3").write_bytes(b"corrupt_mp3_data")
            vid_only = cat_special / "silent_video.mp4"
            make_mp4_meme(
                vid_only, 640, 480, "30", 12.0,
                "#444444", "SILENT", None, False, 0, 48000, 2,
            )

            # 3) Too-short real WAV (1.0s < D)
            short_wav = cat_special / "too_short_1s.wav"
            subprocess.run(
                [
                    "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                    "-f", "lavfi", "-i", "sine=frequency=500:sample_rate=48000:duration=1.0",
                    "-ac", "2", "-c:a", "pcm_s16le", str(short_wav),
                ],
                check=True, capture_output=True, text=True,
            )

            # 4) Multiple formats (.wav, .m4a, .aac, .flac, .ogg) of 10s each in MultiFormat/
            format_cmds = [
                ("track.wav", ["-ac", "2", "-c:a", "pcm_s16le"]),
                ("track.m4a", ["-ac", "2", "-c:a", "aac", "-b:a", "128k"]),
                ("track.aac", ["-ac", "2", "-c:a", "aac", "-b:a", "128k"]),
                ("track.flac", ["-ac", "2", "-c:a", "flac"]),
                ("track.ogg", ["-ac", "2", "-c:a", "libvorbis"]),
            ]
            format_paths: list[Path] = []
            for fname, codec_args in format_cmds:
                out_f = cat_formats / fname
                subprocess.run(
                    [
                        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                        "-f", "lavfi", "-i", "sine=frequency=260:sample_rate=48000:duration=10.0",
                        *codec_args, str(out_f),
                    ],
                    check=True, capture_output=True, text=True,
                )
                format_paths.append(out_f)

            # Verify scan_music_library discovers both dynamic categories and filters MultiFormat cleanly
            scan_res = scan_music_library(
                lib_dir, required_frames=120, rate=compute_rate_spec(30, 1)
            )
            self.assertEqual(scan_res["categories"], ["Hài & Kịch #1", "MultiFormat"])
            mf_entry = next(c for c in scan_res["scanned"] if c["name"] == "MultiFormat")
            self.assertEqual(mf_entry["valid_count"], 5)
            self.assertEqual(mf_entry["eligible_count"], 5)

            # Snapshot source files SHA-256 + mtime
            all_sources = [*assets_dir.iterdir(), bg_vid, mp3_cover, short_wav, vid_only, *format_paths]
            stats_before = {
                str(p): (p.stat().st_size, p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest())
                for p in all_sources if p.is_file()
            }

            # Baseline Phase 1 (V1 ON, A6 OFF)
            xml_bg_only = tmp / "BG_Only.xml"
            plan_bg_only = generate_timeline_xml(
                short_manifest,
                settings_path,
                xml_bg_only,
                meme_audio_mode="wav_fallback",
                derived_audio_dir=tmp / "derived_bg_only",
                background_enabled=True,
                background_dir=bg_dir,
                background_seed=5,
                music_enabled=False,
            )

            # Case A: Content + Music ONLY (V1 OFF, A6 Random inside Hài & Kịch #1 with gain=-10dB)
            xml_music_only = tmp / "Content_Plus_Music.xml"
            plan_music_only = generate_timeline_xml(
                short_manifest,
                settings_path,
                xml_music_only,
                meme_audio_mode="wav_fallback",
                derived_audio_dir=tmp / "derived_music_only",
                background_enabled=False,
                music_enabled=True,
                music_dir=lib_dir,
                music_category="Hài & Kịch #1",
                music_random=True,
                music_seed=1,
                music_gain_db=-10.0,
            )
            root_mo = ET.parse(xml_music_only).getroot()
            assert_valid_xmeml(root_mo, check_local_paths_exist=True)
            self.assertEqual(len(root_mo.findall("./sequence/media/video/track[1]/clipitem")), 0)
            self.assertEqual(len(root_mo.findall("./sequence/media/audio/track[6]/clipitem")), 1)
            self.assertEqual(plan_music_only.music_selection.source_path, mp3_cover.resolve())
            self.assertEqual(plan_music_only.total_frames, plan_bg_only.total_frames)

            # Case B: Full Stack (Content + V1 Background + A6 Manual Vietnamese/Special-Char Music)
            xml_full = tmp / "Full_BG_Music.xml"
            ffprobe_log = tmp / "full_ffprobe_log.json"
            plan_full = generate_timeline_xml(
                short_manifest,
                settings_path,
                xml_full,
                meme_audio_mode="wav_fallback",
                derived_audio_dir=tmp / "derived_full",
                ffprobe_log_path=ffprobe_log,
                background_enabled=True,
                background_dir=bg_dir,
                background_seed=5,
                music_enabled=True,
                music_dir=lib_dir,
                music_category="Hài & Kịch #1",
                music_file="nhạc nền #1 & test.mp3",
                music_gain_db=0.0,
            )
            root_full = ET.parse(xml_full).getroot()
            assert_valid_xmeml(root_full, check_local_paths_exist=True)

            # Check XML escaping of '&' and presence of music path in media_report & ffprobe_log
            raw_xml = xml_full.read_text(encoding="utf-8")
            self.assertIn("&amp;", raw_xml)
            self.assertNotIn("%26", raw_xml)
            media_rep = generate_media_report(root_full)
            self.assertTrue(all(e["exists_on_disk"] for e in media_rep))
            self.assertTrue(any(e["name"] == mp3_cover.name for e in media_rep))
            self.assertTrue(ffprobe_log.is_file())

            # Compare V1, V2, V3, A1, A2, A3 invariance between plan_bg_only and plan_full
            self.assertEqual(plan_full.total_frames, plan_bg_only.total_frames)
            self.assertEqual(
                [{k: v for k, v in s.items() if k != "meme_audio_path"} for s in plan_full.item_summaries],
                [{k: v for k, v in s.items() if k != "meme_audio_path"} for s in plan_bg_only.item_summaries],
            )
            self.assertEqual(plan_full.video_clips, plan_bg_only.video_clips)
            self.assertEqual(
                [c for c in plan_full.audio_clips if c.track_index in (1, 2)],
                [c for c in plan_bg_only.audio_clips if c.track_index in (1, 2)],
            )
            a3_full = [c for c in plan_full.audio_clips if c.track_index == 3]
            a3_bg = [c for c in plan_bg_only.audio_clips if c.track_index == 3]
            self.assertEqual(
                [(c.clip_id, c.start_frame, c.end_frame, c.in_frame, c.out_frame, c.link_group_id) for c in a3_full],
                [(c.clip_id, c.start_frame, c.end_frame, c.in_frame, c.out_frame, c.link_group_id) for c in a3_bg],
            )
            a6_ci = root_full.find("./sequence/media/audio/track[6]/clipitem")
            self.assertIsNotNone(a6_ci)
            self.assertEqual(int(a6_ci.findtext("start")), 0)
            self.assertEqual(int(a6_ci.findtext("end")), plan_bg_only.total_frames)
            self.assertIsNone(a6_ci.find("filter"))

            # Verify CLI --music-scan returns JSON with discovered dynamic categories
            sub_env = dict(os.environ)
            sub_env["PYTHONUTF8"] = "1"
            sub_env["PYTHONIOENCODING"] = "utf-8"
            cli_scan = subprocess.run(
                [
                    sys.executable,
                    str(PROTOTYPE_SCRIPT),
                    "--music-scan",
                    str(lib_dir),
                    "--music-required-frames",
                    str(plan_bg_only.total_frames),
                ],
                check=True,
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=sub_env,
            )
            cli_scan_json = json.loads(cli_scan.stdout)
            self.assertEqual(cli_scan_json["categories"], ["Hài & Kịch #1", "MultiFormat"])

            # Verify conflicting flags raise ValueError
            with self.assertRaises(ValueError):
                generate_timeline_xml(
                    short_manifest,
                    settings_path,
                    tmp / "conflict.xml",
                    music_enabled=True,
                    music_dir=lib_dir,
                    music_category="MultiFormat",
                    music_file="track.wav",
                    music_random=True,
                )

            # Verify ALL source files untouched on disk
            stats_after = {
                str(p): (p.stat().st_size, p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest())
                for p in all_sources if p.is_file()
            }
            self.assertEqual(stats_before, stats_after)


class TestSubprocessPortability(unittest.TestCase):
    def test_python_subprocesses_use_sys_executable_and_absolute_script_paths(self) -> None:
        import ast
        import subprocess

        test_source = Path(__file__).resolve().read_text(encoding="utf-8")
        tree = ast.parse(test_source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                is_subproc_run = (
                    isinstance(func, ast.Attribute)
                    and func.attr == "run"
                    and isinstance(func.value, ast.Name)
                    and func.value.id == "subprocess"
                )
                if is_subproc_run and node.args and isinstance(node.args[0], ast.List):
                    first_elt = node.args[0].elts[0] if node.args[0].elts else None
                    if isinstance(first_elt, ast.Constant) and isinstance(first_elt.value, str):
                        self.assertNotIn(
                            first_elt.value.lower(),
                            {"python", "python3", "python.exe"},
                            "Subprocess calls in test_timeline.py must use sys.executable instead of hardcoded python/python3",
                        )

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_root = Path(tmp_dir)
            lib_dir = tmp_root / "Music Bài #1 & (Test)"
            (lib_dir / "Hài & Kịch #1").mkdir(parents=True, exist_ok=True)
            sub_env = dict(os.environ)
            sub_env["PYTHONUTF8"] = "1"
            sub_env["PYTHONIOENCODING"] = "utf-8"

            # Execute from a completely separate cwd to ensure Path(__file__)-relative script resolution works
            proc = subprocess.run(
                [
                    sys.executable,
                    str(PROTOTYPE_SCRIPT),
                    "--music-scan",
                    str(lib_dir),
                ],
                cwd=str(tmp_root),
                check=True,
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=sub_env,
            )
            parsed = json.loads(proc.stdout)
            self.assertEqual(parsed["categories"], ["Hài & Kịch #1"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
