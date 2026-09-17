import sqlite3
from typing import Optional

from app.core.logger import get_logger

logger = get_logger(__name__)


def insert(conn: sqlite3.Connection, user_id: int, initial_balance: int = 0) -> int:
    """Insert wallet baru, return id. -1 kalau user_id duplicate."""
    try:
        cur = conn.execute(
            "INSERT INTO wallets (user_id, balance) VALUES (?, ?)",
            (user_id, initial_balance),
        )
        return cur.lastrowid
    except sqlite3.IntegrityError:
        logger.warning(f"Duplicate wallet user_id={user_id}")
        return -1


def get_by_user_id(conn: sqlite3.Connection, user_id: int) -> Optional[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM wallets WHERE user_id = ?", (user_id,)
    ).fetchone()


def update_balance(conn: sqlite3.Connection, wallet_id: int, delta: int) -> int:
    """
    Tambahkan `delta` ke balance (bisa negatif).
    Return baris yang ter-update (0 kalau wallet_id tidak ada).
    CONSTRAINT CHECK(balance >= 0) akan menolak kalau hasil negatif.
    """
    cur = conn.execute(
        "UPDATE wallets SET balance = balance + ?, updated_at = CURRENT_TIMESTAMP "
        "WHERE id = ?",
        (delta, wallet_id),
    )
    return cur.rowcount