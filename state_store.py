"""Persistent state storage under the project's FileState directory."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

DEFAULT_STATE_DIR_NAME = "FileState"
DEFAULT_STATE_FILENAME = "state.json"


@dataclass
class AppState:
    """Persisted user selections and options."""

    source_paths: list[str] = field(default_factory=list)
    destination_path: str = ""
    last_source_dir: str = ""
    last_dest_dir: str = ""
    overwrite: bool = True
    include_dir_files: bool = True


def get_default_state_file(base_dir: str | Path | None = None) -> Path:
    """Return the path to FileState/state.json under base_dir (defaults to project root)."""
    root = Path(base_dir) if base_dir is not None else Path(__file__).resolve().parent
    return root / DEFAULT_STATE_DIR_NAME / DEFAULT_STATE_FILENAME


def load_state(state_file: str | Path | None = None) -> AppState:
    """Load AppState from JSON. Returns default AppState if missing or invalid."""
    path = Path(state_file) if state_file is not None else get_default_state_file()
    if not path.is_file():
        return AppState()

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return AppState()

    if not isinstance(raw, dict):
        return AppState()

    raw_sources = raw.get("source_paths", [])
    source_paths = [str(p) for p in raw_sources if isinstance(p, str)] if isinstance(raw_sources, list) else []

    return AppState(
        source_paths=source_paths,
        destination_path=str(raw.get("destination_path", "")) if isinstance(raw.get("destination_path"), str) else "",
        last_source_dir=str(raw.get("last_source_dir", "")) if isinstance(raw.get("last_source_dir"), str) else "",
        last_dest_dir=str(raw.get("last_dest_dir", "")) if isinstance(raw.get("last_dest_dir"), str) else "",
        overwrite=bool(raw.get("overwrite", True)),
        include_dir_files=bool(raw.get("include_dir_files", True)),
    )


def save_state(state: AppState, state_file: str | Path | None = None) -> Path:
    """Persist AppState to JSON inside FileState directory and return the file path."""
    path = Path(state_file) if state_file is not None else get_default_state_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(asdict(state), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return path
