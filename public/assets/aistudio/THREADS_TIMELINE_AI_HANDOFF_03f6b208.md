# THREADS TIMELINE BUILDER — HANDOFF FOR A NEW AI

**Purpose:** Continue the existing project from the latest ZIP without restarting or silently changing confirmed behavior.

## 1. Project goal

Build a small Windows application that reads six image/voiceover pairs plus optional meme videos and a shared Pop SFX, then generates a Final Cut Pro 7 XML interchange timeline (XMEML) for import into Adobe Premiere Pro and DaVinci Resolve Free.

The project deliberately avoids Premiere UXP, Premiere scripting APIs, Resolve Python APIs, paid APIs, and AI services. Current implementation uses Python, FFmpeg/FFprobe, and XML generation.

The user prefers Premiere Pro, but wants to preserve Resolve compatibility where possible.

## 2. Latest source snapshot

The latest available source archive is:

`threads-timeline-builder-xmeml-prototype (2).zip`

It contains:
- `prototype.py`
- `test_timeline.py`
- `generate_test_assets.py`
- `settings.json`
- `test_manifest.json`
- `run_prototype_windows.bat`
- `xmeml_v5.dtd`
- `Threads_Timeline_Sample.xml`
- `README.md`, `TEST_RESULTS.md`, `XML_NOTES.md`
- test media assets

Important: this ZIP does **not** include the separate diagnostic XML set 00–12 or the diagnostic-generation scripts described in later chat messages. Recreate diagnostic variants from the source/test assets if needed. The current ZIP's documentation is older than the user's latest manual test results; do not treat its NLE checklist as current results.

## 3. Verified manual results supplied by the user

### Premiere Pro
- Tests 03–07: import succeeded.
- Test 07: both linked and unlinked V3/A3 variants imported successfully.
- Tests 08–11: import succeeded, but all media were Offline.
- Test 12: Premiere rejected the file with: `The project appears to be damaged, it cannot be opened.`
- Test 10B: no result reported.
- Test 00 originally failed. Test 01 and 02 were not directly reported in the latest summary.

Interpretation:
- XML parsing/import and media relinking are separate problems.
- Multiple clips, six items, Pop reuse, and full empty track layout did not cause Premiere to reject XML in tests 08–11.
- Test 12 adds Unicode, spaces, `#`, and `&` names/paths together; the exact failing character has not been isolated.
- Since all media were Offline in 08–11, first investigate actual Windows paths and URI conversion. Do not immediately change XML schema fields.

### DaVinci Resolve Free
- XML import has succeeded.
- Meme audio is now extracted to separate WAV files and placed on A3.
- User confirmed muting A3 silences meme audio and unmuting A3 restores it; no duplicate playback and no Offline issue for the tested extracted audio.

## 4. Current source code behavior — important mismatch with newest requirements

Inspection of `prototype.py` in the latest ZIP shows the old Timeline policy:
- `TimelineInputItem` still has `pop_enabled` per item.
- Pop is only added when `not is_last`.
- Pop starts at `content_end` (after voiceover + meme).
- `gap_frames = max(default_gap_frames, pop_frames)`.
- `item_end = content_end + gap_frames`.
- The image on V2 continues through the gap.
- Meme V3 and its A3 audio end at `vo_end + meme_frames`.

This is the pre-revision policy and does **not** yet implement the user's latest Pop bridge behavior. Do not assume the ZIP source already contains the newest desired Timeline logic.

## 5. Latest user-confirmed visual/audio transition intent

The user clarified:
- Meme belongs to Image 1 and ends exactly when Image 1 ends / Image 2 begins.
- Meme audio also ends with the meme/Image 1.
- Pop is independent of meme duration. It bridges Image 1 to Image 2: it overlaps the end of Image 1 (and meme audio if it is still playing before the cut) and continues over the beginning of Image 2.
- Pop must not extend the meme or move its end.
- Image 2 appears while Pop is still playing.

The user explicitly said: “pop đè lên cả âm thanh meme/ảnh 1. Đè lên phần đầu ảnh 2.”

Still unresolved and must not be guessed:
- Exact amount of Pop duration before vs after the image cut (where inside the Pop clip the visual cut occurs).
- Whether/when the next voiceover begins relative to the Pop and Image 2. Do not infer that the next voiceover is J-cut unless the user confirms.
- Whether final item has an outgoing Pop (earlier requirements said no Pop after final item; the most recent clarification concerns a transition between Image 1 and Image 2, not an explicit change to final-item behavior).

Do not change Timeline Planner while the current task is diagnosing Premiere import/path issues, unless the user explicitly asks.

## 6. Known XML findings and cautions

- The generator is XMEML v5 and includes a local `xmeml_v5.dtd`.
- Previous independent inspection established that `stillframe` and `channelcount` are legal elements in the Apple XMEML v5 DTD. Do not label them invalid merely because they differ from Premiere's own export.
- `numOutputChannels` appears in Premiere's own XML and may be a Premiere-specific extension; no controlled test has proven it is required.
- `masterclipid` is not required by the XMEML v5 DTD.
- Do not claim DTD validation proves Premiere import compatibility.
- Premiere Reference XMLs included in earlier chat were not necessarily structurally equivalent: some were project exports / single-PNG references and may not contain linked video/audio sequence examples.
- Adjustment Layer: do not try to serialize one through generic XMEML yet. Safest current proposal is prepare it in the Premiere Master Template; Resolve can use its own native Adjustment Clip.

## 7. First task for the new AI: audit only, no production edits

Start by inspecting the ZIP and report:
1. Exact source tree and entry points.
2. How `run_prototype_windows.bat` creates local media and XML.
3. Actual pathurl construction and percent-encoding implementation.
4. How repeated file IDs and clipitem references are emitted.
5. What the current tests cover and do not cover.
6. Differences between current source behavior and this handoff's latest Timeline intent.

Then create **diagnostic-only** tooling, without modifying production files:
- `diagnostics/path_audit.py`: parse every `<pathurl>`, decode to Windows path correctly, report whether that file exists, and detect double encoding.
- Small diagnostic XMEML variants for one media file using:
  - `file://localhost/C%3a/...`
  - `file:///C:/...`
  - current generator's URI form.
- Variants isolating filename/path characters one at a time: ASCII, spaces, Vietnamese Unicode, `#`, `&`, then combined.
- Recreate Tests 08–12 from current test assets/source if original diagnostic XML files are unavailable.

Do not edit `prototype.py`, `generate_test_assets.py`, `test_timeline.py`, or the Windows BAT during this diagnostic stage.

For each variant, record separately:
- XML well-formed status.
- XMEML DTD validation status.
- Actual decoded file existence on the user's Windows machine.
- Premiere XML import status.
- Premiere media Online/Offline status.

Never mark Premiere PASS unless the user imports the exact file in Premiere and reports the result.

## 8. After root cause is isolated

Only then propose the smallest production-code change, supported by a failing/passing controlled test. Preserve Resolve compatibility and rerun the current unit tests.

Keep import failure and Media Offline as separate issue categories.

## 9. Communication rules

- Work in small phases and state exactly which files were changed.
- Do not ask the user to repeat information already in this handoff.
- Do not restart or redesign the project.
- Do not claim success based solely on Python tests or XML parsing.
- Before altering the Timeline semantics, show the proposed frame-level schedule and ask the user only about genuinely unresolved timing.
- Treat the latest ZIP as the source snapshot, but treat this handoff as the newer record of user-confirmed requirements and manual test results.
