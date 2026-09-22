"""
Unit tests untuk OpenRouterClient.
Semua pakai httpx.MockTransport — TIDAK ada live network call.
"""
import asyncio
import json as jsonlib

import httpx
import pytest

from app.ai.base import (
    AIAuthenticationError,
    AIInvalidResponseError,
    AIProviderError,
    AIRateLimitError,
    AIResponse,
    AITimeoutError,
)
from app.ai.client import OpenRouterClient
from app.core.config import settings

# API key khusus test — string unik untuk deteksi leakage
TEST_KEY = "sk-or-v1-THIS-IS-A-TEST-KEY-DO-NOT-LEAK"


# ============================================================
# HELPERS
# ============================================================
def _make_transport(handler):
    """Bungkus handler jadi httpx.MockTransport."""
    return httpx.MockTransport(handler)


def _ok_payload(content="Hello from AI", model="qwen/qwen3-coder", req_id="gen-abc123"):
    """Payload sukses standar."""
    return {
        "id": req_id,
        "model": model,
        "choices": [
            {"index": 0, "message": {"role": "assistant", "content": content}}
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30},
    }


@pytest.fixture
def client_factory(monkeypatch):
    """
    Factory: bikin OpenRouterClient dengan transport mocked.
    Semua client ditutup setelah test.
    """
    created: list[OpenRouterClient] = []

    def _factory(handler, api_key=TEST_KEY):
        monkeypatch.setattr(settings, "OPENROUTER_API_KEY", api_key, raising=False)
        transport = _make_transport(handler)
        c = OpenRouterClient(api_key=api_key, transport=transport)
        created.append(c)
        return c

    yield _factory

    for c in created:
        try:
            asyncio.run(c.close())
        except Exception:
            pass


# ============================================================
# INIT / CONFIG
# ============================================================
def test_missing_api_key(monkeypatch):
    """Tanpa API key → AIAuthenticationError, TIDAK ada network call."""
    monkeypatch.setattr(settings, "OPENROUTER_API_KEY", "", raising=False)
    with pytest.raises(AIAuthenticationError):
        OpenRouterClient(api_key="")


def test_shared_client_reused(client_factory):
    """AsyncClient dibuat sekali, bukan per request."""
    def handler(request):
        return httpx.Response(200, json=_ok_payload())

    client = client_factory(handler)
    first_id = id(client._client)
    asyncio.run(client.generate("sys", "user", "model"))
    asyncio.run(client.generate("sys", "user", "model"))
    assert id(client._client) == first_id


def test_default_max_tokens_from_settings(client_factory, monkeypatch):
    """max_output_tokens None → ambil dari settings."""
    captured = {}

    def handler(request):
        captured["body"] = jsonlib.loads(request.content)
        return httpx.Response(200, json=_ok_payload())

    monkeypatch.setattr(settings, "MERU_AI_MAX_OUTPUT_TOKENS", 999, raising=False)
    client = client_factory(handler)
    asyncio.run(client.generate("sys", "user", "model"))
    assert captured["body"]["max_tokens"] == 999


def test_default_temperature_from_settings(client_factory, monkeypatch):
    """temperature None → ambil dari settings."""
    captured = {}

    def handler(request):
        captured["body"] = jsonlib.loads(request.content)
        return httpx.Response(200, json=_ok_payload())

    monkeypatch.setattr(settings, "MERU_AI_TEMPERATURE", 0.42, raising=False)
    client = client_factory(handler)
    asyncio.run(client.generate("sys", "user", "model"))
    assert captured["body"]["temperature"] == 0.42


def test_explicit_overrides_defaults(client_factory, monkeypatch):
    """Argumen eksplisit override settings."""
    captured = {}

    def handler(request):
        captured["body"] = jsonlib.loads(request.content)
        return httpx.Response(200, json=_ok_payload())

    monkeypatch.setattr(settings, "MERU_AI_MAX_OUTPUT_TOKENS", 999, raising=False)
    monkeypatch.setattr(settings, "MERU_AI_TEMPERATURE", 0.42, raising=False)
    client = client_factory(handler)
    asyncio.run(client.generate("sys", "user", "model", max_output_tokens=50, temperature=0.1))
    assert captured["body"]["max_tokens"] == 50
    assert captured["body"]["temperature"] == 0.1


# ============================================================
# SUCCESS PATH
# ============================================================
def test_successful_response(client_factory):
    def handler(request):
        return httpx.Response(200, json=_ok_payload(content="Hi there"))

    client = client_factory(handler)
    r = asyncio.run(client.generate("sys", "user", "qwen/qwen3-coder"))
    assert isinstance(r, AIResponse)
    assert r.content == "Hi there"


def test_token_usage_parsing(client_factory):
    def handler(request):
        return httpx.Response(200, json=_ok_payload())

    client = client_factory(handler)
    r = asyncio.run(client.generate("sys", "user", "model"))
    assert r.input_tokens == 10
    assert r.output_tokens == 20
    assert r.total_tokens == 30


def test_token_usage_missing(client_factory):
    """Response tanpa usage → token 0, tetap sukses."""
    payload = _ok_payload()
    del payload["usage"]

    def handler(request):
        return httpx.Response(200, json=payload)

    client = client_factory(handler)
    r = asyncio.run(client.generate("sys", "user", "model"))
    assert r.input_tokens == 0
    assert r.output_tokens == 0
    assert r.total_tokens == 0


def test_actual_model_parsing(client_factory):
    """Model aktual dari response (bukan dari request)."""
    payload = _ok_payload(model="actual-model-xyz")

    def handler(request):
        return httpx.Response(200, json=payload)

    client = client_factory(handler)
    r = asyncio.run(client.generate("sys", "user", "requested-model"))
    assert r.model == "actual-model-xyz"


def test_provider_request_id_parsing(client_factory):
    payload = _ok_payload(req_id="gen-77777")

    def handler(request):
        return httpx.Response(200, json=payload)

    client = client_factory(handler)
    r = asyncio.run(client.generate("sys", "user", "model"))
    assert r.provider_request_id == "gen-77777"


def test_latency_measured(client_factory):
    def handler(request):
        return httpx.Response(200, json=_ok_payload())

    client = client_factory(handler)
    r = asyncio.run(client.generate("sys", "user", "model"))
    assert r.latency_ms >= 0


# ============================================================
# ERROR PATHS
# ============================================================
def test_timeout(client_factory):
    def handler(request):
        raise httpx.ReadTimeout("simulated timeout")

    client = client_factory(handler)
    with pytest.raises(AITimeoutError):
        asyncio.run(client.generate("sys", "user", "model"))


def test_network_error(client_factory):
    def handler(request):
        raise httpx.ConnectError("simulated DNS failure")

    client = client_factory(handler)
    with pytest.raises(AIProviderError):
        asyncio.run(client.generate("sys", "user", "model"))


def test_rate_limit_429(client_factory):
    def handler(request):
        return httpx.Response(429, json={"error": "rate limited"})

    client = client_factory(handler)
    with pytest.raises(AIRateLimitError):
        asyncio.run(client.generate("sys", "user", "model"))


def test_auth_error_401(client_factory):
    def handler(request):
        return httpx.Response(401, json={"error": "unauthorized"})

    client = client_factory(handler)
    with pytest.raises(AIAuthenticationError):
        asyncio.run(client.generate("sys", "user", "model"))


def test_auth_error_403(client_factory):
    def handler(request):
        return httpx.Response(403, json={"error": "forbidden"})

    client = client_factory(handler)
    with pytest.raises(AIAuthenticationError):
        asyncio.run(client.generate("sys", "user", "model"))


def test_server_error_500(client_factory):
    def handler(request):
        return httpx.Response(500, json={"error": "internal"})

    client = client_factory(handler)
    with pytest.raises(AIProviderError):
        asyncio.run(client.generate("sys", "user", "model"))


def test_server_error_503(client_factory):
    def handler(request):
        return httpx.Response(503, json={"error": "unavailable"})

    client = client_factory(handler)
    with pytest.raises(AIProviderError):
        asyncio.run(client.generate("sys", "user", "model"))


def test_generic_4xx_404(client_factory):
    def handler(request):
        return httpx.Response(404, json={"error": "not found"})

    client = client_factory(handler)
    with pytest.raises(AIProviderError):
        asyncio.run(client.generate("sys", "user", "model"))


def test_invalid_json(client_factory):
    def handler(request):
        return httpx.Response(200, content=b"not valid json {{{")

    client = client_factory(handler)
    with pytest.raises(AIInvalidResponseError):
        asyncio.run(client.generate("sys", "user", "model"))


def test_missing_choices(client_factory):
    payload = {"id": "x", "model": "m"}  # no choices

    def handler(request):
        return httpx.Response(200, json=payload)

    client = client_factory(handler)
    with pytest.raises(AIInvalidResponseError):
        asyncio.run(client.generate("sys", "user", "model"))


def test_choices_not_list(client_factory):
    payload = {"choices": "not-a-list"}

    def handler(request):
        return httpx.Response(200, json=payload)

    client = client_factory(handler)
    with pytest.raises(AIInvalidResponseError):
        asyncio.run(client.generate("sys", "user", "model"))


def test_missing_message(client_factory):
    payload = {"choices": [{"index": 0}]}  # no message

    def handler(request):
        return httpx.Response(200, json=payload)

    client = client_factory(handler)
    with pytest.raises(AIInvalidResponseError):
        asyncio.run(client.generate("sys", "user", "model"))


def test_empty_content(client_factory):
    payload = _ok_payload(content="")

    def handler(request):
        return httpx.Response(200, json=payload)

    client = client_factory(handler)
    with pytest.raises(AIInvalidResponseError):
        asyncio.run(client.generate("sys", "user", "model"))


def test_whitespace_content(client_factory):
    payload = _ok_payload(content="   \n\t  ")

    def handler(request):
        return httpx.Response(200, json=payload)

    client = client_factory(handler)
    with pytest.raises(AIInvalidResponseError):
        asyncio.run(client.generate("sys", "user", "model"))


def test_content_not_string(client_factory):
    payload = {
        "choices": [{"message": {"role": "assistant", "content": 12345}}],
    }

    def handler(request):
        return httpx.Response(200, json=payload)

    client = client_factory(handler)
    with pytest.raises(AIInvalidResponseError):
        asyncio.run(client.generate("sys", "user", "model"))


# ============================================================
# INPUT VALIDATION (adapter hanya cek basic presence)
# ============================================================
def test_empty_system_prompt(client_factory):
    def handler(request):
        return httpx.Response(200, json=_ok_payload())

    client = client_factory(handler)
    with pytest.raises(AIProviderError):
        asyncio.run(client.generate("", "user", "model"))


def test_empty_user_prompt(client_factory):
    def handler(request):
        return httpx.Response(200, json=_ok_payload())

    client = client_factory(handler)
    with pytest.raises(AIProviderError):
        asyncio.run(client.generate("sys", "", "model"))


def test_empty_model(client_factory):
    def handler(request):
        return httpx.Response(200, json=_ok_payload())

    client = client_factory(handler)
    with pytest.raises(AIProviderError):
        asyncio.run(client.generate("sys", "user", ""))


# ============================================================
# SECURITY — API KEY LEAKAGE
# ============================================================
def test_api_key_not_in_logs(client_factory, caplog):
    """Pastikan TEST_KEY tidak muncul di log (init + success)."""
    def handler(request):
        return httpx.Response(200, json=_ok_payload())

    with caplog.at_level("DEBUG"):
        client = client_factory(handler)
        asyncio.run(client.generate("sys", "user", "model"))

    full_log = "\n".join(rec.getMessage() for rec in caplog.records)
    assert TEST_KEY not in full_log
    assert "Bearer" not in full_log


def test_api_key_not_in_auth_exception(client_factory, caplog):
    """
    401 response bisa berisi hint key di body. Pastikan body TIDAK
    diteruskan ke exception message.
    """
    def handler(request):
        # Body SENGAJA mengandung key — untuk verify tidak bocor
        return httpx.Response(
            401,
            json={"error": f"Invalid key: {TEST_KEY}"},
        )

    with caplog.at_level("DEBUG"):
        client = client_factory(handler)
        with pytest.raises(AIAuthenticationError) as exc_info:
            asyncio.run(client.generate("sys", "user", "model"))

    # Exception message tidak boleh ada key
    assert TEST_KEY not in str(exc_info.value)

    # Log juga tidak boleh ada key
    full_log = "\n".join(rec.getMessage() for rec in caplog.records)
    assert TEST_KEY not in full_log


def test_api_key_not_in_server_error(client_factory, caplog):
    """5xx response tidak bocorkan key via log atau exception."""
    def handler(request):
        return httpx.Response(500, json={"error": f"crash {TEST_KEY}"})

    with caplog.at_level("DEBUG"):
        client = client_factory(handler)
        with pytest.raises(AIProviderError) as exc_info:
            asyncio.run(client.generate("sys", "user", "model"))

    assert TEST_KEY not in str(exc_info.value)
    full_log = "\n".join(rec.getMessage() for rec in caplog.records)
    assert TEST_KEY not in full_log


# ============================================================
# LIFECYCLE
# ============================================================
def test_close_idempotent(client_factory):
    """close() bisa dipanggil berkali-kali tanpa error."""
    def handler(request):
        return httpx.Response(200, json=_ok_payload())

    client = client_factory(handler)
    asyncio.run(client.close())
    asyncio.run(client.close())  # second call harus aman