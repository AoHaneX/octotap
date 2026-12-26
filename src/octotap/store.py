"""Local persistence: versioned JSON files (atomic writes, backups, quarantine) and a SQLite run history.

Nothing is ever dropped silently: a corrupt file is moved aside and reported, an item that fails validation is
kept as-is in the file's ``rejected`` list and reported, and the previous good file is kept as ``.bak``.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .engine import RunResult
from .models import DEFAULT_LIMITS, Limits, ValidationError, dump, load

SCHEMA_VERSION = 1
# format -> {from_version: function returning the data of from_version + 1}; empty while only version 1 exists.
MIGRATIONS: dict[str, dict[int, Callable[[dict[str, Any]], dict[str, Any]]]] = {}


def data_directory() -> Path:
    override = os.environ.get("OCTOTAP_DATA_DIR")
    if override:
        return Path(override)
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "BlueShrimp" / "OctoTap"


def atomic_write(path: Path, text: str) -> None:
    """Write ``text`` so that a crash leaves either the old file or the new one, never half of each."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    with open(temp, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    if path.exists():
        shutil.copy2(path, path.with_name(path.name + ".bak"))
    os.replace(temp, path)


def _stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def _quarantine(path: Path, label: str) -> Path:
    target = path.with_name(f"{path.stem}.{label}-{_stamp()}{path.suffix}")
    shutil.copy2(path, target)
    return target


def _migrate(fmt: str, data: dict[str, Any]) -> dict[str, Any]:
    """Apply the registered steps until the data has the current version (each step returns the next version)."""
    while data["version"] < SCHEMA_VERSION:
        step = MIGRATIONS.get(fmt, {}).get(data["version"])
        if step is None:
            raise ValidationError(f"no migration from version {data['version']}")
        data = step(data)
    return data


def read_document(path: Path, fmt: str, warnings: list[str]) -> dict[str, Any] | None:
    """Read and migrate one JSON document; None when absent or unusable (the bad file is kept aside)."""

    def attempt(file: Path) -> dict[str, Any] | None:
        data = json.loads(file.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("format") != fmt or not isinstance(data.get("version"), int):
            raise ValidationError("not an OctoTap file of the expected kind")
        if data["version"] > SCHEMA_VERSION:
            raise ValidationError(f"written by a newer OctoTap (version {data['version']})")
        return _migrate(fmt, data)

    if not path.exists():
        return None
    try:
        return attempt(path)
    except (OSError, ValueError, RecursionError) as error:  # a deeply nested file raises RecursionError
        kept = _quarantine(path, "corrupt")
        warnings.append(f"{path.name} could not be read ({error}); a copy was kept as {kept.name}.")
    backup = path.with_name(path.name + ".bak")
    if backup.exists():
        try:
            data = attempt(backup)
            warnings.append(f"{path.name} was restored from its backup.")
            return data
        except (OSError, ValueError):
            pass
    return None


@dataclass
class Collection:
    """A list of models stored in one JSON file."""

    path: Path
    fmt: str
    decode: Callable[[Any], Any]
    items: list[Any] = field(default_factory=list)
    rejected: list[Any] = field(default_factory=list)  # raw items that failed validation, preserved in the file
    warnings: list[str] = field(default_factory=list)

    def load(self) -> None:
        self.items, self.rejected, self.warnings = [], [], []
        data = read_document(self.path, self.fmt, self.warnings)
        if data is None:
            return
        items, rejected = data.get("items", []), data.get("rejected", [])
        if not isinstance(items, list) or not isinstance(rejected, list):
            kept = _quarantine(self.path, "corrupt")
            self.warnings.append(f"{self.path.name} has an unexpected layout; a copy was kept as {kept.name}.")
            return
        self.rejected = list(rejected)
        for index, raw in enumerate(items):
            try:
                self.items.append(self.decode(raw))
            except (ValidationError, TypeError, AttributeError, KeyError, ValueError) as error:
                self.rejected.append(raw)
                name = raw.get("name", "?") if isinstance(raw, dict) else "?"
                self.warnings.append(f"{self.path.name}: item {index + 1} ({name}) kept aside: {error}")

    def save(self) -> None:
        document = {
            "format": self.fmt, "version": SCHEMA_VERSION, "items": [dump(i) for i in self.items],
            "rejected": self.rejected,
        }  # fmt: skip
        atomic_write(self.path, json.dumps(document, ensure_ascii=False, indent=2))


@dataclass
class Hotkeys:
    emergency_stop: str = "F6"
    start: str = "F7"
    pause: str = "F8"
    resume: str = "F9"
    stop: str = "Shift+F6"
    record: str = "Ctrl+F6"


@dataclass
class Settings:
    hotkeys: Hotkeys = field(default_factory=Hotkeys)
    default_countdown_ms: float = 3000.0
    close_to_tray: bool = True
    start_in_tray: bool = False
    history_limit: int = 1000
    selected_macro_id: str = ""
    # execution limits (see models.Limits)
    min_interval_ms: float = 1.0
    max_rate_per_second: float = 1000.0
    max_run_hours: float = 12.0
    scheduler_grace_s: float = 60.0
    # recording
    record_moves: bool = False
    record_delays: bool = True
    record_move_epsilon_px: float = 3.0
    recording_warning_ack: bool = False
    # interface
    ui_scale: float = 1.0
    last_page: int = 0
    pinned: bool = False  # keep the window above the others
    window_geometry: str = ""

    def limits(self) -> Limits:
        return Limits(
            min_interval_ms=self.min_interval_ms, max_rate_per_second=self.max_rate_per_second,
            max_run_hours=self.max_run_hours,
        )  # fmt: skip

    def check(self) -> list[str]:
        problems = []
        if not 0 <= self.default_countdown_ms <= DEFAULT_LIMITS.max_countdown_s * 1000:
            problems.append("countdown out of range")
        if not 0.5 <= self.min_interval_ms <= 60_000:
            problems.append("minimum interval out of range")
        if not 1 <= self.max_rate_per_second <= 10_000:
            problems.append("maximum rate out of range")
        if not 0.1 <= self.max_run_hours <= 168:
            problems.append("maximum run length out of range")
        if not 10 <= self.history_limit <= 100_000:
            problems.append("history size out of range")
        if not 0.5 <= self.ui_scale <= 3:
            problems.append("interface scale out of range")
        return problems


class SettingsStore:
    fmt = "octotap.settings"

    def __init__(self, path: Path):
        self.path = path
        self.warnings: list[str] = []

    def load(self) -> Settings:
        self.warnings = []
        data = read_document(self.path, self.fmt, self.warnings)
        if data is None:
            return Settings()
        try:
            settings = load(Settings, data.get("settings", {}))
            if problems := settings.check():
                raise ValidationError(problems)
            return settings
        except ValidationError as error:
            kept = _quarantine(self.path, "invalid")
            self.warnings.append(f"settings were invalid ({error}); defaults used, copy kept as {kept.name}.")
            return Settings()

    def save(self, settings: Settings) -> None:
        atomic_write(
            self.path,
            json.dumps({"format": self.fmt, "version": SCHEMA_VERSION, "settings": dump(settings)}, indent=2),
        )


# ---------------------------------------------------------------------------------------------- history


@dataclass(frozen=True)
class HistoryEntry:
    id: int
    started_at: str
    name: str
    kind: str
    origin: str
    result: str  # completed, error, skipped, missed
    reason: str
    message: str
    actions: int
    clicks: int
    cycles: int
    duration_s: float
    target: str  # process name only: window titles can be private
    dry_run: bool


_COLUMNS = (
    "id, started_at, name, kind, origin, result, reason, message, actions, clicks, cycles, duration_s, target, dry"
)


class History:
    """Run history in SQLite. It stores counts and outcomes, never the keys or text an automation typed."""

    def __init__(self, path: Path, limit: int = 1000):
        self.path = path
        self.limit = limit
        self.warnings: list[str] = []
        self._lock = threading.Lock()
        self._db = self._open()

    def _open(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            return self._create()
        except sqlite3.DatabaseError:
            kept = _quarantine(self.path, "corrupt")
            self.path.unlink(missing_ok=True)
            self.warnings.append(f"The history database was unreadable; a copy was kept as {kept.name}.")
            return self._create()

    def _create(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, check_same_thread=False)
        try:
            self._prepare(db)
        except sqlite3.DatabaseError:
            db.close()  # release the file so that the caller can move it aside
            raise
        return db

    @staticmethod
    def _prepare(db: sqlite3.Connection) -> None:
        db.execute(
            "CREATE TABLE IF NOT EXISTS runs (id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT, name TEXT, "
            "kind TEXT, origin TEXT, result TEXT, reason TEXT, message TEXT, actions INT, clicks INT, cycles INT, "
            "duration_s REAL, target TEXT, dry INT)"
        )
        db.execute("PRAGMA user_version = 1")
        db.execute("SELECT count(*) FROM runs").fetchone()
        db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def add_result(self, r: RunResult) -> None:
        self._insert(
            (r.started_at, r.macro_name, r.kind, r.origin, r.state.value.lower(), r.reason.value, r.message,
             r.counters.actions, r.counters.clicks, r.counters.cycles, round(r.elapsed_s, 3), r.target_process,
             int(r.dry_run))
        )  # fmt: skip

    def add_event(
        self, name: str, origin: str, result: str, reason: str, message: str = "", kind: str = "macro"
    ) -> None:
        """A run that did not happen (a schedule skipped or missed)."""
        self._insert(
            (
                datetime.now().astimezone().isoformat(timespec="seconds"),
                name,
                kind,
                origin,
                result,
                reason,
                message,
                0,
                0,
                0,
                0.0,
                "",
                0,
            )
        )

    def _insert(self, row: tuple) -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO runs (started_at, name, kind, origin, result, reason, message, actions, clicks, cycles, "
                "duration_s, target, dry) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", row,
            )  # fmt: skip
            self._db.execute(
                "DELETE FROM runs WHERE id NOT IN (SELECT id FROM runs ORDER BY id DESC LIMIT ?)", (self.limit,)
            )
            self._db.commit()

    def list(self, limit: int = 500, search: str = "") -> list[HistoryEntry]:
        with self._lock:
            rows = self._db.execute(
                f"SELECT {_COLUMNS} FROM runs WHERE name LIKE ? OR result LIKE ? OR reason LIKE ? ORDER BY id DESC LIMIT ?",
                (f"%{search}%",) * 3 + (limit,),
            ).fetchall()
        return [HistoryEntry(*row[:13], bool(row[13])) for row in rows]  # type: ignore[call-arg]

    def clear(self) -> None:
        with self._lock:
            self._db.execute("DELETE FROM runs")
            self._db.commit()
