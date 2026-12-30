"""Sliding-window per-provider telemetry store (live P90 override + gatekeeper quality fail rate)."""

from __future__ import annotations

import json
import math
from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


@dataclass
class TelemetrySample:
    timestamp: str
    provider_id: str
    latency_ms: float | None = None
    transport_ok: bool | None = None
    gatekeeper_passed: bool | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ProviderTelemetryStats:
    provider_id: str
    latency_samples: int
    live_p50_latency_ms: float | None
    live_p90_latency_ms: float | None
    transport_samples: int
    transport_error_rate: float | None
    quality_samples: int
    gatekeeper_fail_rate: float | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil(len(ordered) * p) - 1))
    return round(ordered[idx], 3)


class ProviderTelemetryStore:
    """
    Lightweight local sliding-window telemetry for multi-provider routing.
    - Tracks recent transport latencies (to override stale static P90 in providers.yaml).
    - Tracks gatekeeper pass/fail outcomes per provider (to trip quality circuit breaker on hallucinations/schema drift).
    - Optionally persists to JSONL so telemetry survives across CLI invocations.
    """

    def __init__(
        self,
        window_size: int = 20,
        min_latency_samples: int = 3,
        min_quality_samples: int = 3,
        max_gatekeeper_fail_rate: float = 0.40,
        path: str | Path | None = None,
    ) -> None:
        self.window_size = max(1, int(window_size))
        self.min_latency_samples = max(1, int(min_latency_samples))
        self.min_quality_samples = max(1, int(min_quality_samples))
        self.max_gatekeeper_fail_rate = float(max_gatekeeper_fail_rate)
        self.path = Path(path) if path is not None else None
        self._latencies: dict[str, deque[float]] = {}
        self._transports: dict[str, deque[bool]] = {}
        self._qualities: dict[str, deque[bool]] = {}
        if self.path is not None and self.path.exists():
            self._load_jsonl()

    def _load_jsonl(self) -> None:
        assert self.path is not None
        for raw_line in self.path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            pid = rec.get("provider_id")
            if not pid:
                continue
            self._ingest_memory(
                provider_id=str(pid),
                latency_ms=rec.get("latency_ms"),
                transport_ok=rec.get("transport_ok"),
                gatekeeper_passed=rec.get("gatekeeper_passed"),
            )

    def _ingest_memory(
        self,
        provider_id: str,
        latency_ms: float | None = None,
        transport_ok: bool | None = None,
        gatekeeper_passed: bool | None = None,
    ) -> None:
        if latency_ms is not None:
            buf = self._latencies.setdefault(provider_id, deque(maxlen=self.window_size))
            buf.append(float(latency_ms))
        if transport_ok is not None:
            tbuf = self._transports.setdefault(provider_id, deque(maxlen=self.window_size))
            tbuf.append(bool(transport_ok))
        if gatekeeper_passed is not None:
            qbuf = self._qualities.setdefault(provider_id, deque(maxlen=self.window_size))
            qbuf.append(bool(gatekeeper_passed))

    def _persist(self, sample: TelemetrySample) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(sample.to_dict(), ensure_ascii=False) + "\n")

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")

    def record_transport(
        self,
        provider_id: str,
        latency_ms: float,
        ok: bool,
        error: str | None = None,
    ) -> None:
        self._ingest_memory(provider_id, latency_ms=latency_ms, transport_ok=ok)
        self._persist(
            TelemetrySample(
                timestamp=self._now_iso(),
                provider_id=provider_id,
                latency_ms=round(float(latency_ms), 3),
                transport_ok=ok,
                error=error,
            )
        )

    def record_quality(self, provider_id: str, gatekeeper_passed: bool) -> None:
        self._ingest_memory(provider_id, gatekeeper_passed=gatekeeper_passed)
        self._persist(
            TelemetrySample(
                timestamp=self._now_iso(),
                provider_id=provider_id,
                gatekeeper_passed=gatekeeper_passed,
            )
        )

    def get_stats(self, provider_id: str) -> ProviderTelemetryStats:
        lats = list(self._latencies.get(provider_id, ()))
        trans = list(self._transports.get(provider_id, ()))
        quals = list(self._qualities.get(provider_id, ()))

        live_p50 = _percentile(lats, 0.50) if len(lats) >= self.min_latency_samples else None
        live_p90 = _percentile(lats, 0.90) if len(lats) >= self.min_latency_samples else None
        err_rate = round(sum(1 for ok in trans if not ok) / len(trans), 4) if trans else None
        gk_fail_rate = (
            round(sum(1 for ok in quals if not ok) / len(quals), 4)
            if len(quals) >= self.min_quality_samples
            else None
        )
        return ProviderTelemetryStats(
            provider_id=provider_id,
            latency_samples=len(lats),
            live_p50_latency_ms=live_p50,
            live_p90_latency_ms=live_p90,
            transport_samples=len(trans),
            transport_error_rate=err_rate,
            quality_samples=len(quals),
            gatekeeper_fail_rate=gk_fail_rate,
        )

    def is_quality_degraded(self, provider_id: str) -> tuple[bool, float | None]:
        stats = self.get_stats(provider_id)
        if stats.gatekeeper_fail_rate is not None and stats.gatekeeper_fail_rate > self.max_gatekeeper_fail_rate:
            return True, stats.gatekeeper_fail_rate
        return False, stats.gatekeeper_fail_rate
