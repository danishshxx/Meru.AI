"""
ServiceResult: KONTRAK RESMI Service Layer Meru AI.

Semua method service WAJIB return ServiceResult.
Caller WAJIB cek `result.ok` & `result.code` — JANGAN parse `result.message`.

--- Contract ---
| ok    | code                    | Meaning                                  |
|-------|-------------------------|------------------------------------------|
| True  | "success"               | Operasi berhasil.                        |
| True  | "already_processed"     | Idempotent: sudah pernah diproses.       |
| False | "insufficient_balance"  | Business rule: saldo tidak cukup.        |
| False | "invalid_input"         | Input / state tidak valid.               |
| False | "not_found"             | Entity tidak ditemukan.                  |
| False | "error"                 | Database / internal error.               |

`message` hanya untuk manusia/logging.
"""
from dataclasses import dataclass, field
from typing import Any, Optional


class ServiceCode:
    """Kode resmi ServiceResult.code — pakai ini, bukan literal string."""
    SUCCESS = "success"
    ALREADY_PROCESSED = "already_processed"
    INSUFFICIENT_BALANCE = "insufficient_balance"
    INVALID_INPUT = "invalid_input"
    NOT_FOUND = "not_found"
    ERROR = "error"


@dataclass
class ServiceResult:
    ok: bool
    code: str
    message: str = ""
    data: Optional[dict] = None

    # ---- Constructors ----
    @classmethod
    def success(cls, message: str = "", data: Optional[dict] = None) -> "ServiceResult":
        return cls(ok=True, code=ServiceCode.SUCCESS, message=message, data=data)

    @classmethod
    def already_processed(cls, message: str = "", data: Optional[dict] = None) -> "ServiceResult":
        return cls(ok=True, code=ServiceCode.ALREADY_PROCESSED, message=message, data=data)

    @classmethod
    def insufficient_balance(cls, message: str = "") -> "ServiceResult":
        return cls(ok=False, code=ServiceCode.INSUFFICIENT_BALANCE, message=message)

    @classmethod
    def invalid_input(cls, message: str = "") -> "ServiceResult":
        return cls(ok=False, code=ServiceCode.INVALID_INPUT, message=message)

    @classmethod
    def not_found(cls, message: str = "") -> "ServiceResult":
        return cls(ok=False, code=ServiceCode.NOT_FOUND, message=message)

    @classmethod
    def error(cls, message: str = "") -> "ServiceResult":
        return cls(ok=False, code=ServiceCode.ERROR, message=message)