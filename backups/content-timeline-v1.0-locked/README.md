# Threads Timeline Builder — XMEML v5 Compatibility Prototype

Prototype Python tạo timeline **Final Cut Pro 7 XML (`xmeml version="5"`)** tương thích **DaVinci Resolve Free** và **Adobe Premiere Pro** (không dùng UXP, Premiere API, Resolve Python API hay API trả phí).

## Yêu cầu môi trường

- Python 3.10+
- `ffmpeg` và `ffprobe` có sẵn trong `PATH`

## Cơ chế tự động tách Audio Meme (`derived_audio/`)

Khi tạo XMEML, chương trình **tự động** dùng `ffprobe` kiểm tra audio stream của từng meme MP4 và dùng `ffmpeg` tách audio thành WAV chuẩn (`pcm_s16le`, `48000 Hz`, `2 ch`) lưu trong `derived_audio/<tên_xml>/`:

- **V3**: chứa clip video của MP4 nguồn (và `<file>` chỉ khai báo `<media><video>` để không phát lại âm thanh nhúng).
- **A3**: chứa clip WAV đã tách, đồng bộ thời điểm bắt đầu và cắt đúng theo thời lượng meme/audio nguồn.
- **Tắt âm (`meme_audio_enabled=false`)**: không tách WAV và không chèn clip trên `A3`.
- **Không có audio stream**: chỉ chèn video trên `V3`, không tách WAV và không chèn `A3`.

## Cấu trúc file bàn giao

- `settings.json`, `xmeml_v5.dtd`, `test_manifest.json`
- `test_assets/`: Bộ media test đầy đủ (6 PNG, 6 MP3, 2 MP4 có audio, 1 MP4 không audio, 1 Pop SFX 0.8s).
- `derived_audio/Threads_Timeline_Sample/`: Các file WAV được tách tự động cho `Threads_Timeline_Sample.xml` (`item_01`, `item_02`, `item_06`).
- `Threads_Timeline_Sample.xml`: File XMEML v5 mẫu sạch (đã qua Official DTD + Structural Validation).
- `FFPROBE_MEME_LOG.json`: Log FFprobe thực tế của các file MP4 meme và WAV đã tách.
- `prototype.py`, `generate_test_assets.py`, `test_timeline.py`, `run_prototype_windows.bat`
- `XML_NOTES.md`, `TEST_RESULTS.md`

## Cách chạy trên Windows (khuyến nghị)

1. Mở Command Prompt trong thư mục dự án và chạy:
   ```bat
   run_prototype_windows.bat
   ```
   Script sẽ tự động:
   - Sinh lại media test trong `test_assets\` và `test_manifest.json`.
   - Tách WAV từ các meme có audio bật vào `derived_audio\Threads_Timeline_Local\`.
   - Sinh `Threads_Timeline_Local.xml` với đường dẫn thực tế trên máy bạn + `FFPROBE_MEME_LOG_Local.json`.
   - Chạy `--validate`, `--media-report`, `--meme-audio-report` và `python -m unittest test_timeline.py -v` (**14/14 PASS**).

## Hướng dẫn import vào DaVinci Resolve Free & kiểm tra trùng âm thanh

1. Sau khi chạy `run_prototype_windows.bat`, mở **DaVinci Resolve Free**.
2. Chọn **File > Import > Timeline...** -> chọn `Threads_Timeline_Local.xml` (nên import `Threads_Timeline_Local.xml` vừa sinh trên máy bạn để `pathurl` trỏ đúng ổ đĩa cục bộ, tránh Media Offline do khác đường dẫn).
3. Kiểm tra trên timeline:
   - Track **V3**: có 5 clip video meme (`item_01`, `item_02`, `item_03`, `item_05`, `item_06`).
   - Track **A3**: chỉ có 3 clip WAV đã tách (`item_01`, `item_02`, `item_06`), **bắt đầu khớp chính xác** với clip `V3` tương ứng; `item_03` (không có audio stream) và `item_05` (tắt audio) không có clip trên `A3`.
4. **Kiểm tra không phát trùng âm thanh nhúng từ MP4:**
   - Phát thử qua `item_01`, `item_02`, `item_06`: nghe tiếng meme rõ ràng trên `A3`.
   - Nhấn nút **M (Mute)** trên đầu track **A3** rồi phát lại qua các meme đó: hình meme trên **V3** vẫn chạy bình thường và âm thanh meme im lặng hoàn toàn -> xác nhận audio nhúng trong MP4 không phát thêm lần nữa.
   - Bỏ **Mute** trên `A3` và lưu kết quả vào `TEST_RESULTS.md`.
