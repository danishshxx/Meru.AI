import sqlite3
from typing import Optional

from app.core.logger import get_logger

logger = get_logger(__name__)


def insert(conn: sqlite3.Connection, discord_id: str, username: str) -> int:
    """Insert user baru, return id. Return -1 kalau duplicate."""
    try:
        cur = conn.execute(
            "INSERT INTO users (discord_id, username) VALUES (?, ?)",
            (str(discord_id), username),
        )
        return cur.lastrowid
    except sqlite3.IntegrityError:
        logger.warning(f"Duplicate user discord_id={discord_id}")
        return -1


def get_by_id(conn: sqlite3.Connection, user_id: int) -> Optional[sqlite3.Row]:
    return conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def get_by_discord_id(conn: sqlite3.Connection, discord_id: str) -> Optional[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM users WHERE discord_id = ?", (str(discord_id),)
    ).fetchone()