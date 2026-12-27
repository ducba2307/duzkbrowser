"""Video tabs of the social hub: write scripts, review and schedule videos, read order results."""

from __future__ import annotations

import os
import tkinter as tk
from datetime import datetime, timedelta
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

import social_publish as sp
import video_studio as vs

NOT_SELECTED = "Không đăng"
NO_LINK = "Không gắn link"
DATE_FORMAT = "%d/%m/%Y %H:%M"
MEDIA_PATTERN = " ".join(f"*{ext}" for ext in sorted(vs.IMAGE_TYPES | vs.VIDEO_TYPES))


class VideoTabs:
    """Builds three notebook tabs inside ``SocialHubDialog`` and shares its workers and accounts."""

    def __init__(self, hub: Any, service: vs.VideoService) -> None:
        self.hub = hub
        self.service = service
        self.store = service.store
        self._media: list[str] = []
        self._snapshot: list[dict[str, Any]] | None = None
        self._editing = ""

        self.create_tab = ttk.Frame(hub.notebook, padding=16)
        self.review_tab = ttk.Frame(hub.notebook, padding=16)
        self.result_tab = ttk.Frame(hub.notebook, padding=16)
        self._build_create()
        self._build_review()
        self._build_results()
        self.refresh()

    # ---- Create ----

    def _build_create(self) -> None:
        tab = self.create_tab
        tab.columnconfigure(0, weight=3)
        tab.columnconfigure(1, weight=2)
        tab.rowconfigure(0, weight=1)

        left = ttk.Frame(tab, style="Card.TFrame", padding=16)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        left.columnconfigure(0, weight=1)
        left.rowconfigure(5, weight=3)
        left.rowconfigure(7, weight=2)
        self.name_var, self.audience_var = tk.StringVar(), tk.StringVar()
        for row, text, var in ((0, "Tên sản phẩm", self.name_var), (2, "Người xem là ai (tùy chọn)", self.audience_var)):
            ttk.Label(left, text=text, style="Card.TLabel").grid(row=row, column=0, sticky="w")
            ttk.Entry(left, textvariable=var).grid(row=row + 1, column=0, sticky="ew", pady=(4, 10))
        ttk.Label(left, text="3 đến 5 điều đúng về sản phẩm, mỗi dòng một điều. AI chỉ dùng những gì ghi ở đây.", style="Card.TLabel").grid(
            row=4, column=0, sticky="w"
        )
        self.facts = tk.Text(left, height=5, wrap="word", font=("Segoe UI", 11), padx=10, pady=8, undo=True)
        self.facts.grid(row=5, column=0, sticky="nsew", pady=(4, 10))
        head = ttk.Frame(left, style="Surface.TFrame")
        head.grid(row=6, column=0, sticky="ew")
        ttk.Label(head, text="Ảnh, clip thật của sản phẩm", style="Card.TLabel").pack(side="left")
        ttk.Button(head, text="Xóa file đã chọn", command=self._remove_media).pack(side="right")
        ttk.Button(head, text="Thêm file", style="Primary.TButton", command=self._add_media).pack(side="right", padx=(0, 8))
        self.media_list = tk.Listbox(left, height=4, selectmode="extended", font=("Segoe UI", 10), activestyle="none")
        self.media_list.grid(row=7, column=0, sticky="nsew", pady=(6, 0))

        right = ttk.Frame(tab, style="Card.TFrame", padding=16)
        right.grid(row=0, column=1, sticky="nsew")
        right.columnconfigure(0, weight=1)
        self.link_var = tk.StringVar(value=NO_LINK)
        self.voice_var = tk.StringVar(value=next(iter(vs.VOICES.values())))
        self.engine_var = tk.StringVar(value=vs.CLIP_ENGINES["none"][0])
        self.count_var = tk.StringVar(value="5")
        self.cost_var = tk.StringVar()
        choices = (
            ("Link affiliate", self.link_var, [NO_LINK, *self.hub.affiliate_links]),
            ("Giọng đọc", self.voice_var, list(vs.VOICES.values())),
            ("Clip AI cho câu mở đầu", self.engine_var, [item[0] for item in vs.CLIP_ENGINES.values()]),
            ("Số video", self.count_var, [str(n) for n in range(1, vs.MAX_SCRIPTS + 1)]),
        )
        for index, (text, var, values) in enumerate(choices):
            ttk.Label(right, text=text, style="Card.TLabel").grid(row=index * 2, column=0, sticky="w")
            box = ttk.Combobox(right, textvariable=var, values=values, state="readonly")
            box.grid(row=index * 2 + 1, column=0, sticky="ew", pady=(4, 12))
            box.bind("<<ComboboxSelected>>", lambda _e: self._update_cost())
        ttk.Label(right, textvariable=self.cost_var, style="CardMuted.TLabel", wraplength=self.hub._px(320), justify="left").grid(
            row=8, column=0, sticky="w"
        )
        right.rowconfigure(9, weight=1)
        self.write_button = ttk.Button(right, text="Viết kịch bản", style="Accent.TButton", command=self._write_scripts)
        self.write_button.grid(row=10, column=0, sticky="ew", pady=(14, 0))
        self._update_cost()

    def _engine(self) -> str:
        return next(key for key, item in vs.CLIP_ENGINES.items() if item[0] == self.engine_var.get())

    def _update_cost(self) -> None:
        price = vs.CLIP_ENGINES[self._engine()][1]
        if price:
            text = (
                f"Clip AI khoảng {price:.2f} USD mỗi video, tổng khoảng {price * int(self.count_var.get()):.2f} USD. "
                "Chỉ tính tiền khi bạn bấm Tạo video ở bước sau."
            )
        else:
            text = "Video dùng hoàn toàn ảnh, clip thật của bạn. Kịch bản và giọng đọc chạy bằng Gemini."
        self.cost_var.set(text)

    def _add_media(self) -> None:
        chosen = filedialog.askopenfilenames(
            parent=self.hub, title="Chọn ảnh, clip sản phẩm", filetypes=[("Ảnh và video", MEDIA_PATTERN)]
        )
        self._media.extend(path for path in chosen if path not in self._media)
        self._show_media()

    def _remove_media(self) -> None:
        for index in reversed(self.media_list.curselection()):
            del self._media[index]
        self._show_media()

    def _show_media(self) -> None:
        self.media_list.delete(0, "end")
        for path in self._media:
            self.media_list.insert("end", f"  {Path(path).name}")

    def _write_scripts(self) -> None:
        if not self.hub.store.has_credential("gemini"):
            self.hub.open_guide("gemini", "Hãy kết nối Gemini để viết kịch bản và tạo giọng đọc.")
            return
        product = {
            "name": self.name_var.get().strip(),
            "audience": self.audience_var.get().strip(),
            "facts": self.facts.get("1.0", "end").strip(),
            "media": list(self._media),
            "voice": next(key for key, label in vs.VOICES.items() if label == self.voice_var.get()),
            "clip_engine": self._engine(),
        }
        count, link = int(self.count_var.get()), self.hub.affiliate_links.get(self.link_var.get())

        def link_for(code: str) -> str:
            return self.hub.track_url(link, "video", code) if link else ""

        def done(written: int) -> None:
            self.refresh()
            self.hub.notebook.select(self.review_tab)
            self.hub.status_var.set(f"Đã viết {written} kịch bản. Đọc, sửa, rồi chọn các dòng muốn làm và bấm Tạo video.")

        self.hub._run(
            lambda: self.service.write_scripts(product, count, link_for), done, self.write_button, "Gemini đang viết kịch bản…"
        )

    # ---- Review ----

    def _build_review(self) -> None:
        tab = self.review_tab
        tab.columnconfigure(0, weight=3)
        tab.columnconfigure(1, weight=2)
        tab.rowconfigure(0, weight=1)

        left = ttk.Frame(tab)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        left.rowconfigure(0, weight=1)
        left.columnconfigure(0, weight=1)
        columns = (("status", "Trạng thái", 100), ("angle", "Góc nhìn", 230), ("product", "Sản phẩm", 130), ("seconds", "Dài", 55))
        self.tree = self._table(left, columns, "angle", "extended")
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._load_selected())
        actions = ttk.Frame(left)
        actions.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        ttk.Button(actions, text="Tạo video", style="Primary.TButton", command=self._render).pack(side="left")
        ttk.Button(actions, text="Duyệt và lên lịch", style="Accent.TButton", command=self._schedule).pack(side="left", padx=8)
        ttk.Button(actions, text="Xóa", command=self._delete).pack(side="right")

        right = ttk.Frame(tab, style="Card.TFrame", padding=14)
        right.grid(row=0, column=1, sticky="nsew")
        right.columnconfigure(0, weight=1)
        right.rowconfigure(1, weight=3)
        right.rowconfigure(3, weight=2)
        wrap = self.hub._px(360)
        ttk.Label(right, text="Lời đọc, mỗi dòng một câu", style="Card.TLabel").grid(row=0, column=0, sticky="w")
        self.lines = tk.Text(right, height=6, width=38, wrap="word", font=("Segoe UI", 11), padx=8, pady=6, undo=True)
        self.lines.grid(row=1, column=0, sticky="nsew", pady=(4, 8))
        ttk.Label(right, text="Caption", style="Card.TLabel").grid(row=2, column=0, sticky="w")
        self.caption = tk.Text(right, height=3, width=38, wrap="word", font=("Segoe UI", 11), padx=8, pady=6, undo=True)
        self.caption.grid(row=3, column=0, sticky="nsew", pady=(4, 8))
        ttk.Label(right, text="Cảnh mở đầu AI (tiếng Anh)", style="Card.TLabel").grid(row=4, column=0, sticky="w")
        self.prompt_var, self.video_link_var = tk.StringVar(), tk.StringVar()
        self.prompt_entry = ttk.Entry(right, textvariable=self.prompt_var)
        self.prompt_entry.grid(row=5, column=0, sticky="ew", pady=(4, 8))
        ttk.Label(right, text="Link affiliate của video này", style="Card.TLabel").grid(row=6, column=0, sticky="w")
        ttk.Entry(right, textvariable=self.video_link_var).grid(row=7, column=0, sticky="ew", pady=(4, 4))
        self.info_var = tk.StringVar(value="Chọn một dòng để đọc và sửa kịch bản.")
        ttk.Label(right, textvariable=self.info_var, style="CardMuted.TLabel", wraplength=wrap, justify="left").grid(
            row=8, column=0, sticky="w"
        )
        buttons = ttk.Frame(right, style="Surface.TFrame")
        buttons.grid(row=9, column=0, sticky="ew", pady=(10, 0))
        ttk.Button(buttons, text="Lưu sửa đổi", command=self._save_edit).pack(side="left")
        ttk.Button(buttons, text="Copy mã", command=self._copy_code).pack(side="left", padx=8)
        ttk.Button(buttons, text="Xem video", style="Primary.TButton", command=self._watch).pack(side="right")

    def _table(self, parent: ttk.Frame, columns: Any, stretch: str, mode: str) -> ttk.Treeview:
        tree = ttk.Treeview(parent, columns=[c[0] for c in columns], show="headings", selectmode=mode, height=6)
        for key, label, width in columns:
            tree.heading(key, text=label, anchor="w")
            tree.column(key, width=self.hub._px(width), anchor="w", stretch=key == stretch)
        scroll = ttk.Scrollbar(parent, command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        tree.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        return tree

    def refresh(self) -> None:
        videos = list(reversed(self.store.videos()))
        if videos == self._snapshot:
            return
        self._snapshot = videos
        selected = [item for item in self.tree.selection() if any(v["id"] == item for v in videos)]
        self.tree.delete(*self.tree.get_children())
        tags = {"ready": "running", "scheduled": "running", "failed": "proxy_error", "rendering": "attention"}
        for video in videos:
            seconds = f"{video['seconds']:.0f}s" if video["seconds"] else ""
            values = (vs.STATUS_LABELS[video["status"]], video["angle"], video["product"], seconds)
            self.tree.insert("", "end", iid=video["id"], values=values, tags=(tags.get(video["status"], "ready"),))
        if selected:
            self.tree.selection_set(*selected)
        self._refresh_results()

    def _selected(self) -> list[dict[str, Any]]:
        chosen = set(self.tree.selection())
        return [video for video in self.store.videos() if video["id"] in chosen]

    def _load_selected(self) -> None:
        videos = self._selected()
        if len(videos) != 1:
            if videos:
                self.info_var.set(f"Đang chọn {len(videos)} video. Ô bên trên vẫn là video chọn trước đó.")
            return
        video = videos[0]
        self._show_info(video)
        # Status refreshes re-select the row; never overwrite text the user is editing.
        if video["id"] == self._editing:
            return
        self._editing = video["id"]
        for widget, text in ((self.lines, "\n".join(video["lines"])), (self.caption, video["caption"])):
            widget.delete("1.0", "end")
            widget.insert("1.0", text)
        self.prompt_var.set(video["clip_prompt"])
        self.prompt_entry.state(["disabled"] if video["clip_engine"] == "none" else ["!disabled"])
        self.video_link_var.set(video["link"])

    def _show_info(self, video: dict[str, Any]) -> None:
        info = f"Mã theo dõi (Sub ID): {video['id']}."
        if video["cost"]:
            info += f" Đã dùng khoảng {video['cost']:.2f} USD."
        self.info_var.set(f"{info}\n{video['error']}" if video["error"] else info)

    def _current(self) -> dict[str, Any] | None:
        video = self.store.get(self._editing) if self._editing else None
        if video is None:
            messagebox.showinfo("Chưa chọn video", "Hãy chọn một dòng trong danh sách.", parent=self.hub)
        return video

    def _edit_changes(self, video: dict[str, Any]) -> dict[str, Any]:
        new = {
            "lines": [line.strip() for line in self.lines.get("1.0", "end").splitlines() if line.strip()],
            "caption": self.caption.get("1.0", "end").strip(),
            "clip_prompt": self.prompt_var.get().strip(),
            "link": self.video_link_var.get().strip(),
        }
        return {key: value for key, value in new.items() if value != video[key]}

    def _save_edit(self) -> bool:
        video = self._current()
        if video is None:
            return False
        changes = self._edit_changes(video)
        if not changes:
            return True
        if video["status"] in ("queued", "rendering"):
            messagebox.showinfo("Đang tạo video", "Chờ video tạo xong rồi hãy sửa.", parent=self.hub)
            return False
        if "lines" in changes and not changes["lines"]:
            messagebox.showwarning("Thiếu lời đọc", "Video cần ít nhất một câu.", parent=self.hub)
            return False
        if changes.get("link") and not sp.is_public_https(changes["link"]):
            messagebox.showwarning("Link chưa đúng", "Link affiliate phải bắt đầu bằng https://.", parent=self.hub)
            return False
        if {"lines", "clip_prompt"} & changes.keys() and video["path"]:
            # The rendered file no longer matches the script.
            changes.update(status="draft", path="", seconds=0.0, viewed=False)
        self.store.update(video["id"], **changes)
        self.refresh()
        self.hub.status_var.set("Đã lưu sửa đổi.")
        return True

    def _copy_code(self) -> None:
        video = self._current()
        if video:
            self.hub.clipboard_clear()
            self.hub.clipboard_append(video["id"])
            self.hub.status_var.set(f"Đã copy {video['id']}.")

    def _watch(self) -> None:
        video = self._current()
        if video is None:
            return
        if not video["path"] or not Path(video["path"]).is_file():
            messagebox.showinfo("Chưa có video", "Hãy bấm Tạo video trước.", parent=self.hub)
            return
        os.startfile(video["path"])
        self.store.update(video["id"], viewed=True)

    def _unsaved(self) -> bool:
        """Offer to save pending edits before acting on them. True means stop."""
        video = self.store.get(self._editing) if self._editing in self.tree.selection() else None
        if video is None or not self._edit_changes(video):
            return False
        return not self._save_edit()

    def _render(self) -> None:
        if self._unsaved():
            return
        videos = [v for v in self._selected() if v["status"] in ("draft", "failed", "ready")]
        if not videos:
            messagebox.showinfo("Tạo video", "Chọn ít nhất một kịch bản (giữ Ctrl để chọn nhiều).", parent=self.hub)
            return
        if not self.hub.store.has_credential("gemini"):
            self.hub.open_guide("gemini", "Hãy kết nối Gemini để tạo giọng đọc.")
            return
        if not vs.find_ffmpeg():
            self.hub.open_guide("ffmpeg", "Hãy cài ffmpeg để ghép video.")
            return
        if any(v["clip_engine"] == "muse" for v in videos) and not self.hub.store.has_muse():
            self.hub.open_guide("muse", "Hãy kết nối Muse để tạo clip mở đầu.")
            return
        cost = sum(vs.CLIP_ENGINES[v["clip_engine"]][1] for v in videos)
        price = f"Tối đa khoảng {cost:.2f} USD tiền clip AI." if cost else "Không dùng clip AI trả phí."
        if not messagebox.askyesno("Tạo video", f"Tạo {len(videos)} video. {price} Tiếp tục?", parent=self.hub):
            return
        for video in videos:
            self.store.update(video["id"], viewed=False)
        self.service.enqueue([video["id"] for video in videos])
        self.refresh()
        self.hub.status_var.set("Đang tạo lần lượt từng video. Bạn có thể làm việc khác, đừng đóng app.")

    def _delete(self) -> None:
        videos = [v for v in self._selected() if v["status"] not in ("queued", "rendering")]
        if not videos:
            return
        if messagebox.askyesno(
            "Xóa", f"Xóa {len(videos)} dòng khỏi danh sách và khỏi bảng kết quả? File video vẫn còn trong máy.", parent=self.hub
        ):
            for video in videos:
                self.store.delete(video["id"])
            self._editing = ""
            self.refresh()

    # ---- Schedule ----

    def _schedule(self) -> None:
        if self._unsaved():
            return
        videos = [v for v in self._selected() if v["status"] in ("ready", "scheduled")]
        if not videos:
            messagebox.showinfo("Lên lịch", "Chọn ít nhất một video đã tạo xong.", parent=self.hub)
            return
        unseen = [v["angle"] for v in videos if not v.get("viewed")]
        if unseen:
            messagebox.showinfo("Chưa xem video", "Hãy bấm Xem video và kiểm tra trước khi duyệt:\n\n" + "\n".join(unseen), parent=self.hub)
            return
        if not self.hub.store.accounts():
            self.hub.open_guide("facebook", "Hãy kết nối ít nhất một tài khoản để đăng.")
            return
        if not self.hub.store.has_credential("r2"):
            self.hub.open_guide("r2", "Hãy kết nối Cloudflare R2 để Meta tải được video từ máy bạn.")
            return
        ScheduleDialog(self.hub, self, videos)

    def queue_posts(self, videos: list[dict[str, Any]], accounts: dict[str, dict[str, str]], start: datetime, gap: int) -> None:
        """Validate everything first so a batch is never half scheduled."""
        posts = []
        for index, video in enumerate(videos):
            for platform, account in accounts.items():
                text = vs.post_text(video)
                try:
                    sp.validate_post(platform, text, "", "video", has_file=True)
                except sp.SocialError as exc:
                    raise sp.SocialError(f"{sp.PLATFORMS[platform]}, video “{video['angle']}”: {exc}") from exc
                posts.append(
                    (
                        {
                            "account_key": account["id"],
                            "account_name": account["name"],
                            "platform": platform,
                            "text": text,
                            "link": video["link"],
                            "media_url": "",
                            "media_path": video["path"],
                            "media_type": "video",
                            "made_with_ai": True,
                        },
                        start + timedelta(minutes=gap * index),
                    )
                )
        for post, when in posts:
            self.hub.store.add_post(post, when)
        for video in videos:
            self.store.update(video["id"], status="scheduled")
        self.refresh()
        self.hub._refresh_queue()
        self.hub.notebook.select(self.hub.queue_tab)

    # ---- Results ----

    def _build_results(self) -> None:
        tab = self.result_tab
        tab.rowconfigure(1, weight=1)
        tab.columnconfigure(0, weight=1)
        ttk.Label(
            tab,
            text="Tải báo cáo đơn hàng dạng CSV từ trang affiliate rồi nhập vào đây. App ghép đơn với video theo mã Sub ID.",
            style="Muted.TLabel",
        ).grid(row=0, column=0, sticky="w", pady=(0, 10))
        holder = ttk.Frame(tab)
        holder.grid(row=1, column=0, sticky="nsew")
        holder.rowconfigure(0, weight=1)
        holder.columnconfigure(0, weight=1)
        columns = (
            ("angle", "Góc nhìn", 300),
            ("product", "Sản phẩm", 200),
            ("id", "Mã", 110),
            ("orders", "Đơn", 70),
            ("commission", "Hoa hồng", 120),
            ("cost", "Chi phí AI", 100),
        )
        self.result_tree = self._table(holder, columns, "angle", "browse")
        actions = ttk.Frame(tab)
        actions.grid(row=2, column=0, sticky="ew", pady=(12, 0))
        ttk.Button(actions, text="Nhập báo cáo CSV", style="Accent.TButton", command=self._import).pack(side="right")
        ttk.Label(
            actions, text="Đơn đã hủy không được tính. Nhập lại báo cáo mới hơn sẽ cập nhật, không cộng trùng.", style="Muted.TLabel"
        ).pack(side="left")
        self._refresh_results()

    def _refresh_results(self) -> None:
        if not hasattr(self, "result_tree"):
            return
        self.result_tree.delete(*self.result_tree.get_children())
        for row in self.store.results():
            money = f"{row['commission']:,.2f}".rstrip("0").rstrip(".").translate(str.maketrans(",.", ".,"))
            values = (row["angle"], row["product"], row["id"], row["orders"], money, f"{row['cost']:.2f} USD")
            self.result_tree.insert("", "end", values=values, tags=("running" if row["orders"] else "ready",))

    def _import(self) -> None:
        path = filedialog.askopenfilename(parent=self.hub, title="Chọn báo cáo đơn hàng", filetypes=[("CSV", "*.csv")])
        if not path:
            return
        try:
            count = self.store.import_orders(Path(path).read_bytes())
        except (OSError, sp.SocialError) as exc:
            messagebox.showerror("Không nhập được", str(exc), parent=self.hub)
            return
        self._refresh_results()
        if count:
            self.hub.status_var.set(f"Đã ghép {count} đơn với video.")
        else:
            messagebox.showinfo(
                "Không có đơn khớp",
                "Không dòng nào chứa mã video. Kiểm tra Sub ID của link affiliate có đúng là mã v… của video không.",
                parent=self.hub,
            )


class ScheduleDialog(tk.Toplevel):
    def __init__(self, hub: Any, tabs: VideoTabs, videos: list[dict[str, Any]]) -> None:
        super().__init__(hub)
        self.tabs, self.videos = tabs, videos
        self.title("Duyệt và lên lịch")
        self.transient(hub)
        self.resizable(False, False)
        shell = ttk.Frame(self, padding=20)
        shell.pack(fill="both", expand=True)
        shell.columnconfigure(1, weight=1)
        ttk.Label(shell, text=f"Đăng {len(videos)} video", style="Title.TLabel").grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 12))
        self.targets: dict[str, tk.StringVar] = {}
        self.accounts: dict[str, dict[str, dict[str, str]]] = {}
        row = 1
        for key, label in sp.PLATFORMS.items():
            self.accounts[key] = {f"{acc['name']} ({acc['account_id']})": acc for acc in hub.store.accounts(key)}
            self.targets[key] = tk.StringVar(value=NOT_SELECTED)
            ttk.Label(shell, text=label).grid(row=row, column=0, sticky="w", pady=5, padx=(0, 16))
            ttk.Combobox(
                shell, textvariable=self.targets[key], values=[NOT_SELECTED, *self.accounts[key]], state="readonly", width=36
            ).grid(row=row, column=1, sticky="ew", pady=5)
            row += 1
        self.start_var = tk.StringVar(value=(datetime.now() + timedelta(hours=1)).strftime(DATE_FORMAT))
        self.gap_var = tk.StringVar(value="24")
        for text, var in (("Video đầu tiên lúc", self.start_var), ("Cách nhau (giờ)", self.gap_var)):
            ttk.Label(shell, text=text).grid(row=row, column=0, sticky="w", pady=5, padx=(0, 16))
            ttk.Entry(shell, textvariable=var).grid(row=row, column=1, sticky="ew", pady=5)
            row += 1
        ttk.Label(
            shell,
            text="Mỗi bài tự có link, dòng công khai tiếp thị liên kết và ghi chú AI. App phải đang mở đúng giờ đăng.",
            style="Muted.TLabel",
            wraplength=hub._px(430),
            justify="left",
        ).grid(row=row, column=0, columnspan=2, sticky="w", pady=(10, 14))
        ttk.Button(shell, text="Lên lịch", style="Accent.TButton", command=self._confirm).grid(row=row + 1, column=0, columnspan=2, sticky="ew")
        hub.theme_manager.theme_widget_tree(self)
        self.grab_set()

    def _confirm(self) -> None:
        chosen = {key: self.accounts[key][var.get()] for key, var in self.targets.items() if var.get() in self.accounts[key]}
        if not chosen:
            messagebox.showwarning("Chưa chọn nơi đăng", "Hãy chọn ít nhất một tài khoản.", parent=self)
            return
        try:
            start = datetime.strptime(self.start_var.get().strip(), DATE_FORMAT)
            gap = round(float(self.gap_var.get().strip().replace(",", ".")) * 60)
        except (ValueError, OverflowError):
            messagebox.showerror("Sai thời gian", "Giờ nhập dạng 31/12/2026 20:30, khoảng cách là số giờ.", parent=self)
            return
        if start <= datetime.now() or gap < 0:
            messagebox.showerror("Sai thời gian", "Giờ đăng phải ở tương lai.", parent=self)
            return
        missing = [v["angle"] for v in self.videos if not v["link"]]
        again = [v["angle"] for v in self.videos if v["status"] == "scheduled"]
        notes = [f"Đăng công khai {len(self.videos)} video lên {', '.join(sp.PLATFORMS[key] for key in chosen)}?"]
        if missing:
            notes.append("Chưa có link affiliate: " + ", ".join(missing))
        if again:
            notes.append("Đã lên lịch trước đó, sẽ đăng thêm lần nữa: " + ", ".join(again))
        if not messagebox.askyesno("Xác nhận đăng", "\n\n".join(notes), parent=self):
            return
        try:
            self.tabs.queue_posts(self.videos, chosen, start, gap)
        except sp.SocialError as exc:
            messagebox.showerror("Chưa lên lịch được", str(exc), parent=self)
            return
        self.destroy()
