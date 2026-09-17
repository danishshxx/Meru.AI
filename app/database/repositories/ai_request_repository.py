import sqlite3
from typing import Optional

from app.core.logger import get_logger

logger = get_logger(__name__)


def insert(
    conn: sqlite3.Connection,
    request_id: str,
    user_id: int,
    session_id: Optional[int],
    workflow: str,
    credits_reserved: int,
    status: str = "reserved",
) -> int:
    """
    Insert ai_request baru.
    Return id kalau sukses, -1 kalau request_id duplicate.
    """
    try:
        cur = conn.execute(
            """
            INSERT INTO ai_requests
                (request_id, user_id, session_id, workflow,
                 credits_reserved, status)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (request_id, user_id, session_id, workflow, credits_reserved, status),
        )
        return cur.lastrowid
    except sqlite3.IntegrityError:
        logger.warning(f"Duplicate request_id={request_id}")
        return -1


def get_by_request_id(conn: sqlite3.Connection, request_id: str) -> Optional[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM ai_requests WHERE request_id = ?", (request_id,)
    ).fetchone()


def mark_success(
    conn: sqlite3.Connection,
    request_id: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
    latency_ms: int,
    credits_charged: int,
) -> int:
    cur = conn.execute(
        """
        UPDATE ai_requests
        SET status = 'success',
            model = ?,
            input_tokens = ?,
            output_tokens = ?,
            total_tokens = ?,
            latency_ms = ?,
            credits_charged = ?,
            updated_at = CURRENT_TIMESTAMP
        WHERE request_id = ?
        """,
        (
            model,
            input_tokens,
            output_tokens,
            input_tokens + output_tokens,
            latency_ms,
            credits_charged,
            request_id,
        ),
    )
    return cur.rowcount


def mark_failed(
    conn: sqlite3.Connection,
    request_id: str,
    error_message: str,
) -> int:
    cur = conn.execute(
        """
        UPDATE ai_requests
        SET status = 'failed',
            error_message = ?,
            updated_at = CURRENT_TIMESTAMP
        WHERE request_id = ?
        """,
        (error_message, request_id),
    )
    return cur.rowcount


def mark_refunded(
    conn: sqlite3.Connection,
    request_id: str,
    error_message: str = "",
) -> int:
    cur = conn.execute(
        """
        UPDATE ai_requests
        SET status = 'refunded',
            error_message = ?,
            credits_charged = 0,
            updated_at = CURRENT_TIMESTAMP
        WHERE request_id = ?
        """,
        (error_message, request_id),
    )
    return cur.rowcount
