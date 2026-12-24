# Research: Tự động nhận diện & tra cứu tài khoản đã đăng nhập trên từng Profile

**Ngày khảo sát:** 2026-12-08  
**Phạm vi:** `d:\VIBECODE\CloakBrowserApp` và `d:\VIBECODE\CloakBrowserApp\data\profiles`

---

## 1. Hiện trạng phát hiện trên mã nguồn & dữ liệu thực tế

1. **Dữ liệu nhập tay hiện bằng 0** (`d:\VIBECODE\CloakBrowserApp\data\profiles.json`):
   - Trong toàn bộ **32 hồ sơ**, **0/32** có sẵn `account_username` hoặc `account_email` được điền trong Tab *Tài khoản & 2FA*.
   - Người dùng đăng nhập trực tiếp bên trong cửa sổ Chromium khi mở profile nên thông tin tài khoản chỉ nằm trong thư mục dữ liệu Chromium (`data/profiles/<uuid>/Default/`).
2. **Hiển thị & Tìm kiếm trong `CloakBrowserApp`** (`d:\VIBECODE\CloakBrowserApp\app.py`):
   - `CloakManager._filtered_profiles()` (dòng 6513–6525) đã hỗ trợ tìm kiếm theo `account_username`, `account_email`, `channel_url`, `notes`, `tags`.
   - Tuy nhiên bảng chính `CloakManager.tree` (dòng 5849–5860) hiện chỉ hiển thị 7 cột (`name`, `group`, `platform`, `proxy`, `geo`, `last`, `status`) — **chưa có cột hiển thị tài khoản / nền tảng đã đăng nhập**, dẫn đến việc phải mở từng hồ sơ để nhớ nick nào nằm ở đâu.

---

## 2. Nguồn dữ liệu nhận diện tài khoản trong Chromium Profile (Primary Sources)

Khảo sát thực tế trên các thư mục `Profile 01` .. `Profile 12` và `Profile 30`:

| Nguồn Chromium | File & Bảng/Khóa | Dữ liệu thực tế quan sát được | Độ chính xác & Ràng buộc |
| :--- | :--- | :--- | :--- |
| **Cookies DB** | `Default/Network/Cookies` (`cookies`: `host_key`, `name`, `encrypted_value`) + `Local State` (`os_crypt.encrypted_key`) | `Profile 01`–`10` đều có cookie `c_user` & `xs` trên `facebook.com`; nhiều profile có session trên `tiktok.com`, `youtube.com`, `google.com`, `instagram.com`, `threads.net`. | Đọc danh sách domain & tên cookie (ví dụ `c_user` = còn phiên FB) **không cần mở trình duyệt**. Giá trị `encrypted_value` được mã hóa DPAPI + AES-GCM (hoặc đọc trực tiếp qua Playwright/CDP nếu đang mở). Riêng `c_user` của Facebook chính là **Facebook UID** công khai. |
| **Lịch sử duyệt web** | `Default/History` (`urls`: `url`, `title`, `last_visit_time`) | Có nhiều bản ghi `mail.google.com` (tiêu đề tab thường chứa địa chỉ Gmail), `tiktok.com/@...` (URL chứa `@handle`), `studio.youtube.com`, `facebook.com`. | Đọc SQLite chỉ đọc (copy tạm để tránh lock). Phát hiện nhanh **email Gmail, `@handle` TikTok, link kênh YouTube/Facebook** mà không cần chạm mật khẩu hay mở lại Chrome. |
| **Saved Logins** | `Default/Login Data` (`logins`: `origin_url`, `username_value`) | Hiện tất cả các profile đều có `saved_logins = 0` (người dùng không bấm lưu mật khẩu trong trình duyệt). | Không khả dụng cho dữ liệu hiện tại, nhưng vẫn nên hỗ trợ quét dự phòng nếu sau này người dùng có lưu. |
| **Web Data Autofill** | `Default/Web Data` (`autofill`) | Hiện `autofill_rows = 0` trên các profile kiểm tra. | Tương tự `Login Data`, chỉ dùng làm nguồn phụ. |
| **Preferences** | `Default/Preferences` (`profile.name`, `account_info`) | Có `profile.name`; `account_info` rỗng vì chưa bật Chrome Sync. | Hữu ích để đọc tên profile nội bộ nếu có. |

---

## 3. Các hướng giải quyết khả thi (để thống nhất trong Brainstorming)

1. **Cách 1 — Quét nhanh ngoại tuyến (Offline Fast Scanner từ `History` + `Cookies` metadata)**:
   - Copy tạm DB `History` và `Network/Cookies` (chỉ đọc, tốn <0.5 giây cho 32 profile, **không cần mở Chrome**).
   - Nhận diện ngay: profile nào đang có phiên **FB / TikTok / YT / Google / IG / Threads**, kèm trích xuất **Gmail (từ tiêu đề `mail.google.com`), `@handle` TikTok, link/tên Facebook & YouTube** từ `History` (hoặc giải mã DPAPI chỉ riêng ID công khai như `c_user` Facebook nếu được phép).
2. **Cách 2 — Quét sâu qua Playwright/CDP (Live Account Probe)**:
   - Khi mở hoặc bấm "Quét sâu", đọc tên hiển thị/avatar/handle trực tiếp từ trang đang mở hoặc headless context (chính xác 100% tên nick hiện tại, nhưng chậm hơn vì phải khởi chạy Chromium cho từng profile).
3. **Hiển thị & Tìm kiếm**:
   - Thêm cột **"Tài khoản / Phiên"** ngay trên bảng chính + hiển thị badge nền tảng đã login trong `ProfileInspector` + cho phép tìm thẳng tên nick/email/UID/handle trên thanh tìm kiếm và **tự động đặt tên/tag hoặc lưu vào Vault**.
