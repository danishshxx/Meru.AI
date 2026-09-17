import sqlite3
from typing import Optional

from app.core.logger import get_logger

logger = get_logger(__name__)


def insert(conn: sqlite3.Connection, user_id: int, mode: str) -> int:
    cur = conn.execute(
        "INSERT INTO sessions (user_id, mode, is_active) VALUES (?, ?, 1)",
        (user_id, mode),
    )
    return cur.lastrowid


def get_active(conn: sqlite3.Connection, user_id: int) -> Optional[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM sessions WHERE user_id = ? AND is_active = 1 "
        "ORDER BY id DESC LIMIT 1",
        (user_id,),
    ).fetchone()


def get_by_id(conn: sqlite3.Connection, session_id: int) -> Optional[sqlite3.Row]:
    return conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()


def deactivate_all_for_user(conn: sqlite3.Connection, user_id: int) -> int:
    cur = conn.execute(
        "UPDATE sessions SET is_active = 0, updated_at = CURRENT_TIMESTAMP "
        "WHERE user_id = ? AND is_active = 1",
        (user_id,),
    )
    return cur.rowcount


def update_mode(conn: sqlite3.Connection, session_id: int, mode: str) -> int:
    cur = conn.execute(
        "UPDATE sessions SET mode = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
        (mode, session_id),
    )
    return cur.rowcount