# Hướng dẫn Chạy Diagnostic URI & Ký tự Đặc biệt trên Windows

Tài liệu này hướng dẫn tạo và kiểm thử bộ XML chẩn đoán cô lập cho Adobe Premiere Pro bằng **đường dẫn thật trên máy Windows của bạn** (không dùng đường dẫn môi trường AI và không hardcode `C:\Threads_Timeline_Sample`).

---

## Bước 1 — Sinh bộ XML chẩn đoán theo đường dẫn thật trên máy

Mở **Command Prompt (cmd)** hoặc **PowerShell** tại thư mục gốc của project (nơi chứa `prototype.py` và thư mục `diagnostics\`), rồi chạy:

```bat
diagnostics\run_diagnostics_windows.bat
```

*(Hoặc chạy thủ công bằng Python nếu muốn:)*

```bat
python diagnostics\generate_diagnostics.py --use-local-paths
python diagnostics\generate_uri_char_diagnostics.py --with-split
python diagnostics\path_audit.py
```

### Script tự động thực hiện:
1. Tự xác định thư mục project hiện tại và `test_assets\` trên ổ đĩa Windows của bạn.
2. Kiểm tra sự tồn tại của toàn bộ 14 file media nền (`test_assets\` và `derived_audio\`).
3. Tự tạo 6 file PNG cô lập trong `diagnostics\char_test_assets\` (copy từ `test_assets\thread_04.png`):
   - `diag_12a_ascii.png` (ASCII thuần)
   - `diag_12b_space test.png` (chỉ có khoảng trắng)
   - `diag_12c_bài_đăng_đầu.png` (chỉ có Unicode tiếng Việt)
   - `diag_12d_hash#char.png` (chỉ có dấu `#`)
   - `diag_12e_amp&char.png` (chỉ có dấu `&`)
   - `diag_12f_bài đăng#&test.png` (kết hợp tất cả)
4. Sinh các file XML trỏ về đường dẫn tuyệt đối thực tế trên máy bạn:
   - **Nhóm URI**: `diagnostics\uri_01.xml`, `diagnostics\uri_02.xml`, `diagnostics\uri_03.xml`
   - **Nhóm Ký tự đặc biệt (trên nền Test 11)**: `diagnostics\12a_ascii.xml` .. `diagnostics\12f_combined.xml`
   - **Nhóm Cô lập dấu `&` (khớp basename 100% với `12a_ascii.xml`)**:
     - `diagnostics\13a1_amp_dir_percent26.xml` *(chỉ đổi thư mục sang `char_test_assets_amp%26folder/`)*
     - `diagnostics\13a2_amp_dir_literal_xml_amp.xml` *(chỉ đổi thư mục sang `char_test_assets_amp&amp;folder/`)*
     - `diagnostics\13b_amp_in_clipitem_name_only.xml`, `diagnostics\13c_amp_in_file_name_only.xml`
   - **Nhóm tách `<name>` vs `<pathurl>`**: `diagnostics\char_split\12*_name_only.xml` và `12*_pathurl_only.xml`
5. Xuất báo cáo kiểm toán đường dẫn tại **`diagnostics\PATH_AUDIT_RESULTS.md`**, `diagnostics\path_audit_results.json`, và bảng đối chiếu 1-biến **`diagnostics\TEST_13A_COMPARISON.md`**.

---

## Bước 2 — Kiểm tra `diagnostics\PATH_AUDIT_RESULTS.md` trước khi mở Premiere

Mở `diagnostics\PATH_AUDIT_RESULTS.md` và `diagnostics\TEST_13A_COMPARISON.md`, xác nhận:
- `Well-formed` = `PASS`
- `Double Encoding` = `0` (`NO`)
- `Name==Basename` = `26/26` (riêng `13a1` & `13a2` khớp 100% `diag_12a_ascii.png`)
- `file_exists` = `1/1` (nhóm `uri_*`) và `26/26` (nhóm `12a..12f`, `13a1`, `13a2`, `13b`, `13c`)

---

## Bước 3 — Thứ tự Import vào Adobe Premiere Pro

Mở một **Project trống mới** trong Premiere Pro, dùng **`File -> Import...` (`Ctrl + I`)** (mỗi test nên import vào sequence/project sạch hoặc xoá sequence cũ để tránh cache relink):

### Phần A: Kiểm tra Nhóm URI (cô lập nguyên nhân Media Offline)
1. `diagnostics\uri_01.xml` (`file://localhost/<Drive>%3a/...`)
2. `diagnostics\uri_02.xml` (`file:///<Drive>:/...`)
3. `diagnostics\uri_03.xml` (`file://localhost/<Drive>:/...`)
4. Kiểm tra lại `diagnostics\08_two_items.xml` hoặc `diagnostics\11_full_tracks_7v_6a.xml` (vừa được sinh lại theo đúng đường dẫn local của máy bạn) xem còn Offline hay đã Online.

### Phần B: Kiểm tra Nhóm Ký tự Đặc biệt (cô lập lỗi "The project appears to be damaged")
1. `diagnostics\12a_ascii.xml`
2. `diagnostics\12b_space.xml`
3. `diagnostics\12c_unicode.xml`
4. `diagnostics\12d_hash.xml`
5. `diagnostics\12e_ampersand.xml`
6. `diagnostics\12f_combined.xml`

### Phần C: Kiểm tra Nhóm Cô lập dấu `&` (`13A-1`, `13A-2`, `13B`, `13C`)
1. `diagnostics\13a1_amp_dir_percent26.xml` — Cô lập **chỉ `<pathurl>` trỏ tới thư mục `char_test_assets_amp&folder` bằng `%26`**; mọi thẻ XML, `<clipitem><name>`, `<file><name>` và basename file `diag_12a_ascii.png` giống `12a_ascii.xml` 100%.
2. `diagnostics\13a2_amp_dir_literal_xml_amp.xml` — Giống `13A-1` 100%, chỉ đổi `%26` thành literal `&` (XML `&amp;`).
3. `diagnostics\13b_amp_in_clipitem_name_only.xml` — Cô lập **`<clipitem><name>` có `&` (`&amp;`)** (`<file><name>` & `<pathurl>` dùng ASCII).
4. `diagnostics\13c_amp_in_file_name_only.xml` — Cô lập **`<file><name>` có `&` (`&amp;`)** (`<clipitem><name>` & `<pathurl>` dùng ASCII).

> **Lưu ý khi ghi kết quả**: Luôn tách rõ **Import XML (`PASS` / `FAIL - không import được`)** và **Trạng thái Media (`Online` / `Offline`)**. Import được nhưng Offline là lỗi relink/path, KHÔNG phải lỗi damaged XML.

Ghi toàn bộ kết quả thực tế vào **`diagnostics\TEST_RESULTS.md` (Mục 6 & Mục 7)** và gửi lại để phân tích nguyên nhân gốc.
