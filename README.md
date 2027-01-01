# DuzkBrowser Manager 7.0.0

Ứng dụng desktop Windows (Python/Tkinter + `duzk_engine` Chromium không phụ thuộc key) để quản lý đa hồ sơ trình duyệt cô lập, đa dạng hóa vân tay phần cứng thực tế, nuôi tài khoản mạng xã hội (Facebook, TikTok, YouTube, Instagram, Shopee), sản xuất content, triển khai chiến dịch Affiliate và tích hợp sâu với AI Agents qua MCP / REST API v2.

> **Lưu ý bảo mật dữ liệu**: Kho lưu trữ Git chỉ chứa mã nguồn, bộ test và cấu hình mẫu. Toàn bộ thư mục `data/`, hồ sơ trình duyệt, cookie, tài khoản vault, proxy, log và bản build nhị phân được loại trừ qua `.gitignore`.

## Kiến trúc & Tính năng chính (v7.0.0)

### 1. Lõi độc lập `duzk_engine` & Đa dạng hóa Vân tay
- **Đa engine không cần bản quyền bên thứ 3** (`duzk_engine/engines.py`): Hỗ trợ `Legacy146Adapter` (Chromium 146 offline) và `FingerprintChromiumAdapter` (`adryfish/fingerprint-chromium` tải qua GitHub release với xác thực SHA-256 & chống Zip-Slip).
- **Kho 38 cấu hình thiết bị + Matrix Synthesizer** (`fingerprint_pool.py`): Phủ Windows 10/11, macOS Apple Silicon, Linux Mesa/NVIDIA, iOS và Android; sinh tổ hợp GPU, CPU, RAM, độ phân giải, DPR (`--force-device-scale-factor`), chiều cao Taskbar (`--fingerprint-taskbar-height`), SSD Storage Quota (`16` mức `--fingerprint-storage-quota`), Dark/Light (`--force-dark-mode`), WebRTC Policy (`--force-webrtc-ip-handling-policy`), `--accept-lang`, `--fingerprint-fonts-dir`.
- **Đa dạng hóa chống trùng lặp hàng loạt** (`⋯ Thêm > Đa dạng hóa phần cứng (FP)` / MCP `diversify_fingerprints`): Tự sửa các hồ sơ thiếu hoặc trùng phần cứng mà giữ nguyên `fingerprint_seed`, cookies và phiên đăng nhập.
- **Bảo vệ danh tính & lưu trữ**: `fingerprint_seed` cố định bất biến, mã hóa DPAPI cho mật khẩu/2FA TOTP (`account_vault.py`), quét tài khoản đã đăng nhập read-only (`account_discovery.py`), dọn cache an toàn (`clean_profile_caches`) và phục hồi JSON nguyên tử kèm khóa phiên Windows.

### 2. Tự động hóa Nuôi nick, Content & Affiliate Hub
- **Lịch tự động & Hàng đợi Nuôi nick** (`creator_ops.py`, `automation_scheduler.py`, `warmup_presets.py`): Lập lịch daily/interval/weekdays/cron, chạy đa luồng có kiểm soát và tự phát hiện trạng thái `Live / Checkpoint / Restricted / Die`.
- **Affiliate Clipper & Content Hub** (`content_affiliate.py`, `extensions/affiliate-clipper/`): Clip sản phẩm Shopee/Lazada/TikTok trực tiếp từ trình duyệt về app qua ghép nối PIN 6 số một lần, gắn Sub-ID/UTM tự động và quản lý chiến dịch Seeding chống trùng lặp (`CampaignLedger`).
- **Báo cáo KPI Kênh** (`analytics_core.py`): Thu thập số liệu via network-intercept/CDP, tính delta tăng/giảm, phát hiện biến động follower/view và xuất CSV/XLSX.

### 3. AI Agent Native: 53 MCP Tools & REST API v2 (`127.0.0.1:19995`)
- **MCP Server (53 tools)** ([src/server/duzk_mcp_server.py](src/server/duzk_mcp_server.py)): Hỗ trợ cả `stdio` (`python app.py --mcp` / `DuzkBrowserManager.exe --mcp`) và Streamable HTTP (`POST /mcp`, tương thích spec `2025-06-18` / `2026-07-28`), MCP Resources, 5 Prompts, ARIA `[eN]` snapshots, highlight refs, live CDP action recorder, 1-click cài cấu hình MCP cho Antigravity / Cursor / Claude Desktop / Claude Code (`src/server/mcp_config_writer.py`).
- **Local REST API v1/v2** ([src/server/api_server.py](src/server/api_server.py)): Xác thực Bearer Token, đối xứng 100% schema (`GET /api/v2/schema`), hỗ trợ đầy đủ CRUD hồ sơ, OTP 2FA, cookies, proxy sticky, sync platform, `POST /api/v2/profiles/diversify-fingerprints`, schedules, analytics và campaign runner.

### 4. Làm video affiliate và đăng Facebook Page, Instagram, Threads
Mở **Video & đăng bài** ở menu trái. Tab **Kết nối** hướng dẫn từng bước và có sẵn link tới trang cần mở.

**Cần những gì**

| Kết nối | Dùng để | Cần có | Lấy ở đâu | Chi phí |
| --- | --- | --- | --- | --- |
| Gemini | Kịch bản, giọng đọc, clip AI | API key | [AI Studio > API keys](https://aistudio.google.com/apikey), bật thanh toán ở [Projects](https://aistudio.google.com/projects) | Kịch bản và giọng đọc có gói miễn phí; clip AI khoảng 0,35 USD mỗi clip 5 giây |
| ffmpeg | Ghép video | Không cần key | `winget install --id Gyan.FFmpeg -e` | Miễn phí |
| Cloudflare R2 | Gửi file từ máy cho Meta | Account ID, tên bucket, Access Key ID, Secret Access Key | [Cloudflare > R2](https://dash.cloudflare.com/?to=/:account/r2/overview) > Manage API Tokens, quyền Object Read & Write | Có hạn mức miễn phí hằng tháng |
| Facebook Page | Đăng bài | App ID, App secret, User access token | [Meta for Developers](https://developers.facebook.com/apps), [Graph API Explorer](https://developers.facebook.com/tools/explorer) | Miễn phí |
| Instagram (Business/Creator) | Đăng bài | Access token | App Meta > Instagram > API setup with Instagram business login | Miễn phí |
| Threads | Đăng bài | Threads app ID, Threads app secret, Redirect URI https | App Meta > Use cases > Access the Threads API > Settings | Miễn phí |
| Muse (tùy chọn) | Caption, clip AI thay Gemini | API key bắt đầu bằng `LLM_` | [dev.meta.ai](https://dev.meta.ai/) > API keys | Có tính phí, clip khoảng 0,40 USD mỗi 5 giây |

Giá xem ngày 26/12/2026, hãy kiểm tra lại trên trang của từng dịch vụ. Google Flow không có API công khai nên app dùng Gemini API.

**Cách dùng**

1. **Làm video**: nhập tên, 3 đến 5 điều đúng về sản phẩm, thêm ảnh hoặc clip thật, chọn số video rồi bấm Viết kịch bản.
2. **Duyệt video**: sửa lời đọc và caption, bấm Tạo video, xem lại từng video rồi bấm Duyệt và lên lịch.
3. **Kết quả**: nhập báo cáo đơn hàng CSV của trang affiliate. App ghép đơn theo mã `v…` của từng video.

**Lưu ý về Sub ID**: app gắn mã video vào tham số `sub_id` của link. Link rút gọn thường bỏ qua tham số thêm vào. Khi đó hãy bấm Copy mã, tạo link ở trang affiliate với Sub ID là mã này, rồi dán link vào ô Link affiliate của video.

- Bài hẹn giờ chỉ được đăng khi app đang mở. Bài trễ quá 6 giờ không tự đăng.
- Khi mất kết nối lúc đang đăng, bài chuyển sang **Cần kiểm tra** và không tự đăng lại để tránh trùng.
- Bài có link affiliate tự thêm dòng công khai tiếp thị liên kết; video tự thêm ghi chú giọng đọc hoặc cảnh tạo bằng AI.
- Key và token được mã hóa bằng Windows DPAPI trong `data/social.json`; App secret không được lưu. Video nằm trong `data/videos/`.

## Cấu trúc thư mục dự án

```text
DuzkBrowser/
├── app.py                     # Điểm khởi chạy GUI & CLI (--mcp, --smoke-test)
├── DuzkBrowserManager.spec    # Cấu hình đóng gói PyInstaller
├── duzk_engine/               # Lõi anti-detect Chromium v2 Hybrid (engines, launcher, stealth_runtime, geoip, human)
├── src/
│   ├── core/                  # Quản lý hồ sơ, pool vân tay, extensions, vault 2FA, sync, team
│   ├── automation/            # Đồng bộ cửa sổ, workflow, warmup, scheduler, creator ops, social, video
│   ├── server/                # Local REST API, MCP server (duzk_mcp_server.py), config writer, notifier
│   └── ui/                    # Giao diện dark/light theme, components và các hộp thoại chức năng
├── requirements-lock.txt     # Phiên bản chính xác của mọi thư viện dùng để test và đóng gói
├── extensions/                # Extension đóng gói sẵn (cookies-manager, affiliate-clipper, cleanview-blocker)
├── assets/                    # Mẫu CSV nhập hồ sơ và tài nguyên tĩnh
├── scripts/                   # Script build & chạy ứng dụng (build_app.ps1, run_app.bat, run_debug.bat)
├── docs/                      # Tài liệu kiến trúc, nghiên cứu và lộ trình phát triển
├── tests/                     # Bộ kiểm thử tự động (36 bộ test)
├── engines/                   # (Local, gitignored) Lõi Chromium cục bộ (Fingerprint-Chromium 158, Legacy 146)
├── data/                      # (Local, gitignored) Hồ sơ, cookie, mật khẩu DPAPI, backup
└── releases/                  # (Local, gitignored) Gói ZIP portable sạch dữ liệu
```

## Cài đặt từ mã nguồn

Yêu cầu Windows 10/11. App không chạy trên macOS hoặc Linux.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
.\.venv\Scripts\python.exe app.py
```

## Kiểm thử & Đóng gói Windows `.exe`

```powershell
# Chạy toàn bộ unit test và smoke tests
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v
.\.venv\Scripts\python.exe app.py --smoke-test
.\.venv\Scripts\python.exe app.py --ui-smoke-test

# Đóng gói thành EXE + file ZIP portable sạch dữ liệu trong thư mục releases\
powershell -ExecutionPolicy Bypass -File .\scripts\build_app.ps1
```
