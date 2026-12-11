@echo off
setlocal EnableExtensions
chcp 65001 >nul

REM Switch to repository root (parent of diagnostics\)
pushd "%~dp0.."

echo [1/4] Checking Python...
where python >nul 2>nul
if errorlevel 1 (
    echo ERROR: Python not found in PATH.
    popd
    exit /b 1
)

echo [2/4] Refreshing diagnostics 03..12 with real local Windows paths...
python "%~dp0generate_diagnostics.py" --use-local-paths >nul
if errorlevel 1 (
    echo ERROR: Failed to run generate_diagnostics.py --use-local-paths
    popd
    exit /b 1
)

echo [3/4] Generating uri_01..03, 12A..12F, and split variants with real local Windows paths...
python "%~dp0generate_uri_char_diagnostics.py" --with-split
if errorlevel 1 (
    echo ERROR: Failed to run generate_uri_char_diagnostics.py
    popd
    exit /b 1
)

echo [4/4] Running Path Audit on all diagnostic XMLs...
python "%~dp0path_audit.py"
if errorlevel 1 (
    echo ERROR: Failed to run path_audit.py
    popd
    exit /b 1
)

echo.
echo SUCCESS: Diagnostic XMLs and Path Audit generated using your real Windows folder:
echo   Project root : %CD%
echo   URI tests    : diagnostics\uri_01.xml, uri_02.xml, uri_03.xml
echo   Char tests   : diagnostics\12a_ascii.xml .. diagnostics\12f_combined.xml
echo   Amp isol.    : diagnostics\13a1_amp_dir_percent26.xml, 13a2_amp_dir_literal_xml_amp.xml, 13b_..., 13c_...
echo   Split tests  : diagnostics\char_split\12*_name_only.xml, 12*_pathurl_only.xml
echo   Audit report : diagnostics\PATH_AUDIT_RESULTS.md
echo   13A Compare  : diagnostics\TEST_13A_COMPARISON.md
echo   Checklist    : diagnostics\TEST_RESULTS.md (Section 6 & Section 7)
popd
endlocal
