import pytest

from app.api.ratelimit import RateLimiter
from app.errors import RateLimited


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_limit_per_user_with_sliding_window() -> None:
    clock = Clock()
    limiter = RateLimiter(3, clock)
    for _ in range(3):
        limiter.check("alice")
    with pytest.raises(RateLimited) as exc:
        limiter.check("alice")
    assert exc.value.headers == {"Retry-After": "60"}
    limiter.check("bob")  # other users are unaffected

    clock.now = 30
    with pytest.raises(RateLimited) as exc:
        limiter.check("alice")
    assert exc.value.headers == {"Retry-After": "30"}
    clock.now = 60.1  # the first three hits have left the window
    limiter.check("alice")


def test_zero_disables() -> None:
    limiter = RateLimiter(0)
    for _ in range(1000):
        limiter.check("alice")
