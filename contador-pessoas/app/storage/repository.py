"""Persistência em SQLite.

* ``sessions`` – cada contagem começa uma sessão (o "desde o início").
  Zerar a contagem fecha a sessão atual e abre outra, mantendo o histórico.
* ``events``   – cada entrada/saída registrada (pela câmera ou ajuste manual).
"""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    event_name  TEXT    NOT NULL,
    started_at  REAL    NOT NULL,
    ended_at    REAL
);
CREATE TABLE IF NOT EXISTS events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  INTEGER NOT NULL REFERENCES sessions(id),
    ts          REAL    NOT NULL,
    room_id     TEXT    NOT NULL,
    direction   TEXT    NOT NULL CHECK (direction IN ('in', 'out')),
    source      TEXT    NOT NULL,          -- 'camera' | 'manual'
    fence_id    TEXT,
    camera_id   TEXT,
    track_id    INTEGER
);
CREATE INDEX IF NOT EXISTS idx_events_session_ts ON events(session_id, ts);
"""


@dataclass(frozen=True)
class EventRecord:
    id: int
    session_id: int
    ts: float
    room_id: str
    direction: str
    source: str
    fence_id: str | None = None
    camera_id: str | None = None
    track_id: int | None = None


@dataclass(frozen=True)
class SessionRecord:
    id: int
    event_name: str
    started_at: float
    ended_at: float | None


class Repository:
    def __init__(self, path: str | Path) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock, self._conn:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.executescript(SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # -------------------------------------------------------------- sessions
    def current_session(self) -> SessionRecord | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM sessions WHERE ended_at IS NULL ORDER BY id DESC LIMIT 1"
            ).fetchone()
        return SessionRecord(**dict(row)) if row else None

    def start_session(self, event_name: str, ts: float) -> SessionRecord:
        with self._lock, self._conn:
            self._conn.execute("UPDATE sessions SET ended_at = ? WHERE ended_at IS NULL", (ts,))
            cur = self._conn.execute("INSERT INTO sessions (event_name, started_at) VALUES (?, ?)", (event_name, ts))
        return SessionRecord(cur.lastrowid, event_name, ts, None)

    def rename_session(self, session_id: int, event_name: str) -> None:
        with self._lock, self._conn:
            self._conn.execute("UPDATE sessions SET event_name = ? WHERE id = ?", (event_name, session_id))

    # ---------------------------------------------------------------- events
    def add_event(
        self,
        session_id: int,
        ts: float,
        room_id: str,
        direction: str,
        source: str,
        fence_id: str | None = None,
        camera_id: str | None = None,
        track_id: int | None = None,
    ) -> EventRecord:
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO events (session_id, ts, room_id, direction, source, fence_id, camera_id, track_id)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (session_id, ts, room_id, direction, source, fence_id, camera_id, track_id),
            )
        return EventRecord(cur.lastrowid, session_id, ts, room_id, direction, source, fence_id, camera_id, track_id)

    def events(self, session_id: int, limit: int | None = None, newest_first: bool = False) -> list[EventRecord]:
        order = "DESC" if newest_first else "ASC"
        sql = f"SELECT * FROM events WHERE session_id = ? ORDER BY id {order}"
        params: tuple = (session_id,)
        if limit is not None:
            sql += " LIMIT ?"
            params += (limit,)
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [EventRecord(**dict(r)) for r in rows]
