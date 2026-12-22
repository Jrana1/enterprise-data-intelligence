import pytest

from app.api.rate_limit import RateLimitExceededError, UserRateLimiter


def test_requests_per_window_are_limited_per_user(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [100.0]
    monkeypatch.setattr("app.api.rate_limit.time.monotonic", lambda: clock[0])
    limiter = UserRateLimiter(requests_per_minute=2, max_concurrent=5)

    limiter.acquire("alice").release()
    limiter.acquire("alice").release()
    with pytest.raises(RateLimitExceededError) as exc:
        limiter.acquire("alice")
    limiter.acquire("bob").release()

    assert exc.value.retry_after_seconds == 60
    clock[0] += 60
    limiter.acquire("alice").release()


def test_concurrent_requests_are_limited_and_leases_expire(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [100.0]
    monkeypatch.setattr("app.api.rate_limit.time.monotonic", lambda: clock[0])
    limiter = UserRateLimiter(requests_per_minute=100, max_concurrent=1, lease_seconds=600)

    lease = limiter.acquire("alice")
    with pytest.raises(RateLimitExceededError):
        limiter.acquire("alice")
    lease.release()
    lease.release()  # idempotent
    limiter.acquire("alice")  # never released, e.g. the client vanished before streaming

    with pytest.raises(RateLimitExceededError):
        limiter.acquire("alice")
    clock[0] += 601
    limiter.acquire("alice").release()
