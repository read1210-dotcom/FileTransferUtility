"""Core file copy logic with progress reporting, conflict handling, and cancellation."""

from __future__ import annotations

import os
import shutil
import threading
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable, Iterable


class ConflictPolicy(Enum):
    """How to handle an existing file at the destination."""

    OVERWRITE = "overwrite"
    SKIP = "skip"


class CopyItemStatus(Enum):
    """Result status for a single copied item."""

    COPIED = "copied"
    SKIPPED = "skipped"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class CopyItemResult:
    """Outcome of copying a single source path."""

    source: Path
    destination: Path | None
    status: CopyItemStatus
    message: str


@dataclass
class CopySummary:
    """Aggregated outcome of a copy batch."""

    total: int = 0
    copied: int = 0
    skipped: int = 0
    failed: int = 0
    cancelled: bool = False
    results: list[CopyItemResult] = field(default_factory=list)


ProgressCallback = Callable[[int, int, CopyItemResult], None]


def _copy_single_file(
    src: Path,
    dst: Path,
    conflict_policy: ConflictPolicy,
) -> CopyItemResult:
    """Copy one file to dst, honoring conflict_policy and same-file safety."""
    if dst.exists():
        try:
            if os.path.samefile(src, dst):
                return CopyItemResult(
                    source=src,
                    destination=dst,
                    status=CopyItemStatus.SKIPPED,
                    message="來源與目的檔案相同，已略過",
                )
        except OSError:
            pass

        if conflict_policy == ConflictPolicy.SKIP:
            return CopyItemResult(
                source=src,
                destination=dst,
                status=CopyItemStatus.SKIPPED,
                message="目的檔案已存在，已略過",
            )

    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    return CopyItemResult(
        source=src,
        destination=dst,
        status=CopyItemStatus.COPIED,
        message="複製成功",
    )


def _collect_directory_tasks(
    src_dir: Path,
    dst_dir: Path,
    recursive: bool,
) -> list[tuple[Path, Path]]:
    """Collect (src_file, dst_file) pairs from src_dir."""
    tasks: list[tuple[Path, Path]] = []
    for root, dirs, files in os.walk(src_dir):
        if not recursive:
            dirs.clear()
        rel_root = Path(root).relative_to(src_dir)
        target_root = dst_dir / rel_root
        for filename in files:
            tasks.append((Path(root) / filename, target_root / filename))
    return tasks


def copy_items(
    sources: Iterable[str | Path],
    destination_dir: str | Path,
    conflict_policy: ConflictPolicy = ConflictPolicy.OVERWRITE,
    cancel_event: threading.Event | None = None,
    on_progress: ProgressCallback | None = None,
    include_dir_files: bool = False,
) -> CopySummary:
    """Copy one or more files/directories into destination_dir, reporting per-file progress.

    Args:
        sources: Source file or directory paths.
        destination_dir: Target directory where items will be copied.
        conflict_policy: Whether to overwrite or skip existing files.
        cancel_event: Optional threading.Event to request cancellation.
        on_progress: Optional callback invoked after each file:
            on_progress(completed_count, total_count, item_result).
        include_dir_files: When True, selecting a file copies all files under its
            parent directory (recursively), and directories are copied recursively.
            When False, files are copied individually and directories only copy
            top-level files.
    """
    source_list = [Path(s) for s in sources]
    dest_root = Path(destination_dir)
    dest_root.mkdir(parents=True, exist_ok=True)

    # Expand sources into per-file tasks and pre-flight results (missing/skipped dirs).
    file_tasks: list[tuple[Path, Path]] = []
    seen_files: set[Path] = set()
    seen_dirs: set[Path] = set()
    preflight_results: list[CopyItemResult] = []

    for src in source_list:
        if not src.exists():
            preflight_results.append(
                CopyItemResult(
                    source=src,
                    destination=None,
                    status=CopyItemStatus.FAILED,
                    message="來源路徑不存在",
                )
            )
            continue

        effective_dir = src if src.is_dir() else (src.parent if include_dir_files else None)
        if effective_dir is not None:
            resolved_dir = effective_dir.resolve()
            if resolved_dir in seen_dirs:
                continue
            seen_dirs.add(resolved_dir)

            target_dir = dest_root / effective_dir.name
            if target_dir.exists() and os.path.samefile(effective_dir, target_dir):
                preflight_results.append(
                    CopyItemResult(
                        source=effective_dir,
                        destination=target_dir,
                        status=CopyItemStatus.SKIPPED,
                        message="來源與目的資料夾相同，已略過",
                    )
                )
                continue

            dir_tasks = _collect_directory_tasks(
                effective_dir, target_dir, recursive=include_dir_files
            )
            if not dir_tasks:
                preflight_results.append(
                    CopyItemResult(
                        source=effective_dir,
                        destination=target_dir,
                        status=CopyItemStatus.SKIPPED,
                        message="目錄內無可複製的檔案",
                    )
                )
                continue

            for s_file, d_file in dir_tasks:
                resolved_file = s_file.resolve()
                if resolved_file not in seen_files:
                    seen_files.add(resolved_file)
                    file_tasks.append((s_file, d_file))
        else:
            resolved_file = src.resolve()
            if resolved_file not in seen_files:
                seen_files.add(resolved_file)
                file_tasks.append((src, dest_root / src.name))

    total_count = len(preflight_results) + len(file_tasks)
    summary = CopySummary(total=total_count)
    completed = 0

    for res in preflight_results:
        completed += 1
        if res.status == CopyItemStatus.FAILED:
            summary.failed += 1
        elif res.status == CopyItemStatus.SKIPPED:
            summary.skipped += 1
        summary.results.append(res)
        if on_progress:
            on_progress(completed, total_count, res)

    for src_file, dst_file in file_tasks:
        if cancel_event and cancel_event.is_set():
            summary.cancelled = True
            cancelled_res = CopyItemResult(
                source=src_file,
                destination=dst_file,
                status=CopyItemStatus.CANCELLED,
                message="使用者已取消複製",
            )
            summary.results.append(cancelled_res)
            if on_progress:
                on_progress(completed, total_count, cancelled_res)
            break

        try:
            res = _copy_single_file(src_file, dst_file, conflict_policy)
            if res.status == CopyItemStatus.COPIED:
                summary.copied += 1
            elif res.status == CopyItemStatus.SKIPPED:
                summary.skipped += 1
            else:
                summary.failed += 1
        except OSError as exc:
            res = CopyItemResult(
                source=src_file,
                destination=dst_file,
                status=CopyItemStatus.FAILED,
                message=f"複製失敗：{exc}",
            )
            summary.failed += 1

        completed += 1
        summary.results.append(res)
        if on_progress:
            on_progress(completed, total_count, res)

    return summary
