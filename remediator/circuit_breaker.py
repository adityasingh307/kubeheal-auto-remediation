import time
from collections import defaultdict


class CircuitBreaker:
    """Prevents infinite auto-healing loops using a sliding retry window and cooldown."""

    def __init__(
        self,
        max_retries: int = 2,
        window_seconds: int = 900,
        cooldown_seconds: int = 60,
    ):
        self.max_retries = max_retries
        self.window_seconds = window_seconds
        self.cooldown_seconds = cooldown_seconds
        self._attempts: dict[str, list[float]] = defaultdict(list)

    # Forget old fixes outside the 15-minute sliding window
    def _prune_old(self, key: str, now: float) -> None:
        cutoff = now - self.window_seconds
        self._attempts[key] = [ts for ts in self._attempts[key] if ts > cutoff]

    def check(self, key: str) -> tuple[str, int]:
        """
        Returns (status, attempt_count):
          - "ALLOW": safe to remediate
          - "COOLDOWN": recently remediated; skip duplicate webhook
          - "OPEN": retry limit reached; escalate to human
        """
        now = time.time()
        self._prune_old(key, now)
        attempts = self._attempts[key]
        # Ignore duplicate alerts for 60s while a fix is already running
        if attempts and (now - attempts[-1]) < self.cooldown_seconds:
            return "COOLDOWN", len(attempts)
        # Stop auto-fixing after 2 retries to prevent infinite restart loops
        if len(attempts) >= self.max_retries:
            return "OPEN", len(attempts)

        return "ALLOW", len(attempts)

    def record(self, key: str) -> int:
        now = time.time()
        self._prune_old(key, now)
        self._attempts[key].append(now)
        return len(self._attempts[key])
