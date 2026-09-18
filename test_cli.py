"""
Manual CLI sanity check Meru.ai.
Verifikasi cepat wallet, billing, dan session flow.

Jalankan: python test_cli.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from app.core.config import settings
from app.core.logger import get_logger
from app.database.schema import init_db
from app.services import billing_service, session_service, user_service, wallet_service

logger = get_logger(__name__)


def sep(title: str = "") -> None:
    print(f"\n{'=' * 60}")
    if title:
        print(f"  {title}")
        print("=" * 60)


def main() -> None:
    print("Meru.ai — CLI Sanity Check")
    print(f"DB path: {settings.DB_PATH}")

    sep("INIT DB")
    init_db()

    discord_id = "cli_demo_001"

    sep("1. REGISTER USER")
    r = user_service.register_user(discord_id, "demo_user")
    print(f"   ok={r.ok} code={r.code} msg={r.message}")
    if r.ok:
        print(f"   data={r.data}")

    sep("2. GET BALANCE")
    r = wallet_service.get_balance(discord_id)
    print(f"   ok={r.ok} code={r.code} balance={r.data['balance'] if r.ok else '-'}")

    sep("3. TOPUP +50")
    r = wallet_service.topup(discord_id, 50, reference_id="cli_topup_001")
    print(f"   ok={r.ok} code={r.code} new_balance={r.data['balance'] if r.ok else '-'}")

    sep("4. IDEMPOTENT TOPUP (ref sama)")
    r = wallet_service.topup(discord_id, 50, reference_id="cli_topup_001")
    print(f"   ok={r.ok} code={r.code} balance={r.data['balance'] if r.ok else '-'}")
    print("   → expected: already_processed, balance TIDAK bertambah")

    sep("5. RESERVE (coding, 2 credit)")
    r = billing_service.reserve(discord_id, mode="coding", request_id="cli_req_001")
    print(f"   ok={r.ok} code={r.code} balance={r.data['balance'] if r.ok else '-'}")

    sep("6. SETTLE")
    r = billing_service.settle("cli_req_001", model="dummy", input_tokens=100, output_tokens=50)
    print(f"   ok={r.ok} code={r.code}")

    sep("7. RESERVE (research, 3 credit)")
    r = billing_service.reserve(discord_id, mode="research", request_id="cli_req_002")
    print(f"   ok={r.ok} code={r.code} balance={r.data['balance'] if r.ok else '-'}")

    sep("8. REFUND")
    r = billing_service.refund("cli_req_002", reason="simulated failure")
    print(f"   ok={r.ok} code={r.code} balance={r.data['balance'] if r.ok else '-'}")

    sep("9. SESSION CREATE")
    r = session_service.get_or_create_active_session(discord_id, mode="coding")
    print(f"   ok={r.ok} code={r.code} data={r.data}")

    sep("10. CLEAR SESSION")
    r = session_service.clear_session(discord_id)
    print(f"   ok={r.ok} code={r.code}")

    sep("11. AUDIT BALANCE (invariant)")
    r = wallet_service.audit_balance(discord_id)
    print(f"   wallet_balance={r.data['wallet_balance']}")
    print(f"   ledger_sum    ={r.data['ledger_sum']}")
    print(f"   consistent    ={r.data['consistent']}")
    print("   → expected: consistent=True")

    sep("12. HISTORY (5 terakhir)")
    r = wallet_service.get_history(discord_id, limit=5)
    if r.ok:
        for tx in r.data["transactions"]:
            sign = "+" if tx["amount"] > 0 else ""
            print(f"   [{tx['type']:10}] {sign}{tx['amount']:5} | {tx['description'][:40]}")

    sep("SELESAI")
    print("✅ Kalau semua code success/already_processed & consistent=True, Sprint 1 siap closed.")


if __name__ == "__main__":
    main()