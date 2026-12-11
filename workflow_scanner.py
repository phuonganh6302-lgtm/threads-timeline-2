#!/usr/bin/env python3
"""
Phase 3.3 Production Workflow Helpers for Threads Timeline Builder.

Reuses the locked engines in prototype.py without altering any timeline rules:
  - Scans real Threads folders and pairs images with voiceovers.
  - Scans Gameplay Background folders against real Content Timeline duration D + 2*H.
  - Computes real Content Timeline plan preview and exact duration D.
  - Exports persistent XML + derived_audio WAVs and verifies every media reference on disk.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import prototype

IMAGE_EXTENSIONS: frozenset[str] = frozenset(
    {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
)
AUDIO_EXTENSIONS: frozenset[str] = frozenset(
    {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg"}
)
COMMON_ROLE_PREFIXES: tuple[str, ...] = (
    "threads_",
    "thread_",
    "voiceover_",
    "voice_",
    "image_",
    "audio_",
    "img_",
    "anh_",
    "pic_",
    "vo_",
)
COMMON_ROLE_SUFFIXES: tuple[str, ...] = (
    "_voiceover",
    "_threads",
    "_thread",
    "_image",
    "_voice",
    "_audio",
    "_img",
    "_vo",
)


def natural_sort_key(text: str) -> tuple[Any, ...]:
    parts = re.split(r"(\d+)", text.casefold())
    key: list[Any] = []
    for part in parts:
        if part.isdigit():
            key.append((0, int(part), part))
        elif part:
            key.append((1, 0, part))
    return tuple(key)


def _strip_role_affixes(stem: str) -> str:
    cleaned = unicodedata.normalize("NFC", stem).strip().casefold()
    changed = True
    while changed:
        changed = False
        for prefix in COMMON_ROLE_PREFIXES:
            if cleaned.startswith(prefix) and len(cleaned) > len(prefix):
                cleaned = cleaned[len(prefix) :].lstrip(" _-")
                changed = True
                break
    changed = True
    while changed:
        changed = False
        for suffix in COMMON_ROLE_SUFFIXES:
            if cleaned.endswith(suffix) and len(cleaned) > len(suffix):
                cleaned = cleaned[: -len(suffix)].rstrip(" _-")
                changed = True
                break
    return cleaned


def _extract_leading_index(stem: str) -> str | None:
    stripped = _strip_role_affixes(stem)
    m = re.match(r"^(\d+)(?:$|[\s._-]+)", stripped)
    if m:
        return str(int(m.group(1)))
    m_orig = re.match(r"^(?:[a-zA-Z]+[\s._-]+)?(\d+)(?:$|[\s._-]+)", stem.strip())
    if m_orig:
        return str(int(m_orig.group(1)))
    return None


def _normalized_slug(stem: str) -> str:
    stripped = _strip_role_affixes(stem)
    tokens = re.findall(r"[^\W_]+", stripped, flags=re.UNICODE)
    normalized_tokens: list[str] = []
    for tok in tokens:
        if tok.isdigit():
            normalized_tokens.append(str(int(tok)))
        else:
            normalized_tokens.append(tok)
    return "_".join(normalized_tokens)


def _probe_safe(path: Path, probe_fn=prototype.probe_media) -> tuple[prototype.MediaProbe | None, str | None]:
    try:
        return probe_fn(path), None
    except Exception as exc:
        return None, str(exc)


def scan_threads_folder(
    folder: Path,
    rate: prototype.RateSpec,
    probe_fn=prototype.probe_media,
) -> dict[str, Any]:
    """
    Scan a real Threads folder and deterministically pair images with voiceovers.

    Matching precedence:
      1. Exact filename stem match (case-insensitive NFC), e.g. post_01.png + post_01.mp3.
      2. Role-stripped normalized stem match, e.g. thread_01_bài đăng.png + vo_01_bài đăng.mp3.
      3. Unique leading/role numeric index match, e.g. thread_01.png + vo_01.mp3.
      4. Subfolder-per-item fallback if root has no direct media files and a subdir holds 1 image + 1 voiceover.
    """
    if not folder.exists():
        raise FileNotFoundError(f"Threads folder not found: {folder}")
    if not folder.is_dir():
        raise NotADirectoryError(f"Threads path is not a directory: {folder}")

    resolved_root = folder.resolve()

    direct_files = sorted(
        (
            p
            for p in resolved_root.iterdir()
            if p.is_file() and not p.name.startswith(".")
        ),
        key=lambda p: natural_sort_key(p.name),
    )

    images = [p for p in direct_files if p.suffix.lower() in IMAGE_EXTENSIONS]
    audios = [p for p in direct_files if p.suffix.lower() in AUDIO_EXTENSIONS]

    paired_records: list[tuple[Path, Path, str]] = []
    unmatched_images: list[Path] = []
    unmatched_audios: list[Path] = []
    warnings: list[str] = []

    if images or audios:
        used_audio_paths: set[Path] = set()
        audio_by_exact_stem: dict[str, list[Path]] = {}
        audio_by_norm_slug: dict[str, list[Path]] = {}
        audio_by_num_idx: dict[str, list[Path]] = {}

        for a in audios:
            exact_key = unicodedata.normalize("NFC", a.stem).casefold()
            audio_by_exact_stem.setdefault(exact_key, []).append(a)
            slug_key = _normalized_slug(a.stem)
            if slug_key:
                audio_by_norm_slug.setdefault(slug_key, []).append(a)
            num_key = _extract_leading_index(a.stem)
            if num_key is not None:
                audio_by_num_idx.setdefault(num_key, []).append(a)

        remaining_images: list[Path] = []
        # Pass 1: exact stem
        for img in images:
            exact_key = unicodedata.normalize("NFC", img.stem).casefold()
            cands = [a for a in audio_by_exact_stem.get(exact_key, []) if a not in used_audio_paths]
            if len(cands) == 1:
                used_audio_paths.add(cands[0])
                paired_records.append((img, cands[0], "exact_stem"))
            else:
                remaining_images.append(img)

        # Pass 2: normalized stem (after stripping thread_/vo_/etc.)
        remaining_after_slug: list[Path] = []
        for img in remaining_images:
            slug_key = _normalized_slug(img.stem)
            cands = (
                [a for a in audio_by_norm_slug.get(slug_key, []) if a not in used_audio_paths]
                if slug_key
                else []
            )
            if len(cands) == 1:
                used_audio_paths.add(cands[0])
                paired_records.append((img, cands[0], "normalized_stem"))
            else:
                remaining_after_slug.append(img)

        # Pass 3: unique leading numeric index
        for img in remaining_after_slug:
            num_key = _extract_leading_index(img.stem)
            cands = (
                [a for a in audio_by_num_idx.get(num_key, []) if a not in used_audio_paths]
                if num_key is not None
                else []
            )
            if len(cands) == 1:
                used_audio_paths.add(cands[0])
                paired_records.append((img, cands[0], "numeric_index"))
            else:
                if len(cands) > 1:
                    warnings.append(
                        f"Ambiguous audio match for '{img.name}' (index {num_key}): "
                        + ", ".join(c.name for c in cands)
                    )
                unmatched_images.append(img)

        unmatched_audios = [a for a in audios if a not in used_audio_paths]
    else:
        # Subfolder-per-item fallback
        subdirs = sorted(
            (
                d
                for d in resolved_root.iterdir()
                if d.is_dir()
                and not d.name.startswith(".")
                and d.name not in {"derived_audio", "__pycache__"}
            ),
            key=lambda d: natural_sort_key(d.name),
        )
        for sub in subdirs:
            sub_files = sorted(
                (p for p in sub.iterdir() if p.is_file() and not p.name.startswith(".")),
                key=lambda p: natural_sort_key(p.name),
            )
            sub_imgs = [p for p in sub_files if p.suffix.lower() in IMAGE_EXTENSIONS]
            sub_auds = [p for p in sub_files if p.suffix.lower() in AUDIO_EXTENSIONS]
            if len(sub_imgs) == 1 and len(sub_auds) == 1:
                paired_records.append((sub_imgs[0], sub_auds[0], "subfolder_pair"))
            else:
                unmatched_images.extend(sub_imgs)
                unmatched_audios.extend(sub_auds)
                if sub_imgs or sub_auds:
                    warnings.append(
                        f"Subfolder '{sub.name}' has {len(sub_imgs)} image(s) and {len(sub_auds)} audio file(s); expected 1+1."
                    )

    paired_records.sort(key=lambda rec: natural_sort_key(rec[0].name))

    items: list[dict[str, Any]] = []
    invalid_files: list[dict[str, Any]] = []

    for idx, (img_path, vo_path, match_rule) in enumerate(paired_records, start=1):
        img_probe, img_err = _probe_safe(img_path, probe_fn)
        vo_probe, vo_err = _probe_safe(vo_path, probe_fn)

        errors: list[str] = []
        if img_err:
            errors.append(f"Image unreadable: {img_err}")
            invalid_files.append({"path": str(img_path), "name": img_path.name, "reason": img_err})
        elif img_probe is not None and (
            not img_probe.has_video
            or (img_probe.width or 0) <= 0
            or (img_probe.height or 0) <= 0
        ):
            msg = (
                "Image file has no video/image stream"
                if not img_probe.has_video
                else f"Image file has invalid dimensions ({img_probe.width}x{img_probe.height})"
            )
            errors.append(msg)
            invalid_files.append({"path": str(img_path), "name": img_path.name, "reason": msg})

        if vo_err:
            errors.append(f"Voiceover unreadable: {vo_err}")
            invalid_files.append({"path": str(vo_path), "name": vo_path.name, "reason": vo_err})
        elif vo_probe is not None and (not vo_probe.has_audio or vo_probe.duration_seconds <= 0):
            msg = "Voiceover has no valid positive-duration audio stream"
            errors.append(msg)
            invalid_files.append({"path": str(vo_path), "name": vo_path.name, "reason": msg})

        vo_dur = vo_probe.duration_seconds if vo_probe is not None else 0.0
        vo_raw_frames = (
            prototype.voiceover_seconds_to_frames(vo_dur, rate)
            if vo_probe is not None and vo_dur > 0
            else 0
        )

        items.append(
            {
                "id": f"item_{idx:02d}",
                "description": f"{img_path.name} + {vo_path.name} ({match_rule})",
                "match_rule": match_rule,
                "image": str(img_path.resolve()),
                "image_name": img_path.name,
                "image_width": img_probe.width if img_probe else None,
                "image_height": img_probe.height if img_probe else None,
                "voiceover": str(vo_path.resolve()),
                "voiceover_name": vo_path.name,
                "voiceover_duration_seconds": vo_dur,
                "voiceover_raw_frames": vo_raw_frames,
                "meme": None,
                "meme_enabled": False,
                "meme_duration_seconds": 2.0,
                "meme_audio_enabled": True,
                "valid": len(errors) == 0,
                "error": "; ".join(errors) if errors else None,
            }
        )

    return {
        "exists": True,
        "folder": str(resolved_root),
        "matched_count": len(items),
        "valid_item_count": sum(1 for it in items if it["valid"]),
        "items": items,
        "unmatched_images": [
            {"path": str(p.resolve()), "name": p.name} for p in unmatched_images
        ],
        "unmatched_voiceovers": [
            {"path": str(p.resolve()), "name": p.name} for p in unmatched_audios
        ],
        "invalid_files": invalid_files,
        "warnings": warnings,
    }


def scan_background_folder(
    background_dir: Path,
    rate: prototype.RateSpec,
    required_content_frames: int | None = None,
    handle_seconds: float = prototype.DEFAULT_BACKGROUND_HANDLE_SECONDS,
    supported_extensions: tuple[str, ...] | list[str] = prototype.DEFAULT_BACKGROUND_EXTENSIONS,
    probe_fn=prototype.probe_media,
) -> dict[str, Any]:
    """
    Scan a Gameplay Background folder and check which videos satisfy the locked
    Auto Background V1 rule: source_total_frames >= D + 2 * H (10s hidden handles).
    """
    if not background_dir.exists():
        raise FileNotFoundError(f"Background folder not found: {background_dir}")
    if not background_dir.is_dir():
        raise NotADirectoryError(f"Background path is not a directory: {background_dir}")

    ext_set = {
        (e.lower() if e.startswith(".") else f".{e.lower()}")
        for e in supported_extensions
    } or set(prototype.DEFAULT_BACKGROUND_EXTENSIONS)

    resolved_dir = background_dir.resolve()
    all_files = sorted(
        (p for p in resolved_dir.iterdir() if p.is_file() and not p.name.startswith(".")),
        key=lambda p: natural_sort_key(p.name),
    )

    handle_frames = prototype.background_handle_frames(rate, handle_seconds)
    req_d = required_content_frames if (required_content_frames and required_content_frames > 0) else None
    req_window = (req_d + 2 * handle_frames) if req_d is not None else None

    candidates: list[dict[str, Any]] = []
    valid_count = 0
    eligible_count = 0
    too_short_count = 0
    invalid_count = 0

    for cand in all_files:
        if cand.suffix.lower() not in ext_set:
            invalid_count += 1
            candidates.append(
                {
                    "filename": cand.name,
                    "path": str(cand),
                    "valid": False,
                    "has_video": False,
                    "has_audio": False,
                    "duration_seconds": None,
                    "source_total_frames": None,
                    "eligible_for_duration": False if req_window is not None else None,
                    "rejection_reason": f"unsupported_extension ({cand.suffix.lower() or 'none'})",
                }
            )
            continue

        probe, err = _probe_safe(cand, probe_fn)
        if err or probe is None:
            invalid_count += 1
            candidates.append(
                {
                    "filename": cand.name,
                    "path": str(cand),
                    "valid": False,
                    "has_video": False,
                    "has_audio": False,
                    "duration_seconds": None,
                    "source_total_frames": None,
                    "eligible_for_duration": False if req_window is not None else None,
                    "rejection_reason": f"corrupt_or_unreadable_video: {err}",
                }
            )
            continue

        if probe.is_still or not probe.has_video:
            invalid_count += 1
            candidates.append(
                {
                    "filename": cand.name,
                    "path": str(cand),
                    "valid": False,
                    "has_video": probe.has_video,
                    "has_audio": probe.has_audio,
                    "duration_seconds": probe.duration_seconds,
                    "source_total_frames": None,
                    "eligible_for_duration": False if req_window is not None else None,
                    "rejection_reason": "no_gameplay_video_stream (still/audio/attached_pic only)",
                }
            )
            continue

        src_frames = prototype.background_source_total_frames(probe, rate)
        if src_frames <= 0:
            invalid_count += 1
            candidates.append(
                {
                    "filename": cand.name,
                    "path": str(cand),
                    "valid": False,
                    "has_video": True,
                    "has_audio": probe.has_audio,
                    "duration_seconds": probe.duration_seconds,
                    "source_total_frames": src_frames,
                    "eligible_for_duration": False if req_window is not None else None,
                    "rejection_reason": "zero_video_frames",
                }
            )
            continue

        valid_count += 1
        eligible: bool | None = None
        reason: str | None = None
        if req_window is not None:
            eligible = src_frames >= req_window
            if eligible:
                eligible_count += 1
            else:
                too_short_count += 1
                reason = (
                    f"too_short: source={src_frames}f < required={req_window}f "
                    f"(D={req_d}f + 2*H={2 * handle_frames}f)"
                )

        candidates.append(
            {
                "filename": cand.name,
                "path": str(cand),
                "valid": True,
                "has_video": True,
                "has_audio": probe.has_audio,
                "duration_seconds": prototype.frames_to_seconds_rational(src_frames, rate),
                "source_total_frames": src_frames,
                "eligible_for_duration": eligible,
                "rejection_reason": reason,
            }
        )

    return {
        "exists": True,
        "folder": str(resolved_dir),
        "handle_seconds": handle_seconds,
        "handle_frames": handle_frames,
        "required_content_frames": req_d,
        "required_window_frames": req_window,
        "total_files": len(candidates),
        "valid_count": valid_count,
        "eligible_count": eligible_count,
        "too_short_count": too_short_count,
        "invalid_count": invalid_count,
        "candidates": candidates,
    }


def plan_to_ui_summary(
    plan: prototype.TimelinePlan,
    url_host: str = "localhost",
) -> dict[str, Any]:
    """
    Convert a computed prototype.TimelinePlan into the exact ParsedSequenceSummary
    structure rendered by the NLE timeline track map & Clip Inspector.
    """
    file_ids: dict[Path, str] = {}
    for clip in [*plan.video_clips, *plan.audio_clips]:
        if clip.media_path not in file_ids:
            file_ids[clip.media_path] = f"file-{len(file_ids) + 1}"

    v_by_track: dict[int, list[prototype.ClipPlacement]] = {
        i: [] for i in range(1, plan.video_track_count + 1)
    }
    for c in plan.video_clips:
        v_by_track.setdefault(c.track_index, []).append(c)

    a_by_track: dict[int, list[prototype.ClipPlacement]] = {
        i: [] for i in range(1, plan.audio_track_count + 1)
    }
    for c in plan.audio_clips:
        a_by_track.setdefault(c.track_index, []).append(c)

    link_lookup: dict[str, list[tuple[prototype.ClipPlacement, int, int]]] = {}
    for t_idx, clips in v_by_track.items():
        for c_idx, c in enumerate(clips, start=1):
            if c.link_group_id:
                link_lookup.setdefault(c.link_group_id, []).append((c, t_idx, c_idx))
    for t_idx, clips in a_by_track.items():
        for c_idx, c in enumerate(clips, start=1):
            if c.link_group_id:
                link_lookup.setdefault(c.link_group_id, []).append((c, t_idx, c_idx))

    def _serialize_track(t_idx: int, media_kind: str, clips: list[prototype.ClipPlacement]) -> dict[str, Any]:
        serialized_clips = []
        for c in clips:
            links = []
            if c.link_group_id and c.link_group_id in link_lookup:
                for linked_c, lt, lc in link_lookup[c.link_group_id]:
                    links.append(
                        {
                            "linkclipref": linked_c.clip_id,
                            "mediatype": linked_c.media_type,
                            "trackindex": lt,
                            "clipindex": lc,
                        }
                    )
            serialized_clips.append(
                {
                    "id": c.clip_id,
                    "name": c.name,
                    "start": c.start_frame,
                    "end": c.end_frame,
                    "inFrame": c.in_frame,
                    "outFrame": c.out_frame,
                    "duration": c.out_frame - c.in_frame,
                    "isStill": c.probe.is_still,
                    "fileId": file_ids[c.media_path],
                    "pathurl": prototype.path_to_file_url(c.media_path, host=url_host),
                    "diskPath": str(c.media_path.resolve()),
                    "mediaKind": media_kind,
                    "trackIndex": t_idx,
                    "links": links,
                }
            )
        return {"index": t_idx, "mediaKind": media_kind, "clips": serialized_clips}

    return {
        "name": plan.sequence_name,
        "duration": plan.total_frames,
        "timebase": plan.rate.timebase,
        "ntsc": plan.rate.ntsc,
        "width": plan.width,
        "height": plan.height,
        "sampleRate": plan.audio_sample_rate,
        "audioDepth": plan.audio_depth,
        "channelCount": plan.audio_channels,
        "videoTracks": [
            _serialize_track(i, "video", v_by_track.get(i, []))
            for i in range(1, plan.video_track_count + 1)
        ],
        "audioTracks": [
            _serialize_track(i, "audio", a_by_track.get(i, []))
            for i in range(1, plan.audio_track_count + 1)
        ],
        "uniqueFilesCount": len(file_ids),
    }


def preview_content_timeline(
    manifest_path: Path,
    settings_path: Path,
    url_host: str = "localhost",
) -> dict[str, Any]:
    """
    Compute the REAL Content Timeline plan and exact duration D from the active
    manifest & settings (never from sample XML), without emitting XML or WAVs yet.
    """
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
    items, pop_path = prototype.load_manifest_items(
        manifest_data,
        manifest_path.parent,
        settings=settings,
        settings_base_dir=settings_path.resolve().parent,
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

    missing = [str(p) for p in sorted(paths_to_probe) if not p.is_file()]
    if missing:
        raise FileNotFoundError(
            "Missing media files for timeline preview:\n- " + "\n- ".join(missing)
        )

    probes = {p: prototype.probe_media(p) for p in sorted(paths_to_probe)}

    # 1. Always compute exact locked Content Timeline duration D first (independent of V1/A6 readiness)
    content_settings = json.loads(json.dumps(settings))
    if isinstance(content_settings.get("background"), dict):
        content_settings["background"]["enabled"] = False
    if isinstance(content_settings.get("music"), dict):
        content_settings["music"]["enabled"] = False

    # Frame placement for V2, V3, A1, A2, A3 is identical in embedded vs wav_fallback mode;
    # using embedded mode here computes exact D & track positions without writing WAVs prematurely.
    content_plan = prototype.compute_timeline_plan(
        items=items,
        probes=probes,
        settings=content_settings,
        pop_path=pop_path,
        meme_audio_mode="embedded",
    )

    active_plan = content_plan
    bg_enabled = bool((settings.get("background") or {}).get("enabled"))
    music_enabled = bool((settings.get("music") or {}).get("enabled"))
    optional_warnings: list[str] = []

    if bg_enabled or music_enabled:
        try:
            active_plan = prototype.compute_timeline_plan(
                items=items,
                probes=probes,
                settings=settings,
                pop_path=pop_path,
                meme_audio_mode="embedded",
            )
        except Exception as exc:
            # Try isolating background vs music so one incomplete setting does not hide the other
            if bg_enabled and music_enabled:
                only_bg_settings = json.loads(json.dumps(settings))
                only_bg_settings["music"]["enabled"] = False
                try:
                    active_plan = prototype.compute_timeline_plan(
                        items=items,
                        probes=probes,
                        settings=only_bg_settings,
                        pop_path=pop_path,
                        meme_audio_mode="embedded",
                    )
                    optional_warnings.append(f"Music A6 preview pending: {exc}")
                except Exception as bg_exc:
                    only_music_settings = json.loads(json.dumps(settings))
                    only_music_settings["background"]["enabled"] = False
                    try:
                        active_plan = prototype.compute_timeline_plan(
                            items=items,
                            probes=probes,
                            settings=only_music_settings,
                            pop_path=pop_path,
                            meme_audio_mode="embedded",
                        )
                        optional_warnings.append(f"Background V1 preview pending: {bg_exc}")
                    except Exception:
                        optional_warnings.append(str(exc))
            else:
                optional_warnings.append(str(exc))

    return {
        "ok": True,
        "total_frames": content_plan.total_frames,
        "total_seconds": prototype.frames_to_seconds_rational(
            content_plan.total_frames, content_plan.rate
        ),
        "rate": {
            "timebase": content_plan.rate.timebase,
            "ntsc": content_plan.rate.ntsc,
            "fps_numerator": content_plan.rate.fps_numerator,
            "fps_denominator": content_plan.rate.fps_denominator,
            "exact_fps": content_plan.rate.exact_fps,
        },
        "item_summaries": content_plan.item_summaries,
        "preview_warnings": optional_warnings,
        "summary": plan_to_ui_summary(active_plan, url_host=url_host),
    }


def export_and_verify_timeline(
    manifest_path: Path,
    settings_path: Path,
    output_path: Path,
    meme_audio_mode: str = "wav_fallback",
    url_host: str = "localhost",
    ffprobe_log_path: Path | None = None,
    dtd_path: Path = prototype.DEFAULT_DTD_PATH,
) -> dict[str, Any]:
    """
    Generate XMEML v5 + persistent derived WAVs into `output_path` directory,
    then re-open the exported XML and validate DTD, structural invariants,
    every disk media reference, and Meme A3 status before reporting success.
    """
    resolved_output = output_path.resolve()
    plan = prototype.generate_timeline_xml(
        manifest_path=manifest_path,
        settings_path=settings_path,
        output_path=resolved_output,
        url_host=url_host,
        meme_audio_mode=meme_audio_mode,
        derived_audio_dir=None,  # Persistent: <output_dir>/derived_audio/<output_stem>/
        ffprobe_log_path=ffprobe_log_path,
    )

    # Re-parse written XML from disk & verify 100% of referenced files exist
    tree = ET.parse(resolved_output)
    xml_root = tree.getroot()
    prototype.assert_valid_xmeml(
        xml_root,
        check_local_paths_exist=True,
        dtd_path=dtd_path,
    )

    media_entries = prototype.generate_media_report(xml_root)
    missing_entries = [e for e in media_entries if not e["exists_on_disk"]]
    if missing_entries:
        missing_list = "\n- ".join(
            f"{e['file_id']} ({e['name']}): {e['decoded_path']}"
            for e in missing_entries
        )
        raise FileNotFoundError(
            f"Export verification failed: missing media references on disk:\n- {missing_list}"
        )

    meme_entries = prototype.diagnose_meme_audio_a3(
        xml_root, manifest_path=manifest_path, check_disk=True
    )
    bad_meme = [
        e
        for e in meme_entries
        if e["status"]
        in {"A3_MEDIA_OFFLINE", "A3_MISSING_UNEXPECTEDLY", "A3_XML_STRUCTURE_INVALID"}
    ]
    if bad_meme:
        bad_summary = "; ".join(f"{e['item_id']}:{e['status']}" for e in bad_meme)
        raise RuntimeError(f"Meme Audio A3 verification failed: {bad_summary}")

    derived_dir = resolved_output.parent / "derived_audio" / resolved_output.stem
    derived_wavs = (
        [
            {"name": p.name, "path": str(p.resolve())}
            for p in sorted(derived_dir.glob("*.wav"))
        ]
        if derived_dir.is_dir()
        else []
    )

    validation_report = "\n".join(
        [
            f"[PASS] Well-formed XML: '{resolved_output}'",
            f"[PASS] Official XMEML v5 DTD Validation ({dtd_path.name}): '{resolved_output}'",
            f"[PASS] Structural & Referential Validation: '{resolved_output}'",
            f"[PASS] All Media References Verified Online: {len(media_entries)}/{len(media_entries)} file(s)",
        ]
    )

    return {
        "ok": True,
        "output_path": str(resolved_output),
        "output_name": resolved_output.name,
        "derived_audio_dir": str(derived_dir) if derived_dir.is_dir() else None,
        "derived_wavs": derived_wavs,
        "total_frames": plan.total_frames,
        "total_seconds": prototype.frames_to_seconds_rational(plan.total_frames, plan.rate),
        "video_clips_count": len(plan.video_clips),
        "audio_clips_count": len(plan.audio_clips),
        "media_check": {
            "total_files": len(media_entries),
            "existing_files": len(media_entries) - len(missing_entries),
            "missing_files": [],
            "all_files_online": True,
        },
        "summary": plan_to_ui_summary(plan, url_host=url_host),
        "generation_report": (
            f"Exported '{resolved_output}' | sequence='{plan.sequence_name}' | "
            f"frames={plan.total_frames} ({plan.total_frames / plan.rate.exact_fps:.3f}s) | "
            f"V clips={len(plan.video_clips)} | A clips={len(plan.audio_clips)} | "
            f"derived_wavs={len(derived_wavs)} | verified={len(media_entries)}/{len(media_entries)} online"
        ),
        "validation_report": validation_report,
        "media_report": prototype.format_media_report(media_entries),
        "meme_audio_report": prototype.format_meme_audio_report(meme_entries),
        "background_report": (
            prototype.format_background_report(plan)
            if plan.background_selection is not None
            else None
        ),
        "music_report": (
            prototype.format_music_report(plan)
            if plan.music_selection is not None
            else None
        ),
    }


def _rate_from_settings(settings_path: Path) -> prototype.RateSpec:
    if settings_path.is_file():
        cfg = json.loads(settings_path.read_text(encoding="utf-8"))
        seq = cfg.get("sequence", {})
        return prototype.compute_rate_spec(
            int(seq.get("fps_numerator", 30)),
            int(seq.get("fps_denominator", 1)),
        )
    return prototype.compute_rate_spec(30, 1)


def _configure_utf8_stdio() -> None:
    """Ensure stdout/stderr always emit UTF-8 on Windows (avoid cp1252 UnicodeEncodeError)."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def main() -> None:
    _configure_utf8_stdio()
    parser = argparse.ArgumentParser(
        description="Threads Timeline Builder — Phase 3.3 Production Workflow Scanner & Exporter."
    )
    parser.add_argument("--scan-threads", default=None, help="Scan a Threads content folder.")
    parser.add_argument("--scan-background", default=None, help="Scan a Gameplay Background folder.")
    parser.add_argument("--preview-plan", action="store_true", help="Compute real Content Timeline plan JSON.")
    parser.add_argument("--export-and-verify", action="store_true", help="Export persistent XML + derived WAVs and verify all media references.")
    parser.add_argument("--settings", default="settings.json")
    parser.add_argument("--manifest", default="test_manifest.json")
    parser.add_argument("--output", default="Threads_Timeline_Generated.xml")
    parser.add_argument("--required-frames", type=int, default=None)
    parser.add_argument("--handle-seconds", type=float, default=prototype.DEFAULT_BACKGROUND_HANDLE_SECONDS)
    parser.add_argument("--url-host", default="localhost")
    parser.add_argument("--meme-audio-mode", choices=prototype.VALID_MEME_AUDIO_MODES, default="wav_fallback")
    parser.add_argument("--ffprobe-log", default=None)
    parser.add_argument("--dtd", default=str(prototype.DEFAULT_DTD_PATH))
    args = parser.parse_args()

    settings_path = Path(args.settings)
    rate = _rate_from_settings(settings_path)

    if args.scan_threads:
        res = scan_threads_folder(Path(args.scan_threads), rate=rate)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return

    if args.scan_background:
        exts = prototype.DEFAULT_BACKGROUND_EXTENSIONS
        if settings_path.is_file():
            cfg = json.loads(settings_path.read_text(encoding="utf-8"))
            exts = tuple(cfg.get("background", {}).get("supported_extensions", exts))
        res = scan_background_folder(
            Path(args.scan_background),
            rate=rate,
            required_content_frames=args.required_frames,
            handle_seconds=args.handle_seconds,
            supported_extensions=exts,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return

    if args.preview_plan:
        res = preview_content_timeline(
            manifest_path=Path(args.manifest),
            settings_path=settings_path,
            url_host=args.url_host,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return

    if args.export_and_verify:
        res = export_and_verify_timeline(
            manifest_path=Path(args.manifest),
            settings_path=settings_path,
            output_path=Path(args.output),
            meme_audio_mode=args.meme_audio_mode,
            url_host=args.url_host,
            ffprobe_log_path=Path(args.ffprobe_log) if args.ffprobe_log else None,
            dtd_path=Path(args.dtd),
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return

    parser.print_help()


if __name__ == "__main__":
    main()
