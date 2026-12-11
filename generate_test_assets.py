#!/usr/bin/env python3
"""
Generate synthetic test media assets and a test manifest using FFmpeg.

Reads sequence dimensions, frame rate, and audio sample rate from settings.json
so nothing is hardcoded.

Dataset created in ./test_assets:
  - 6 PNG images (including Unicode, spaces, and special characters in filenames)
  - 6 MP3 voiceover files
  - 2 MP4 meme videos WITH audio (long 5.0s and short 1.2s)
  - 1 MP4 meme video WITHOUT audio (2.0s)
  - 1 shared Pop SFX audio file (0.8s, testing Pop > 0.5s gap rule)
  - test_manifest.json covering all 10 prototype test cases
"""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path
from typing import Any


def find_font_path() -> str | None:
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "C:/Windows/Fonts/arial.ttf",
    ]
    for candidate in candidates:
        if Path(candidate).exists():
            return candidate
    return None


def escape_drawtext(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "\\'")
        .replace("%", "\\%")
    )


def run_ffmpeg(args: list[str]) -> None:
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *args]
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"FFmpeg failed ({' '.join(cmd)}):\n{(result.stderr or '').strip()}"
        )


def make_png(
    output_path: Path,
    width: int,
    height: int,
    bg_color: str,
    label: str,
    font_path: str | None,
) -> None:
    vf_parts = [
        f"drawbox=x=60:y=60:w={width - 120}:h={height - 120}:color=white@0.18:t=4"
    ]
    if font_path:
        safe_font = font_path.replace("\\", "/").replace(":", "\\:")
        safe_label = escape_drawtext(label)
        vf_parts.append(
            f"drawtext=fontfile='{safe_font}':text='{safe_label}':"
            "fontcolor=white:fontsize=54:x=(w-text_w)/2:y=(h-text_h)/2"
        )
    run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            f"color=c={bg_color}:s={width}x{height}:d=1",
            "-vf",
            ",".join(vf_parts),
            "-frames:v",
            "1",
            str(output_path),
        ]
    )


def make_mp3(
    output_path: Path,
    duration_sec: float,
    freq_hz: int,
    sample_rate: int,
    channels: int,
) -> None:
    fade_out_start = max(0.0, duration_sec - 0.08)
    af = (
        f"volume=0.35,"
        f"afade=t=in:st=0:d=0.05,"
        f"afade=t=out:st={fade_out_start:.3f}:d=0.08"
    )
    run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={freq_hz}:sample_rate={sample_rate}:duration={duration_sec}",
            "-af",
            af,
            "-ac",
            str(channels),
            "-ar",
            str(sample_rate),
            "-c:a",
            "libmp3lame",
            "-b:a",
            "192k",
            str(output_path),
        ]
    )


def make_mp4_meme(
    output_path: Path,
    width: int,
    height: int,
    fps_str: str,
    duration_sec: float,
    bg_color: str,
    label: str,
    font_path: str | None,
    with_audio: bool,
    audio_freq_hz: int,
    sample_rate: int,
    channels: int,
) -> None:
    box_w = max(200, int(width * 0.72))
    box_h = max(200, int(height * 0.36))
    box_x = (width - box_w) // 2
    box_y = (height - box_h) // 2

    vf_parts = [
        f"drawbox=x={box_x}:y={box_y}:w={box_w}:h={box_h}:color=black@0.45:t=fill",
        f"drawbox=x={box_x}:y={box_y}:w={box_w}:h={box_h}:color=yellow@0.9:t=6",
    ]
    if font_path:
        safe_font = font_path.replace("\\", "/").replace(":", "\\:")
        safe_label = escape_drawtext(label)
        vf_parts.append(
            f"drawtext=fontfile='{safe_font}':text='{safe_label}':"
            "fontcolor=yellow:fontsize=46:x=(w-text_w)/2:y=(h-text_h)/2"
        )
        vf_parts.append(
            f"drawtext=fontfile='{safe_font}':text='t=%{{pts\\:hms}}':"
            "fontcolor=white:fontsize=38:x=(w-text_w)/2:y=(h-text_h)/2+80"
        )

    args = [
        "-f",
        "lavfi",
        "-i",
        f"color=c={bg_color}:s={width}x{height}:r={fps_str}:d={duration_sec}",
    ]
    if with_audio:
        args.extend(
            [
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency={audio_freq_hz}:sample_rate={sample_rate}:duration={duration_sec}",
            ]
        )

    args.extend(["-vf", ",".join(vf_parts)])
    args.extend(["-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", fps_str])

    if with_audio:
        args.extend(
            [
                "-c:a",
                "aac",
                "-ar",
                str(sample_rate),
                "-ac",
                str(channels),
                "-b:a",
                "192k",
                "-shortest",
            ]
        )
    else:
        args.append("-an")

    args.extend(["-movflags", "+faststart", str(output_path)])
    run_ffmpeg(args)


def make_pop_wav(
    output_path: Path,
    duration_sec: float,
    sample_rate: int,
    channels: int,
) -> None:
    # Distinct short percussive burst followed by tail up to exact duration_sec (0.8s)
    af = "volume=0.5,afade=t=in:st=0:d=0.01,afade=t=out:st=0.12:d=0.68"
    run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=880:sample_rate={sample_rate}:duration={duration_sec}",
            "-af",
            af,
            "-ac",
            str(channels),
            "-ar",
            str(sample_rate),
            "-c:a",
            "pcm_s16le",
            str(output_path),
        ]
    )


def generate_all(
    settings_path: Path,
    assets_dir: Path,
    manifest_path: Path,
    force: bool = False,
) -> dict[str, Any]:
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    seq = settings["sequence"]
    width = int(seq["width"])
    height = int(seq["height"])
    fps_num = int(seq["fps_numerator"])
    fps_den = int(seq["fps_denominator"])
    fps_str = f"{fps_num}/{fps_den}" if fps_den != 1 else str(fps_num)
    sample_rate = int(seq["audio_sample_rate"])
    channels = int(seq.get("audio_channels", 2))

    assets_dir.mkdir(parents=True, exist_ok=True)
    font_path = find_font_path()

    png_specs = [
        ("thread_01_bài đăng đầu.png", "#1B263B", "THREAD 01 - UNICODE"),
        ("thread_02_space test.png", "#2B2D42", "THREAD 02 - SPACES"),
        ("thread_03_special#&char.png", "#3A0CA3", "THREAD 03 - SPECIAL #&"),
        ("thread_04.png", "#1D3557", "THREAD 04 - NO MEME"),
        ("thread_05.png", "#2D6A4F", "THREAD 05 - MUTED MEME"),
        ("thread_06.png", "#5C164E", "THREAD 06 - LAST ITEM"),
    ]
    for filename, color, label in png_specs:
        target = assets_dir / filename
        if force or not target.exists():
            make_png(target, width, height, color, label, font_path)

    vo_specs = [
        ("vo_01_bài đọc.mp3", 2.5, 330),
        ("vo_02_space test.mp3", 3.0, 370),
        ("vo_03.mp3", 2.0, 415),
        ("vo_04.mp3", 2.8, 440),
        ("vo_05.mp3", 2.2, 494),
        ("vo_06.mp3", 3.5, 523),
    ]
    for filename, dur, freq in vo_specs:
        target = assets_dir / filename
        if force or not target.exists():
            make_mp3(target, dur, freq, sample_rate, channels)

    meme_specs = [
        (
            "meme_01_long_with_audio.mp4",
            5.0,
            "#7F1D1D",
            "MEME LONG 5.0s (WITH AUDIO)",
            True,
            660,
        ),
        (
            "meme_02_short_with_audio.mp4",
            1.2,
            "#78350F",
            "MEME SHORT 1.2s (WITH AUDIO)",
            True,
            740,
        ),
        (
            "meme_03_no_audio.mp4",
            2.0,
            "#312E81",
            "MEME 2.0s (NO AUDIO STREAM)",
            False,
            0,
        ),
    ]
    for filename, dur, color, label, with_audio, freq in meme_specs:
        target = assets_dir / filename
        if force or not target.exists():
            make_mp4_meme(
                target,
                width,
                height,
                fps_str,
                dur,
                color,
                label,
                font_path,
                with_audio,
                freq,
                sample_rate,
                channels,
            )

    pop_path = assets_dir / "pop_sfx.wav"
    if force or not pop_path.exists():
        make_pop_wav(pop_path, 0.8, sample_rate, channels)

    # 6 consecutive items covering all test cases with mandatory shared Pop (0.8s)
    manifest = {
        "pop_audio": str((assets_dir / "pop_sfx.wav").as_posix()),
        "items": [
            {
                "id": "item_01",
                "description": "PNG+MP3, meme longer (5.0s) capped at 2.0s with audio, Pop 0.8s overlaps last 0.8s of meme, Unicode path",
                "image": str((assets_dir / "thread_01_bài đăng đầu.png").as_posix()),
                "voiceover": str((assets_dir / "vo_01_bài đọc.mp3").as_posix()),
                "meme": str((assets_dir / "meme_01_long_with_audio.mp4").as_posix()),
                "meme_enabled": True,
                "meme_duration_seconds": 2.0,
                "meme_audio_enabled": True,
            },
            {
                "id": "item_02",
                "description": "Meme shorter (1.2s) than 2.5s config (no loop/freeze), Pop 0.8s overlaps last 0.8s of 1.2s meme, spaces in path",
                "image": str((assets_dir / "thread_02_space test.png").as_posix()),
                "voiceover": str((assets_dir / "vo_02_space test.mp3").as_posix()),
                "meme": str((assets_dir / "meme_02_short_with_audio.mp4").as_posix()),
                "meme_enabled": True,
                "meme_duration_seconds": 2.5,
                "meme_audio_enabled": True,
            },
            {
                "id": "item_03",
                "description": "Meme WITHOUT audio stream (A3 omitted even when meme_audio_enabled=true), special #& path, Pop 0.8s",
                "image": str((assets_dir / "thread_03_special#&char.png").as_posix()),
                "voiceover": str((assets_dir / "vo_03.mp3").as_posix()),
                "meme": str((assets_dir / "meme_03_no_audio.mp4").as_posix()),
                "meme_enabled": True,
                "meme_duration_seconds": 1.5,
                "meme_audio_enabled": True,
            },
            {
                "id": "item_04",
                "description": "PNG+MP3 only (no meme): V2 holds across VO + 0.8s Pop transition, Pop 0.8s on A2",
                "image": str((assets_dir / "thread_04.png").as_posix()),
                "voiceover": str((assets_dir / "vo_04.mp3").as_posix()),
                "meme": None,
                "meme_enabled": False,
                "meme_duration_seconds": 0.0,
                "meme_audio_enabled": False,
            },
            {
                "id": "item_05",
                "description": "Meme with audio stream but meme_audio_enabled=false (A3 omitted), Pop 0.8s overlaps last 0.8s of 1.8s meme",
                "image": str((assets_dir / "thread_05.png").as_posix()),
                "voiceover": str((assets_dir / "vo_05.mp3").as_posix()),
                "meme": str((assets_dir / "meme_01_long_with_audio.mp4").as_posix()),
                "meme_enabled": True,
                "meme_duration_seconds": 1.8,
                "meme_audio_enabled": False,
            },
            {
                "id": "item_06",
                "description": "Last item: Pop 0.8s is mandatory and overlaps last 0.8s of 1.2s meme (no silent skipping)",
                "image": str((assets_dir / "thread_06.png").as_posix()),
                "voiceover": str((assets_dir / "vo_06.mp3").as_posix()),
                "meme": str((assets_dir / "meme_02_short_with_audio.mp4").as_posix()),
                "meme_enabled": True,
                "meme_duration_seconds": 2.0,
                "meme_audio_enabled": True,
            },
        ],
    }
    manifest_path.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return manifest


def generate_background_test_assets(
    settings_path: Path,
    background_dir: Path,
    duration_seconds: float = 48.0,
    force: bool = False,
) -> list[Path]:
    """Generate synthetic timecoded gameplay-style MP4 files for V1 Auto Background tests."""
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    seq = settings["sequence"]
    width = int(seq["width"])
    height = int(seq["height"])
    fps_num = int(seq["fps_numerator"])
    fps_den = int(seq["fps_denominator"])
    fps_str = f"{fps_num}/{fps_den}" if fps_den != 1 else str(fps_num)
    sample_rate = int(seq["audio_sample_rate"])
    channels = int(seq.get("audio_channels", 2))

    background_dir.mkdir(parents=True, exist_ok=True)
    font_path = find_font_path()

    bg_specs = [
        (
            "gameplay_01_parkour.mp4",
            duration_seconds,
            "#0F172A",
            "GAMEPLAY 01 - PARKOUR",
            True,
            220,
        ),
        (
            "gameplay_02_racing.mp4",
            duration_seconds + 6.0,
            "#1E1B4B",
            "GAMEPLAY 02 - RACING",
            True,
            260,
        ),
    ]
    created: list[Path] = []
    for filename, dur, bg_color, label, with_audio, freq_hz in bg_specs:
        target = background_dir / filename
        if force or not target.exists():
            make_mp4_meme(
                target,
                width,
                height,
                fps_str,
                dur,
                bg_color,
                label,
                font_path,
                with_audio,
                freq_hz,
                sample_rate,
                channels,
            )
        created.append(target)
    return created


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate synthetic FFmpeg test assets for Threads Timeline XMEML prototype."
    )
    parser.add_argument("--settings", default="settings.json", help="Path to settings.json")
    parser.add_argument("--assets-dir", default="test_assets", help="Directory for generated assets")
    parser.add_argument("--manifest", default="test_manifest.json", help="Output test manifest JSON path")
    parser.add_argument("--force", action="store_true", help="Overwrite existing assets")
    parser.add_argument(
        "--with-background",
        action="store_true",
        help="Also generate synthetic gameplay videos in --background-dir for Auto Background V1.",
    )
    parser.add_argument(
        "--background-dir",
        default="test_background_assets",
        help="Directory for generated sample background gameplay videos.",
    )
    args = parser.parse_args()

    manifest = generate_all(
        settings_path=Path(args.settings),
        assets_dir=Path(args.assets_dir),
        manifest_path=Path(args.manifest),
        force=args.force,
    )
    print(f"Generated test assets in '{args.assets_dir}' and manifest '{args.manifest}' ({len(manifest['items'])} items).")
    if args.with_background:
        bg_files = generate_background_test_assets(
            settings_path=Path(args.settings),
            background_dir=Path(args.background_dir),
            force=args.force,
        )
        print(f"Generated {len(bg_files)} background gameplay test videos in '{args.background_dir}'.")


if __name__ == "__main__":
    main()
