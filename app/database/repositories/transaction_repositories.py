import sqlite3
from typing import List, Optional

from app.core.logger import get_logger

logger = get_logger(__name__)


def insert(
    conn: sqlite3.Connection,
    wallet_id: int,
    tx_type: str,
    amount: int,
    reference_id: str,
    description: str = "",
) -> int:
    """
    Insert transaction.
    Return tx id kalau sukses, -1 kalau reference_id duplicate.
    """
    try:
        cur = conn.execute(
            """
            INSERT INTO transactions (wallet_id, type, amount, reference_id, description)
            VALUES (?, ?, ?, ?, ?)
            """,
            (wallet_id, tx_type, amount, reference_id, description),
        )
        return cur.lastrowid
    except sqlite3.IntegrityError:
        logger.warning(f"Duplicate reference_id={reference_id}")
        return -1


def get_by_reference_id(conn: sqlite3.Connection, reference_id: str) -> Optional[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM transactions WHERE reference_id = ?", (reference_id,)
    ).fetchone()


def get_by_wallet(conn: sqlite3.Connection, wallet_id: int, limit: int = 20) -> List[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM transactions WHERE wallet_id = ? "
        "ORDER BY created_at DESC, id DESC LIMIT ?",
        (wallet_id, limit),
    ).fetchall()


def sum_amount_by_wallet(conn: sqlite3.Connection, wallet_id: int) -> int:
    """Untuk audit invariant: balance == SUM(amount)."""
    row = conn.execute(
        "SELECT COALESCE(SUM(amount), 0) AS total FROM transactions WHERE wallet_id = ?",
        (wallet_id,),
    ).fetchone()
    return row["total"] if row else 0