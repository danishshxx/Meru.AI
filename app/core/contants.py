# ==================== MODES ====================
MODE_CODING = "coding"
MODE_RESEARCH = "research"
MODE_ACADEMIC = "academic"

VALID_MODES = (MODE_CODING, MODE_RESEARCH, MODE_ACADEMIC)
DEFAULT_MODE = MODE_ACADEMIC


# ==================== TRANSACTION TYPES ====================
TX_TOPUP = "TOPUP"
TX_USAGE = "USAGE"
TX_REFUND = "REFUND"
TX_ADJUSTMENT = "ADJUSTMENT"
TX_BONUS = "BONUS"

VALID_TX_TYPES = (TX_TOPUP, TX_USAGE, TX_REFUND, TX_ADJUSTMENT, TX_BONUS)


# ==================== AI REQUEST STATUS ====================
STATUS_RESERVED = "reserved"
STATUS_SUCCESS = "success"
STATUS_FAILED = "failed"
STATUS_REFUNDED = "refunded"

VALID_AI_STATUSES = (STATUS_RESERVED, STATUS_SUCCESS, STATUS_FAILED, STATUS_REFUNDED)


# ==================== CREDIT COST (simulasi v1.1) ====================
CREDIT_COST = {
    MODE_ACADEMIC: 1,
    MODE_CODING: 2,
    MODE_RESEARCH: 3,
}
CREDIT_COST_COMPLEX = 5
CREDIT_COST_HERMES = 8  # placeholder


# ==================== LIMITS ====================
MAX_REQUEST_LENGTH = 4000     # karakter (input validation nanti)
MAX_CONTEXT_MESSAGES = 20     # batas history per session (Sprint 2+)


# ==================== REFERENCE ID PREFIX ====================
REF_PREFIX_TOPUP = "topup"
REF_PREFIX_USAGE = "usage"
REF_PREFIX_REFUND = "refund"
REF_PREFIX_BONUS = "bonus"
REF_PREFIX_ADJUSTMENT = "adjustment"
REF_PREFIX_REQUEST = "req"