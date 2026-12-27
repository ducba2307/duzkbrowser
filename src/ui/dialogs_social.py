"""Social hub window: make videos, write, schedule and connect every service they need."""

from __future__ import annotations

import queue
import threading
import tkinter as tk
import webbrowser
from datetime import datetime, timedelta
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable

import media_storage
import social_publish as sp
import video_studio as vs
from dialogs_video import MEDIA_PATTERN, VideoTabs

NOT_SELECTED = "Không đăng"
NO_LINK = "Không gắn link"
DATE_FORMAT = "%d/%m/%Y %H:%M"
FFMPEG_COMMAND = "winget install --id Gyan.FFmpeg -e"
# Guides whose fields are stored as one encrypted credential.
CREDENTIALS = ("gemini", "r2")

# needs: what to prepare; steps: how to get it; links: official pages; fields: (key, label, is_secret)
GUIDES: dict[str, dict[str, Any]] = {
    "gemini": {
        "title": "Gemini (kịch bản, giọng đọc, clip AI)",
        "note": (
            "Kịch bản và giọng đọc có gói miễn phí, giới hạn số lần mỗi ngày; ở gói này Google được dùng nội dung bạn gửi "
            "để cải thiện sản phẩm. Clip AI bắt buộc trả phí, khoảng 0,35 USD mỗi clip 5 giây. "
            "Google Flow không có API công khai nên app dùng Gemini API của Google."
        ),
        "needs": [
            "Tài khoản Google từ 18 tuổi",
            "Một Gemini API key từ Google AI Studio",
            "Thẻ thanh toán và nạp trước (thường từ 5 USD), chỉ khi muốn tạo clip AI",
        ],
        "steps": [
            "Bấm Lấy API key bên dưới, đăng nhập Google và đồng ý điều khoản nếu được hỏi.",
            "Bấm Create API key, chọn hoặc tạo một project rồi copy key.",
            "Dán key vào ô bên dưới rồi bấm Kết nối. Bước kiểm tra này không tốn tiền.",
            "Muốn dùng clip AI: mở Bật thanh toán, tìm project vừa tạo, bấm Set up billing, thêm thẻ và nạp tiền.",
            "Nên đặt giới hạn chi tiêu trong trang thanh toán của AI Studio để không bị vượt ngân sách.",
        ],
        "links": [
            ("Lấy API key", "https://aistudio.google.com/apikey"),
            ("Bật thanh toán", "https://aistudio.google.com/projects"),
            ("Bảng giá", "https://ai.google.dev/gemini-api/docs/pricing"),
        ],
        "fields": [("api_key", "API key", True)],
    },
    "r2": {
        "title": "Cloudflare R2 (gửi file từ máy)",
        "note": (
            "Meta chỉ nhận video qua một link công khai. App tải video lên kho riêng của bạn và tạo link dùng được 24 giờ. "
            "Cloudflare có hạn mức miễn phí mỗi tháng, vượt mức mới tính phí."
        ),
        "needs": [
            "Tài khoản Cloudflare (miễn phí) và thẻ thanh toán để bật R2",
            "Một bucket, để ở chế độ riêng tư",
            "Account ID, Access Key ID và Secret Access Key",
        ],
        "steps": [
            "Bấm Mở R2 bên dưới, đăng nhập Cloudflare và làm theo hướng dẫn để bật R2.",
            "Bấm Create bucket, đặt tên (ví dụ duzk-video), giữ vị trí Automatic. Không bật truy cập công khai.",
            "Quay lại trang R2, ở mục Account Details copy Account ID, rồi bấm Manage cạnh API Tokens.",
            "Bấm Create Account API token. Chọn quyền Object Read & Write và giới hạn cho đúng bucket vừa tạo.",
            "Copy Access Key ID và Secret Access Key ngay vì Secret chỉ hiện một lần. Điền đủ bốn ô rồi bấm Kết nối.",
            "Để file cũ tự xóa: mở bucket > Settings > Object Lifecycle Rules > Add rule, đặt xóa sau 7 ngày.",
        ],
        "links": [
            ("Mở R2", "https://dash.cloudflare.com/?to=/:account/r2/overview"),
            ("Tài liệu token", "https://developers.cloudflare.com/r2/api/tokens/"),
            ("Bảng giá", "https://developers.cloudflare.com/r2/pricing/"),
        ],
        "fields": [
            ("account_id", "Account ID", False),
            ("bucket", "Tên bucket", False),
            ("access_key", "Access Key ID", False),
            ("secret_key", "Secret Access Key", True),
        ],
    },
    "ffmpeg": {
        "title": "ffmpeg (ghép video)",
        "note": "Phần mềm miễn phí chạy trên máy bạn để ghép ảnh, clip, giọng đọc và phụ đề. Không cần tài khoản hay key.",
        "needs": ["Windows 10/11 có winget (có sẵn trong App Installer)"],
        "steps": [
            "Bấm Start, gõ PowerShell rồi mở lên.",
            "Bấm Copy lệnh cài bên dưới, dán vào PowerShell, nhấn Enter và chờ cài xong.",
            "Quay lại đây bấm Kiểm tra. Nếu chưa thấy, đóng app rồi mở lại.",
        ],
        "links": [("Trang ffmpeg", "https://ffmpeg.org/download.html#build-windows")],
        "fields": [],
    },
    "facebook": {
        "title": "Facebook Page",
        "note": "Chỉ đăng được lên Page. Meta không cho ứng dụng đăng bài lên trang cá nhân.",
        "needs": [
            "Một Facebook Page mà bạn có quyền tạo nội dung",
            "Tài khoản Meta for Developers (miễn phí) và một app trong đó",
            "App ID, App secret và một User access token",
        ],
        "steps": [
            "Mở Meta for Developers, bấm Create app và làm theo hướng dẫn. Chọn mục đích sử dụng liên quan đến quản lý Page.",
            "Vào App settings > Basic, copy App ID và App secret vào hai ô bên dưới.",
            "Mở Graph API Explorer, chọn app vừa tạo. Thêm quyền pages_show_list, pages_read_engagement và pages_manage_posts.",
            "Bấm Generate Access Token, đăng nhập và chọn đúng Page muốn dùng. Copy token vào ô thứ ba.",
            "Bấm Kết nối. App tự đổi sang token Page dài hạn và thêm các Page bạn được đăng bài.",
        ],
        "links": [
            ("Meta for Developers", "https://developers.facebook.com/apps"),
            ("Graph API Explorer", "https://developers.facebook.com/tools/explorer"),
            ("Tài liệu Page", "https://developers.facebook.com/documentation/pages-api/getting-started"),
        ],
        "fields": [("app_id", "App ID", False), ("app_secret", "App secret", True), ("token", "User access token", True)],
    },
    "instagram": {
        "title": "Instagram",
        "note": "Mỗi bài cần một ảnh JPEG hoặc video. Link trong caption Instagram không bấm được.",
        "needs": [
            "Tài khoản Instagram loại Business hoặc Creator (đổi miễn phí trong cài đặt Instagram)",
            "Một app loại Business trên Meta for Developers",
            "Access token của tài khoản Instagram đó",
        ],
        "steps": [
            "Trong app Meta, mở Instagram > API setup with Instagram business login ở menu trái.",
            "Bấm Generate token bên cạnh tài khoản Instagram, đăng nhập và cho phép đăng nội dung.",
            "Copy token vào ô bên dưới rồi bấm Kết nối.",
            "Token dùng được 60 ngày. App tự gia hạn mỗi tuần khi đang mở.",
        ],
        "links": [
            ("Meta for Developers", "https://developers.facebook.com/apps"),
            (
                "Hướng dẫn lấy token",
                "https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-instagram-login/get-started",
            ),
        ],
        "fields": [("token", "Access token", True)],
    },
    "threads": {
        "title": "Threads",
        "note": "Tối đa 500 ký tự và 5 link mỗi bài.",
        "needs": [
            "Tài khoản Threads, nên để công khai để token gia hạn được",
            "Một app Meta có mục đích sử dụng Access the Threads API",
            "Threads app ID, Threads app secret (khác với App ID thường)",
            "Một địa chỉ https của bạn để làm Redirect URI, ví dụ trang chủ website",
        ],
        "steps": [
            "Tạo app với mục đích Access the Threads API và thêm quyền threads_content_publish.",
            "Trong Use cases > Customize > Settings, copy Threads app ID và secret. Thêm Redirect URI của bạn rồi bấm Save.",
            "Vào App roles > Roles, bấm Add People và chọn Threads Tester cho tài khoản của bạn.",
            "Đăng nhập Threads, mở Settings > Account > Website permissions và chấp nhận lời mời.",
            "Điền ba ô đầu, bấm Mở trang cấp quyền và bấm cho phép.",
            "Trình duyệt sẽ chuyển về Redirect URI. Copy cả thanh địa chỉ vào ô cuối trong vòng 1 giờ rồi bấm Kết nối.",
        ],
        "links": [
            ("Meta for Developers", "https://developers.facebook.com/apps"),
            ("Lời mời Tester", "https://www.threads.com/settings/account"),
            ("Tài liệu Threads", "https://developers.facebook.com/documentation/threads/get-started"),
        ],
        "fields": [
            ("app_id", "Threads app ID", False),
            ("app_secret", "Threads app secret", True),
            ("redirect", "Redirect URI", False),
            ("returned", "Địa chỉ sau khi cho phép", True),
        ],
    },
    "muse": {
        "title": "Muse (tùy chọn)",
        "note": (
            "Dùng để viết caption và tạo clip mở đầu thay cho Gemini. Muse có tính phí, clip khoảng 0,40 USD mỗi 5 giây, "
            "và có thể chưa mở ở một số quốc gia."
        ),
        "needs": [
            "Tài khoản Meta Model API tại dev.meta.ai",
            "Phương thức thanh toán, nếu tài khoản của bạn được yêu cầu",
            "Một API key, bắt đầu bằng LLM_",
        ],
        "steps": [
            "Mở dev.meta.ai và đăng nhập. Nếu trang báo chưa hỗ trợ khu vực của bạn thì chưa dùng được Muse.",
            "Mở tab API keys, bấm Create API key, đặt tên rồi bấm Create.",
            "Copy key ngay vì chỉ hiện một lần, dán vào ô bên dưới.",
            "Chọn model rồi bấm Kết nối. Bước kiểm tra này không tạo nội dung.",
        ],
        "links": [
            ("Lấy API key", "https://dev.meta.ai/"),
            ("Bảng giá", "https://dev.meta.ai/docs/pricing-rate-limits"),
            ("Khu vực hỗ trợ", "https://dev.meta.ai/legal/geographic-use-policy"),
        ],
        "fields": [("token", "API key", True)],
    },
}


class SocialHubDialog(tk.Toplevel):
    def __init__(
        self,
        parent: tk.Misc,
        service: sp.SocialService,
        theme_manager: Any,
        *,
        links: list[dict[str, Any]],
        track_url: Callable[[dict[str, Any], str, str], str],
        videos: vs.VideoService,
    ) -> None:
        super().__init__(parent)
        self.service = service
        self.store = service.store
        self.theme_manager = theme_manager
        self.affiliate_links = {f"{item['name']} ({item['network']})": item for item in links}
        self.track_url = track_url
        self._results: queue.Queue[Callable[[], None]] = queue.Queue()
        self._account_maps: dict[str, dict[str, str]] = {}
        self._threads_state = ""
        self._post_snapshot: list[dict[str, Any]] | None = None
        self._ticks = 0

        self.title("Video và đăng bài")
        # The app is DPI aware: fonts grow with Windows scaling, so pixel sizes must too.
        self._scale = max(1.0, self.winfo_fpixels("1i") / 96)
        max_width, max_height = self.winfo_screenwidth() - 40, self.winfo_screenheight() - 100
        self.geometry(f"{min(self._px(1120), max_width)}x{min(self._px(760), max_height)}")
        self.minsize(min(self._px(1060), max_width), min(self._px(700), max_height))
        self.transient(parent)

        shell = ttk.Frame(self, padding=20)
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text="Video và đăng bài", style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            shell,
            text="Làm video từ ảnh, clip thật của sản phẩm, duyệt rồi hẹn giờ đăng lên Facebook, Instagram và Threads.",
            style="Subtitle.TLabel",
        ).pack(anchor="w", pady=(2, 14))

        self.status_var = tk.StringVar(value="")
        ttk.Label(shell, textvariable=self.status_var, style="Muted.TLabel").pack(side="bottom", anchor="w", pady=(10, 0))

        self.notebook = ttk.Notebook(shell)
        self.notebook.pack(fill="both", expand=True)
        self.compose_tab = ttk.Frame(self.notebook, padding=16)
        self.queue_tab = ttk.Frame(self.notebook, padding=16)
        self.connect_tab = ttk.Frame(self.notebook, padding=16)
        self.videos = VideoTabs(self, videos)
        self.notebook.add(self.videos.create_tab, text="Làm video")
        self.notebook.add(self.videos.review_tab, text="Duyệt video")
        self.notebook.add(self.compose_tab, text="Soạn bài")
        self.notebook.add(self.queue_tab, text="Lịch đăng")
        self.notebook.add(self.videos.result_tab, text="Kết quả")
        self.notebook.add(self.connect_tab, text="Kết nối")
        self._build_compose()
        self._build_queue()
        self._build_connect()

        self.refresh_accounts()
        if not self.store.accounts() and not self.store.has_credential("gemini"):
            self.open_guide("gemini", "Kết nối các dịch vụ theo thứ tự ở cột bên trái. Mỗi mục ghi rõ cần gì và lấy ở đâu.")
        self.theme_manager.theme_widget_tree(self)
        self._poll()

    def _px(self, size: int) -> int:
        return round(size * self._scale)

    # ---- Background work ----

    def _run(self, work: Callable[[], Any], done: Callable[[Any], None], button: ttk.Button, busy: str) -> None:
        """Run ``work`` off the UI thread. Tk is only touched from ``_poll``."""
        button.state(["disabled"])
        self.status_var.set(busy)

        def finish(result: Any, error: str) -> None:
            if button.winfo_exists():
                button.state(["!disabled"])
            self.status_var.set("")
            if error:
                messagebox.showerror("Chưa thực hiện được", error, parent=self)
            else:
                done(result)

        def target() -> None:
            try:
                result, error = work(), ""
            except sp.SocialError as exc:
                result, error = None, str(exc)
            except Exception as exc:
                result, error = None, f"Lỗi không mong đợi: {type(exc).__name__}"
            self._results.put(lambda: finish(result, error))

        threading.Thread(target=target, daemon=True).start()

    def _poll(self) -> None:
        if not self.winfo_exists():
            return
        while True:
            try:
                callback = self._results.get_nowait()
            except queue.Empty:
                break
            callback()
        self._ticks += 1
        if self._ticks % 5 == 0:
            self._refresh_queue()
            self.videos.refresh()
        self.after(200, self._poll)

    # ---- Compose ----

    def _build_compose(self) -> None:
        tab = self.compose_tab
        tab.columnconfigure(0, weight=3)
        tab.columnconfigure(1, weight=2)
        tab.rowconfigure(0, weight=1)

        left = ttk.Frame(tab, style="Card.TFrame", padding=16)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        left.columnconfigure(0, weight=1)
        left.rowconfigure(4, weight=1)

        ttk.Label(left, text="Ý chính cho Muse viết (tùy chọn)", style="Card.TLabel").grid(row=0, column=0, sticky="w")
        brief_row = ttk.Frame(left, style="Surface.TFrame")
        brief_row.grid(row=1, column=0, sticky="ew", pady=(6, 14))
        self.brief_var = tk.StringVar()
        ttk.Entry(brief_row, textvariable=self.brief_var).pack(side="left", fill="x", expand=True)
        self.muse_button = ttk.Button(brief_row, text="Viết bằng Muse", style="Primary.TButton", command=self._write_with_muse)
        self.muse_button.pack(side="left", padx=(8, 0))

        ttk.Label(left, text="Nội dung bài", style="Card.TLabel").grid(row=2, column=0, sticky="w", pady=(0, 6))
        self.text = tk.Text(left, height=10, wrap="word", font=("Segoe UI", 11), padx=10, pady=8, undo=True)
        self.text.grid(row=4, column=0, sticky="nsew")
        self.text.bind("<KeyRelease>", lambda _e: self._update_counts())

        self.ai_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            left, text="Nội dung do AI tạo (Threads sẽ gắn nhãn)", variable=self.ai_var, style="Card.TCheckbutton"
        ).grid(
            row=5, column=0, sticky="w", pady=(10, 14)
        )

        ttk.Label(left, text="Ảnh hoặc video: link https công khai, hoặc file trên máy", style="Card.TLabel").grid(row=6, column=0, sticky="w")
        media_row = ttk.Frame(left, style="Surface.TFrame")
        media_row.grid(row=7, column=0, sticky="ew", pady=(6, 14))
        self.media_var = tk.StringVar()
        self.media_type_var = tk.StringVar(value="Ảnh")
        ttk.Entry(media_row, textvariable=self.media_var).pack(side="left", fill="x", expand=True)
        ttk.Combobox(media_row, textvariable=self.media_type_var, values=["Ảnh", "Video"], state="readonly", width=8).pack(
            side="left", padx=(8, 0)
        )
        ttk.Button(media_row, text="Chọn file", command=self._pick_media).pack(side="left", padx=(8, 0))

        ttk.Label(left, text="Link affiliate", style="Card.TLabel").grid(row=8, column=0, sticky="w")
        self.link_var = tk.StringVar(value=NO_LINK)
        link_box = ttk.Combobox(left, textvariable=self.link_var, values=[NO_LINK, *self.affiliate_links], state="readonly")
        link_box.grid(row=9, column=0, sticky="ew", pady=(6, 4))
        link_box.bind("<<ComboboxSelected>>", lambda _e: self._update_counts())
        ttk.Label(
            left,
            text="Khi gắn link, app tự thêm mã theo dõi và dòng công khai tiếp thị liên kết.",
            style="CardMuted.TLabel",
        ).grid(row=10, column=0, sticky="w")

        right = ttk.Frame(tab, style="Card.TFrame", padding=16)
        right.grid(row=0, column=1, sticky="nsew")
        right.columnconfigure(0, weight=1)
        ttk.Label(right, text="Đăng lên", style="Card.TLabel", font=("Segoe UI Semibold", 12)).grid(row=0, column=0, sticky="w")

        self.target_vars: dict[str, tk.StringVar] = {}
        self.target_boxes: dict[str, ttk.Combobox] = {}
        self.count_vars: dict[str, tk.StringVar] = {}
        row = 1
        for key, label in sp.PLATFORMS.items():
            head = ttk.Frame(right, style="Surface.TFrame")
            head.grid(row=row, column=0, sticky="ew", pady=(14, 4))
            ttk.Label(head, text=label, style="Card.TLabel").pack(side="left")
            self.count_vars[key] = tk.StringVar()
            ttk.Label(head, textvariable=self.count_vars[key], style="CardMuted.TLabel").pack(side="right")
            self.target_vars[key] = tk.StringVar(value=NOT_SELECTED)
            self.target_boxes[key] = ttk.Combobox(right, textvariable=self.target_vars[key], state="readonly")
            self.target_boxes[key].grid(row=row + 1, column=0, sticky="ew")
            row += 2

        ttk.Separator(right).grid(row=row, column=0, sticky="ew", pady=18)
        ttk.Label(right, text="Thời gian", style="Card.TLabel", font=("Segoe UI Semibold", 12)).grid(
            row=row + 1, column=0, sticky="w", pady=(0, 6)
        )
        self.when_var = tk.StringVar(value="now")
        for offset, (value, text) in enumerate((("now", "Đăng ngay"), ("later", "Hẹn giờ")), 2):
            ttk.Radiobutton(
                right,
                text=text,
                value=value,
                variable=self.when_var,
                command=self._sync_when,
                style="Card.TRadiobutton",
            ).grid(row=row + offset, column=0, sticky="w", pady=(0, 6))
        self.due_var = tk.StringVar(value=(datetime.now() + timedelta(hours=1)).strftime(DATE_FORMAT))
        self.due_entry = ttk.Entry(right, textvariable=self.due_var)
        self.due_entry.grid(row=row + 4, column=0, sticky="ew")
        ttk.Label(right, text="Ngày/tháng/năm giờ:phút. App phải đang mở lúc đó.", style="CardMuted.TLabel").grid(
            row=row + 5, column=0, sticky="w", pady=(4, 0)
        )
        right.rowconfigure(row + 6, weight=1)
        self.submit_button = ttk.Button(right, text="Đăng bài", style="Accent.TButton", command=self._submit)
        self.submit_button.grid(row=row + 7, column=0, sticky="ew", pady=(16, 0))
        self._sync_when()
        self._update_counts()

    def _sync_when(self) -> None:
        later = self.when_var.get() == "later"
        self.due_entry.state(["!disabled"] if later else ["disabled"])
        self.submit_button.configure(text="Lên lịch" if later else "Đăng bài")

    def _pick_media(self) -> None:
        path = filedialog.askopenfilename(parent=self, title="Chọn ảnh hoặc video", filetypes=[("Ảnh và video", MEDIA_PATTERN)])
        if path:
            self.media_var.set(path)
            self.media_type_var.set("Video" if Path(path).suffix.lower() in vs.VIDEO_TYPES else "Ảnh")

    def _tracked_link(self, platform: str) -> str:
        item = self.affiliate_links.get(self.link_var.get())
        return self.track_url(item, platform, platform) if item else ""

    def _final_text(self, platform: str) -> str:
        return sp.compose_text(self.text.get("1.0", "end").strip(), self._tracked_link(platform))

    def _update_counts(self) -> None:
        for key in sp.PLATFORMS:
            used, limit = sp.text_length(key, self._final_text(key)), sp.TEXT_LIMITS[key]
            over = "  Quá dài" if used > limit else ""
            self.count_vars[key].set(f"{used}/{limit}{over}")

    def refresh_accounts(self) -> None:
        for key, box in self.target_boxes.items():
            mapping: dict[str, str] = {}
            for acc in self.store.accounts(key):
                name = acc["name"] if acc["name"] not in mapping else f"{acc['name']} ({acc['account_id']})"
                mapping[name] = acc["id"]
            self._account_maps[key] = mapping
            box.configure(values=[NOT_SELECTED, *mapping] if mapping else ["Chưa kết nối"])
            if self.target_vars[key].get() not in mapping:
                self.target_vars[key].set(NOT_SELECTED if mapping else "Chưa kết nối")
        for key, button in self.nav_buttons.items():
            if key in sp.PLATFORMS:
                count = len(self.store.accounts(key))
                state = f"{count} tài khoản" if count else "Chưa kết nối"
            elif key == "ffmpeg":
                state = "Đã cài" if vs.find_ffmpeg() else "Chưa cài"
            else:
                ready = self.store.has_muse() if key == "muse" else self.store.has_credential(key)
                state = "Đã kết nối" if ready else "Chưa kết nối"
            button.configure(text=f"{GUIDES[key]['title'].split(' (')[0]}\n{state}")

    def open_guide(self, key: str, message: str) -> None:
        self.notebook.select(self.connect_tab)
        self._show_guide(key)
        self.status_var.set(message)

    def _write_with_muse(self) -> None:
        api_key, model = self.store.muse()
        if not api_key:
            self.open_guide("muse", "Hãy kết nối Muse trước khi dùng AI viết bài.")
            return
        if self.text.get("1.0", "end").strip() and not messagebox.askyesno(
            "Thay nội dung?", "Nội dung đang soạn sẽ được thay bằng bài Muse viết. Tiếp tục?", parent=self
        ):
            return
        brief = self.brief_var.get()
        # The shortest selected platform decides the length.
        platform = "threads" if self.target_vars["threads"].get() in self._account_maps["threads"] else "facebook"

        def done(text: str) -> None:
            self.text.delete("1.0", "end")
            self.text.insert("1.0", text)
            self.ai_var.set(True)
            self._update_counts()
            self.status_var.set("Muse đã viết xong. Hãy đọc lại và kiểm tra thông tin trước khi đăng.")

        self._run(
            lambda: self.service.client.write_caption(api_key, model, brief, platform),
            done,
            self.muse_button,
            "Muse đang viết…",
        )

    def _submit(self) -> None:
        when: datetime | None = None
        if self.when_var.get() == "later":
            try:
                when = datetime.strptime(self.due_var.get().strip(), DATE_FORMAT)
            except ValueError:
                messagebox.showerror("Sai thời gian", "Nhập theo dạng 31/12/2026 20:30.", parent=self)
                return
            if when <= datetime.now():
                messagebox.showerror("Sai thời gian", "Giờ hẹn phải ở tương lai.", parent=self)
                return

        media_url, media_path = self.media_var.get().strip(), ""
        media_type = ("video" if self.media_type_var.get() == "Video" else "image") if media_url else ""
        if media_url and Path(media_url).is_file():
            media_url, media_path = "", media_url
            if not self.store.has_credential("r2"):
                self.open_guide("r2", "Hãy kết nối Cloudflare R2 để đăng file từ máy, hoặc dùng link https công khai.")
                return
        posts: list[dict[str, Any]] = []
        for key, label in sp.PLATFORMS.items():
            name = self.target_vars[key].get()
            account_key = self._account_maps[key].get(name)
            if not account_key:
                continue
            post = {
                "account_key": account_key,
                "account_name": name,
                "platform": key,
                "text": self._final_text(key),
                "link": self._tracked_link(key),
                "media_url": media_url,
                "media_path": media_path,
                "media_type": media_type,
                "made_with_ai": self.ai_var.get(),
            }
            try:
                sp.validate_post(key, post["text"], media_url, media_type, has_file=bool(media_path))
            except sp.SocialError as exc:
                messagebox.showerror(label, str(exc), parent=self)
                return
            posts.append(post)
        if not posts:
            messagebox.showwarning("Chưa chọn nơi đăng", "Hãy chọn ít nhất một tài khoản.", parent=self)
            return

        names = "\n".join(f"{sp.PLATFORMS[p['platform']]}: {p['account_name']}" for p in posts)
        moment = f"lúc {when.strftime(DATE_FORMAT)}" if when else "ngay bây giờ"
        if not messagebox.askyesno("Xác nhận đăng", f"Đăng công khai {moment} lên:\n\n{names}", parent=self):
            return
        for post in posts:
            self.store.add_post(post, when)
        if when is None:
            self.service.kick()
        self.text.delete("1.0", "end")
        self.media_var.set("")
        self.brief_var.set("")
        self.ai_var.set(False)
        self._update_counts()
        self._refresh_queue()
        self.notebook.select(self.queue_tab)

    # ---- Queue ----

    def _build_queue(self) -> None:
        tab = self.queue_tab
        actions = ttk.Frame(tab)
        actions.pack(side="bottom", fill="x", pady=(12, 0))
        ttk.Button(actions, text="Xóa khỏi danh sách", command=self._delete_post).pack(side="right")
        ttk.Button(actions, text="Đăng lại", style="Primary.TButton", command=self._retry_post).pack(side="right", padx=(0, 8))
        self.detail_var = tk.StringVar(value="Chọn một bài để xem chi tiết.")
        ttk.Label(actions, textvariable=self.detail_var, style="Muted.TLabel", wraplength=self._px(700), justify="left").pack(side="left")

        columns = (("time", "Thời gian", 140), ("where", "Nơi đăng", 210), ("text", "Nội dung", 460), ("status", "Trạng thái", 120))
        self.tree = ttk.Treeview(tab, columns=[c[0] for c in columns], show="headings", selectmode="browse")
        for key, label, width in columns:
            self.tree.heading(key, text=label, anchor="w")
            self.tree.column(key, width=self._px(width), anchor="w", stretch=key == "text")
        scroll = ttk.Scrollbar(tab, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._show_detail())
        self._refresh_queue()

    def _refresh_queue(self) -> None:
        posts = sorted(self.store.posts(), key=lambda p: p["due_at"], reverse=True)
        if posts == self._post_snapshot:
            return
        self._post_snapshot = posts
        selected = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        tags = {"published": "running", "failed": "proxy_error", "uncertain": "attention", "missed": "attention"}
        for post in posts:
            self.tree.insert(
                "",
                "end",
                iid=post["id"],
                values=(
                    datetime.fromisoformat(post["due_at"]).strftime(DATE_FORMAT),
                    f"{sp.PLATFORMS[post['platform']]}: {post['account_name']}",
                    " ".join(post["text"].split())[:120],
                    sp.STATUS_LABELS[post["status"]],
                ),
                tags=(tags.get(post["status"], "ready"),),
            )
        if selected and self.tree.exists(selected[0]):
            self.tree.selection_set(selected[0])
        else:
            self.detail_var.set("Chọn một bài để xem chi tiết." if posts else "Chưa có bài nào. Soạn bài đầu tiên ở tab Soạn bài.")

    def _selected_post(self) -> dict[str, Any] | None:
        selected = self.tree.selection()
        return next((p for p in self.store.posts() if selected and p["id"] == selected[0]), None)

    def _show_detail(self) -> None:
        post = self._selected_post()
        if post:
            published = f"Đã đăng, mã bài {post['result_id']}." if post["status"] == "published" else ""
            self.detail_var.set(post["error"] or published or sp.STATUS_LABELS[post["status"]])

    def _retry_post(self) -> None:
        post = self._selected_post()
        if not post or post["status"] not in ("failed", "missed", "uncertain"):
            messagebox.showinfo("Đăng lại", "Chọn một bài bị lỗi, quá giờ hoặc cần kiểm tra.", parent=self)
            return
        question = f"Đăng công khai ngay lên {post['account_name']}?"
        if post["status"] == "uncertain":
            question = f"Bài này có thể đã lên {post['account_name']}. Bạn đã kiểm tra trang và chắc chắn chưa có bài?"
        if messagebox.askyesno("Đăng lại", question, parent=self):
            self.store.retry_post(post["id"])
            self.service.kick()
            self._refresh_queue()

    def _delete_post(self) -> None:
        post = self._selected_post()
        if not post:
            return
        if messagebox.askyesno("Xóa khỏi danh sách", "Bài đã đăng trên mạng xã hội sẽ không bị gỡ. Xóa dòng này?", parent=self):
            self.store.delete_post(post["id"])
            self._refresh_queue()

    # ---- Connections ----

    def _build_connect(self) -> None:
        nav = ttk.Frame(self.connect_tab)
        nav.pack(side="left", fill="y", padx=(0, 14))
        self.nav_buttons: dict[str, ttk.Button] = {}
        for key in GUIDES:
            button = ttk.Button(nav, width=22, style="Sidebar.TButton", command=lambda k=key: self._show_guide(k))
            button.pack(fill="x", pady=(0, 6))
            self.nav_buttons[key] = button

        holder = ttk.Frame(self.connect_tab, style="Card.TFrame", padding=1)
        holder.pack(side="left", fill="both", expand=True)
        self.canvas = tk.Canvas(holder, highlightthickness=0, borderwidth=0)
        scroll = ttk.Scrollbar(holder, command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.guide = ttk.Frame(self.canvas, style="Surface.TFrame", padding=20)
        window = self.canvas.create_window((0, 0), window=self.guide, anchor="nw")
        self.guide.bind("<Configure>", lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))

        def fit(_event: Any = None) -> None:
            height = max(self.guide.winfo_reqheight(), self.canvas.winfo_height())
            self.canvas.itemconfigure(window, width=self.canvas.winfo_width(), height=height)

        self._fit_guide = fit
        self.canvas.bind("<Configure>", fit)
        for widget in (self.canvas, self.guide):
            widget.bind("<Enter>", lambda _e: self.canvas.bind_all("<MouseWheel>", self._on_wheel))
        holder.bind("<Leave>", lambda _e: self.canvas.unbind_all("<MouseWheel>"))
        self.bind("<Destroy>", lambda e: self.canvas.unbind_all("<MouseWheel>") if e.widget is self else None)
        self._show_guide("gemini")

    def _on_wheel(self, event: tk.Event) -> None:
        if self.guide.winfo_height() > self.canvas.winfo_height():
            self.canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

    def _show_guide(self, key: str) -> None:
        guide = GUIDES[key]
        for name, button in self.nav_buttons.items():
            button.configure(style="SidebarActive.TButton" if name == key else "Sidebar.TButton")
        for child in self.guide.winfo_children():
            child.destroy()
        self.canvas.yview_moveto(0)

        def label(text: str, style: str = "Card.TLabel", pady: Any = 0, **kwargs: Any) -> None:
            ttk.Label(self.guide, text=text, style=style, wraplength=self._px(690), justify="left", **kwargs).pack(anchor="w", pady=pady)

        heading = {"font": ("Segoe UI Semibold", 11)}
        label(guide["title"], font=("Segoe UI Semibold", 16))
        label(guide["note"], pady=(4, 0))
        label("Cần chuẩn bị", pady=(16, 4), **heading)
        for item in guide["needs"]:
            label(f"•  {item}", pady=1)
        label("Cách lấy", pady=(16, 4), **heading)
        for index, step in enumerate(guide["steps"], 1):
            label(f"{index}.  {step}", pady=2)

        link_row = ttk.Frame(self.guide, style="Surface.TFrame")
        link_row.pack(anchor="w", pady=(12, 16))
        for text, url in guide["links"]:
            ttk.Button(link_row, text=text, command=lambda u=url: webbrowser.open(u)).pack(side="left", padx=(0, 8))

        form = ttk.Frame(self.guide, style="Surface.TFrame")
        form.pack(fill="x")
        form.columnconfigure(1, weight=1)
        fields: dict[str, tk.StringVar] = {}
        for index, (name, text, secret) in enumerate(guide["fields"]):
            fields[name] = tk.StringVar()
            ttk.Label(form, text=text, style="Card.TLabel").grid(row=index, column=0, sticky="w", padx=(0, 12), pady=5)
            ttk.Entry(form, textvariable=fields[name], show="•" if secret else "").grid(row=index, column=1, sticky="ew", pady=5)
        if key == "muse":
            fields["model"] = tk.StringVar(value=self.store.muse()[1])
            ttk.Label(form, text="Model", style="Card.TLabel").grid(row=9, column=0, sticky="w", pady=5)
            ttk.Combobox(form, textvariable=fields["model"], values=sp.MUSE_MODELS, state="readonly").grid(
                row=9, column=1, sticky="ew", pady=5
            )

        buttons = ttk.Frame(self.guide, style="Surface.TFrame")
        buttons.pack(fill="x", pady=(12, 0))
        if key == "ffmpeg":
            ttk.Button(buttons, text="Kiểm tra", style="Accent.TButton", command=self._check_ffmpeg).pack(side="right")
            ttk.Button(buttons, text="Copy lệnh cài", style="Primary.TButton", command=self._copy_ffmpeg).pack(side="right", padx=(0, 8))
            ttk.Label(buttons, text=FFMPEG_COMMAND, style="Card.TLabel", font=("Consolas", 11)).pack(side="left")
            self.guide.update_idletasks()
            self._fit_guide()
            return
        connect = ttk.Button(buttons, text="Kết nối", style="Accent.TButton")
        connect.configure(command=lambda: self._connect(key, fields, connect))
        connect.pack(side="right")
        if key == "threads":
            ttk.Button(buttons, text="Mở trang cấp quyền", style="Primary.TButton", command=lambda: self._open_threads(fields)).pack(
                side="right", padx=(0, 8)
            )
        ttk.Label(
            buttons,
            text="Key được Windows mã hóa, chỉ lưu trên máy này."
            + (" App secret không được lưu." if key in ("facebook", "threads") else ""),
            style="CardMuted.TLabel",
        ).pack(side="left")
        self._build_connected_list(key)
        self.guide.update_idletasks()
        self._fit_guide()

    def _build_connected_list(self, key: str) -> None:
        rows = [(acc["id"], acc["name"]) for acc in self.store.accounts(key)]
        if key == "muse" and self.store.has_muse():
            rows = [("muse", self.store.muse()[1])]
        if key in CREDENTIALS and self.store.has_credential(key):
            rows = [(key, GUIDES[key]["title"].split(" (")[0])]
        if not rows:
            return
        ttk.Label(self.guide, text="Đang kết nối", style="Card.TLabel", font=("Segoe UI Semibold", 11)).pack(anchor="w", pady=(18, 4))
        for account_key, name in rows:
            row = ttk.Frame(self.guide, style="Surface.TFrame")
            row.pack(fill="x", pady=3)
            ttk.Label(row, text=name, style="Card.TLabel").pack(side="left")
            ttk.Button(row, text="Ngắt kết nối", command=lambda k=account_key, n=name: self._disconnect(key, k, n)).pack(side="right")

    def _copy_ffmpeg(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(FFMPEG_COMMAND)
        self.status_var.set("Đã copy. Dán vào PowerShell rồi nhấn Enter.")

    def _check_ffmpeg(self) -> None:
        self.refresh_accounts()
        found = vs.find_ffmpeg()
        self.status_var.set(f"Đã thấy ffmpeg: {found}" if found else "Chưa thấy ffmpeg. Nếu vừa cài xong, hãy đóng app rồi mở lại.")

    def _open_threads(self, fields: dict[str, tk.StringVar]) -> None:
        app_id, redirect = fields["app_id"].get().strip(), fields["redirect"].get().strip()
        if not app_id or not redirect.startswith("https://"):
            messagebox.showwarning("Thiếu thông tin", "Nhập Threads app ID và Redirect URI (https://) trước.", parent=self)
            return
        url, self._threads_state = self.service.client.threads_authorize_url(app_id, redirect)
        webbrowser.open(url)

    def _connect(self, key: str, fields: dict[str, tk.StringVar], button: ttk.Button) -> None:
        values = {name: var.get().strip() for name, var in fields.items()}
        if not all(values.values()):
            messagebox.showwarning("Thiếu thông tin", "Hãy điền đủ các ô.", parent=self)
            return
        client, state = self.service.client, self._threads_state

        def work() -> list[dict[str, Any]]:
            if key == "facebook":
                return client.facebook_pages(values["app_id"], values["app_secret"], values["token"])
            if key == "instagram":
                return [client.instagram_account(values["token"])]
            if key == "threads":
                return [
                    client.threads_account(
                        values["app_id"], values["app_secret"], values["redirect"], values["returned"], state
                    )
                ]
            if key == "gemini":
                self.videos.service.gemini.check(values["api_key"])
                return []
            if key == "r2":
                media_storage.R2Storage(**values).check()
                return []
            models = client.check_muse(values["token"])
            if models and values["model"] not in models:
                raise sp.SocialError(f"Key hợp lệ nhưng chưa dùng được {values['model']}. Hãy chọn model khác.")
            return []

        def done(accounts: list[dict[str, Any]]) -> None:
            if key == "muse":
                self.store.set_muse(values["token"], values["model"])
            if key in CREDENTIALS:
                self.store.set_credential(key, values)
            for account in accounts:
                self.store.save_account(account)
            self.refresh_accounts()
            self._show_guide(key)
            names = ", ".join(account["name"] for account in accounts) or GUIDES[key]["title"].split(" (")[0]
            self.status_var.set(f"Đã kết nối {names}.")

        self._run(work, done, button, "Đang kiểm tra kết nối…")

    def _disconnect(self, key: str, account_key: str, name: str) -> None:
        if not messagebox.askyesno("Ngắt kết nối", f"Xóa key của {name} khỏi máy này?", parent=self):
            return
        if key == "muse":
            self.store.clear_muse()
        elif key in CREDENTIALS:
            self.store.clear_credential(key)
        else:
            self.store.remove_account(account_key)
        self.refresh_accounts()
        self._show_guide(key)
