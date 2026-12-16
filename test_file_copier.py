"""Unit tests for file_copier."""

from __future__ import annotations

import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path

from copy_logger import format_elapsed, get_daily_log_path, write_copy_log
from file_copier import (
    ConflictPolicy,
    CopyItemResult,
    CopyItemStatus,
    CopySummary,
    copy_items,
)
from state_store import AppState, get_default_state_file, load_state, save_state


class TestFileCopier(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.src_dir = self.root / "src"
        self.dst_dir = self.root / "dst"
        self.src_dir.mkdir()
        self.dst_dir.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_copy_multiple_files(self) -> None:
        f1 = self.src_dir / "a.txt"
        f2 = self.src_dir / "b.txt"
        f1.write_text("hello", encoding="utf-8")
        f2.write_text("world", encoding="utf-8")

        progress_calls: list[tuple[int, int]] = []
        summary = copy_items(
            [f1, f2],
            self.dst_dir,
            on_progress=lambda done, total, _res: progress_calls.append((done, total)),
        )

        self.assertEqual(summary.total, 2)
        self.assertEqual(summary.copied, 2)
        self.assertEqual(summary.skipped, 0)
        self.assertEqual(summary.failed, 0)
        self.assertFalse(summary.cancelled)
        self.assertEqual((self.dst_dir / "a.txt").read_text(encoding="utf-8"), "hello")
        self.assertEqual((self.dst_dir / "b.txt").read_text(encoding="utf-8"), "world")
        self.assertEqual(progress_calls, [(1, 2), (2, 2)])

    def test_conflict_skip_and_overwrite(self) -> None:
        src = self.src_dir / "doc.txt"
        dst = self.dst_dir / "doc.txt"
        src.write_text("new", encoding="utf-8")
        dst.write_text("old", encoding="utf-8")

        skip_summary = copy_items([src], self.dst_dir, conflict_policy=ConflictPolicy.SKIP)
        self.assertEqual(skip_summary.skipped, 1)
        self.assertEqual(dst.read_text(encoding="utf-8"), "old")

        overwrite_summary = copy_items(
            [src], self.dst_dir, conflict_policy=ConflictPolicy.OVERWRITE
        )
        self.assertEqual(overwrite_summary.copied, 1)
        self.assertEqual(dst.read_text(encoding="utf-8"), "new")

    def test_same_file_is_skipped(self) -> None:
        f = self.dst_dir / "same.txt"
        f.write_text("keep", encoding="utf-8")

        summary = copy_items([f], self.dst_dir)
        self.assertEqual(summary.skipped, 1)
        self.assertEqual(summary.results[0].status, CopyItemStatus.SKIPPED)
        self.assertEqual(f.read_text(encoding="utf-8"), "keep")

    def test_missing_source_reports_failed(self) -> None:
        missing = self.src_dir / "nope.txt"
        summary = copy_items([missing], self.dst_dir)

        self.assertEqual(summary.failed, 1)
        self.assertEqual(summary.results[0].status, CopyItemStatus.FAILED)

    def test_copy_directory_top_level_vs_recursive(self) -> None:
        folder = self.src_dir / "folder"
        sub = folder / "nested"
        sub.mkdir(parents=True)
        (folder / "top.txt").write_text("top", encoding="utf-8")
        (sub / "item.txt").write_text("inside", encoding="utf-8")

        # When include_dir_files=False, only top-level files are copied
        summary_top = copy_items([folder], self.dst_dir, include_dir_files=False)
        self.assertEqual(summary_top.copied, 1)
        self.assertTrue((self.dst_dir / "folder" / "top.txt").exists())
        self.assertFalse((self.dst_dir / "folder" / "nested" / "item.txt").exists())

        # When include_dir_files=True, subdirectories are also copied (2 files total)
        progress_calls: list[tuple[int, int]] = []
        summary_rec = copy_items(
            [folder],
            self.dst_dir,
            include_dir_files=True,
            on_progress=lambda done, total, _res: progress_calls.append((done, total)),
        )
        self.assertEqual(summary_rec.total, 2)
        self.assertEqual(summary_rec.copied, 2)
        self.assertEqual(progress_calls, [(1, 2), (2, 2)])
        copied_file = self.dst_dir / "folder" / "nested" / "item.txt"
        self.assertTrue(copied_file.exists())
        self.assertEqual(copied_file.read_text(encoding="utf-8"), "inside")

    def test_include_dir_files_from_selected_file_and_dedup(self) -> None:
        group = self.src_dir / "group"
        nested = group / "sub"
        nested.mkdir(parents=True)
        f1 = group / "a.txt"
        f2 = group / "b.txt"
        f3 = nested / "c.txt"
        f1.write_text("A", encoding="utf-8")
        f2.write_text("B", encoding="utf-8")
        f3.write_text("C", encoding="utf-8")

        summary = copy_items([f1, f2], self.dst_dir, include_dir_files=True)
        self.assertEqual(summary.total, 3)
        self.assertEqual(summary.copied, 3)
        self.assertEqual(summary.skipped, 0)
        self.assertEqual((self.dst_dir / "group" / "a.txt").read_text(encoding="utf-8"), "A")
        self.assertEqual((self.dst_dir / "group" / "b.txt").read_text(encoding="utf-8"), "B")
        self.assertEqual((self.dst_dir / "group" / "sub" / "c.txt").read_text(encoding="utf-8"), "C")

    def test_cancel_before_start(self) -> None:
        f1 = self.src_dir / "a.txt"
        f1.write_text("data", encoding="utf-8")
        cancel = threading.Event()
        cancel.set()

        summary = copy_items([f1], self.dst_dir, cancel_event=cancel)
        self.assertTrue(summary.cancelled)
        self.assertEqual(summary.copied, 0)
        self.assertFalse((self.dst_dir / "a.txt").exists())


class TestStateStore(unittest.TestCase):
    def test_save_and_load_state_in_file_state_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_file = get_default_state_file(tmp)
            self.assertEqual(state_file.parent.name, "FileState")

            original = AppState(
                source_paths=["C:/a.txt", "C:/b.txt"],
                destination_path="D:/out",
                last_source_dir="C:/",
                last_dest_dir="D:/out",
                overwrite=False,
                include_dir_files=True,
            )
            save_state(original, state_file)
            loaded = load_state(state_file)
            self.assertEqual(loaded, original)


class TestCopyLogger(unittest.TestCase):
    def test_daily_log_file_records_summary_and_appends_same_day(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            day = datetime(2026, 12, 16, 14, 25, 0)
            expected_path = get_daily_log_path(base_dir=tmp, when=day)
            self.assertEqual(expected_path.parent.name, "logs")
            self.assertEqual(expected_path.name, "2026-12-16.log")

            summary1 = CopySummary(
                total=3,
                copied=1,
                skipped=1,
                failed=1,
                cancelled=False,
                results=[
                    CopyItemResult(Path("C:/src/a.txt"), Path("D:/dst/a.txt"), CopyItemStatus.COPIED, "複製成功"),
                    CopyItemResult(Path("C:/src/b.txt"), Path("D:/dst/b.txt"), CopyItemStatus.SKIPPED, "目的檔案已存在，已略過"),
                    CopyItemResult(Path("C:/src/c.txt"), None, CopyItemStatus.FAILED, "來源路徑不存在"),
                ],
            )
            log_path = write_copy_log(
                sources=["C:/src/a.txt", "C:/src/b.txt", "C:/src/c.txt"],
                destination_dir="D:/dst",
                summary=summary1,
                base_dir=tmp,
                when=day,
            )
            self.assertEqual(log_path, expected_path)

            summary2 = CopySummary(total=1, copied=1, skipped=0, failed=0, cancelled=False)
            write_copy_log(
                sources=["C:/src/d.txt"],
                destination_dir="D:/dst",
                summary=summary2,
                base_dir=tmp,
                started_at=datetime(2026, 12, 16, 15, 0, 0),
                ended_at=datetime(2026, 12, 16, 16, 5, 12),
            )

            content = log_path.read_text(encoding="utf-8")
            self.assertIn("=== 複製紀錄-開始 [2026-12-16 14:25:00] ===", content)
            self.assertIn(
                "=== 複製紀錄-結束 [2026-12-16 14:25:00] (耗時: 0 小時 0 分鐘 0 秒) ===",
                content,
            )
            self.assertIn("目的位置: D:/dst", content)
            self.assertIn("來源檔案數: 3", content)
            self.assertIn("目的已複製: 1", content)
            self.assertIn("未複製: 1", content)
            self.assertIn("錯誤: 1", content)
            self.assertIn("[已複製] C:\\src\\a.txt", content)
            self.assertIn("[未複製(略過)] C:\\src\\b.txt", content)
            self.assertIn("[錯誤] C:\\src\\c.txt", content)
            self.assertIn("=== 複製紀錄-開始 [2026-12-16 15:00:00] ===", content)
            self.assertIn(
                "=== 複製紀錄-結束 [2026-12-16 16:05:12] (耗時: 1 小時 5 分鐘 12 秒) ===",
                content,
            )
            self.assertEqual(
                format_elapsed(
                    datetime(2026, 12, 16, 10, 0, 0),
                    datetime(2026, 12, 16, 12, 30, 5),
                ),
                "2 小時 30 分鐘 5 秒",
            )
            self.assertEqual(
                format_elapsed(
                    datetime(2026, 12, 16, 14, 26, 6, 950000),
                    datetime(2026, 12, 16, 14, 26, 7, 150000),
                ),
                "0 小時 0 分鐘 1 秒",
            )


if __name__ == "__main__":
    unittest.main()
