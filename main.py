"""Desktop GUI application for copying one or more files to a destination folder."""

from __future__ import annotations

import os
import queue
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk

from copy_logger import format_elapsed, write_copy_log
from file_copier import (
    ConflictPolicy,
    CopyItemResult,
    CopyItemStatus,
    CopySummary,
    copy_items,
)
from state_store import AppState, load_state, save_state


class FileCopyApp:
    """Main Tkinter window for selecting source files, destination folder, and viewing copy status."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("檔案複製工具 (File Copy Utility)")
        self.root.geometry("960x640")
        self.root.minsize(760, 500)

        self._source_paths: list[str] = []
        self._event_queue: queue.Queue[tuple[str, object]] = queue.Queue()
        self._cancel_event: threading.Event | None = None
        self._worker_thread: threading.Thread | None = None
        self._is_running = False
        self._current_run_sources: list[str] = []
        self._current_run_dest: str = ""
        self._current_run_started_at: datetime | None = None

        self._saved_state = load_state()
        self._last_source_dir = self._saved_state.last_source_dir
        self._last_dest_dir = self._saved_state.last_dest_dir

        self.dest_var = tk.StringVar(value=self._saved_state.destination_path)
        self.overwrite_var = tk.BooleanVar(value=self._saved_state.overwrite)
        self.include_dir_files_var = tk.BooleanVar(
            value=self._saved_state.include_dir_files
        )
        self.source_count_var = tk.StringVar(value="已選擇 0 個來源項目")
        self.progress_text_var = tk.StringVar(value="0 / 0")
        self.status_var = tk.StringVar(value="就緒")

        self._build_ui()
        self._restore_saved_sources()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._poll_queue()

    def _build_ui(self) -> None:
        style = ttk.Style()
        if "vista" in style.theme_names():
            style.theme_use("vista")

        main_frame = ttk.Frame(self.root, padding=10)
        main_frame.pack(fill=tk.BOTH, expand=True)

        # Top split pane: Left (Source) | Right (Destination)
        paned = ttk.PanedWindow(main_frame, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True)

        left_frame = self._build_source_panel(paned)
        right_frame = self._build_dest_panel(paned)
        paned.add(left_frame, weight=3)
        paned.add(right_frame, weight=2)

        # Middle action & progress bar
        action_frame = ttk.Frame(main_frame, padding=(0, 10, 0, 6))
        action_frame.pack(fill=tk.X)

        self.start_btn = ttk.Button(
            action_frame, text="開始複製", command=self._start_copy, width=14
        )
        self.start_btn.pack(side=tk.LEFT)

        self.cancel_btn = ttk.Button(
            action_frame,
            text="取消複製",
            command=self._cancel_copy,
            width=12,
            state=tk.DISABLED,
        )
        self.cancel_btn.pack(side=tk.LEFT, padx=(8, 16))

        self.progress_bar = ttk.Progressbar(
            action_frame, mode="determinate", maximum=100, value=0
        )
        self.progress_bar.pack(side=tk.LEFT, fill=tk.X, expand=True)

        ttk.Label(
            action_frame, textvariable=self.progress_text_var, width=12, anchor=tk.E
        ).pack(side=tk.LEFT, padx=(8, 0))

        # Bottom panel: Execution status & logs
        status_group = ttk.LabelFrame(main_frame, text="執行狀態", padding=8)
        status_group.pack(fill=tk.BOTH, expand=False, pady=(4, 0))

        log_header = ttk.Frame(status_group)
        log_header.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(log_header, textvariable=self.status_var).pack(side=tk.LEFT)
        ttk.Button(
            log_header, text="清除紀錄", command=self._clear_log, width=10
        ).pack(side=tk.RIGHT)

        self.log_text = scrolledtext.ScrolledText(
            status_group, height=10, state=tk.DISABLED, wrap=tk.WORD, font=("Consolas", 9)
        )
        self.log_text.pack(fill=tk.BOTH, expand=True)

    def _build_source_panel(self, parent: ttk.PanedWindow) -> ttk.LabelFrame:
        frame = ttk.LabelFrame(parent, text="來源檔案位置（可多選）", padding=8)

        btn_bar = ttk.Frame(frame)
        btn_bar.pack(fill=tk.X, pady=(0, 6))

        self.add_files_btn = ttk.Button(
            btn_bar, text="選擇檔案（可多選）", command=self._add_files
        )
        self.add_files_btn.pack(side=tk.LEFT)

        self.add_folder_btn = ttk.Button(
            btn_bar, text="加入資料夾", command=self._add_folder
        )
        self.add_folder_btn.pack(side=tk.LEFT, padx=(6, 0))

        self.remove_btn = ttk.Button(
            btn_bar, text="移除選取", command=self._remove_selected
        )
        self.remove_btn.pack(side=tk.LEFT, padx=(6, 0))

        self.clear_src_btn = ttk.Button(
            btn_bar, text="清空列表", command=self._clear_sources
        )
        self.clear_src_btn.pack(side=tk.RIGHT)

        list_container = ttk.Frame(frame)
        list_container.pack(fill=tk.BOTH, expand=True)

        y_scroll = ttk.Scrollbar(list_container, orient=tk.VERTICAL)
        x_scroll = ttk.Scrollbar(list_container, orient=tk.HORIZONTAL)

        self.source_listbox = tk.Listbox(
            list_container,
            selectmode=tk.EXTENDED,
            yscrollcommand=y_scroll.set,
            xscrollcommand=x_scroll.set,
            activestyle="dotbox",
        )
        y_scroll.config(command=self.source_listbox.yview)
        x_scroll.config(command=self.source_listbox.xview)

        y_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        x_scroll.pack(side=tk.BOTTOM, fill=tk.X)
        self.source_listbox.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        ttk.Label(frame, textvariable=self.source_count_var).pack(
            anchor=tk.W, pady=(6, 0)
        )
        return frame

    def _build_dest_panel(self, parent: ttk.PanedWindow) -> ttk.LabelFrame:
        frame = ttk.LabelFrame(parent, text="目的檔案位置", padding=8)

        ttk.Label(frame, text="目的資料夾路徑：").pack(anchor=tk.W, pady=(0, 4))

        path_row = ttk.Frame(frame)
        path_row.pack(fill=tk.X, pady=(0, 8))

        self.dest_entry = ttk.Entry(path_row, textvariable=self.dest_var)
        self.dest_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)

        self.browse_dest_btn = ttk.Button(
            path_row, text="瀏覽...", command=self._choose_destination, width=8
        )
        self.browse_dest_btn.pack(side=tk.LEFT, padx=(6, 0))

        self.open_dest_btn = ttk.Button(
            path_row, text="開啟目錄", command=self._open_destination, width=9
        )
        self.open_dest_btn.pack(side=tk.LEFT, padx=(6, 0))

        options_group = ttk.LabelFrame(frame, text="複製選項", padding=8)
        options_group.pack(fill=tk.X, pady=(6, 0))

        self.overwrite_chk = ttk.Checkbutton(
            options_group,
            text="覆蓋已存在的同名檔案（取消勾選則略過）",
            variable=self.overwrite_var,
            command=self._persist_state,
        )
        self.overwrite_chk.pack(anchor=tk.W)

        self.include_dir_files_chk = ttk.Checkbutton(
            options_group,
            text="連同目錄下所有檔案（含子目錄）",
            variable=self.include_dir_files_var,
            command=self._persist_state,
        )
        self.include_dir_files_chk.pack(anchor=tk.W, pady=(4, 0))

        hint = (
            "說明：\n"
            "• 左側可選擇一個或多個檔案，亦可加入整個資料夾。\n"
            "• 右側請選擇目的資料夾位置（若資料夾不存在將於複製時自動建立）。\n"
            "• 勾選「連同目錄下所有檔案」時，會一併複製來源檔案所在目錄\n"
            "  （含子目錄）中的所有檔案；未勾選時，資料夾僅複製第一層檔案。\n"
            "• 選取的位置與選項會自動記憶於專案的 FileState 目錄中。"
        )
        ttk.Label(frame, text=hint, justify=tk.LEFT, foreground="#555555").pack(
            anchor=tk.NW, pady=(14, 0)
        )
        return frame

    def _valid_initial_dir(self, path_str: str) -> str | None:
        if path_str and Path(path_str).is_dir():
            return path_str
        return None

    def _restore_saved_sources(self) -> None:
        if not self._saved_state.source_paths:
            return
        self._append_sources(self._saved_state.source_paths, log_message=False)
        self._append_log(
            f"已從 FileState 載入上次記憶的 {len(self._source_paths)} 個來源項目。"
        )

    def _persist_state(self) -> None:
        state = AppState(
            source_paths=list(self._source_paths),
            destination_path=self.dest_var.get().strip(),
            last_source_dir=self._last_source_dir,
            last_dest_dir=self._last_dest_dir,
            overwrite=self.overwrite_var.get(),
            include_dir_files=self.include_dir_files_var.get(),
        )
        save_state(state)

    def _on_close(self) -> None:
        self._persist_state()
        self.root.destroy()

    def _add_files(self) -> None:
        paths = filedialog.askopenfilenames(
            title="選擇來源檔案（可多選）",
            initialdir=self._valid_initial_dir(self._last_source_dir),
        )
        if not paths:
            return
        self._last_source_dir = str(Path(paths[0]).parent)
        self._append_sources(paths)
        self._persist_state()

    def _add_folder(self) -> None:
        folder = filedialog.askdirectory(
            title="選擇來源資料夾",
            initialdir=self._valid_initial_dir(self._last_source_dir),
        )
        if not folder:
            return
        self._last_source_dir = str(Path(folder))
        self._append_sources([folder])
        self._persist_state()

    def _append_sources(
        self, paths: tuple[str, ...] | list[str], log_message: bool = True
    ) -> None:
        existing = set(self._source_paths)
        added = 0
        for raw in paths:
            norm = str(Path(raw))
            if norm not in existing:
                self._source_paths.append(norm)
                self.source_listbox.insert(tk.END, norm)
                existing.add(norm)
                added += 1
        self._update_source_count()
        if added and log_message:
            self._append_log(f"已加入 {added} 個來源項目。")

    def _remove_selected(self) -> None:
        selected = list(self.source_listbox.curselection())
        if not selected:
            return
        for idx in reversed(selected):
            self.source_listbox.delete(idx)
            del self._source_paths[idx]
        self._update_source_count()
        self._persist_state()

    def _clear_sources(self) -> None:
        self.source_listbox.delete(0, tk.END)
        self._source_paths.clear()
        self._update_source_count()
        self._persist_state()

    def _update_source_count(self) -> None:
        self.source_count_var.set(f"已選擇 {len(self._source_paths)} 個來源項目")

    def _choose_destination(self) -> None:
        initial = self._valid_initial_dir(self.dest_var.get().strip()) or self._valid_initial_dir(
            self._last_dest_dir
        )
        folder = filedialog.askdirectory(title="選擇目的資料夾位置", initialdir=initial)
        if folder:
            norm = str(Path(folder))
            self.dest_var.set(norm)
            self._last_dest_dir = norm
            self._persist_state()

    def _open_destination(self) -> None:
        dest_text = self.dest_var.get().strip()
        if not dest_text or not Path(dest_text).is_dir():
            messagebox.showwarning("目錄不存在", "目的資料夾尚未建立或路徑無效。")
            return
        os.startfile(dest_text)
    def _set_controls_state(self, running: bool) -> None:
        self._is_running = running
        normal_state = tk.DISABLED if running else tk.NORMAL
        self.add_files_btn.config(state=normal_state)
        self.add_folder_btn.config(state=normal_state)
        self.remove_btn.config(state=normal_state)
        self.clear_src_btn.config(state=normal_state)
        self.dest_entry.config(state=normal_state)
        self.browse_dest_btn.config(state=normal_state)
        self.overwrite_chk.config(state=normal_state)
        self.include_dir_files_chk.config(state=normal_state)
        self.start_btn.config(state=normal_state)
        self.cancel_btn.config(state=tk.NORMAL if running else tk.DISABLED)

    def _start_copy(self) -> None:
        if self._is_running:
            return
        if not self._source_paths:
            messagebox.showwarning("未選擇來源", "請先在左側選擇至少一個來源檔案或資料夾。")
            return

        dest_text = self.dest_var.get().strip()
        if not dest_text:
            messagebox.showwarning("未選擇目的位置", "請先在右側選擇目的檔案位置（資料夾）。")
            return

        dest_path = Path(dest_text)
        if dest_path.exists() and not dest_path.is_dir():
            messagebox.showerror("目的路徑無效", "目的位置必須是資料夾，而非檔案。")
            return

        sources_snapshot = list(self._source_paths)
        policy = (
            ConflictPolicy.OVERWRITE
            if self.overwrite_var.get()
            else ConflictPolicy.SKIP
        )
        include_dir_files = self.include_dir_files_var.get()
        self._current_run_sources = sources_snapshot
        self._current_run_dest = str(dest_path)
        self._current_run_started_at = datetime.now()
        self._persist_state()

        self._cancel_event = threading.Event()
        self._set_controls_state(True)
        total = len(sources_snapshot)
        self.progress_bar.config(maximum=max(total, 1), value=0)
        self.progress_text_var.set(f"0 / {total}")
        self.status_var.set("複製中...")
        self._append_log(f"開始複製 {total} 個項目至：{dest_path}")

        def worker() -> None:
            def on_progress(done: int, count: int, item_result: CopyItemResult) -> None:
                self._event_queue.put(("progress", (done, count, item_result)))

            summary = copy_items(
                sources=sources_snapshot,
                destination_dir=dest_path,
                conflict_policy=policy,
                cancel_event=self._cancel_event,
                on_progress=on_progress,
                include_dir_files=include_dir_files,
            )
            self._event_queue.put(("done", summary))

        self._worker_thread = threading.Thread(target=worker, daemon=True)
        self._worker_thread.start()

    def _cancel_copy(self) -> None:
        if self._cancel_event and self._is_running:
            self._cancel_event.set()
            self.status_var.set("正在取消...")
            self.cancel_btn.config(state=tk.DISABLED)

    def _poll_queue(self) -> None:
        log_lines: list[str] = []
        last_progress: tuple[int, int] | None = None
        done_summary: CopySummary | None = None

        try:
            while True:
                kind, payload = self._event_queue.get_nowait()
                if kind == "progress":
                    done, total, item_result = payload  # type: ignore[misc]
                    last_progress = (done, total)
                    log_lines.append(self._format_item_result(item_result))
                elif kind == "done":
                    done_summary = payload  # type: ignore[assignment]
        except queue.Empty:
            pass

        if last_progress is not None:
            done, total = last_progress
            self.progress_bar.config(maximum=max(total, 1), value=done)
            self.progress_text_var.set(f"{done} / {total}")

        if log_lines:
            self._append_log_lines(log_lines)

        if done_summary is not None:
            self._handle_done(done_summary)

        self.root.after(50, self._poll_queue)

    def _format_item_result(self, result: CopyItemResult) -> str:
        tag_map = {
            CopyItemStatus.COPIED: "成功",
            CopyItemStatus.SKIPPED: "略過",
            CopyItemStatus.FAILED: "失敗",
            CopyItemStatus.CANCELLED: "取消",
        }
        prefix = tag_map.get(result.status, result.status.value)
        if result.destination is not None:
            return f"[{prefix}] {result.source} -> {result.destination}（{result.message}）"
        return f"[{prefix}] {result.source} -> {result.message}"

    def _handle_done(self, summary: CopySummary) -> None:
        self._set_controls_state(False)
        end_dt = datetime.now()
        start_dt = self._current_run_started_at or end_dt
        elapsed_text = format_elapsed(start_dt, end_dt)
        not_copied = max(summary.total - summary.copied - summary.failed, 0)

        log_file = write_copy_log(
            sources=self._current_run_sources,
            destination_dir=self._current_run_dest,
            summary=summary,
            started_at=start_dt,
            ended_at=end_dt,
        )
        self._append_log(f"已寫入複製紀錄檔：{log_file}")

        if summary.cancelled:
            self.status_var.set(f"已取消（耗時 {elapsed_text}）")
            self._append_log(
                f"複製已取消。來源檔案數 {summary.total}、已複製 {summary.copied}、"
                f"未複製 {not_copied}、錯誤 {summary.failed}，耗時 {elapsed_text}。"
            )
        else:
            self.status_var.set(
                f"完成（已複製 {summary.copied}、未複製 {not_copied}、錯誤 {summary.failed}，耗時 {elapsed_text}）"
            )
            self._append_log(
                f"複製完成！來源檔案數 {summary.total}、已複製 {summary.copied}、"
                f"未複製 {not_copied}、錯誤 {summary.failed}，耗時 {elapsed_text}。"
            )

    def _append_log_lines(self, messages: list[str]) -> None:
        timestamp = datetime.now().strftime("%H:%M:%S")
        text = "".join(f"[{timestamp}] {msg}\n" for msg in messages)
        self.log_text.config(state=tk.NORMAL)
        self.log_text.insert(tk.END, text)
        self.log_text.see(tk.END)
        self.log_text.config(state=tk.DISABLED)

    def _append_log(self, message: str) -> None:
        self._append_log_lines([message])

    def _clear_log(self) -> None:
        self.log_text.config(state=tk.NORMAL)
        self.log_text.delete("1.0", tk.END)
        self.log_text.config(state=tk.DISABLED)


def main() -> None:
    """Launch the File Copy Utility GUI."""
    root = tk.Tk()
    FileCopyApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
