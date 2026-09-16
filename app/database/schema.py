import sqlite3

from app.core.logger import get_logger
from app.database.connection import get_db

logger = get_logger(__name__)


SCHEMA_SQL = [
    # 1. users
    """
    CREATE TABLE IF NOT EXISTS users (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        discord_id  TEXT    NOT NULL UNIQUE,
        username    TEXT,
        created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    # 2. wallets
    """
    CREATE TABLE IF NOT EXISTS wallets (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id     INTEGER NOT NULL UNIQUE,
        balance     INTEGER NOT NULL DEFAULT 0 CHECK (balance >= 0),
        updated_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    )
    """,
    # 3. transactions (ledger)
    """
    CREATE TABLE IF NOT EXISTS transactions (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        wallet_id     INTEGER NOT NULL,
        type          TEXT    NOT NULL
                      CHECK (type IN ('TOPUP','USAGE','REFUND','ADJUSTMENT','BONUS')),
        amount        INTEGER NOT NULL,
        reference_id  TEXT    NOT NULL UNIQUE,
        description   TEXT,
        created_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (wallet_id) REFERENCES wallets(id) ON DELETE CASCADE
    )
    """,
    # 4. sessions
    """
    CREATE TABLE IF NOT EXISTS sessions (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id     INTEGER NOT NULL,
        mode        TEXT    NOT NULL DEFAULT 'academic'
                    CHECK (mode IN ('coding','research','academic')),
        is_active   INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1)),
        created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    )
    """,
    # 5. ai_requests
    """
    CREATE TABLE IF NOT EXISTS ai_requests (
        id                INTEGER PRIMARY KEY AUTOINCREMENT,
        request_id        TEXT    NOT NULL UNIQUE,
        user_id           INTEGER NOT NULL,
        session_id        INTEGER,
        workflow          TEXT,
        model             TEXT,
        input_tokens      INTEGER DEFAULT 0,
        output_tokens     INTEGER DEFAULT 0,
        total_tokens      INTEGER DEFAULT 0,
        credits_reserved  INTEGER DEFAULT 0,
        credits_charged   INTEGER DEFAULT 0,
        status            TEXT    NOT NULL DEFAULT 'reserved'
                          CHECK (status IN ('reserved','success','failed','refunded')),
        latency_ms        INTEGER DEFAULT 0,
        error_message     TEXT,
        created_at        TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at        TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id)    REFERENCES users(id)    ON DELETE CASCADE,
        FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE SET NULL
    )
    """,
    # Indexes
    "CREATE INDEX IF NOT EXISTS idx_tx_wallet ON transactions(wallet_id)",
    "CREATE INDEX IF NOT EXISTS idx_tx_ref ON transactions(reference_id)",
    "CREATE INDEX IF NOT EXISTS idx_sessions_user_active ON sessions(user_id, is_active)",
    "CREATE INDEX IF NOT EXISTS idx_ai_req_user ON ai_requests(user_id)",
    "CREATE INDEX IF NOT EXISTS idx_ai_req_status ON ai_requests(status)",
]


def init_db() -> None:
    """Buat semua tabel & index jika belum ada."""
    try:
        with get_db() as conn:
            for sql in SCHEMA_SQL:
                conn.execute(sql)
        logger.info("✅ Schema Meru AI siap (5 tabel + indexes).")
    except sqlite3.Error as e:
        logger.critical(f"❌ Gagal init_db: {e}")
        raise