import sqlite3
from contextlib import contextmanager
from typing import Generator

from app.core.config import settings
from app.core.logger import get_logger

logger = get_logger(__name__)


def _get_connection() -> sqlite3.Connection:
    """
    Buka koneksi SQLite dengan PRAGMA:
    - journal_mode = WAL  (anti-lock)
    - foreign_keys = ON
    - synchronous = NORMAL
    """
    conn = sqlite3.connect(settings.DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn


@contextmanager
def get_db() -> Generator[sqlite3.Connection, None, None]:
    """
    Context manager koneksi database.

    Semua operasi di dalam blok `with get_db() as conn:` dijalankan
    dalam SATU SQLite transaction:
    - Sukses -> COMMIT otomatis.
    - Exception -> ROLLBACK otomatis.
    - Koneksi selalu ditutup.

    PENTING untuk atomicity operasi finansial:
    Semua mutation (insert tx, update wallet, insert ai_request)
    HARUS berada dalam satu blok `with` yang sama.
    """
    conn = _get_connection()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_journal_mode() -> str:
    """Untuk testing: verifikasi WAL mode aktif."""
    with get_db() as conn:
        row = conn.execute("PRAGMA journal_mode;").fetchone()
        return row[0] if row else "unknown"