"""Daily file-copy audit logger writing to logs/YYYY-MM-DD.log."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Iterable

from file_copier import CopyItemStatus, CopySummary

DEFAULT_LOGS_DIR_NAME = "logs"


def get_daily_log_path(
    base_dir: str | Path | None = None,
    when: datetime | None = None,
) -> Path:
    """Return the daily log file path: <base_dir>/logs/YYYY-MM-DD.log."""
    root = Path(base_dir) if base_dir is not None else Path(__file__).resolve().parent
    dt = when or datetime.now()
    return root / DEFAULT_LOGS_DIR_NAME / f"{dt.strftime('%Y-%m-%d')}.log"


def format_elapsed(started_at: datetime, ended_at: datetime) -> str:
    """Format elapsed time between started_at and ended_at as hours, minutes, seconds."""
    start_sec = started_at.replace(microsecond=0)
    end_sec = ended_at.replace(microsecond=0)
    total_seconds = max(int((end_sec - start_sec).total_seconds()), 0)
    hours, rem = divmod(total_seconds, 3600)
    minutes, seconds = divmod(rem, 60)
    return f"{hours} 小時 {minutes} 分鐘 {seconds} 秒"


def write_copy_log(
    sources: Iterable[str | Path],
    destination_dir: str | Path,
    summary: CopySummary,
    base_dir: str | Path | None = None,
    when: datetime | None = None,
    started_at: datetime | None = None,
    ended_at: datetime | None = None,
) -> Path:
    """Append a copy run summary and per-file details to the daily log file."""
    end_dt = ended_at or when or datetime.now()
    start_dt = started_at or end_dt
    log_path = get_daily_log_path(base_dir=base_dir, when=start_dt)
    log_path.parent.mkdir(parents=True, exist_ok=True)

    source_strs = [str(s) for s in sources]
    not_copied = max(summary.total - summary.copied - summary.failed, 0)

    status_labels = {
        CopyItemStatus.COPIED: "已複製",
        CopyItemStatus.SKIPPED: "未複製(略過)",
        CopyItemStatus.FAILED: "錯誤",
        CopyItemStatus.CANCELLED: "未複製(取消)",
    }

    lines: list[str] = [
        f"=== 複製紀錄-開始 [{start_dt.strftime('%Y-%m-%d %H:%M:%S')}] ===",
        f"來源項目 ({len(source_strs)}):",
        *(f"  - {s}" for s in source_strs),
        f"目的位置: {destination_dir}",
        f"來源檔案數: {summary.total}",
        f"目的已複製: {summary.copied}",
        f"未複製: {not_copied} (略過: {summary.skipped}, 取消: {'是' if summary.cancelled else '否'})",
        f"錯誤: {summary.failed}",
        "詳細內容:",
    ]

    for item in summary.results:
        label = status_labels.get(item.status, item.status.value)
        dest_text = str(item.destination) if item.destination is not None else "(無)"
        lines.append(f"  [{label}] {item.source} -> {dest_text} ({item.message})")

    elapsed_text = format_elapsed(start_dt, end_dt)
    lines.append(
        f"=== 複製紀錄-結束 [{end_dt.strftime('%Y-%m-%d %H:%M:%S')}] (耗時: {elapsed_text}) ==="
    )
    lines.append("")

    with log_path.open("a", encoding="utf-8") as fp:
        fp.write("\n".join(lines) + "\n")

    return log_path
