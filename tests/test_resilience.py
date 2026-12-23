import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import fakeredis.aioredis
import httpx
import pytest
from groq import RateLimitError
from redis.exceptions import RedisError

from app.graph.nodes.pipeline import _with_breaker
from app.utils.resilience import RedisCircuitBreaker, invoke_llm_with_backoff


def _make_rate_limit_error(retry_after: str | None = None) -> RateLimitError:
    headers = {"retry-after": retry_after} if retry_after is not None else {}
    req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    resp = httpx.Response(status_code=429, headers=headers, request=req)
    return RateLimitError("Rate limit exceeded", response=resp, body=None)


# ============================================================================
# 1. Groq 429 Exponential Backoff Tests
# ============================================================================

def test_llm_succeeds_first_try():
    llm = MagicMock()
    llm.invoke.return_value = SimpleNamespace(content="OK")

    with patch("time.sleep") as mock_sleep, patch("app.utils.resilience.log_event") as mock_log:
        res = invoke_llm_with_backoff(llm, "hello", job_id="j1", node_name="drafter")

    assert res.content == "OK"
    assert llm.invoke.call_count == 1
    mock_sleep.assert_not_called()
    mock_log.assert_not_called()


def test_llm_recovers_after_429s_and_logs():
    llm = MagicMock()
    llm.invoke.side_effect = [
        _make_rate_limit_error(),
        _make_rate_limit_error(),
        SimpleNamespace(content="recovered"),
    ]

    with patch("time.sleep") as mock_sleep, patch("app.utils.resilience.log_event") as mock_log:
        res = invoke_llm_with_backoff(
            llm, "prompt", job_id="j1", q_id="Q01", node_name="drafter"
        )

    assert res.content == "recovered"
    assert llm.invoke.call_count == 3
    assert mock_sleep.call_count == 2
    assert mock_log.call_count == 2
    assert mock_log.call_args_list[0].args[:3] == ("j1", "drafter", "retried")
    assert mock_log.call_args_list[0].kwargs["q_id"] == "Q01"


def test_llm_honors_retry_after_header():
    llm = MagicMock()
    llm.invoke.side_effect = [
        _make_rate_limit_error(retry_after="5"),
        SimpleNamespace(content="done"),
    ]

    with patch("time.sleep") as mock_sleep:
        invoke_llm_with_backoff(llm, "prompt")

    slept = mock_sleep.call_args.args[0]
    assert 5.1 <= slept <= 6.0


def test_llm_exponential_backoff_without_header():
    llm = MagicMock()
    llm.invoke.side_effect = [
        _make_rate_limit_error(),
        _make_rate_limit_error(),
        _make_rate_limit_error(),
        SimpleNamespace(content="done"),
    ]

    with patch("time.sleep") as mock_sleep:
        invoke_llm_with_backoff(llm, "prompt", max_attempts=4)

    sleeps = [call.args[0] for call in mock_sleep.call_args_list]
    assert 1.1 <= sleeps[0] <= 2.0   # 2^0 + jitter
    assert 2.1 <= sleeps[1] <= 3.0   # 2^1 + jitter
    assert 4.1 <= sleeps[2] <= 5.0   # 2^2 + jitter


def test_llm_exhausts_max_attempts_and_reraises():
    llm = MagicMock()
    llm.invoke.side_effect = _make_rate_limit_error()

    with patch("time.sleep"), pytest.raises(RateLimitError):
        invoke_llm_with_backoff(llm, "prompt", max_attempts=4)

    assert llm.invoke.call_count == 4


def test_llm_does_not_retry_non_retryable_error():
    llm = MagicMock()
    llm.invoke.side_effect = ValueError("bad request")

    with patch("time.sleep") as mock_sleep, pytest.raises(ValueError):
        invoke_llm_with_backoff(llm, "prompt")

    assert llm.invoke.call_count == 1
    mock_sleep.assert_not_called()


# ============================================================================
# 2. Redis Circuit Breaker Tests
# ============================================================================

@pytest.fixture
def fake_redis():
    client = fakeredis.aioredis.FakeRedis(decode_responses=True)
    with patch("app.utils.resilience.get_redis_client", return_value=client):
        yield client


@pytest.mark.asyncio
async def test_breaker_closed_normal_flow(fake_redis):
    breaker = RedisCircuitBreaker("pricing_mcp", fail_max=2, reset_timeout=30)
    fn = AsyncMock(return_value={"ok": True})

    res = await _with_breaker(breaker, fn)

    assert res == {"ok": True}
    assert await breaker.is_open() is False
    assert await fake_redis.keys("cb:*") == []


@pytest.mark.asyncio
async def test_breaker_opens_after_fail_max_and_fails_fast(fake_redis):
    breaker = RedisCircuitBreaker("pricing_mcp", fail_max=2, reset_timeout=30)
    failing_fn = AsyncMock(side_effect=RuntimeError("mcp down"))

    for _ in range(2):
        with pytest.raises(RuntimeError, match="mcp down"):
            await _with_breaker(breaker, failing_fn)

    assert await breaker.is_open() is True
    assert await fake_redis.get("cb:pricing_mcp:failures") == "2"

    # Next call must fail fast without invoking the MCP function
    with pytest.raises(RuntimeError, match="Circuit breaker pricing_mcp is open"):
        await _with_breaker(breaker, failing_fn)

    assert failing_fn.call_count == 2


@pytest.mark.asyncio
async def test_breaker_recovers_after_cooldown(fake_redis):
    breaker = RedisCircuitBreaker("pricing_mcp", fail_max=2, reset_timeout=30)
    failing_fn = AsyncMock(side_effect=RuntimeError("mcp down"))

    for _ in range(2):
        with pytest.raises(RuntimeError):
            await _with_breaker(breaker, failing_fn)

    # Simulate cooldown expiry
    await fake_redis.set("cb:pricing_mcp:open_until", str(time.time() - 1))

    ok_fn = AsyncMock(return_value="recovered")
    res = await _with_breaker(breaker, ok_fn)

    assert res == "recovered"
    assert await breaker.is_open() is False
    assert await fake_redis.keys("cb:*") == []


@pytest.mark.asyncio
async def test_breaker_fails_open_when_redis_is_down():
    breaker = RedisCircuitBreaker("crm_mcp", fail_max=2, reset_timeout=30)
    broken_redis = MagicMock()
    broken_redis.get = AsyncMock(side_effect=RedisError("connection refused"))

    with patch("app.utils.resilience.get_redis_client", return_value=broken_redis):
        assert await breaker.is_open() is False


@pytest.mark.asyncio
async def test_breaker_state_shared_across_instances(fake_redis):
    worker_a = RedisCircuitBreaker("crm_mcp", fail_max=2, reset_timeout=30)
    worker_b = RedisCircuitBreaker("crm_mcp", fail_max=2, reset_timeout=30)

    await worker_a.record_failure()
    await worker_a.record_failure()

    assert await worker_b.is_open() is True