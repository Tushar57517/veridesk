import logging
import time
import redis.asyncio as aioredis
from redis.exceptions import RedisError
import random
from groq import RateLimitError, APIConnectionError, APITimeoutError
from tenacity import (
    Retrying,
    retry_if_exception_type,
    stop_after_attempt,
)
from app.db.repositories import log_event

from app.config import settings

logger = logging.getLogger(__name__)

_redis_client: aioredis.Redis | None = None


def get_redis_client() -> aioredis.Redis:
    global _redis_client
    if _redis_client is None:
        _redis_client = aioredis.from_url(settings.redis_url, decode_responses=True)
    return _redis_client


class RedisCircuitBreaker:
    def __init__(self, name: str, fail_max: int = 3, reset_timeout: int = 30):
        self.name = name
        self.fail_max = fail_max
        self.reset_timeout = reset_timeout
        self._failures_key = f"cb:{name}:failures"
        self._open_until_key = f"cb:{name}:open_until"

    async def is_open(self) -> bool:
        try:
            r = get_redis_client()
            open_until = await r.get(self._open_until_key)
            return bool(open_until and float(open_until) > time.time())
        except RedisError as exc:
            logger.warning("Redis breaker check failed for %s (fail-open): %s", self.name, exc)
            return False

    async def record_success(self) -> None:
        try:
            r = get_redis_client()
            await r.delete(self._failures_key, self._open_until_key)
        except RedisError as exc:
            logger.warning("Redis breaker reset failed for %s: %s", self.name, exc)

    async def record_failure(self) -> None:
        try:
            r = get_redis_client()
            failures = await r.incr(self._failures_key)
            if failures == 1:
                await r.expire(self._failures_key, self.reset_timeout * 2)
            if failures >= self.fail_max:
                open_until = str(time.time() + self.reset_timeout)
                await r.set(self._open_until_key, open_until, ex=self.reset_timeout)
                logger.warning(
                    "Circuit breaker %s OPENED for %ds (failures=%d)",
                    self.name,
                    self.reset_timeout,
                    failures,
                )
        except RedisError as exc:
            logger.warning("Redis breaker record_failure failed for %s: %s", self.name, exc)

def _groq_wait_strategy(retry_state) -> float:
    """Honor Groq's Retry-After header when present; otherwise exponential backoff + jitter."""
    exc = retry_state.outcome.exception() if retry_state.outcome else None
    jitter = random.uniform(0.1, 1.0)

    if isinstance(exc, RateLimitError) and getattr(exc, "response", None) is not None:
        retry_after = exc.response.headers.get("retry-after")
        if retry_after is not None:
            try:
                return min(float(retry_after) + jitter, 60.0)
            except ValueError:
                pass

    attempt = retry_state.attempt_number
    return min((2 ** (attempt - 1)) + jitter, 30.0)


def invoke_llm_with_backoff(
    llm,
    prompt: str,
    *,
    job_id: str | None = None,
    q_id: str | None = None,
    node_name: str = "llm",
    max_attempts: int = 4,
):
    """Invoke a LangChain/Groq LLM with exponential backoff on 429 and transient errors."""
    def _log_retry(retry_state):
        exc = retry_state.outcome.exception() if retry_state.outcome else None
        wait_s = round(retry_state.next_action.sleep, 2) if retry_state.next_action else 0.0
        logger.warning(
            "Groq retry %d/%d on %s (wait=%.2fs): %s",
            retry_state.attempt_number,
            max_attempts,
            node_name,
            wait_s,
            exc,
        )
        if job_id:
            log_event(
                job_id,
                node_name,
                "retried",
                q_id=q_id,
                detail={
                    "reason": type(exc).__name__,
                    "attempt": retry_state.attempt_number,
                    "wait_s": wait_s,
                },
            )

    for attempt in Retrying(
        reraise=True,
        stop=stop_after_attempt(max_attempts),
        retry=retry_if_exception_type((RateLimitError, APIConnectionError, APITimeoutError)),
        wait=_groq_wait_strategy,
        before_sleep=_log_retry,
    ):
        with attempt:
            return llm.invoke(prompt)

pricing_breaker = RedisCircuitBreaker(name="pricing_mcp", fail_max=2, reset_timeout=30)
crm_breaker = RedisCircuitBreaker(name="crm_mcp", fail_max=2, reset_timeout=30)
ticketing_breaker = RedisCircuitBreaker(name="ticketing_mcp", fail_max=3, reset_timeout=20)