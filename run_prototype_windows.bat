@echo off
setlocal EnableExtensions
chcp 65001 >nul

REM Switch working directory to the project folder containing this .bat file
cd /d "%~dp0"

echo [1/5] Checking Python, FFmpeg, and FFprobe...
where python >nul 2>nul
if errorlevel 1 (
    echo ERROR: Python not found in PATH.
    exit /b 1
)
where ffmpeg >nul 2>nul
if errorlevel 1 (
    echo ERROR: ffmpeg not found in PATH.
    exit /b 1
)
where ffprobe >nul 2>nul
if errorlevel 1 (
    echo ERROR: ffprobe not found in PATH.
    exit /b 1
)

if not exist "%~dp0settings.json" (
    echo ERROR: Missing "%~dp0settings.json"
    exit /b 1
)

echo [2/5] Generating local test media assets in "%~dp0test_assets"...
python "%~dp0generate_test_assets.py" --force --settings "%~dp0settings.json" --assets-dir "%~dp0test_assets" --manifest "%~dp0test_manifest.json"
if errorlevel 1 (
    echo ERROR: Failed to generate test assets.
    exit /b 1
)

echo [3/5] Generating Threads_Timeline_Local.xml and extracting meme WAVs into "%~dp0derived_audio\Threads_Timeline_Local"...
python "%~dp0prototype.py" --manifest "%~dp0test_manifest.json" --settings "%~dp0settings.json" --output "%~dp0Threads_Timeline_Local.xml" --ffprobe-log "%~dp0FFPROBE_MEME_LOG_Local.json"
if errorlevel 1 (
    echo ERROR: Failed to generate Threads_Timeline_Local.xml.
    exit /b 1
)

echo [4/5] Validating XMEML v5 DTD, structural invariants, media paths, and A3 WAV diagnostics...
python "%~dp0prototype.py" --validate "%~dp0Threads_Timeline_Local.xml"
if errorlevel 1 (
    echo ERROR: XMEML validation failed.
    exit /b 1
)
python "%~dp0prototype.py" --media-report "%~dp0Threads_Timeline_Local.xml"
if errorlevel 1 (
    echo ERROR: Media diagnostic report failed.
    exit /b 1
)
python "%~dp0prototype.py" --meme-audio-report "%~dp0Threads_Timeline_Local.xml" --manifest "%~dp0test_manifest.json"
if errorlevel 1 (
    echo ERROR: Meme Audio A3 diagnostic report failed.
    exit /b 1
)

echo [5/5] Running Python unit and end-to-end tests...
python -m unittest "%~dp0test_timeline.py" -v
if errorlevel 1 (
    echo ERROR: Unit tests failed.
    exit /b 1
)

echo.
echo SUCCESS: Created "%~dp0Threads_Timeline_Local.xml" and extracted meme WAVs into "%~dp0derived_audio\Threads_Timeline_Local".
echo Next step: Import "%~dp0Threads_Timeline_Local.xml" into DaVinci Resolve Free (File ^> Import ^> Timeline...).
echo Verify V3 shows meme video, A3 plays extracted WAV in sync, and muting track A3 produces silence during memes.
endlocal
