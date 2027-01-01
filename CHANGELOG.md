# Changelog

## Chưa phát hành

- **Giao diện**: Bảng màu Chàm mới cho cả giao diện tối và sáng; màu xanh, vàng, đỏ chỉ dùng cho trạng thái. Nút, khung, ô nhập và biểu tượng thống nhất ở mọi hộp thoại.
- **Giao diện**: Màn hình chính có nút lọc nhanh kèm số lượng, nút "Bộ lọc" gom 4 ô lọc, chấm màu trạng thái và khung chi tiết luôn hiện. Cột tự ẩn bớt khi cửa sổ hẹp. Nhóm "Hệ thống" ở menu trái thu gọn được.
- **Giao diện**: Phím tắt Ctrl+F (tìm), Ctrl+N (thêm hồ sơ), Enter (mở), F2 (sửa); danh sách trống có gợi ý bước tiếp theo.
- **MCP**: Mỗi công cụ có nhãn rủi ro (chỉ đọc, có thể xóa hoặc ghi đè, có dùng mạng) để ứng dụng AI hỏi lại trước khi làm việc nguy hiểm.
- **Nền tảng**: Ghim chính xác phiên bản thư viện (`requirements.txt`, `requirements-lock.txt`); GitHub tự chạy toàn bộ test mỗi lần đẩy code lên.
- **Nền tảng**: Tách các hộp thoại và phần chạy trình duyệt ra khỏi `app.py`; tính năng không đổi.
- **Sửa lỗi**: Chữ và nút trong hộp thoại không còn bị cắt; nhấp đúp tiêu đề cột không còn mở nhầm hồ sơ.
- **Sửa lỗi**: Affiliate Clipper để trống điểm đánh giá khi không đọc được, không còn tự điền 4.8 sao.
- **DuzkEngine**: Trên lõi fingerprint-chromium, trang web không còn đọc được biến mang tên app (`__duzkEngineRuntimeApplied`).
- **Đổi tên**: Thay nốt tên cũ CloakBrowser bằng DuzkBrowser trong mã nguồn, log, tài liệu và địa chỉ MCP (`duzk://…`). Địa chỉ `cloak://…` cũ vẫn đọc được; hồ sơ và backup cũ không đổi.
- **Đổi tên**: Bỏ các biến `CLOAKBROWSER_APP_DIR`, `CLOAKBROWSER_CACHE_DIR`, `CLOAKBROWSER_BINARY_PATH` và các thư mục `CloakBrowserApp`, `CloakBrowserData`. Dùng `DUZK_APP_DIR`, `DUZK_CACHE_DIR`, `DUZK_BINARY_PATH`.
- **Bảo mật**: Extension Affiliate Clipper dùng token riêng, chỉ gọi được 3 chức năng của nó. **Phải ghép đôi lại một lần**; nên bấm "Tạo lại Token" để vô hiệu token toàn quyền đã phát trước đây.
- **Bảo mật**: Mở hồ sơ bằng tay không còn mở cổng điều khiển CDP. Dùng "Mở kèm tự động hóa" (hoặc API/MCP) khi cần quy trình, cookie trực tiếp, quét sâu hay đồng bộ thao tác qua CDP.
- **Bảo mật**: Mật khẩu backup và gói đồng bộ mới cần ít nhất 10 ký tự. File cũ có mật khẩu ngắn vẫn mở được.
- **Sửa lỗi**: Backup `.cbm` giữ được mật khẩu tài khoản và 2FA khi khôi phục ở máy khác. Backup cũ không giải mã được sẽ báo cần nhập lại, không dùng chuỗi mã hóa làm mật khẩu.
- **Sửa lỗi**: Đồng bộ E2E chuyển đúng mật khẩu proxy, thư viện nội dung và link affiliate; dữ liệu vừa nhận không còn bị lần lưu sau ghi đè.
- **Sửa lỗi**: Hồ sơ có proxy dừng đúng khi người dùng đóng cửa sổ; `fill_2fa` chạy được ở mọi cách mở hồ sơ.
- **Sửa lỗi**: MCP từ chối ghi thẳng vào dữ liệu khi app đang mở mà Local API không phản hồi, tránh mất thay đổi.
- **DuzkEngine**: Mọi đường mở hồ sơ qua Playwright dùng chung `build_profile_launch_kwargs`; thêm `pump_session`; ghim WebRTC đi qua proxy trên lõi fingerprint-chromium.
- **Tính năng**: Làm video affiliate hàng loạt từ ảnh, clip thật: Gemini viết kịch bản và đọc tiếng Việt, clip mở đầu AI tùy chọn (Gemini Omni hoặc Muse Video), ghép 9:16 kèm phụ đề bằng ffmpeg. Phải xem từng video trước khi lên lịch.
- **Tính năng**: Đăng ảnh, video từ máy qua Cloudflare R2; đăng video lên Facebook Page; nhập báo cáo CSV để biết video nào ra đơn.
- **Tính năng**: Mục "Video & đăng bài" soạn bài, đăng ngay hoặc hẹn giờ lên Facebook Page, Instagram và Threads qua API chính thức của Meta; viết caption bằng Muse; trang Kết nối ghi rõ cần gì và cách lấy.
- **Affiliate**: Bài có link affiliate tự gắn UTM/Sub-ID theo nền tảng và dòng công khai tiếp thị liên kết.
- **Giao diện**: Giữ Dark Mode làm mặc định; tăng độ tương phản chữ, nút và nền card cho Light Mode.
- **Nền tảng**: App và MCP server chỉ chạy trên Windows.
- **Bảo mật**: Gỡ extension đóng gói sẵn "Urban Browser Guard" và chặn nạp lại từ hồ sơ cũ.
- **Bảo mật**: Khóa PIN áp dụng cho xem mật khẩu/2FA, OTP, sửa và xóa hồ sơ qua API/MCP; không trả hoặc nhận `pin_hash` khi xem/sửa.
- **Bảo mật**: Local API kiểm tra `Host`, giới hạn body 32 MB và đóng kết nối sau phản hồi lỗi; URL khởi động không thể trở thành cờ Chromium.
- **Bảo mật**: Cập nhật engine bắt buộc có SHA-256.
- **Sửa lỗi**: PATCH hồ sơ (và quét tài khoản `deep_cdp`) không còn xóa trắng mật khẩu, 2FA và email đã lưu.
- **Sửa lỗi**: Affiliate Clipper không còn bị từ chối 403 do Origin `chrome-extension://`.
- **Sửa lỗi**: Cập nhật engine thất bại hoặc rollback khôi phục đúng engine đã chọn; workflow bị bỏ bước không còn báo thành công; tải GeoIP lỗi không để lại file tạm bị khóa trên Windows.

## 7.0.0 — 2026-12-26

- **Tách lõi độc lập `duzk_engine` (Keyless)**: Loại bỏ hoàn toàn phụ thuộc runtime/key bên thứ 3; hỗ trợ chuyển đổi đa engine (`CloakLegacy146Adapter` và `FingerprintChromiumAdapter` tải GitHub release kèm kiểm tra SHA-256 & Zip-Slip), chuẩn hóa humanize nội bộ (`duzk_engine/human/`), fail-closed proxy/GeoIP và khóa phiên riêng.
- **Đa dạng hóa vân tay & thông số mở rộng (`fingerprint_pool.py`)**: Mở rộng từ 12 lên **38 cấu hình thiết bị thực tế** (Windows 10/11, macOS Apple Silicon, Linux Mesa/NVIDIA, iOS, Android), thêm Matrix Synthesizer chống trùng lặp hàng loạt (`diversify_profiles`), `16` mức Storage Quota (`--fingerprint-storage-quota`), Taskbar Height, DPR (`--force-device-scale-factor`), Dark/Light (`--force-dark-mode`), WebRTC Policy (`--force-webrtc-ip-handling-policy`), `--accept-lang`, `--fingerprint-fonts-dir` và giao diện chỉnh sửa + Inspector mở rộng.
- **Nâng cấp AI Agent MCP 2026 (**53 tools**) & REST API v2**: Streamable HTTP `/mcp`, MCP Resources/Prompts, ARIA `[eN]` snapshot diff & highlight, Live CDP Action Recorder (`browser_record_actions`), Cookie Robot, Scheduler tổng quát (`automation_scheduler.py`), Sticky Proxy builder, `yt-dlp` media intake, Affiliate Clipper PIN pairing và 1-click cài đặt MCP cho Antigravity/Cursor/Claude (`mcp_config_writer.py`).
- **Đóng gói sạch dữ liệu**: Bổ sung `requirements.txt`, `build_app.ps1` (xuất `DuzkBrowserManager-7.0.0-win64-portable.zip` không chứa `data/`) và mở rộng `.gitignore`.

## 6.2.0 — 2026-12-24

- **An toàn Proxy MCP Standalone**: `StandaloneBrowserManager` hỗ trợ đầy đủ cả proxy không xác thực (`--proxy-server`) và proxy có user/pass (`launch_persistent_context` trên worker thread riêng), đồng thời chặn **fail-closed** nếu `proxy_id`/`proxy_server` thiếu hoặc không hợp lệ (không lộ IP thật).
- **Dọn cache trình duyệt an toàn (`clean_profile_caches`)**: Giải phóng cache tạm của Chromium (`Cache`, `Code Cache`, `GPUCache`, `DawnCache`, `Service Worker/CacheStorage`...) trong khi giữ nguyên tuyệt đối `Cookies`, `Local Storage`, `IndexedDB`, `History`, `Login Data`, `Preferences` và `fingerprint_seed`. Bổ sung nút GUI (`⋯ Thêm > Dọn cache trình duyệt`), REST API `/api/v2/maintenance/clean-caches`, và MCP tool `clean_profile_caches` (tổng **36 tools**).
- **Tối ưu hiệu năng & Log Rotation**: Tối ưu `CampaignLedger.plan_tasks()` từ đọc đĩa lặp $O(N \times M \times L)$ xuống 1 lần quét duy nhất (`_completed_pairs_set()`); thêm `rotate_jsonl_if_needed()` cho `activity.jsonl`, `warmup_logs.jsonl` và `campaign_history.jsonl`.
- **Tái cấu trúc & Helper chung**: Tách 5 dialog lớn khỏi `app.py` (11,460 → ~9,165 dòng) sang `dialogs_creator.py` và `dialogs_integrations.py`; gom 6 khối `connect_over_cdp` lặp trong `cloak_mcp_server.py` thành context manager `_cdp_browser()` có retry.
- **Đồng bộ REST API v2**: Bổ sung `/api/v2/profiles/sync-platforms`, `/api/v2/maintenance/clean-caches`, `/api/v2/analytics/summary`, `/api/v2/analytics/history`, `/api/v2/campaigns`, `/api/v2/warmup-schedule`.
- **Tiện ích vận hành**: Thêm hành động **"Đa dạng hóa phần cứng (FP)"** hàng loạt và **"Xóa lỗi cũ trên danh sách"**; cập nhật `README.md` và thêm `.gitignore`.

## 6.1.0 — 2026-09-27

- Nâng cấp lõi CloakBrowser lên phiên bản 0.5.11 (55 commits từ upstream `CloakHQ/CloakBrowser`).
- Tích hợp kỹ thuật đọc DOM stealth qua isolated-world (`stealth_dom.py`) chống phát hiện automation qua script trang web.
- Hỗ trợ cờ `--fingerprint-portable-cookies` (Cookie di động mã hóa độc lập máy), giữ nguyên phiên đăng nhập khi backup/restore hoặc chuyển máy.
- Hỗ trợ cờ `--fingerprint-windows-font-metrics` chuẩn hóa font metrics chống fingerprinting nâng cao (FingerprintJS Pro, CreepJS).
- Thêm tùy chọn danh tính hệ điều hành giả lập: Windows hoặc macOS (`--fingerprint-platform=macos`).
- Thêm tùy chọn Proxy trong suốt (`--fingerprint-transparent-proxy`) để vượt chặn proxy nâng cao.
- Thêm tùy chọn cho phép Cookie bên thứ 3 (`--fingerprint-allow-3p-cookies`) cho các luồng nhúng SSO/reCAPTCHA v3.
- Bảo toàn thông tin xác thực HTTP Proxy khi phân giải GeoIP.
- Bổ sung chẩn đoán tình trạng bản quyền (License Key) trong hệ thống.

## 6.0.4 — 2026-08-06

- Mở hồ sơ không dùng proxy ở chế độ Chromium độc lập để tab do người dùng tạo không phụ thuộc vào kết nối điều khiển Playwright.
- Giữ nguyên thư mục hồ sơ, cookie, phiên đăng nhập, fingerprint seed, sandbox mặc định và cờ tắt QUIC.
- Đóng cửa sổ bằng WM_CLOSE trước khi kết thúc tiến trình để Chromium có thời gian lưu phiên.
- Hồ sơ có proxy tiếp tục dùng chế độ điều khiển cũ để giữ hỗ trợ xác thực proxy.

## 5.0.0 — 2026-07-28

- Thêm **Reliability Suite** và Trung tâm sẵn sàng trên dashboard.
- Khóa một phiên app bằng file lock do Windows quản lý, ngăn hai cửa sổ ghi cùng dữ liệu.
- Tự lưu bản `.bak` hợp lệ trước khi thay `profiles.json` hoặc `proxies.json`.
- Tự khôi phục JSON hỏng từ `.bak`, đồng thời giữ bản hỏng có dấu thời gian.
- Cảnh báo rõ khi không có bản dự phòng hợp lệ thay vì âm thầm coi dữ liệu là trống.
- Chấm điểm Chromium, dữ liệu, snapshot, dung lượng, backup và độ bền cấu hình.
- Thêm nhắc backup trực tiếp trong trạng thái sẵn sàng.
- Xuất support bundle ZIP đã loại dữ liệu nhạy cảm.
- Bổ sung kiểm thử khóa phiên, phục hồi JSON, readiness và chống rò rỉ dữ liệu trong support bundle.

## 4.1.0 — 2026-07-28

- Thêm **Backup Center** với tổng quan mức độ bảo vệ của từng hồ sơ.
- Phân loại hồ sơ đã backup, backup quá 7 ngày và chưa từng backup.
- Cho phép sao lưu hàng loạt bằng một mật khẩu; mỗi hồ sơ vẫn có file AES-GCM riêng.
- Tạo chỉ mục `backup-index.json` chứa metadata tối thiểu và SHA-256 của file backup.
- Thêm kiểm tra SHA-256 hàng loạt, phát hiện file thiếu hoặc bị chỉnh sửa.
- Cho phép chọn và khôi phục file trực tiếp trong Backup Center.
- Backup cũ chưa có chỉ mục vẫn được nhận diện và kiểm tra AES-GCM lúc khôi phục.
- Ngăn sao lưu hàng loạt khi hồ sơ đang chạy và giữ nguyên yêu cầu PIN.
- Không lưu mật khẩu backup, cookie hoặc nội dung website trong chỉ mục.

## 4.0.0 — 2026-07-28

- Thêm **Data Health & Repair Center** cho người dùng cá nhân.
- Quét tính hợp lệ của ID hồ sơ, thư mục dữ liệu, fingerprint seed và proxy tham chiếu.
- Phát hiện tên hồ sơ hoặc fingerprint seed trùng, thư mục hồ sơ mồ côi, snapshot cũ và dung lượng ổ đĩa thấp.
- Phân loại rõ lỗi nghiêm trọng, cảnh báo và mục có thể sửa an toàn.
- Tạo snapshot cấu hình bắt buộc trước mọi thao tác sửa.
- Chỉ tự tạo thư mục bị thiếu và bỏ tham chiếu proxy không còn tồn tại.
- Không tự đổi fingerprint seed, không xóa thư mục mồ côi, không đọc hoặc sửa cookie.
- Chặn sửa dữ liệu khi còn hồ sơ trình duyệt đang chạy.
- Gộp lối vào kiểm tra hệ thống vào Data Health Center để dashboard gọn hơn.

## 3.9.0 — 2026-07-28

- Thay thao tác cập nhật trực tiếp bằng **Safe Update & Rollback Center**.
- Ghi lại phiên bản, đường dẫn và SHA-256 của `chrome.exe` trước/sau cập nhật.
- Tạo snapshot cấu hình trước khi bắt đầu cập nhật.
- Engine mới được tải vào thư mục cache phiên bản riêng, không ghi đè engine cũ.
- Mở thử Chromium mới bằng hồ sơ tạm, kiểm tra `navigator.webdriver` rồi mới chấp nhận.
- Tự khôi phục marker chọn engine trước nếu tải hoặc kiểm tra khởi chạy thất bại.
- Cho phép rollback thủ công từ lịch sử; kiểm tra hash và mở thử engine cũ trước khi đổi.
- Không cho cập nhật hoặc rollback khi còn hồ sơ trình duyệt đang chạy.
- Cookie, fingerprint seed và dữ liệu hồ sơ không bị thay đổi.

## 3.8.0 — 2026-07-28

- Thêm **Resource Guard** đo RAM vật lý bằng Windows API, không cần thư viện hoặc dịch vụ ngoài.
- Dashboard cập nhật RAM trống và số hồ sơ nên mở đồng thời mỗi 5 giây.
- Màu trạng thái chuyển xanh, cam hoặc đỏ theo mức tài nguyên.
- Tự tính giới hạn khuyến nghị dựa trên RAM còn trống và giữ phần dự phòng cho Windows.
- Cảnh báo trước khi mở vượt mức khuyến nghị.
- Chặn mở thêm hồ sơ khi RAM trống dưới 0,8 GB hoặc mức sử dụng đạt 97%.
- Tích hợp tình trạng RAM vào Preflight Center và Kiểm tra hệ thống.

## 3.7.0 — 2026-07-28

- Thêm nhật ký phiên cục bộ ghi các hồ sơ đang mở bằng thao tác ghi JSON nguyên tử.
- Tự nhận biết lần chạy trước bị gián đoạn do tắt app đột ngột, mất điện hoặc khởi động lại máy.
- Màn hình **Khôi phục phiên sau sự cố** cho phép chọn hồ sơ cần mở lại.
- Tự chạy Preflight trước từng hồ sơ khôi phục; lỗi nghiêm trọng vẫn bị chặn.
- Xóa hồ sơ khỏi nhật ký ngay khi trình duyệt đóng hoặc khởi chạy thất bại.
- Đánh dấu thoát sạch khi app đã đóng toàn bộ trình duyệt, tránh báo khôi phục nhầm.
- Chỉ lưu ID hồ sơ và thời gian; không ghi cookie, mật khẩu hoặc nội dung website vào nhật ký.

## 3.6.0 — 2026-07-28

- Thêm **Preflight Center** để chấm trạng thái hồ sơ trước khi mở.
- Ba kết luận dễ hiểu: Sẵn sàng, Cần chú ý và Không nên mở.
- Kiểm tra cục bộ fingerprint seed, Chromium, dung lượng ổ D, proxy, kết quả IP, độ mới của lần kiểm tra, cấu hình vùng và lỗi lần mở trước.
- Cảnh báo proxy dùng chung, proxy chưa kiểm tra, kết quả quá 24 giờ và IP thay đổi.
- Chặn mở khi Chromium chưa sẵn sàng, fingerprint seed sai, proxy đã gán bị xóa hoặc proxy đang lỗi.
- Hồ sơ có cảnh báo nhẹ vẫn có thể mở sau khi người dùng xem và xác nhận.
- Không đăng nhập website, không đọc cookie và không thay đổi dữ liệu hồ sơ trong quá trình preflight.

## 3.5.0 — 2026-07-28

- Màn hình **Sắp xếp lô** cho nhiều hồ sơ đang đóng.
- Chọn tất cả hoặc chọn từng hồ sơ trong danh sách đã lọc.
- Đổi nhóm, cộng thêm tags, gán/bỏ proxy và ghim/bỏ ghim trong một lần.
- Tags được loại trùng không phân biệt hoa thường; tags cũ không bị xóa.
- Không cho thao tác lên hồ sơ đang chạy.
- Fingerprint seed, cookie và dữ liệu phiên được giữ nguyên.
- Bài kiểm tra xác nhận cập nhật metadata không làm đổi seed.

## 3.4.0 — 2026-07-28

- Nút **Kiểm tra tất cả** trong Proxy Manager.
- Kiểm tra song song tối đa 4 proxy để tránh quá tải máy và dịch vụ IP.
- Thanh tiến độ theo số proxy hoàn thành.
- Cập nhật IP, quốc gia, thành phố và độ trễ cho từng proxy ngay khi có kết quả.
- Tổng hợp proxy tốt, proxy lỗi và số IP đã thay đổi.
- Lỗi từng proxy không làm dừng toàn bộ đợt kiểm tra.
- Bài kiểm tra điều phối xác nhận giới hạn concurrency và số kết quả.

## 3.3.0 — 2026-07-28

- Nhập tối đa 500 hồ sơ từ CSV trong một lần.
- Xem trước hồ sơ hợp lệ và lỗi theo từng dòng trước khi tạo.
- Hỗ trợ gán proxy theo tên đã có trong Proxy Manager.
- Chống trùng tên với hồ sơ hiện tại và giữa các dòng CSV.
- Mỗi hồ sơ nhập được cấp ID và fingerprint seed mới.
- Xuất inventory CSV UTF-8 không chứa cookie, mật khẩu, PIN hoặc fingerprint seed.
- Nút mở file mẫu CSV ngay trên dashboard.

## 3.2.0 — 2026-07-28

- Chế độ cá nhân là mặc định: mở thẳng dashboard, không yêu cầu tài khoản, mật khẩu hoặc 2FA.
- Ẩn Người dùng, Tài khoản và Đăng xuất khi chạy chế độ cá nhân.
- Người dùng cá nhân có đầy đủ chức năng quản lý hồ sơ, proxy, backup và Chromium.
- Chế độ nhóm cũ vẫn được giữ dưới tùy chọn dòng lệnh `--team-mode`, không xuất hiện trong cách mở thông thường.

## 3.1.0 — 2026-07-28

- Tạo 10 mã khôi phục 2FA trong lần thiết lập và mỗi lần bật lại 2FA.
- Mã khôi phục được băm SHA-256, chỉ hiển thị một lần và tự vô hiệu hóa sau khi dùng.
- Nhân viên bắt buộc đổi mật khẩu tạm thời trong lần đăng nhập đầu tiên.
- Quản trị viên đặt lại mật khẩu sẽ kích hoạt yêu cầu đổi mật khẩu ở lần đăng nhập tiếp theo.
- Màn hình Tài khoản cho phép tự đổi mật khẩu và tạo lại bộ mã khôi phục.
- Hiển thị số mã khôi phục còn lại trong quản lý người dùng.
- Đăng xuất an toàn; không cho đăng xuất khi còn trình duyệt đang chạy.

## 3.0.0 — 2026-07-27

- Chế độ triển khai nội bộ trên một máy Windows dùng chung.
- Tài khoản ứng dụng cục bộ với mật khẩu băm scrypt.
- Quản trị viên bắt buộc dùng mã 2FA TOTP từ Authenticator.
- Khóa tài khoản 10 phút sau 5 lần đăng nhập sai.
- Bốn vai trò: Quản trị viên, Quản lý, Nhân viên vận hành và Chỉ xem.
- Phân hồ sơ riêng cho từng Operator/Viewer; dashboard chỉ tính các hồ sơ được phép xem.
- Nhật ký hoạt động ghi người thực hiện nhưng không ghi mật khẩu, cookie hoặc nội dung website.
- Không mở API mạng LAN và không phụ thuộc cloud.

## 2.1.0 — 2026-07-27

- Bảo vệ hồ sơ bằng PIN scrypt.
- Trash Manager khôi phục nguyên fingerprint seed và dữ liệu hồ sơ.
- Xóa vĩnh viễn chỉ sau xác nhận rõ ràng.
- Activity log local, tối giản dữ liệu và không ghi thông tin đăng nhập.
- Snapshot cấu hình hằng ngày với retention 14 bản.
- Running Profiles Manager.
- Cảnh báo proxy dùng trùng.
- Cảnh báo IP proxy thay đổi.
- Bộ safety smoke test cho PIN, trash restore, audit và snapshot.

## 2.0.0 — 2026-07-27

- Ghim fingerprint seed cố định cho từng hồ sơ.
- Migration tự động cho hồ sơ cũ chưa có seed.
- Proxy Manager, kiểm tra IP/quốc gia/độ trễ và import CSV.
- Tự khớp timezone, locale và WebRTC theo proxy qua CloakBrowser geoip.
- File lock chống mở trùng và tự giải phóng khi tiến trình kết thúc.
- Trạng thái Starting/Running/Stopping/Error rõ ràng.
- Dashboard thống kê, tìm kiếm, nhóm, tags, ghi chú và ghim.
- Quick Profile với template tích hợp.
- Clone cấu hình tạo fingerprint seed mới, không sao chép cookie.
- Backup AES-GCM có mật khẩu và khôi phục giữ nguyên seed/profile state.
- Hỗ trợ nhiều start page và extension folder.
- Diagnostics động và nút cập nhật Chromium.
# 6.0.3

- Sửa tab mới treo khi profile cũ ưu tiên trạng thái QUIC/HTTP3 đã lưu.
- Tắt QUIC ở lớp khởi chạy để tự dùng HTTPS TCP/HTTP2 ổn định.
- Không xóa Cookies, Local Storage, Sessions hoặc fingerprint seed.
- Bổ sung probe nhiều tab: Example, Google và Google connectivity endpoint.

# 6.0.2

- Bật Chromium sandbox rõ ràng cho mọi lần mở hồ sơ và kiểm thử engine.
- Loại bỏ cờ `--no-sandbox` khỏi cấu hình khởi chạy của ứng dụng.
- Giữ fingerprint seed cố định và khai báo nền tảng Windows tường minh.

# 6.0.1

- Sửa lỗi mở hồ sơ trong bản Windows không-console: `NoneType` không có thuộc tính `write`.
- Bổ sung traceback đầy đủ vào nhật ký nội bộ khi browser worker gặp lỗi.
- Giữ nguyên fingerprint seed, cookie và thư mục dữ liệu của các hồ sơ hiện có.

# 6.0.0

- Nhập/xuất `.xlsx` thuần cục bộ, không cần cài Excel hoặc thư viện ngoài.
- Bổ sung báo cáo nhất quán vân tay và dữ liệu vị trí proxy (IP, múi giờ, locale, tọa độ khi nhà cung cấp trả về).
- Xếp lưới tối đa 20 cửa sổ CloakBrowser trên Windows.
- Trợ lý quy trình tiếng Việt cho một hồ sơ, với danh sách thao tác an toàn và bước xác nhận.
- Không thêm đồng bộ tương tác hàng loạt hoặc tự động hóa nuôi tài khoản.
