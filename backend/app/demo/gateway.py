"""Mock gateway: purely simulated delay and expiry. No network, no real payment rail."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class MockGateway:
    delay_ms: int
    ttl_ms: int

    def confirm_after(self, now_ms: int) -> int:
        return now_ms + self.delay_ms

    def expires_at(self, now_ms: int) -> int:
        return now_ms + self.ttl_ms


def gateway_from_env() -> MockGateway:
    delay_raw = os.environ.get("DEMO_GATEWAY_DELAY_MS", "").strip()
    ttl_raw = os.environ.get("DEMO_DEPOSIT_TTL_MS", "").strip()
    delay_ms = int(delay_raw) if delay_raw else 250
    ttl_ms = int(ttl_raw) if ttl_raw else 60_000
    return MockGateway(delay_ms=max(delay_ms, 0), ttl_ms=max(ttl_ms, 1))
