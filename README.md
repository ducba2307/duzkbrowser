# CloakBrowser Manager 6.2.0

Ứng dụng Windows (Python/Tkinter + CloakBrowser Chromium + MCP Server) để quản lý nhiều hồ sơ trình duyệt cô lập, nuôi tài khoản mạng xã hội (Facebook, TikTok, YouTube, Instagram, Shopee), sản xuất content, triển khai chiến dịch Affiliate và kết nối AI Agents.

## Kiến trúc & Tính năng chính (v6.2.0)

### 1. Quản lý Hồ sơ & Anti-Detect
- **Cô lập hoàn toàn**: Mỗi hồ sơ có thư mục dữ liệu riêng, `fingerprint_seed` cố định không trùng lặp, cấu hình Proxy/Geo/Timezone/Locale độc lập.
- **Đa dạng hóa phần cứng hàng loạt** (`⋯ Thêm > Đa dạng hóa phần cứng (FP)`): Áp dụng GPU, CPU cores, RAM, độ phân giải và browser brand thực tế từ `fingerprint_pool.py` mà không thay đổi `fingerprint_seed`.
- **Quét tài khoản đã đăng nhập** (`account_discovery.py`): Đọc nhanh bản sao SQLite read-only (`Cookies`, `History`, `Login Data`, `Preferences`) để hiển thị tài khoản Facebook (tên + UID), TikTok (`@handle`), YouTube, Gmail, Instagram, Shopee ngay trên bảng chính và tìm kiếm tức thì.
- **Account Vault & 2FA TOTP** (`account_vault.py`): Mã hóa Windows DPAPI, tạo mã OTP 6 số trực tiếp trên app, API và MCP.
- **Dọn cache trình duyệt an toàn** (`clean_profile_caches`): Giải phóng GB cache tạm (`Cache`, `Code Cache`, `GPUCache`, `Service Worker CacheStorage`) mà **giữ nguyên toàn bộ Cookie, phiên đăng nhập, Local Storage, History và seed**.
- **Xoay vòng log JSONL tự động** (`rotate_jsonl_if_needed`) cho `activity.jsonl`, `warmup_logs.jsonl` và `campaign_history.jsonl`.

### 2. Nuôi nick, Đăng bài & Chiến dịch Affiliate
- **Hàng đợi Nuôi nick & Lịch tự động hằng ngày** (`dialogs_creator.py` / `creator_ops.py`): 12+ kịch bản warm-up (`warmup_presets.py`), chạy đa luồng có kiểm soát, tự phát hiện **Checkpoint / Hạn chế / Die / Chưa đăng nhập** và tự động đồng bộ `platform` & `tags` từ tài khoản đã quét.
- **Content & Affiliate Hub (5 Tab)**:
  1. Kho Content & Spintax
  2. Link Affiliate & Sub-ID tự động theo từng profile
  3. Đăng bài đa kênh (**Facebook**, **TikTok Studio**, **YouTube Studio**) kèm nạp sẵn file & caption qua CDP
  4. **Chiến dịch Seeding** tự động với `CampaignLedger` chống trùng lặp ($O(L + N \times M)$), jitter ngẫu nhiên, guard chống Checkpoint và xuất báo cáo CSV/Excel
  5. **Báo cáo Kênh (Analytics)** (`analytics_core.py`): Thu thập số liệu TikTok Studio / YouTube Studio / Facebook qua CDP, tự phân tích định dạng EN/VN (`1.2K`, `1,5 Tr`), theo dõi **delta tăng/giảm** và xuất CSV/Excel

### 3. Kết nối AI Agents (MCP Server & Local REST API v2)
- **MCP Server `stdio` (36 tools)** ([cloak_mcp_server.py](cloak_mcp_server.py)):
  - Khởi chạy qua `python cloak_mcp_server.py`, `python app.py --mcp`, hoặc `CloakBrowserManager.exe --mcp`.
  - **Hybrid thông minh**: Tự dùng chung phiên GUI qua `127.0.0.1:19995` khi app mở; khi GUI đóng sẽ tự chạy standalone (có bảo vệ **fail-closed proxy**, hỗ trợ cả proxy có user/pass qua `launch_persistent_context` để không bao giờ lộ IP thật).
  - Kết nối Playwright CDP tái sử dụng helper `_cdp_browser` cho `browser_snapshot` (tối ưu token), `browser_eval_js`, `browser_interact`, `browser_screenshot` (base64), `browser_tabs`, `run_workflow`, `clean_profile_caches`.
- **REST API v2 (`127.0.0.1:19995`, Bearer Token)** (`api_server.py`):
  - `GET /api/v1/health`, `/api/v2/health`, `/api/v2/schema`
  - `GET/POST /api/v2/profiles` (`?q=&platform=&group=&status=&account=&limit=`)
  - `GET/PATCH/DELETE /api/v2/profiles/{id}`, `/clone`, `/otp`, `/start`, `/stop`, `/status`, `/workflow`, `/workflow-sync`, `/cookies`
  - `POST /api/v2/profiles/scan-accounts`, `/api/v2/profiles/sync-platforms`
  - `POST /api/v2/maintenance/clean-caches`
  - `GET /api/v2/analytics/summary`, `/api/v2/analytics/history`
  - `GET/POST /api/v2/campaigns`, `GET/POST /api/v2/warmup-schedule`
  - `GET/POST /api/v2/proxies`, `POST /api/v2/proxies/{id}/test`

## Cấu trúc module chính
- `app.py` — Giao diện chính (`CloakManager`) & worker runtime (`BrowserWorker`)
- `dialogs_creator.py` — `ContentAffiliateDialog`, `WarmupQueueDialog`
- `dialogs_integrations.py` — `LocalAPIDialog`, `ExtensionLibraryDialog`, `CloudSyncDialog`
- `manager_core.py` — Lưu trữ atomic, DPAPI, proxy, backup, trash, cache cleaner, log rotation
- `cloak_mcp_server.py` — MCP stdio server (36 tools) + `HybridBackend` + `StandaloneBrowserManager` + `CdpPageController`
- `api_server.py` — Local REST API v1/v2 server
- `creator_ops.py` — Auto-Warmup scheduler, checkpoint detector, multi-channel publisher, campaign runner & anti-duplicate ledger
- `analytics_core.py` — Channel KPI parser, snapshot store, delta calculator & CSV/XLSX exporter
- `account_discovery.py` — Offline SQLite & CDP account discovery

## Kiểm thử & Đóng gói
```powershell
& "d:\VIBECODE\CloakBrowser\.venv\Scripts\python.exe" -m unittest discover -s "d:\VIBECODE\CloakBrowserApp" -p "test_*.py" -v
& "d:\VIBECODE\CloakBrowser\.venv\Scripts\python.exe" app.py --smoke-test
& "d:\VIBECODE\CloakBrowser\.venv\Scripts\python.exe" app.py --ui-smoke-test
& "d:\VIBECODE\CloakBrowser\.venv\Scripts\python.exe" -m PyInstaller --noconfirm CloakBrowserManager.spec
```
