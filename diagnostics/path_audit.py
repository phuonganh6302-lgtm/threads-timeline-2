#!/usr/bin/env python3
"""
Path Audit Tool for Threads Timeline Builder Diagnostic XMEML files.

Inspects raw XML encoding/BOM/escaping, decodes every <pathurl> into a local
OS path (Windows or POSIX), checks os.path.exists()/Path.exists(), detects
double-encoding or invalid URI/Unicode/XML escaping, and outputs both a
Markdown report (diagnostics/PATH_AUDIT_RESULTS.md) and JSON report.

Every clip entry reports:
  - File ID
  - Clipitem ID
  - Name (<clipitem>/<name> and <file>/<name>)
  - pathurl
  - Decoded path
  - File exists (on current host OS)
  - Double encoding status
  - Unicode / XML escaping status
"""

from __future__ import annotations

import argparse
import json
import ntpath
import os
import re
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent

_DOUBLE_ENCODED_RE = re.compile(r"%25[0-9A-Fa-f]{2}")
_UNESCAPED_XML_AMP_RE = re.compile(r"&(?!amp;|lt;|gt;|quot;|apos;|#\d+;|#x[0-9A-Fa-f]+;)")
_RAW_PATHURL_RE = re.compile(r"<pathurl>(.*?)</pathurl>", flags=re.DOTALL)


def classify_uri_style(pathurl: str) -> str:
    if pathurl.startswith("file://localhost/"):
        rest = pathurl[len("file://localhost/") :]
        if len(rest) >= 4 and rest[0].isalpha() and rest[1:4].lower() == "%3a":
            return "localhost_c3a (file://localhost/C%3a/...)"
        if len(rest) >= 2 and rest[0].isalpha() and rest[1] == ":":
            return "localhost_c_colon (file://localhost/C:/...)"
        return "localhost_other"
    if pathurl.startswith("file:///"):
        rest = pathurl[len("file:///") :]
        if len(rest) >= 4 and rest[0].isalpha() and rest[1:4].lower() == "%3a":
            return "triple_slash_c3a (file:///C%3a/...)"
        if len(rest) >= 2 and rest[0].isalpha() and rest[1] == ":":
            return "triple_slash_c_colon (file:///C:/...)"
        return "triple_slash_posix"
    return "non_file_uri"


def analyze_pathurl_issues(pathurl: str) -> tuple[bool, list[str]]:
    """
    Inspect a <pathurl> string for double-encoding and URI/Unicode/escaping errors.
    Returns (has_double_encoding, issues_list).
    """
    issues: list[str] = []
    has_double_encoding = bool(_DOUBLE_ENCODED_RE.search(pathurl))
    if has_double_encoding:
        issues.append("DOUBLE_ENCODED (%25XX)")

    if not pathurl.startswith("file://"):
        issues.append("NOT_FILE_URI")
        return has_double_encoding, issues

    if " " in pathurl:
        issues.append("UNENCODED_SPACE")
    if "#" in pathurl:
        issues.append("UNENCODED_HASH")
    if "&" in pathurl:
        issues.append("UNENCODED_AMPERSAND_IN_URI")
    if any(ord(ch) > 127 for ch in pathurl):
        issues.append("UNENCODED_NON_ASCII")
    if "\\" in pathurl:
        issues.append("BACKSLASH_IN_URI")

    i = 0
    while i < len(pathurl):
        if pathurl[i] == "%":
            if i + 2 >= len(pathurl) or not all(
                c in "0123456789abcdefABCDEF" for c in pathurl[i + 1 : i + 3]
            ):
                issues.append("MALFORMED_PERCENT_ESCAPE")
                break
            i += 3
        else:
            i += 1

    try:
        urllib.parse.unquote(pathurl, encoding="utf-8", errors="strict")
    except UnicodeDecodeError:
        issues.append("INVALID_UTF8_PERCENT_SEQUENCE")

    return has_double_encoding, issues


def decode_file_uri_to_local_path(pathurl: str) -> str:
    """
    Decode file:// URI (both C:/ and C%3a/ forms, plus POSIX) into a local path string.
    Handles unencoded '#' safely by stripping the scheme/host directly instead of relying
    on urlparse fragment splitting.
    """
    if pathurl.startswith("file://localhost/"):
        raw_path = pathurl[len("file://localhost") :]
    elif pathurl.startswith("file:///"):
        raw_path = pathurl[len("file://") :]
    elif pathurl.startswith("file://"):
        rest = pathurl[len("file://") :]
        # UNC style: file://server/share/path
        decoded_unc = urllib.parse.unquote(rest, encoding="utf-8", errors="replace")
        return "\\\\" + decoded_unc.replace("/", "\\")
    else:
        return pathurl

    decoded = urllib.parse.unquote(raw_path, encoding="utf-8", errors="replace")
    # Convert '/C:/foo/bar' or '/c:/foo/bar' -> 'C:\foo\bar'
    if len(decoded) >= 3 and decoded[0] == "/" and decoded[1].isalpha() and decoded[2] == ":":
        win = decoded[1].upper() + decoded[2:]
        return win.replace("/", "\\")
    return decoded


def _resolve_workspace_candidate(decoded_path: str, workspace_root: Path) -> Path | None:
    """Fallback check if decoded path references a folder inside workspace_root."""
    normalized = decoded_path.replace("\\", "/")
    for marker in ("diagnostics/", "test_assets/", "derived_audio/"):
        idx = normalized.find(marker)
        if idx != -1:
            return workspace_root / normalized[idx:]
    return None


def _check_name_unicode_and_escaping(clip_name: str, file_name: str) -> list[str]:
    notes: list[str] = []
    for label, text in (("CLIP_NAME", clip_name), ("FILE_NAME", file_name)):
        if not text:
            continue
        if any(ord(ch) > 127 for ch in text):
            notes.append(f"{label}:NON_ASCII")
        if "&" in text:
            notes.append(f"{label}:AMPERSAND")
        if "#" in text:
            notes.append(f"{label}:HASH")
        if " " in text:
            notes.append(f"{label}:SPACE")
    return notes


def audit_xml_file(xml_path: Path, workspace_root: Path | None = None) -> dict[str, Any]:
    ws_root = workspace_root or REPO_ROOT
    raw_bytes = xml_path.read_bytes()

    bom_type: str | None = None
    if raw_bytes.startswith(b"\xef\xbb\xbf"):
        bom_type = "UTF-8 BOM (EF BB BF)"
    elif raw_bytes.startswith(b"\xff\xfe"):
        bom_type = "UTF-16 LE BOM"
    elif raw_bytes.startswith(b"\xfe\xff"):
        bom_type = "UTF-16 BE BOM"

    file_level_errors: list[str] = []
    if bom_type:
        file_level_errors.append(f"BOM_PRESENT: {bom_type}")

    try:
        raw_text = raw_bytes.decode("utf-8-sig" if bom_type == "UTF-8 BOM (EF BB BF)" else "utf-8")
        utf8_valid = True
    except UnicodeDecodeError as exc:
        return {
            "file": str(xml_path.relative_to(ws_root))
            if xml_path.is_relative_to(ws_root)
            else xml_path.name,
            "utf8_valid": False,
            "bom": bom_type,
            "well_formed": False,
            "file_level_errors": [f"INVALID_UTF8_BYTES: {exc}"],
            "entries": [],
        }

    # Check raw XML text before ElementTree parsing
    raw_pathurl_matches = [m.group(1) for m in _RAW_PATHURL_RE.finditer(raw_text)]
    for raw_pu in raw_pathurl_matches:
        if "&amp;" in raw_pu:
            file_level_errors.append(f"XML_ENTITY_IN_PATHURL: {raw_pu}")
        elif _UNESCAPED_XML_AMP_RE.search(raw_pu):
            file_level_errors.append(f"UNESCAPED_AMP_IN_RAW_PATHURL: {raw_pu}")

    if _UNESCAPED_XML_AMP_RE.search(raw_text):
        file_level_errors.append("UNESCAPED_XML_AMPERSAND_IN_DOCUMENT")

    try:
        root = ET.fromstring(raw_text)
        well_formed = True
    except ET.ParseError as exc:
        return {
            "file": str(xml_path.relative_to(ws_root))
            if xml_path.is_relative_to(ws_root)
            else xml_path.name,
            "utf8_valid": utf8_valid,
            "bom": bom_type or "None",
            "well_formed": False,
            "file_level_errors": file_level_errors + [f"XML_PARSE_ERROR: {exc}"],
            "entries": [],
        }

    # Map file@id -> (pathurl, file_name) from full <file> definitions
    file_defs: dict[str, tuple[str, str]] = {}
    for f_el in root.iter("file"):
        fid = f_el.get("id")
        pu = f_el.findtext("pathurl")
        fn = f_el.findtext("name") or ""
        if fid and pu is not None and fid not in file_defs:
            file_defs[fid] = (pu, fn)

    entries: list[dict[str, Any]] = []
    for ci in root.iter("clipitem"):
        cid = ci.get("id") or ""
        clip_name = ci.findtext("name") or ""
        f_el = ci.find("file")
        if f_el is None:
            continue
        fid = f_el.get("id") or ""
        direct_pu = f_el.findtext("pathurl")
        direct_fn = f_el.findtext("name")
        is_backref = direct_pu is None
        if direct_pu is not None:
            pathurl = direct_pu
            file_name = direct_fn or ""
        else:
            pathurl, file_name = file_defs.get(fid, ("", ""))

        display_name = clip_name if clip_name == file_name or not file_name else f"{clip_name} (file: {file_name})"

        errors: list[str] = []
        has_double_encoding = False
        if not pathurl:
            errors.append("MISSING_PATHURL")
            decoded = ""
            uri_style = "missing"
            exists_host = False
            exists_ws = False
        else:
            has_double_encoding, uri_issues = analyze_pathurl_issues(pathurl)
            errors.extend(uri_issues)
            uri_style = classify_uri_style(pathurl)
            decoded = decode_file_uri_to_local_path(pathurl)
            exists_host = os.path.exists(decoded) and Path(decoded).is_file()
            ws_candidate = _resolve_workspace_candidate(decoded, ws_root)
            exists_ws = bool(ws_candidate and ws_candidate.is_file())

        decoded_basename = (
            (ntpath.basename(decoded) if "\\" in decoded else os.path.basename(decoded))
            if decoded
            else ""
        )
        name_basename_match = bool(
            decoded_basename and clip_name == file_name == decoded_basename
        )

        name_notes = _check_name_unicode_and_escaping(clip_name, file_name)
        xml_escaping_ok = (
            well_formed
            and "UNESCAPED_XML_AMPERSAND_IN_DOCUMENT" not in file_level_errors
            and not any(
                e in ("UNENCODED_SPACE", "UNENCODED_HASH", "UNENCODED_AMPERSAND_IN_URI", "UNENCODED_NON_ASCII", "MALFORMED_PERCENT_ESCAPE", "INVALID_UTF8_PERCENT_SEQUENCE")
                for e in errors
            )
        )

        entries.append(
            {
                "file_id": fid,
                "clipitem_id": cid,
                "is_file_ref": is_backref,
                "clip_name": clip_name,
                "file_name": file_name,
                "decoded_basename": decoded_basename,
                "name_basename_match": name_basename_match,
                "display_name": display_name,
                "pathurl": pathurl,
                "uri_style": uri_style,
                "decoded_path": decoded,
                "file_exists": exists_host,
                "exists_workspace_fallback": exists_ws,
                "double_encoding": has_double_encoding,
                "xml_escaping_ok": xml_escaping_ok,
                "name_characteristics": name_notes,
                "errors": errors,
            }
        )

    rel_name = (
        str(xml_path.relative_to(ws_root)).replace("\\", "/")
        if xml_path.is_relative_to(ws_root)
        else xml_path.name
    )

    return {
        "file": rel_name,
        "utf8_valid": utf8_valid,
        "bom": bom_type or "None",
        "well_formed": well_formed,
        "file_level_errors": file_level_errors,
        "total_clip_file_refs": len(entries),
        "unique_file_urls": len({e["pathurl"] for e in entries if e["pathurl"]}),
        "valid_escaping_count": sum(1 for e in entries if e["xml_escaping_ok"]),
        "double_encoded_count": sum(1 for e in entries if e["double_encoding"]),
        "file_exists_count": sum(1 for e in entries if e["file_exists"]),
        "basename_match_count": sum(1 for e in entries if e["name_basename_match"]),
        "entries": entries,
    }


def render_markdown_report(audits: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    lines.append("# PATH AUDIT RESULTS — XMEML Media Path, URI & Special Character Audit\n")
    lines.append(
        "Báo cáo kiểm toán độc lập cho từng `<clipitem>` / `<file>` trong các XML chẩn đoán:\n"
        "- **File ID / Clipitem ID / Name**: đối chiếu thẻ `<name>` và `<file id>`.\n"
        "- **pathurl & Decoded path**: decode URL thực tế sang đường dẫn tuyệt đối trên hệ điều hành đang chạy.\n"
        "- **File exists**: kiểm tra `os.path.exists()` + `Path.is_file()` trực tiếp trên đường dẫn sau khi decode.\n"
        "- **Double encoding**: phát hiện chuỗi `%25XX`.\n"
        "- **Unicode / XML escaping**: phát hiện BOM, UTF-8 hỏng, `&` chưa escape `&amp;`, `#`/`&`/khoảng trắng/non-ASCII thô trong `<pathurl>`, hoặc `&amp;` rò vào `<pathurl>`.\n"
    )

    lines.append("## 1. Tổng hợp theo từng file XML\n")
    lines.append(
        "| File XML | UTF-8 / BOM | Well-formed | Clip refs | URI RFC OK | Double Encoding | Name==Basename | `file_exists` (Host OS) | Ghi chú mức file |"
    )
    lines.append("| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | :--- |")
    for a in audits:
        fl_err = ", ".join(a.get("file_level_errors", [])) or "Không có"
        bom_txt = f"UTF-8 / {a.get('bom', 'None')}" if a.get("utf8_valid") else "INVALID UTF-8"
        n = a.get("total_clip_file_refs", 0)
        lines.append(
            f"| `{a['file']}` | {bom_txt} | {'PASS' if a.get('well_formed') else 'FAIL'} | "
            f"{n} | {a.get('valid_escaping_count', 0)}/{n} | {a.get('double_encoded_count', 0)} | "
            f"{a.get('basename_match_count', 0)}/{n} | {a.get('file_exists_count', 0)}/{n} | {fl_err} |"
        )

    lines.append("\n## 2. Chi tiết từng mục (File ID, Clipitem ID, Name, pathurl, Decoded, Exists, Double Encoding, Unicode/XML Escaping)\n")
    for a in audits:
        lines.append(f"### `{a['file']}`\n")
        if not a.get("entries"):
            lines.append("_Không có clipitem/file nào hoặc XML lỗi cú pháp._\n")
            continue
        lines.append(
            "| File ID | Clipitem ID | Name | pathurl | Decoded Path | Name==Basename | File Exists | Double Encoding | Unicode / XML Escaping |"
        )
        lines.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |")
        for e in a["entries"]:
            fid_label = f"`{e['file_id']}`" + (" *(ref)*" if e["is_file_ref"] else "")
            match_label = "TRUE" if e.get("name_basename_match") else "FALSE"
            exists_label = "TRUE" if e["file_exists"] else "FALSE"
            dbl_label = "YES (%25XX)" if e["double_encoding"] else "NO"
            esc_parts: list[str] = []
            esc_parts.append("XML_OK" if e["xml_escaping_ok"] else "URI_NON_RFC")
            if e["name_characteristics"]:
                esc_parts.extend(e["name_characteristics"])
            if e["errors"]:
                esc_parts.extend(e["errors"])
            esc_label = ", ".join(esc_parts)
            lines.append(
                f"| {fid_label} | `{e['clipitem_id']}` | `{e['display_name']}` | "
                f"`{e['pathurl']}` | `{e['decoded_path']}` | {match_label} | {exists_label} | {dbl_label} | {esc_label} |"
            )
        lines.append("")

    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Audit XMEML <pathurl> URIs, decoded local paths, file existence, double-encoding, and Unicode/XML escaping."
    )
    parser.add_argument(
        "xml_files",
        nargs="*",
        help="XML files to audit (defaults to uri_*.xml, 12*.xml, 08..11*.xml in diagnostics/ and char_split/).",
    )
    parser.add_argument(
        "--workspace",
        default=str(REPO_ROOT),
        help="Workspace root directory (defaults to repository root).",
    )
    parser.add_argument(
        "--md-out",
        default=str(Path(__file__).resolve().parent / "PATH_AUDIT_RESULTS.md"),
        help="Output Markdown audit path (default: diagnostics/PATH_AUDIT_RESULTS.md).",
    )
    parser.add_argument(
        "--json-out",
        default=str(Path(__file__).resolve().parent / "path_audit_results.json"),
        help="Output JSON audit path (default: diagnostics/path_audit_results.json).",
    )
    args = parser.parse_args()

    ws_root = Path(args.workspace).resolve()
    if args.xml_files:
        targets = [Path(p).resolve() for p in args.xml_files]
    else:
        diag_dir = Path(__file__).resolve().parent
        targets = sorted(diag_dir.glob("*.xml"))
        split_dir = diag_dir / "char_split"
        if split_dir.is_dir():
            targets.extend(sorted(split_dir.glob("*.xml")))

    audits = [audit_xml_file(p, workspace_root=ws_root) for p in targets]

    md_text = render_markdown_report(audits)
    Path(args.md_out).write_text(md_text, encoding="utf-8")
    Path(args.json_out).write_text(
        json.dumps(audits, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    for a in audits:
        n = a.get("total_clip_file_refs", 0)
        print(
            f"{a['file']:48s} wf={a.get('well_formed')} bom={a.get('bom')} "
            f"esc_ok={a.get('valid_escaping_count')}/{n} dbl={a.get('double_encoded_count')} "
            f"exists={a.get('file_exists_count')}/{n} file_errs={a.get('file_level_errors')}"
        )


if __name__ == "__main__":
    main()
