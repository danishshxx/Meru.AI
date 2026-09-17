"""
ServiceResult: standardized return type untuk semua service method.

Tujuan: membedakan dengan jelas antara:
- success       : operasi berhasil
- already_processed : idempotency (bukan error!)
- insufficient_balance : business rule violation
- not_found     : resource tidak ada
- invalid_input : input tidak valid
- error         : error tak terduga (DB failure, dll)
"""
from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class ServiceResult:
    ok: bool
    code: str
    message: str = ""
    data: Optional[Any] = None

    # ---- Convenience constructors ----
    @classmethod
    def success(cls, message: str = "", data: Any = None) -> "ServiceResult":
        return cls(ok=True, code="success", message=message, data=data)

    @classmethod
    def already_processed(cls, message: str = "Already processed.", data: Any = None) -> "ServiceResult":
        # PENTING: idempotency = sukses dari sisi caller
        return cls(ok=True, code="already_processed", message=message, data=data)

    @classmethod
    def insufficient_balance(cls, message: str = "Insufficient balance.") -> "ServiceResult":
        return cls(ok=False, code="insufficient_balance", message=message)

    @classmethod
    def not_found(cls, message: str = "Not found.") -> "ServiceResult":
        return cls(ok=False, code="not_found", message=message)

    @classmethod
    def invalid_input(cls, message: str = "Invalid input.") -> "ServiceResult":
        return cls(ok=False, code="invalid_input", message=message)

    @classmethod
    def error(cls, message: str = "Unexpected error.") -> "ServiceResult":
        return cls(ok=False, code="error", message=message)