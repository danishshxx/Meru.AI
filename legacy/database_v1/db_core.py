import sqlite3
import logging
from contextlib import contextmanager
from typing import Generator

logger = logging.getLogger(__name__)

# Path database (relatif terhadap working directory)
DB_PATH = "bot.db"


def _get_connection() -> sqlite3.Connection:
    """
    Membuka koneksi ke SQLite dengan pengaturan optimal:
    - row_factory = sqlite3.Row  -> hasil query bisa diakses seperti dict (row['kolom'])
    - PRAGMA journal_mode = WAL  -> Write-Ahead Logging, cegah database lock
                                    ketika ada baca & tulis bersamaan.
    - PRAGMA foreign_keys = ON   -> aktifkan constraint FK (untuk ke depan).
    """
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row

    # WAL: penting agar bot tidak sering kena "database is locked"
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    # Sinkronisasi NORMAL cukup aman & lebih cepat dari FULL
    conn.execute("PRAGMA synchronous=NORMAL;")

    return conn


@contextmanager
def get_db() -> Generator[sqlite3.Connection, None, None]:
    """
    Context manager untuk koneksi database.
    Otomatis commit jika sukses, rollback jika error, dan selalu close.

    Contoh pakai:
        with get_db() as conn:
            conn.execute("INSERT ...")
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


def init_db() -> None:
    """
    Inisialisasi database: buat tabel `users` jika belum ada.
    Dipanggil sekali saat bot pertama kali start (lihat main.py).
    """
    try:
        with get_db() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    telegram_id   INTEGER PRIMARY KEY,
                    username      TEXT,
                    saldo_koin    INTEGER DEFAULT 15,
                    active_mode   TEXT    DEFAULT 'general',
                    session_id    TEXT,
                    created_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            # Index tambahan (opsional, mempercepat lookup berdasarkan session_id)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_users_session_id
                ON users(session_id)
            """)
        logger.info("✅ Tabel 'users' siap digunakan.")
    except sqlite3.Error as e:
        logger.critical(f"❌ Gagal inisialisasi database: {e}")
        raise