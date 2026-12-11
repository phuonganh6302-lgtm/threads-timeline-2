# XML NOTES — XMEML v5 DTD, Timeline Formula, Automatic Meme WAV & Compatibility

Tài liệu tổng hợp cấu trúc **Apple Final Cut Pro 7 XML (`xmeml version="5"`)**, cơ chế kiểm chứng theo DTD chính thức (`xmeml_v5.dtd`), công thức Timeline Planner (Pop bắt buộc & chuyển cảnh nằm bên trong meme), chính sách làm tròn, và quy trình **tự động tách Audio Meme sang WAV trên track `A3`**.

---

## 1. Công thức Timeline Planner (Giữ nguyên không đổi)

Với mỗi item bắt đầu tại frame `S`:

- `A` = thời lượng Voiceover (làm tròn lên `ceil`).
- `pop_duration` = thời lượng file Pop dùng chung (bắt buộc tồn tại và có audio stream, làm tròn lên `ceil`).
- `G = max(0.5s, pop_duration)`.
- `M = min(configured_meme_duration, source_meme_duration)` (làm tròn xuống `floor`), hoặc `0` nếu không chọn meme.
- `B = max(M, G)`
- `T = A + B` (item kế tiếp bắt đầu tại `S + A + B`).

| Track | Thành phần | Khoảng frame `[start, end)` | Ghi chú |
|---|---|---|---|
| `A1` | Voiceover | `[S, S + A)` | Luôn có |
| `V3` | Meme video (MP4) | `[S + A, S + A + M)` | Chỉ phát sinh khi `M > 0`. `<file>` chỉ khai báo `<media><video>` |
| `A3` | Meme audio (WAV tách) | `[S + A, S + A + min(M, floor(audio_duration)))` | Tự động tách PCM WAV lưu trong `derived_audio/<run>/` chỉ khi `M > 0`, `meme_audio_enabled=true` và FFprobe xác nhận MP4 có audio stream; link đối xứng với `V3` |
| `A2` | Pop SFX | `[S + A + B - G, S + A + B - G + pop_frames)` | **Bắt buộc có ở mọi item**, kể cả item cuối |
| `V2` | Ảnh Threads (PNG) | `[S, S + A + B)` | Giữ liên tục từ đầu Voiceover đến hết block chuyển cảnh (`image_frames = A + B`) |

---

## 2. Cơ chế tự động tách Audio Meme sang WAV (`derived_audio/`)

- **Chế độ mặc định (`wav_fallback`)**:
  1. `ffprobe` kiểm tra audio stream của từng meme MP4.
  2. Chỉ những item bật âm thanh (`meme_audio_enabled=true`) và MP4 có audio stream mới được `ffmpeg` tách audio sang WAV (`pcm_s16le`, `48000 Hz`, `2 ch`) lưu trong `derived_audio/<output_stem>/` mà **không chỉnh sửa file MP4 gốc**.
  3. File WAV được cắt đúng bằng `a3_frames = min(M, floor(audio_duration))` frame để đồng bộ điểm bắt đầu với `V3` và không tràn sang phần gap/freeze.
  4. Trong XMEML: `<file>` của MP4 trên `V3` chỉ chứa `<media><video>` (không khai báo `<media><audio>`), còn `A3` trỏ tới `<file>` độc lập của file WAV trong `derived_audio/` với `<sourcetrack><mediatype>audio</mediatype>` và `<link>` đối xứng với `V3`. Nhờ vậy âm thanh nhúng trong MP4 không bao giờ phát thêm lần nữa.
  5. Khi người dùng tắt audio meme (`meme_audio_enabled=false`) hoặc MP4 không có audio stream, hệ thống **không** tạo WAV và **không** chèn clip trên `A3`.

*(Chế độ `--meme-audio-mode embedded` vẫn được giữ lại làm tùy chọn dòng lệnh để đối chiếu khi cần.)*

---

## 3. Tách biệt Official DTD Validation và Structural Validation

1. **Official DTD Validation (`validate_xmeml_official_dtd`)**: đọc `xmeml_v5.dtd` cục bộ (`Copyright 2009 Apple Inc.`), kiểm tra toàn bộ `<!ELEMENT>` và `<!ATTLIST>`.
2. **Structural & Referential Validation (`validate_xmeml_structural`)**: kiểm tra `xmeml@version == "5"`, `<sequence>`, chống trùng `file@id`, `<pathurl>`, `<stillframe>`, `duration == end - start == out - in > 0`, `sequence/duration >= max(clip/end)`, và đối xứng `<link>` V3/A3.
