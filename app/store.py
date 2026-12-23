"""SQLite storage: conversation memory, policy state, small key/value facts.

Everything lives on the mounted volume (/data) so it survives redeploys.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS turns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    role TEXT NOT NULL,
    text TEXT NOT NULL,
    ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_turns_chat ON turns(chat_id, id);
CREATE TABLE IF NOT EXISTS kv (
    k TEXT PRIMARY KEY,
    v TEXT NOT NULL
);
"""


class Store:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    # ---------- conversation memory ----------
    def add_turn(self, chat_id: int, role: str, text: str, ts: float, keep: int = 40) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO turns(chat_id, role, text, ts) VALUES (?,?,?,?)",
                (int(chat_id), role, text, float(ts)),
            )
            # Keep the table small: only the newest `keep` turns per chat matter.
            self._conn.execute(
                "DELETE FROM turns WHERE chat_id = ? AND id NOT IN "
                "(SELECT id FROM turns WHERE chat_id = ? ORDER BY id DESC LIMIT ?)",
                (int(chat_id), int(chat_id), int(keep)),
            )
            self._conn.commit()

    def recent_turns(self, chat_id: int, limit: int) -> list[dict]:
        if limit <= 0:
            return []
        with self._lock:
            rows = self._conn.execute(
                "SELECT role, text, ts FROM turns WHERE chat_id = ? ORDER BY id DESC LIMIT ?",
                (int(chat_id), int(limit)),
            ).fetchall()
        return [dict(row) for row in reversed(rows)]

    def forget(self, chat_id: int) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM turns WHERE chat_id = ?", (int(chat_id),))
            self._conn.commit()

    # ---------- key/value ----------
    def set_json(self, key: str, value: object) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO kv(k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v",
                (key, json.dumps(value, ensure_ascii=False)),
            )
            self._conn.commit()

    def get_json(self, key: str) -> object | None:
        with self._lock:
            row = self._conn.execute("SELECT v FROM kv WHERE k = ?", (key,)).fetchone()
        if row is None:
            return None
        try:
            return json.loads(row["v"])
        except json.JSONDecodeError:
            return None

    def close(self) -> None:
        with self._lock:
            self._conn.close()
