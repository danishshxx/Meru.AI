import pytest
from pathlib import Path


@pytest.fixture
def temp_db(monkeypatch, tmp_path):
    """
    Patch settings.DB_PATH ke file temp, lalu init_db().
    Cleanup WAL & SHM files setelah test selesai.
    """
    db_file = tmp_path / "test_meru.db"

    # Patch DB_PATH sebelum apapun
    from app.core import config
    monkeypatch.setattr(config.settings, "DB_PATH", str(db_file))

    # Init schema
    from app.database.schema import init_db
    init_db()

    yield str(db_file)

    # Cleanup (best effort)
    for suffix in ("", "-shm", "-wal"):
        p = Path(str(db_file) + suffix)
        if p.exists():
            try:
                p.unlink()
            except OSError:
                pass


@pytest.fixture
def registered_user(temp_db):
    """User terdaftar siap pakai (bonus 15 kredit)."""
    from app.services import user_service
    result = user_service.register_user("discord_001", "alice")
    assert result.ok, f"Setup user gagal: {result.message}"
    assert result.code == "success"
    return {
        "discord_id": "discord_001",
        "user_id": result.data["user_id"],
        "wallet_id": result.data["wallet_id"],
        "balance": result.data["balance"],  # 15
    }