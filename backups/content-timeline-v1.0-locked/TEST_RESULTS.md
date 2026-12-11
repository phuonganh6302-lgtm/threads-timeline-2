# TEST RESULTS — Threads Timeline Builder XMEML Prototype

Tài liệu này tổng hợp kết quả kiểm thử tự động (**14/14 PASS**), kết quả FFprobe (`FFPROBE_MEME_LOG.json`), chẩn đoán `--meme-audio-report` cho cơ chế **tự động tách WAV lưu trong `derived_audio/`**, và hướng dẫn kiểm thử thực tế trên **DaVinci Resolve Free**.

---

## 1. Phân tách 5 cấp độ kiểm thử

| Cấp độ | Hạng mục | Trạng thái hiện tại | Cách kiểm chứng |
|---|---|---|---|
| **1. Well-formed XML** | Cú pháp XML UTF-8 hợp lệ, đóng/mở thẻ và escape ký tự | **PASS (Tự động)** | `xml.etree.ElementTree.parse()` |
| **2. Official DTD Validation** | Kiểm chứng theo file DTD chính thức của Apple (`xmeml_v5.dtd`, Copyright 2009 Apple Inc.) đọc cục bộ | **PASS (Tự động)** | `validate_xmeml_official_dtd()` / `--validate Threads_Timeline_Sample.xml` |
| **3. Structural Validation** | Kiểm tra `xmeml@version=="5"`, `file@id` chống trùng lặp, `<pathurl>`, `<stillframe>`, `duration == end - start == out - in`, `sequence/duration`, `<sourcetrack><mediatype>audio</mediatype>`, và đối xứng `<link>` V3/A3 | **PASS (Tự động)** | `validate_xmeml_structural()` / `TestXMEML5DTDAndStructuralValidation` |
| **4. Unit & Integration test logic** | Timeline Planner (Pop bắt buộc & chuyển cảnh trong meme), làm tròn theo vai trò, chẩn đoán Media Offline, và **9 kịch bản Audio Meme A3 + tự động tách WAV** (bao gồm kiểm tra `<file>` V3 không khai báo `<media><audio>`) | **PASS (Tự động)** | `python -m unittest test_timeline.py -v` (**14/14 PASS**) |
| **5. Import thực tế vào NLE** | Kiểm thử `Threads_Timeline_Local.xml` (tự động tách WAV vào `derived_audio\Threads_Timeline_Local\`) trên **DaVinci Resolve Free** và **Adobe Premiere Pro** | **Sẵn sàng kiểm thử trên Windows** | Chạy `run_prototype_windows.bat` rồi kiểm tra theo checklist bên dưới |

---

## 2. Kết quả tách Audio Meme tự động vào `derived_audio/`

Mặc định khi chạy `prototype.py` (hoặc `run_prototype_windows.bat`), chương trình tự động dùng `ffprobe` kiểm tra từng MP4 và dùng `ffmpeg` tách audio thành WAV (`pcm_s16le`, `48000 Hz`, `2 ch`) vào `derived_audio/<tên_xml>/`:

| Item | File MP4 nguồn | FFprobe Audio Stream | Kết quả tách WAV trong `derived_audio/Threads_Timeline_Sample/` | Track `V3` & `A3` trong XMEML | Trạng thái |
|---|---|---|---|---|---|
| `item_01` | `meme_01_long_with_audio.mp4` | `has_audio=True` (idx `1`, `aac`, `48000 Hz`, `2 ch`, `5.0s`) | `01_item_01_meme_01_long_with_audio_60f.wav` (`2.000s` = `60f`) | `V3` (`start=77, end=137`, chỉ `<media><video>`), `A3` (`start=77, end=137`, file WAV `file-11`) | `A3_ONLINE_WAV_FALLBACK` |
| `item_02` | `meme_02_short_with_audio.mp4` | `has_audio=True` (idx `1`, `aac`, `48000 Hz`, `2 ch`, `1.2s`) | `02_item_02_meme_02_short_with_audio_36f.wav` (`1.200s` = `36f`) | `V3` (`start=228, end=264`, chỉ `<media><video>`), `A3` (`start=228, end=264`, file WAV `file-14`) | `A3_ONLINE_WAV_FALLBACK` |
| `item_03` | `meme_03_no_audio.mp4` | `has_audio=False` (chỉ có `h264`) | **Không tạo WAV** | Chỉ có `V3` (`start=326, end=371`); **không có `A3`** | `NO_AUDIO_STREAM` |
| `item_04` | *(Không có meme)* | — | — | Không có `V3` / `A3` | — |
| `item_05` | `meme_01_long_with_audio.mp4` | `has_audio=True` (`5.0s`), `meme_audio_enabled=false` | **Không tạo WAV** | Chỉ có `V3` (`start=547, end=601`); **không có `A3`** | `MUTED_BY_CONFIG` |
| `item_06` | `meme_02_short_with_audio.mp4` | `has_audio=True` (idx `1`, `aac`, `48000 Hz`, `2 ch`, `1.2s`) | `06_item_06_meme_02_short_with_audio_36f.wav` (`1.200s` = `36f`) | `V3` (`start=707, end=743`, chỉ `<media><video>`), `A3` (`start=707, end=743`, file WAV `file-19`) | `A3_ONLINE_WAV_FALLBACK` |

- Tổng unique `<file>` trong XML: **19 files** (`6` PNG + `6` MP3 + `3` MP4 + `1` Pop WAV + `3` derived WAV).
- `<file>` của MP4 trên `V3` chỉ khai báo `<media><video>` (loại bỏ `<media><audio>`) để bảo đảm âm thanh nhúng trong MP4 không bao giờ phát thêm lần nữa.

---

## 3. Hướng dẫn & Checklist kiểm thử trên DaVinci Resolve Free

1. Chạy `run_prototype_windows.bat` trên Windows để sinh `Threads_Timeline_Local.xml` và thư mục `derived_audio\Threads_Timeline_Local\` với đường dẫn tuyệt đối trên máy bạn (tránh mở nhầm XML cũ từ bản trước khiến file audio bị Offline).
2. Mở **DaVinci Resolve Free** -> **File > Import > Timeline...** -> chọn `Threads_Timeline_Local.xml`.
3. Kiểm tra theo bảng sau:

| STT | Hạng mục kiểm tra | Kỳ vọng | Kết quả | Ghi chú thực tế |
|---|---|---|---|---|
| R1 | Import `Threads_Timeline_Local.xml` | Không lỗi XML/DTD; sequence `Threads_Timeline` (`743` frames, `1080x1920`, `30fps`) | `[ ]` | |
| R2 | Video meme trên `V3` | Đủ 5 clip meme (`item_01`, `02`, `03`, `05`, `06`), phát hình đúng | `[ ]` | |
| R3 | Audio WAV trên `A3` | `item_01`, `02`, `06` online (không còn Media Offline), khớp điểm bắt đầu với `V3`, không tràn sang khoảng nghỉ | `[ ]` | |
| R4 | `item_03` (no audio) & `item_05` (muted) | Không có clip trên `A3`, không phát tiếng meme | `[ ]` | |
| R5 | **Thử Mute track `A3`** | Bấm **M (Mute)** ở header track `A3` -> khi chạy qua meme `01/02/06`, hình trên `V3` vẫn chạy và **im lặng hoàn toàn** (không phát trùng audio nhúng từ MP4) | `[ ]` | |
| R6 | Pop (`A2`), Ảnh (`V2`) & Save/Reopen | Đủ 6 Pop trên `A2`; lưu & mở lại project không báo Offline | `[ ]` | |
