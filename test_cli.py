"""
Meru.ai — CLI Demo (Sprint 2 final).

Demo end-to-end flow: register → topup → tracker.execute → settle/refund.

2 mode:
- MOCK mode (default): pakai mock AI, tidak butuh OPENROUTER_API_KEY.
- LIVE mode (--live): pakai OpenRouter asli (butuh API key + internet).

Jalankan:
    python test_cli.py              # mock mode
    python test_cli.py --live       # live mode (opsional)
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from app.ai.base import AIClient, AIResponse
from app.ai.tracker import AITracker, TrackerCode
from app.core.config import settings
from app.core.logger import get_logger
from app.database.schema import init_db
from app.services import (
    session_service,
    user_service,
    wallet_service,
)

logger = get_logger(__name__)


# ============================================================
# MOCK AI (untuk demo tanpa API key)
# ============================================================
class _DemoMockAIClient(AIClient):
    """Mock yang return response konsisten, supaya demo bisa dijalankan offline."""

    async def generate(self, system_prompt, user_prompt, model, **kwargs):
        return AIResponse(
            content=(
                f"[MOCK AI — {model}]\n\n"
                f"Kamu bertanya: {user_prompt[:80]}\n\n"
                "Ini jawaban simulasi. Untuk jawaban asli, jalankan "
                "`python test_cli.py --live` dengan OPENROUTER_API_KEY di .env."
            ),
            model=model,
            input_tokens=42,
            output_tokens=100,
            total_tokens=142,
            latency_ms=1234,
        )

    async def close(self):
        pass


def _sep(title: str = ""):
    print(f"\n{'=' * 62}")
    if title:
        print(f"  {title}")
        print("=" * 62)


def _print_result(r):
    print(f"   ok={r.ok} | code={r.code}")
    if r.ok and r.content:
        print(f"   content: {r.content[:120]}...")
        print(f"   model={r.model} | tokens={r.total_tokens} | latency={r.latency_ms}ms")
    if r.error:
        print(f"   error: {r.error}")
    if r.detail:
        print(f"   detail: {r.detail}")


async def run_demo(use_live: bool):
    print("Meru.ai — CLI Demo (Sprint 2)")
    print(f"DB path: {settings.DB_PATH}")
    print(f"Mode: {'LIVE (OpenRouter)' if use_live else 'MOCK'}")

    _sep("INIT DB")
    init_db()

    if use_live:
        from app.ai.client import OpenRouterClient
        ai_client = OpenRouterClient()
        print("   OpenRouterClient (live) siap.")
    else:
        ai_client = _DemoMockAIClient()
        print("   DemoMockAIClient (offline) siap.")

    tracker = AITracker(ai_client=ai_client)
    discord_id = "cli_demo_001"

    try:
        _sep("1. REGISTER USER")
        r = user_service.register_user(discord_id, "cli_user")
        print(f"   ok={r.ok} code={r.code}")
        if r.data:
            print(f"   balance={r.data.get('balance')}")

        _sep("2. GET BALANCE")
        r = wallet_service.get_balance(discord_id)
        print(f"   balance={r.data['balance'] if r.ok else '-'}")

        _sep("3. TOPUP +50 (idempotent test)")
        r1 = wallet_service.topup(discord_id, 50, reference_id="cli_topup_001")
        print(f"   first : ok={r1.ok} code={r1.code} balance={r1.data.get('balance')}")
        r2 = wallet_service.topup(discord_id, 50, reference_id="cli_topup_001")
        print(f"   second: ok={r2.ok} code={r2.code} balance={r2.data.get('balance')}")
        print("   → expected: second = already_processed, balance tidak berubah")

        _sep("4. TRACKER EXECUTE (coding, -2)")
        r = await tracker.execute(
            discord_id, mode="coding", user_input="Explain Python list comprehension",
            request_id="cli_req_coding_001",
        )
        _print_result(r)

        _sep("5. TRACKER EXECUTE (research, -3)")
        r = await tracker.execute(
            discord_id, mode="research", user_input="Summarize quantum computing basics",
            request_id="cli_req_research_001",
        )
        _print_result(r)

        _sep("6. TRACKER EXECUTE (duplicate request_id)")
        r = await tracker.execute(
            discord_id, mode="coding", user_input="Explain Python list comprehension",
            request_id="cli_req_coding_001",
        )
        print(f"   ok={r.ok} code={r.code}")
        print("   → expected: already_processed, tidak ada AI call baru")

        _sep("7. TRACKER EXECUTE (invalid input — no reserve)")
        r = await tracker.execute(
            discord_id, mode="coding", user_input="   ",
            request_id="cli_req_invalid_001",
        )
        print(f"   ok={r.ok} code={r.code}")
        print(f"   error: {r.error}")
        print("   → expected: invalid_input, balance tidak berubah")

        _sep("8. FINAL BALANCE")
        r = wallet_service.get_balance(discord_id)
        print(f"   balance={r.data['balance']}")

        _sep("9. SESSION STATUS")
        s = session_service.get_or_create_active_session(discord_id, "coding")
        if s.ok:
            print(f"   session_id={s.data['session_id']} mode={s.data['mode']}")

        _sep("10. LEDGER AUDIT")
        a = wallet_service.audit_balance(discord_id)
        print(f"   wallet_balance={a.data['wallet_balance']}")
        print(f"   ledger_sum    ={a.data['ledger_sum']}")
        print(f"   consistent    ={a.data['consistent']}")
        print("   → expected: consistent=True")

        _sep("11. TRANSACTION HISTORY (last 8)")
        h = wallet_service.get_history(discord_id, limit=8)
        if h.ok:
            for tx in h.data["transactions"]:
                sign = "+" if tx["amount"] > 0 else ""
                print(f"   [{tx['type']:10}] {sign}{tx['amount']:5} | {tx['description'][:50]}")

        _sep("SELESAI")
        print("✅ Kalau semua code success/already_processed & consistent=True,")
        print("   Sprint 2 AI layer terverifikasi end-to-end.")

    finally:
        await ai_client.close()


def main():
    use_live = "--live" in sys.argv

    if use_live and not settings.OPENROUTER_API_KEY:
        print("❌ --live butuh OPENROUTER_API_KEY di .env")
        print("   Jalankan tanpa --live untuk mode mock, atau isi API key dulu.")
        sys.exit(1)

    asyncio.run(run_demo(use_live))


if __name__ == "__main__":
    main()