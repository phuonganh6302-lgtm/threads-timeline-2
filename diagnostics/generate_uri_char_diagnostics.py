#!/usr/bin/env python3
"""
Controlled Diagnostic Generator for Premiere Pro URI & Special Character Isolation.

Strictly diagnostic-only: writes ONLY inside diagnostics/ and NEVER modifies
prototype.py, generate_test_assets.py, test_timeline.py, or run_prototype_windows.bat.

When run on Windows, this script automatically:
  1. Detects the current project root (REPO_ROOT) and test_assets/ folder.
  2. Verifies all required base media files exist on disk.
  3. Prepares isolated PNG test files in diagnostics/char_test_assets/ from
     test_assets/thread_04.png for tests 12A-12F.
  4. Generates:
       - uri_01.xml: file://localhost/<Drive>%3a/...
       - uri_02.xml: file:///<Drive>:/...
       - uri_03.xml: file://localhost/<Drive>:/...
       - 12a_ascii.xml, 12b_space.xml, 12c_unicode.xml,
         12d_hash.xml, 12e_ampersand.xml, 12f_combined.xml
       - 13a1_amp_dir_percent26.xml        (12A clone; ONLY <pathurl> points to char_test_assets_amp%26folder/diag_12a_ascii.png)
       - 13a2_amp_dir_literal_xml_amp.xml  (12A clone; ONLY <pathurl> points to char_test_assets_amp&amp;folder/diag_12a_ascii.png)
       - 13b_amp_in_clipitem_name_only.xml (only <clipitem><name> has &; <file><name> and <pathurl> are ASCII)
       - 13c_amp_in_file_name_only.xml     (only <file><name> has &; <clipitem><name> and <pathurl> are ASCII)
       - (Optional --with-split) char_split/12*_name_only.xml and 12*_pathurl_only.xml
  5. Runs mandatory XML/diff/basename/existence validations and writes:
       - PATH_AUDIT_RESULTS.md / path_audit_results.json
       - TEST_13A_COMPARISON.md
"""

from __future__ import annotations

import argparse
import copy
import json
import ntpath
import shutil
import sys
import xml.etree.ElementTree as ET
from pathlib import Path, PureWindowsPath
from typing import Any
from urllib.parse import quote

DIAG_DIR = Path(__file__).resolve().parent
REPO_ROOT = DIAG_DIR.parent

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(DIAG_DIR) not in sys.path:
    sys.path.insert(0, str(DIAG_DIR))

from generate_diagnostics import (  # noqa: E402
    _set_text,
    _write_xml,
    build_04_generated_single_png,
    build_08_two_items,
    build_09_six_items_no_pop,
    build_10_six_items_with_pop,
    build_11_full_tracks_7v_6a,
)
from path_audit import (  # noqa: E402
    audit_xml_file,
    decode_file_uri_to_local_path,
    render_markdown_report,
)

CHAR_ASSETS_DIR = DIAG_DIR / "char_test_assets"
AMP_FOLDER_NAME = "char_test_assets_amp&folder"

REQUIRED_BASE_FILES = [
    "test_assets/thread_04.png",
    "test_assets/thread_05.png",
    "test_assets/thread_06.png",
    "test_assets/vo_03.mp3",
    "test_assets/vo_04.mp3",
    "test_assets/vo_05.mp3",
    "test_assets/vo_06.mp3",
    "test_assets/meme_01_long_with_audio.mp4",
    "test_assets/meme_02_short_with_audio.mp4",
    "test_assets/meme_03_no_audio.mp4",
    "test_assets/pop_sfx.wav",
    "derived_audio/Threads_Timeline_Sample/01_item_01_meme_01_long_with_audio_60f.wav",
    "derived_audio/Threads_Timeline_Sample/02_item_02_meme_02_short_with_audio_36f.wav",
    "derived_audio/Threads_Timeline_Sample/06_item_06_meme_02_short_with_audio_36f.wav",
]

CHAR_CASES: list[dict[str, str]] = [
    {
        "key": "12a_ascii",
        "label": "12A (ASCII only)",
        "filename": "diag_12a_ascii.png",
        "seq_name": "Threads_Diag_12A_ASCII",
    },
    {
        "key": "12b_space",
        "label": "12B (Spaces only)",
        "filename": "diag_12b_space test.png",
        "seq_name": "Threads_Diag_12B_Space",
    },
    {
        "key": "12c_unicode",
        "label": "12C (Vietnamese Unicode only)",
        "filename": "diag_12c_bài_đăng_đầu.png",
        "seq_name": "Threads_Diag_12C_Unicode",
    },
    {
        "key": "12d_hash",
        "label": "12D (Hash # only)",
        "filename": "diag_12d_hash#char.png",
        "seq_name": "Threads_Diag_12D_Hash",
    },
    {
        "key": "12e_ampersand",
        "label": "12E (Ampersand & only)",
        "filename": "diag_12e_amp&char.png",
        "seq_name": "Threads_Diag_12E_Ampersand",
    },
    {
        "key": "12f_combined",
        "label": "12F (Combined: Unicode + space + # + &)",
        "filename": "diag_12f_bài đăng#&test.png",
        "seq_name": "Threads_Diag_12F_Combined",
    },
]


def _join_base_and_rel(media_base: str, rel_posix: str) -> str:
    base = media_base.rstrip("/\\")
    if len(base) >= 2 and base[1] == ":" and base[0].isalpha():
        rel_win = rel_posix.replace("/", "\\")
        return ntpath.normpath(f"{base}\\{rel_win}")
    return str((Path(base) / rel_posix).resolve())


def format_uri_variant(raw_path: str, variant: str) -> str:
    """
    Build exact file:// URI variant for a Windows or POSIX path:
      - uri_01: file://localhost/C%3a/...  (Premiere encoded colon style)
      - uri_02: file:///C:/...             (Triple-slash raw colon)
      - uri_03: file://localhost/C:/...    (Current prototype.py style)
    """
    is_win_drive = len(raw_path) >= 2 and raw_path[1] == ":" and raw_path[0].isalpha()
    if is_win_drive:
        win_path = PureWindowsPath(ntpath.normpath(raw_path))
        posix_like = win_path.as_posix()  # e.g. C:/Users/...
        if not posix_like.startswith("/"):
            posix_like = "/" + posix_like
        encoded = quote(posix_like, safe="/:")  # /C:/...
        if variant == "uri_01":
            drive = encoded[1]
            # Encode drive colon as lowercase %3a matching Premiere Pro exports
            encoded_c3a = f"/{drive}%3a{encoded[3:]}"
            return f"file://localhost{encoded_c3a}"
        if variant == "uri_02":
            return f"file://{encoded}"
        if variant == "uri_03":
            return f"file://localhost{encoded}"
        raise ValueError(f"Unknown URI variant: {variant}")

    resolved = Path(raw_path).resolve().as_posix()
    if not resolved.startswith("/"):
        resolved = "/" + resolved
    encoded = quote(resolved, safe="/:")
    if variant == "uri_01":
        return f"file://localhost{encoded}"
    if variant == "uri_02":
        return f"file://{encoded}"
    if variant == "uri_03":
        return f"file://localhost{encoded}"
    raise ValueError(f"Unknown URI variant: {variant}")


def verify_base_media(workspace_root: Path) -> list[str]:
    missing: list[str] = []
    for rel in REQUIRED_BASE_FILES:
        if not (workspace_root / rel).is_file():
            missing.append(rel)
    return missing


def prepare_char_test_assets(source_png: Path, target_dir: Path) -> dict[str, Path]:
    target_dir.mkdir(parents=True, exist_ok=True)
    created: dict[str, Path] = {}
    for case in CHAR_CASES:
        dest = target_dir / case["filename"]
        shutil.copy2(source_png, dest)
        if not dest.is_file():
            raise RuntimeError(f"Failed to prepare isolated PNG asset: {dest}")
        created[case["key"]] = dest
    return created


def prepare_amp_dir_asset(source_png: Path, target_dir: Path, filename: str) -> Path:
    target_dir.mkdir(parents=True, exist_ok=True)
    dest = target_dir / filename
    shutil.copy2(source_png, dest)
    if not dest.is_file():
        raise RuntimeError(f"Failed to prepare ampersand-directory PNG asset: {dest}")
    return dest


def _mutate_first_v2_item(
    base_11: ET.Element,
    seq_name: str | None = None,
    clip_name: str | None = None,
    file_name: str | None = None,
    new_url: str | None = None,
) -> ET.Element:
    """Clone Test 11 XML and mutate ONLY clipitem-v2-1 <clipitem>/<name>, <file>/<name>, and/or <file>/<pathurl>."""
    root = copy.deepcopy(base_11)
    if seq_name is not None:
        _set_text(root, "./sequence/name", seq_name)
    ci = root.find("./sequence/media/video/track[2]/clipitem[@id='clipitem-v2-1']")
    if ci is None:
        raise ValueError("Base Test 11 XML missing clipitem-v2-1 on V2.")
    f_el = ci.find("file")
    if f_el is None:
        raise ValueError("clipitem-v2-1 missing <file>.")
    if clip_name is not None:
        _set_text(ci, "name", clip_name)
    if file_name is not None:
        _set_text(f_el, "name", file_name)
    if new_url is not None:
        _set_text(f_el, "pathurl", new_url)
    return root


def _collect_xml_diffs(
    el_a: ET.Element, el_b: ET.Element, path: str = "xmeml"
) -> list[tuple[str, str, str]]:
    """Return structural diffs (node_path, val_a, val_b) across two XML trees."""
    diffs: list[tuple[str, str, str]] = []
    if el_a.tag != el_b.tag:
        diffs.append((path, f"tag:{el_a.tag}", f"tag:{el_b.tag}"))
        return diffs
    if el_a.attrib != el_b.attrib:
        diffs.append((f"{path}/@attrib", repr(el_a.attrib), repr(el_b.attrib)))
    ta = (el_a.text or "").strip()
    tb = (el_b.text or "").strip()
    if ta != tb:
        diffs.append((path, ta, tb))
    ch_a = list(el_a)
    ch_b = list(el_b)
    if len(ch_a) != len(ch_b):
        diffs.append((f"{path}/#children", str(len(ch_a)), str(len(ch_b))))
        return diffs
    tag_counters: dict[str, int] = {}
    for ca, cb in zip(ch_a, ch_b):
        idx = tag_counters.get(ca.tag, 0) + 1
        tag_counters[ca.tag] = idx
        suffix = f"{ca.tag}[{idx}]" if sum(1 for x in ch_a if x.tag == ca.tag) > 1 else ca.tag
        diffs.extend(_collect_xml_diffs(ca, cb, f"{path}/{suffix}"))
    return diffs


def _validate_fixed_13a_variant(
    label: str,
    xml_path: Path,
    ascii_control_path: Path,
    expected_decoded_path: str,
    expected_basename: str,
    physical_asset_path: Path,
    media_base: str,
) -> dict[str, Any]:
    """Enforce all mandatory validations before finalizing fixed 13A tests."""
    raw_text = xml_path.read_text(encoding="utf-8")
    ctrl_text = ascii_control_path.read_text(encoding="utf-8")

    # 1. Parse XML via ElementTree
    parsed_root = ET.fromstring(raw_text)
    ctrl_root = ET.fromstring(ctrl_text)

    # 2. Check exact structural diff vs ASCII control (12a_ascii.xml)
    diffs = _collect_xml_diffs(ctrl_root, parsed_root)
    expected_diff_node = "xmeml/sequence/media/video/track[2]/clipitem[1]/file/pathurl"
    if len(diffs) != 1 or diffs[0][0] != expected_diff_node:
        raise AssertionError(
            f"{label}: expected ONLY '{expected_diff_node}' to differ from {ascii_control_path.name}, "
            f"got {diffs}"
        )

    # 3. Check raw line diff count
    raw_line_diffs = [
        (la.strip(), lb.strip())
        for la, lb in zip(ctrl_text.splitlines(), raw_text.splitlines())
        if la != lb
    ]
    if len(ctrl_text.splitlines()) != len(raw_text.splitlines()) or len(raw_line_diffs) != 1:
        raise AssertionError(
            f"{label}: raw XML line diff vs {ascii_control_path.name} expected 1 line, got {raw_line_diffs}"
        )

    # 4. Check clipitem/name, file/name, decoded basename, and physical file existence
    ci = parsed_root.find("./sequence/media/video/track[2]/clipitem[@id='clipitem-v2-1']")
    if ci is None:
        raise AssertionError(f"{label}: missing clipitem-v2-1")
    f_el = ci.find("file")
    if f_el is None:
        raise AssertionError(f"{label}: missing <file>")

    clip_name = ci.findtext("name") or ""
    file_name = f_el.findtext("name") or ""
    pathurl = f_el.findtext("pathurl") or ""
    decoded_path = decode_file_uri_to_local_path(pathurl)
    decoded_basename = (
        ntpath.basename(decoded_path) if "\\" in decoded_path else Path(decoded_path).name
    )

    if clip_name != expected_basename or file_name != expected_basename or decoded_basename != expected_basename:
        raise AssertionError(
            f"{label}: name mismatch: clipitem/name={clip_name!r}, file/name={file_name!r}, "
            f"decoded_basename={decoded_basename!r}, expected={expected_basename!r}"
        )

    if decoded_path != expected_decoded_path:
        raise AssertionError(
            f"{label}: decoded path {decoded_path!r} != expected {expected_decoded_path!r}"
        )

    if not physical_asset_path.is_file():
        raise FileNotFoundError(f"{label}: physical asset does not exist: {physical_asset_path}")

    # On local host runs (e.g. Windows), verify decoded path directly on OS filesystem
    if media_base == str(REPO_ROOT) and not Path(decoded_path).is_file():
        raise FileNotFoundError(f"{label}: decoded host path does not exist: {decoded_path}")

    return {
        "label": label,
        "xml_file": xml_path.name,
        "well_formed": True,
        "physical_asset": str(physical_asset_path),
        "physical_exists": physical_asset_path.is_file(),
        "clip_name": clip_name,
        "file_name": file_name,
        "decoded_basename": decoded_basename,
        "names_match": True,
        "raw_pathurl_line": raw_line_diffs[0][1],
        "parsed_pathurl": pathurl,
        "decoded_path": decoded_path,
        "struct_diff_count": len(diffs),
        "struct_diff_node": diffs[0][0],
        "ctrl_pathurl": diffs[0][1],
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate URI (uri_01..03) and Special Character (12A..12F) Premiere diagnostic XMLs using real local project paths."
    )
    parser.add_argument(
        "--media-base",
        default=None,
        help="Optional override base path (defaults to auto-detected project root directory).",
    )
    parser.add_argument(
        "--reference",
        default=str(REPO_ROOT / "public" / "assets" / "aistudio" / "Petit_Planet_Icon__91a39188.xml"),
        help="Premiere single-PNG reference XML.",
    )
    parser.add_argument(
        "--out-dir",
        default=str(DIAG_DIR),
        help="Output folder (default: diagnostics/).",
    )
    parser.add_argument(
        "--with-split",
        action="store_true",
        help="Also generate sub-variants in diagnostics/char_split/ isolating <name> vs <pathurl> for 12B-12F.",
    )
    args = parser.parse_args()

    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    ref_path = Path(args.reference).resolve()
    if not ref_path.is_file():
        raise FileNotFoundError(f"Reference XML not found: {ref_path}")

    media_base = args.media_base if args.media_base is not None else str(REPO_ROOT)
    print(f"[INFO] Project Root : {REPO_ROOT}")
    print(f"[INFO] Media Base   : {media_base}")
    print(f"[INFO] test_assets/ : {REPO_ROOT / 'test_assets'}")

    missing_base = verify_base_media(REPO_ROOT)
    if missing_base:
        raise FileNotFoundError(
            "Missing required base media files in workspace:\n- " + "\n- ".join(missing_base)
        )
    print(f"[OK] Verified {len(REQUIRED_BASE_FILES)} base media files exist in workspace.")

    source_png = REPO_ROOT / "test_assets" / "thread_04.png"
    char_dir = out_dir / "char_test_assets"
    prepared_chars = prepare_char_test_assets(source_png, char_dir)
    print(f"[OK] Prepared {len(prepared_chars)} isolated PNG files in {char_dir}.")

    is_win_drive = len(media_base) >= 2 and media_base[1] == ":" and media_base[0].isalpha()
    if not is_win_drive:
        print(
            "[WARN] Current OS media base is not a Windows drive path (e.g. C:\\... or D:\\...). "
            "Run this script on Windows so uri_01..03 test C%3a vs C: with your real disk paths."
        )

    ref_root = ET.parse(ref_path).getroot()
    png_disk_str = _join_base_and_rel(media_base, "test_assets/thread_04.png")

    generated_paths: list[Path] = []

    # 1) Group A: URI variants (uri_01, uri_02, uri_03) using identical Test 04 XML except <pathurl>
    for variant, seq_suffix in (
        ("uri_01", "URI_01_Localhost_C3a"),
        ("uri_02", "URI_02_TripleSlash_C_Colon"),
        ("uri_03", "URI_03_Localhost_C_Colon"),
    ):
        url = format_uri_variant(png_disk_str, variant)
        root_u = build_04_generated_single_png(ref_root, url, png_name="thread_04.png")
        # Keep sequence name identical across uri_01..03 so strictly ONLY <pathurl> differs
        _set_text(root_u, "./sequence/name", "Threads_Diag_URI_Test")
        out_p = out_dir / f"{variant}.xml"
        _write_xml(root_u, out_p)
        generated_paths.append(out_p)
        print(f"[GEN] {out_p.name:30s} -> {url}")

    # 2) Build Test 11 baseline dynamically using media_base (NO hardcoded C:\Threads_Timeline_Sample)
    r04 = build_04_generated_single_png(
        ref_root, format_uri_variant(png_disk_str, "uri_03"), png_name="thread_04.png"
    )
    r08 = build_08_two_items(r04, media_base)
    r09 = build_09_six_items_no_pop(r04, media_base)
    r10 = build_10_six_items_with_pop(r09, media_base)
    r11 = build_11_full_tracks_7v_6a(r10)

    # Also update 11_full_tracks_7v_6a.xml in out_dir only if user ran on Windows or requested local paths
    p11_local = out_dir / "11_full_tracks_7v_6a.xml"
    _write_xml(r11, p11_local)
    generated_paths.append(p11_local)

    # 3) Group B: 12A - 12F isolating special characters on Test 11 baseline
    ascii_case = CHAR_CASES[0]
    ascii_rel = f"diagnostics/char_test_assets/{ascii_case['filename']}"
    ascii_url = format_uri_variant(_join_base_and_rel(media_base, ascii_rel), "uri_03")

    for case in CHAR_CASES:
        rel_char = f"diagnostics/char_test_assets/{case['filename']}"
        full_char_path = _join_base_and_rel(media_base, rel_char)
        char_url = format_uri_variant(full_char_path, "uri_03")
        xml_root = _mutate_first_v2_item(
            r11,
            seq_name=case["seq_name"],
            clip_name=case["filename"],
            file_name=case["filename"],
            new_url=char_url,
        )
        out_p = out_dir / f"{case['key']}.xml"
        _write_xml(xml_root, out_p)
        generated_paths.append(out_p)
        print(f"[GEN] {out_p.name:34s} -> name={case['filename']} | url={char_url}")

    # 3B) Fixed Group C (13A-1, 13A-2) + 13B, 13C
    # Prepare physical folder diagnostics/char_test_assets_amp&folder/diag_12a_ascii.png
    amp_dir_path = out_dir / AMP_FOLDER_NAME
    amp_dir_asset = prepare_amp_dir_asset(source_png, amp_dir_path, ascii_case["filename"])
    print(f"[OK] Prepared ampersand-directory asset: {amp_dir_asset}")

    p12a = out_dir / "12a_ascii.xml"
    r12a = ET.parse(p12a).getroot()

    amp_dir_rel = f"diagnostics/{AMP_FOLDER_NAME}/{ascii_case['filename']}"
    amp_dir_disk_str = _join_base_and_rel(media_base, amp_dir_rel)
    amp_dir_url_pct26 = format_uri_variant(amp_dir_disk_str, "uri_03")
    if "%26" not in amp_dir_url_pct26:
        raise AssertionError(f"Expected %26 in 13A-1 URI, got: {amp_dir_url_pct26}")
    amp_dir_url_literal = amp_dir_url_pct26.replace("%26", "&")

    # Test 13A-1: Exact clone of 12a_ascii.xml; ONLY <pathurl> changed to %26 directory
    p13a1 = out_dir / "13a1_amp_dir_percent26.xml"
    r13a1 = _mutate_first_v2_item(
        r12a,
        seq_name=None,
        clip_name=ascii_case["filename"],
        file_name=ascii_case["filename"],
        new_url=amp_dir_url_pct26,
    )
    _write_xml(r13a1, p13a1)
    generated_paths.append(p13a1)

    # Test 13A-2: Exact clone of 12a_ascii.xml; ONLY <pathurl> changed to literal '&' (&amp; in XML)
    p13a2 = out_dir / "13a2_amp_dir_literal_xml_amp.xml"
    r13a2 = _mutate_first_v2_item(
        r12a,
        seq_name=None,
        clip_name=ascii_case["filename"],
        file_name=ascii_case["filename"],
        new_url=amp_dir_url_literal,
    )
    _write_xml(r13a2, p13a2)
    generated_paths.append(p13a2)

    val_13a1 = _validate_fixed_13a_variant(
        label="Test 13A-1 (%26 in directory)",
        xml_path=p13a1,
        ascii_control_path=p12a,
        expected_decoded_path=amp_dir_disk_str,
        expected_basename=ascii_case["filename"],
        physical_asset_path=amp_dir_asset,
        media_base=media_base,
    )
    val_13a2 = _validate_fixed_13a_variant(
        label="Test 13A-2 (&amp; in XML directory URI)",
        xml_path=p13a2,
        ascii_control_path=p12a,
        expected_decoded_path=amp_dir_disk_str,
        expected_basename=ascii_case["filename"],
        physical_asset_path=amp_dir_asset,
        media_base=media_base,
    )
    print(f"[GEN] {p13a1.name:34s} -> {val_13a1['raw_pathurl_line']} (1-line diff vs 12a_ascii.xml)")
    print(f"[GEN] {p13a2.name:34s} -> {val_13a2['raw_pathurl_line']} (1-line diff vs 12a_ascii.xml)")

    # Keep 13B and 13C (already single-variable vs 12a_ascii)
    amp_case = next(c for c in CHAR_CASES if c["key"] == "12e_ampersand")
    if not prepared_chars["12a_ascii"].is_file() or not prepared_chars["12e_ampersand"].is_file():
        raise FileNotFoundError("Missing prepared ASCII or ampersand PNG asset for tests 13B-13C.")

    amp_name_specs = [
        {
            "filename": "13b_amp_in_clipitem_name_only.xml",
            "seq_name": "Threads_Diag_13B_Amp_In_Clipitem_Name_Only",
            "clip_name": amp_case["filename"],
            "file_name": ascii_case["filename"],
            "url": ascii_url,
            "focus": "ONLY <clipitem><name> has '&' (&amp;); <file><name> & <pathurl> are ASCII",
        },
        {
            "filename": "13c_amp_in_file_name_only.xml",
            "seq_name": "Threads_Diag_13C_Amp_In_File_Name_Only",
            "clip_name": ascii_case["filename"],
            "file_name": amp_case["filename"],
            "url": ascii_url,
            "focus": "ONLY <file><name> has '&' (&amp;); <clipitem><name> & <pathurl> are ASCII",
        },
    ]

    for spec in amp_name_specs:
        xml_13 = _mutate_first_v2_item(
            r11,
            seq_name=spec["seq_name"],
            clip_name=spec["clip_name"],
            file_name=spec["file_name"],
            new_url=spec["url"],
        )
        out_13 = out_dir / spec["filename"]
        _write_xml(xml_13, out_13)
        generated_paths.append(out_13)
        print(
            f"[GEN] {out_13.name:34s} -> clip_name={spec['clip_name']} | "
            f"file_name={spec['file_name']} | url={spec['url']} ({spec['focus']})"
        )

    if args.with_split:
        split_dir = out_dir / "char_split"
        split_dir.mkdir(parents=True, exist_ok=True)
        for case in CHAR_CASES[1:]:
            rel_char = f"diagnostics/char_test_assets/{case['filename']}"
            char_url = format_uri_variant(_join_base_and_rel(media_base, rel_char), "uri_03")

            # Name-only variant: <name> has special char, <pathurl> is ASCII
            r_name_only = _mutate_first_v2_item(
                r11,
                seq_name=f"{case['seq_name']}_NameOnly",
                clip_name=case["filename"],
                file_name=case["filename"],
                new_url=ascii_url,
            )
            p_name = split_dir / f"{case['key']}_name_only.xml"
            _write_xml(r_name_only, p_name)
            generated_paths.append(p_name)

            # Pathurl-only variant: <name> is ASCII, <pathurl> has special char
            r_url_only = _mutate_first_v2_item(
                r11,
                seq_name=f"{case['seq_name']}_PathUrlOnly",
                clip_name=ascii_case["filename"],
                file_name=ascii_case["filename"],
                new_url=char_url,
            )
            p_url = split_dir / f"{case['key']}_pathurl_only.xml"
            _write_xml(r_url_only, p_url)
            generated_paths.append(p_url)
        print(f"[OK] Generated split <name> vs <pathurl> variants in {split_dir}.")

    # 4) Run Path Audit across all generated files
    audits = [audit_xml_file(p, workspace_root=REPO_ROOT) for p in generated_paths]
    md_out = out_dir / "PATH_AUDIT_RESULTS.md"
    json_out = out_dir / "path_audit_results.json"
    md_out.write_text(render_markdown_report(audits), encoding="utf-8")
    json_out.write_text(json.dumps(audits, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print("\n--- PATH AUDIT SUMMARY ---")
    for a in audits:
        n = a.get("total_clip_file_refs", 0)
        print(
            f"{a['file']:42s} wf={a.get('well_formed')} esc_ok={a.get('valid_escaping_count')}/{n} "
            f"match={a.get('basename_match_count')}/{n} dbl={a.get('double_encoded_count')} exists={a.get('file_exists_count')}/{n}"
        )

    # Write dedicated comparison report for Fixed Test 13A-1 & 13A-2 vs ASCII Control (12A)
    audit_by_name = {Path(a["file"]).name: a for a in audits}
    comp_lines = [
        "# TEST 13A COMPARISON REPORT — Ampersand in Directory Only\n",
        f"- **ASCII Control XML**: `diagnostics/12a_ascii.xml` (đã PASS trên Premiere Pro)",
        f"- **ASCII Control Asset**: `diagnostics/char_test_assets/{ascii_case['filename']}`",
        f"- **Ampersand-Dir Asset**: `diagnostics/{AMP_FOLDER_NAME}/{ascii_case['filename']}` (exists: `{amp_dir_asset.is_file()}`)",
        "",
        "## 1. So sánh trực tiếp 1-biến duy nhất (vs `12a_ascii.xml`)\n",
        "| Trường | `12a_ascii.xml` (Control PASS) | `13a1_amp_dir_percent26.xml` (Test 13A-1) | `13a2_amp_dir_literal_xml_amp.xml` (Test 13A-2) |",
        "| :--- | :--- | :--- | :--- |",
        f"| `sequence/name` | `Threads_Diag_12A_ASCII` | `Threads_Diag_12A_ASCII` *(giữ nguyên)* | `Threads_Diag_12A_ASCII` *(giữ nguyên)* |",
        f"| `clipitem/name` | `{ascii_case['filename']}` | `{val_13a1['clip_name']}` *(khớp)* | `{val_13a2['clip_name']}` *(khớp)* |",
        f"| `file/name` | `{ascii_case['filename']}` | `{val_13a1['file_name']}` *(khớp)* | `{val_13a2['file_name']}` *(khớp)* |",
        f"| Target basename | `{ascii_case['filename']}` | `{val_13a1['decoded_basename']}` *(khớp 100%)* | `{val_13a2['decoded_basename']}` *(khớp 100%)* |",
        f"| `<pathurl>` trong XML thô | `{val_13a1['ctrl_pathurl']}` | `{val_13a1['parsed_pathurl']}` | `{val_13a2['raw_pathurl_line'].replace('<pathurl>', '').replace('</pathurl>', '')}` |",
        f"| Decoded disk path | `{_join_base_and_rel(media_base, ascii_rel)}` | `{val_13a1['decoded_path']}` | `{val_13a2['decoded_path']}` |",
        f"| Số node XML khác biệt vs `12a_ascii` | `0` | `{val_13a1['struct_diff_count']}` (`pathurl` only) | `{val_13a2['struct_diff_count']}` (`pathurl` only) |",
        f"| XML Well-formed | `{audit_by_name['12a_ascii.xml']['well_formed']}` | `{audit_by_name['13a1_amp_dir_percent26.xml']['well_formed']}` | `{audit_by_name['13a2_amp_dir_literal_xml_amp.xml']['well_formed']}` |",
        f"| Basename Match (`name==basename`) | `{audit_by_name['12a_ascii.xml']['basename_match_count']}/26` | `{audit_by_name['13a1_amp_dir_percent26.xml']['basename_match_count']}/26` | `{audit_by_name['13a2_amp_dir_literal_xml_amp.xml']['basename_match_count']}/26` |",
        f"| Path Audit `file_exists` | `{audit_by_name['12a_ascii.xml']['file_exists_count']}/26` | `{audit_by_name['13a1_amp_dir_percent26.xml']['file_exists_count']}/26` | `{audit_by_name['13a2_amp_dir_literal_xml_amp.xml']['file_exists_count']}/26` |",
        f"| URI RFC Encoding | `PASS (26/26)` | `PASS ({audit_by_name['13a1_amp_dir_percent26.xml']['valid_escaping_count']}/26)` | `XML &amp; literal (non-RFC %26)` |",
        "",
        "## 2. Xác nhận cô lập biến",
        "- Mọi thẻ `<sequence>`, `<track>`, `<clipitem>`, `<masterclipid>`, `<media>`, `<rate>`, frame timing, `xmeml version=\"4\"` và URI scheme `file://localhost/` giữa `12a_ascii.xml`, `13a1_amp_dir_percent26.xml` và `13a2_amp_dir_literal_xml_amp.xml` đều **giống nhau 100%**.",
        "- Biến khác biệt duy nhất là thư mục cha chứa file `diag_12a_ascii.png` trong `<pathurl>` (`char_test_assets` → `char_test_assets_amp%26folder` hoặc `char_test_assets_amp&amp;folder`).",
        "",
    ]
    comp_out = out_dir / "TEST_13A_COMPARISON.md"
    comp_out.write_text("\n".join(comp_lines), encoding="utf-8")

    print(f"\n[DONE] Audit report written to     : {md_out}")
    print(f"[DONE] Audit JSON written to       : {json_out}")
    print(f"[DONE] Test 13A comparison written : {comp_out}")


if __name__ == "__main__":
    main()
