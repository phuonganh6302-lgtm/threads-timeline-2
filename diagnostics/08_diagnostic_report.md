# Báo cáo Chẩn đoán Lỗi Import XMEML trên Adobe Premiere Pro (Controlled Diagnostic)

## 1. Phạm vi & Nguyên tắc thực hiện

- **Không sửa Production Generator**: Toàn bộ bộ sinh production (`prototype.py`, `generate_test_assets.py`, `test_timeline.py`, `run_prototype_windows.bat`, `Threads_Timeline_Sample.xml`) được giữ nguyên hoàn toàn trong giai đoạn chẩn đoán này.
- **Đầu vào thực tế đã sử dụng**:
  - `Threads_Timeline_Sample.xml` (được dùng làm `00_original_generated.xml`, vì không có file `02_Threads_Generated.xml` đính kèm riêng).
  - `public/assets/aistudio/Petit_Planet_Icon__91a39188.xml` (`01_Premiere_Reference.xml`, Premiere export chỉ chứa 1 ảnh).
  - `public/assets/aistudio/Premiere_97821748.xml` (Premiere full project export, dùng để đối chiếu cách Premiere serialize clip audio MP3, track, `<link>`, `<sourcetrack>`).
  - `xmeml_v5.dtd` (Apple XMEML v5 DTD cục bộ trong workspace).
- **Thiếu file đầu vào (ghi nhận minh bạch, không tự tạo giả)**:
  - **Thiếu `xmeml_v4.dtd` chính thức của Apple** trong workspace: Do đó, cột **DTD v4** trong báo cáo được ghi rõ là `NOT_RUN (thiếu xmeml_v4.dtd chính thức)`, kèm kiểm tra đối chiếu phần tử v5-only để tham khảo. Nếu bạn bổ sung `xmeml_v4.dtd`, có thể chạy ngay:
    `python diagnostics/generate_diagnostics.py --dtd-v4 path\to\xmeml_v4.dtd`
  - **Không có file `02_Threads_Generated.xml` tách riêng**: Đang dùng `Threads_Timeline_Sample.xml` mới nhất trong repo (743 frames). Nếu bạn muốn sinh biến thể từ một file generated XML khác, truyền `--generated path\to\file.xml`.

---

## 2. Kết quả Kiểm tra Kỹ thuật (Tách biệt 4 lớp Validation)

Các file chẩn đoán nằm trong thư mục `diagnostics/` được kiểm tra độc lập bằng `diagnostics/generate_diagnostics.py` (lưu chi tiết tại `diagnostics/validation_results.json`):

| File | Well-formed XML | DTD v4 (Official) | DTD v5 (`xmeml_v5.dtd`) | Structural Validation (`validate_xmeml_structural`) | Ghi chú kỹ thuật |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `00_original_generated.xml` | PASS | NOT_RUN (thiếu `xmeml_v4.dtd`; 0 tag v5-only) | **PASS (0 errors)** | **PASS (0 errors)** | `version="5"`, 743 frames, đầy đủ V1–V7, A1–A6, WAV & links |
| `01_generated_v4.xml` | PASS | NOT_RUN (thiếu `xmeml_v4.dtd`; 0 tag v5-only) | **PASS (0 errors)** | 1 rule diff (`version='4'`) | Chỉ đổi đúng `version="5"` -> `"4"` so với `00` |
| `02_premiere_reference_control.xml` | PASS | NOT_RUN (thiếu `xmeml_v4.dtd`; 0 tag v5-only) | 87 Premiere extension diffs | 2 rule diffs (`version='4'`, `duration=1294705 != 149`) | Bản sao nguyên vẹn `Petit_Planet_Icon__91a39188.xml` |
| `03_reference_single_png.xml` | PASS | NOT_RUN (thiếu `xmeml_v4.dtd`; 0 tag v5-only) | 87 Premiere extension diffs | 2 rule diffs (`version='4'`, `duration=1294705 != 149`) | Giống hệt `02` từng byte, chỉ thay đúng `<pathurl>` sang `thread_04.png` |
| `04_generated_single_png.xml` | PASS | NOT_RUN (thiếu `xmeml_v4.dtd`; 0 tag v5-only) | 87 Premiere extension diffs | 2 rule diffs (`version='4'`, `duration=1294705 != 145`) | Sequence 1080x1920 @ 30fps NDF, 1 PNG trên V2, V1/V3 & A1–A3 trống |
| `05_generated_png_plus_mp3.xml` | PASS | NOT_RUN (thiếu `xmeml_v4.dtd`; 0 tag v5-only) | 87 Premiere extension diffs (0 lỗi mới) | 2 rule diffs (như `04`) | Thêm đúng 1 clip `vo_04.mp3` (85f) trên A1 |
| `06_generated_png_plus_meme.xml` | PASS | NOT_RUN (thiếu `xmeml_v4.dtd`; 0 tag v5-only) | 87 Premiere extension diffs (0 lỗi mới) | 2 rule diffs (như `04`) | Thêm đúng 1 clip `meme_01_long_with_audio.mp4` video (60f) trên V3 |
| `07_generated_png_plus_audio_unlinked.xml` | PASS | NOT_RUN (thiếu `xmeml_v4.dtd`; 0 tag v5-only) | 87 Premiere extension diffs (0 lỗi mới) | 2 rule diffs (như `04`) | Thêm đúng 1 clip WAV tách (60f) trên A3, **không** `<link>` |
| `07_generated_png_plus_audio_link.xml` | PASS | NOT_RUN (thiếu `xmeml_v4.dtd`; 0 tag v5-only) | 87 Premiere extension diffs (0 lỗi mới) | 2 rule diffs (như `04`) | Giống `07_unlinked`, chỉ thêm `<link>` đối xứng V3 <-> A3 |

### Giải thích kỹ thuật về các khác biệt ghi nhận được

1. **Tương thích tag XMEML v4 vs v5**: Toàn bộ 50 tag và 4 attribute trong `00_original_generated.xml` (`Threads_Timeline_Sample.xml`) đều thuộc chuẩn XMEML v4.0; **0** phần tử chỉ có ở v5 (`subclipmasterid`, `parameterspecifier`, `color`, `anchoroffset`, `updatebehavior`, `metadata`, ...) được sử dụng. Vì vậy Test 1 (`01_generated_v4.xml`) hợp lệ để kiểm chứng riêng giả thuyết `<xmeml version="5">`.
2. **87 khác biệt DTD v5 trên `02`–`07B`**: Đều là phần mở rộng riêng của Premiere có sẵn trong `01_Premiere_Reference.xml` (`numOutputChannels`, `pproTicksIn`, `pproTicksOut`, `colorinfo`, `originalvideofilename`, `originalaudiofilename`, và 71 attribute `TL.SQ*` / `MZ.*` / `Panner*` / `premiereTrackType` / `explodedTracks`). Các clip thêm vào ở `05`, `06`, `07A`, `07B` tạo **0 lỗi DTD mới**.
3. **2 rule diff trong `validate_xmeml_structural` trên `02`–`07B`**: Do validator của production kiểm tra `version == '5'` và `clipitem/duration == end - start`, trong khi Premiere Reference xuất `version="4"` và ghi duration ảo của ảnh tĩnh (`1294705`) lên `<clipitem><duration>`. Không có bất kỳ lỗi toàn vẹn ID, đường dẫn URL hay liên kết nào.
4. **Độ dài media thực tế khớp `ffprobe`**:
   - `thread_04.png`: `1080x1920`, sequence `145` frames (`0..145` @ 30fps NDF)
   - `vo_04.mp3`: `85` frames (`2.832s`, 48kHz stereo), đặt `0..85` trên A1
   - `meme_01_long_with_audio.mp4`: source `150` frames (`5.000s`, `1080x1920`), đặt `85..145` (`60` frames) trên V3
   - `01_item_01_meme_01_long_with_audio_60f.wav`: `60` frames (`2.000s`, 48kHz stereo PCM s16le), đặt `85..145` trên A3

---

## 3. Bảng Ma trận Chẩn đoán (Điền kết quả Premiere Import)

| Test | Khác biệt so với control | DTD | Premiere import | Kết luận |
| :--- | :--- | :--- | :--- | :--- |
| **Test 0** (`00_original_generated.xml`) | Bản XML gốc do Threads Timeline Builder sinh ra (`version="5"`, đầy đủ sequence/tracks/media/links) | DTD v5: PASS (0) / DTD v4: NOT_RUN | **FAIL (báo cáo ban đầu: `"The project appears to be damaged..."`)** | _(Xác nhận thêm nếu bạn chưa chạy lại riêng file `00` trong lượt mới nhất)_ |
| **Test 1** (`01_generated_v4.xml`) | So với `00`: **CHỈ** đổi `<xmeml version="5">` -> `<xmeml version="4">` | DTD v5: PASS (0) / DTD v4: NOT_RUN | `[ ] PASS / [ ] FAIL` _(chưa báo cáo)_ | _(Kiểm tra xem `version="5"` có phải nguyên nhân đơn lẻ không)_ |
| **Test 2** (`02_premiere_reference_control.xml`) | Control chuẩn: bản sao nguyên vẹn `Petit_Planet_Icon__91a39188.xml` | DTD v5: 87 Premiere ext / DTD v4: NOT_RUN | `[ ] PASS / [ ] FAIL` _(chưa báo cáo riêng; Test 03 dựa trên 02 đã PASS)_ | _(Baseline Premiere Reference)_ |
| **Test 3** (`03_reference_single_png.xml`) | So với `02`: **CHỈ** thay `<pathurl>` sang `test_assets/thread_04.png` | DTD v5: 87 Premiere ext / DTD v4: NOT_RUN | **PASS (user xác nhận)** | Đường dẫn `pathurl` + file PNG test hợp lệ |
| **Test 4** (`04_generated_single_png.xml`) | Từ cấu trúc sequence/still của Reference, đặt `1080x1920 @ 30fps NDF`, `145f`, 1 PNG trên V2 (V1/V3 & A1–A3 trống) | DTD v5: 87 Premiere ext / DTD v4: NOT_RUN | **PASS (user xác nhận)** | Sequence `1080x1920 @ 30fps` + clip trên V2 + track trống hợp lệ |
| **Test 5** (`05_generated_png_plus_mp3.xml`) | So với `04`: **CHỈ** thêm 1 clip `vo_04.mp3` (A1) theo cấu trúc `<clipitem>` của Generator | DTD v5: 87 Premiere ext / DTD v4: NOT_RUN | **PASS (user xác nhận)** | MP3 trên A1 hợp lệ |
| **Test 6** (`06_generated_png_plus_meme.xml`) | So với `05`: **CHỈ** thêm 1 clip video MP4 `meme_01_long_with_audio.mp4` (V3) theo cấu trúc Generator | DTD v5: 87 Premiere ext / DTD v4: NOT_RUN | **PASS (user xác nhận)** | MP4 meme trên V3 hợp lệ |
| **Test 7A** (`07_generated_png_plus_audio_unlinked.xml`) | So với `06`: **CHỈ** thêm 1 clip WAV tách (A3), **không** `<link>` | DTD v5: 87 Premiere ext / DTD v4: NOT_RUN | **PASS** *(cần xác nhận đã test cả 7A và 7B)* | WAV trên A3 không link hợp lệ |
| **Test 7B** (`07_generated_png_plus_audio_link.xml`) | So với `07A`: **CHỈ** thêm `<link>` đối xứng giữa V3 và A3 | DTD v5: 87 Premiere ext / DTD v4: NOT_RUN | **PASS** *(cần xác nhận đã test cả bản link 7B)* | Nền cho Tests 08–12 |
| **Test 8** (`08_two_items.xml`) | So với `07B`: **CHỈ** thêm nội dung thứ 2 (PNG, MP3, MP4 meme, WAV riêng, có `<link>`, ASCII) | DTD v5: 103 Premiere ext / DTD v4: NOT_RUN | `[ ] PASS / [ ] FAIL (lỗi: ...)` | _(Cô lập multi-item 2 nội dung; nếu FAIL dừng tại đây)_ |
| **Test 9** (`09_six_items_no_pop.xml`) | So với `08`: **CHỈ** mở rộng 6 items theo cấu trúc manifest (chưa thêm Pop, ASCII) | DTD v5: 137 Premiere ext / DTD v4: NOT_RUN | `[ ] PASS / [ ] FAIL (lỗi: ...)` | _(Cô lập 6 items + edge cases manifest không Pop)_ |
| **Test 10** (`10_six_items_with_pop.xml`) | So với `09`: **CHỈ** thêm `pop_sfx.wav` (`file-pop`) tái sử dụng 6 lần trên A2 | DTD v5: 137 Premiere ext / DTD v4: NOT_RUN | `[ ] PASS / [ ] FAIL (lỗi: ...)` | _(Cô lập Pop dùng chung trên A2)_ |
| **Test 10B** (`10b_pop_no_file_reuse.xml`) | So với `10`: **CHỈ** tách 6 `<file id="file-pop-1">..`6` riêng biệt (chỉ chạy nếu Test 10 FAIL) | DTD v5: 137 Premiere ext / DTD v4: NOT_RUN | `[ ] PASS / [ ] FAIL (lỗi: ...)` | _(Cô lập riêng lỗi tái sử dụng `<file id>` Pop WAV)_ |
| **Test 11** (`11_full_tracks_7v_6a.xml`) | So với `10`: **CHỈ** thêm track rỗng để đủ 7 video tracks (`V1..V7`) và 6 audio tracks (`A1..A6`) | DTD v5: 189 Premiere ext / DTD v4: NOT_RUN | `[ ] PASS / [ ] FAIL (lỗi: ...)` | _(Cô lập 7V/6A với track rỗng)_ |
| **Test 12** (`12_full_timeline_special_chars.xml`) | So với `11`: **CHỈ** đổi items 1–3 sang file manifest có Unicode, khoảng trắng, `#` và `&` | DTD v5: 189 Premiere ext / DTD v4: NOT_RUN | `[ ] PASS / [ ] FAIL (lỗi: ...)` | _(Cô lập Unicode / khoảng trắng / `#` / `&`)_ |

Chi tiết kiểm tra `clipitem@id`, `file@id`, `<link>` (`linkclipref`, `trackindex`, `clipindex`), bảng thay đổi từng bước và hướng dẫn chạy tiếp `08`–`12` được ghi đầy đủ trong **`diagnostics/TEST_RESULTS.md`**.

---

## 4. Hướng dẫn Kiểm thử tiếp Tests 08–12 trong Adobe Premiere Pro

1. Trên Windows, nếu thư mục project không đặt ở `C:\Threads_Timeline_Sample`, chạy trước:
   ```bat
   python diagnostics\generate_diagnostics.py --use-local-paths
   ```
2. Trong Premiere Pro (project trống mới), dùng **`File -> Import...`** (`Ctrl + I`) chạy lần lượt:
   1. `diagnostics\07_generated_png_plus_audio_link.xml` *(nếu lượt trước bạn mới thử bản unlinked)* và `diagnostics\01_generated_v4.xml`
   2. `diagnostics\08_two_items.xml` — **Nếu FAIL, dừng tại đây để phân tích lỗi trước khi chạy 09–12**
   3. `diagnostics\09_six_items_no_pop.xml`
   4. `diagnostics\10_six_items_with_pop.xml` *(nếu FAIL -> chạy thêm `10b_pop_no_file_reuse.xml`)*
   5. `diagnostics\11_full_tracks_7v_6a.xml`
   6. `diagnostics\12_full_timeline_special_chars.xml`

