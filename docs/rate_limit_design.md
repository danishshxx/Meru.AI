# Rate Limit — Design (Not Implemented)

**Status:** DESIGN ONLY. Tidak ada kode implementasi di Sprint 2.
**Target implementasi:** Sprint 4 — Security Hardening.

## Tujuan

Mencegah abuse terhadap AI layer yang berdampak ke:
- Biaya OpenRouter (free tier ada limit harian).
- Beban DB (SQLite single-writer).
- Fairness antar user.

## Prinsip

- **Per-user, per-workflow.** Bukan global — supaya user wajar tidak kena block.
- **Fail-open** — kalau rate limiter error, AI request tetap diproses (bukan jadi single point of failure).
- **Observable** — setiap reject di-log dengan `user_id`, `workflow`, `reason`.
- **Not user-punitive** — pesan harus edukatif ("Tunggu X detik"), bukan "Banned".

## Interface (Future)

Tidak diimplementasikan. Signature usulan untuk Sprint 4:

```python
class RateLimiter(Protocol):
    def check(self, user_id: int, workflow: str) -> RateLimitDecision:
        """
        Return decision + remaining quota.
        Tidak boleh raise — return decision terstruktur.
        """
        ...

@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    remaining: int
    retry_after_seconds: int | None
    reason: str | None  # internal