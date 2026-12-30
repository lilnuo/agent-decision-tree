"""Deterministic LLM Gateway Router: Hard Gates -> Cache-Aware Effective Cost -> Failover & Circuit Breaker."""

from __future__ import annotations

import asyncio
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from adt.gateway.telemetry import ProviderTelemetryStore
from adt.utils.yaml_loader import load_yaml_file


@dataclass
class ProviderProfile:
    id: str
    vendor: str
    model: str
    base_url: str
    tiers: list[str]
    price_input_per_1m: float
    price_cached_read_per_1m: float
    price_output_per_1m: float
    p90_latency_ms: float
    quantization: str = "unknown"
    region: str = "unknown"
    p50_latency_ms: float | None = None
    ttft_ms: float | None = None
    context_window: int = 128000
    supports_json_mode: bool = True
    api_key_env: str = "ADT_API_KEY"
    enabled: bool = True

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "ProviderProfile":
        return cls(
            id=str(raw["id"]),
            vendor=str(raw.get("vendor", raw["id"])),
            model=str(raw["model"]),
            base_url=str(raw.get("base_url", "https://api.openai.com/v1")).rstrip("/"),
            tiers=[str(t) for t in raw.get("tiers", ["strong"])],
            price_input_per_1m=float(raw["price_input_per_1m"]),
            price_cached_read_per_1m=float(
                raw.get("price_cached_read_per_1m", raw["price_input_per_1m"])
            ),
            price_output_per_1m=float(raw["price_output_per_1m"]),
            p90_latency_ms=float(raw["p90_latency_ms"]),
            quantization=str(raw.get("quantization", "unknown")).lower(),
            region=str(raw.get("region", "unknown")).lower(),
            p50_latency_ms=float(raw["p50_latency_ms"]) if raw.get("p50_latency_ms") is not None else None,
            ttft_ms=float(raw["ttft_ms"]) if raw.get("ttft_ms") is not None else None,
            context_window=int(raw.get("context_window", 128000)),
            supports_json_mode=bool(raw.get("supports_json_mode", True)),
            api_key_env=str(raw.get("api_key_env", "ADT_API_KEY")),
            enabled=bool(raw.get("enabled", True)),
        )


@dataclass
class RoutingPolicy:
    name: str
    max_p90_latency_ms: float | None = 2000.0
    max_ttft_ms: float | None = None
    require_declared_quantization: bool = True
    allowed_quantizations: list[str] = field(default_factory=lambda: ["bf16", "fp16", "fp8"])
    require_declared_region: bool = True
    allowed_regions: list[str] | None = None
    require_json_mode: bool = True
    min_context_window: int = 32000
    tie_breaker_cost_pct: float = 5.0
    allow_failover: bool = True

    @classmethod
    def from_dict(cls, name: str, raw: dict[str, Any]) -> "RoutingPolicy":
        allowed_regions = raw.get("allowed_regions")
        return cls(
            name=name,
            max_p90_latency_ms=(
                float(raw["max_p90_latency_ms"]) if raw.get("max_p90_latency_ms") is not None else None
            ),
            max_ttft_ms=float(raw["max_ttft_ms"]) if raw.get("max_ttft_ms") is not None else None,
            require_declared_quantization=bool(raw.get("require_declared_quantization", True)),
            allowed_quantizations=[str(q).lower() for q in raw.get("allowed_quantizations", ["bf16", "fp16", "fp8"])],
            require_declared_region=bool(raw.get("require_declared_region", True)),
            allowed_regions=[str(r).lower() for r in allowed_regions] if allowed_regions else None,
            require_json_mode=bool(raw.get("require_json_mode", True)),
            min_context_window=int(raw.get("min_context_window", 32000)),
            tie_breaker_cost_pct=float(raw.get("tie_breaker_cost_pct", 5.0)),
            allow_failover=bool(raw.get("allow_failover", True)),
        )


@dataclass
class RoutingRequest:
    tier: str = "strong"
    policy_name: str | None = None
    estimated_input_tokens: int = 4000
    estimated_output_tokens: int = 1000
    expected_cache_hit_rate: float = 0.0
    require_json_mode: bool = True
    min_context_window: int | None = None
    sticky_provider_id: str | None = None
    cache_shared_across_providers: bool = False


@dataclass
class CandidateEvaluation:
    provider_id: str
    vendor: str
    model: str
    passed_hard_gates: bool
    reject_reasons: list[str]
    nominal_input_price_per_1m: float
    effective_cache_hit_rate: float
    effective_cost_usd: float
    effective_cost_per_1m: float
    p90_latency_ms: float
    ttft_ms: float | None
    quantization: str
    region: str
    circuit_state: str  # "closed" | "open"
    p90_source: str = "static_config"  # "static_config" | "live_telemetry"
    live_gatekeeper_fail_rate: float | None = None


@dataclass
class RouteAttempt:
    attempt_index: int
    provider_id: str
    model: str
    status: str  # "ok" | "failed"
    latency_ms: float
    error: str | None = None
    prompt_tokens: int | None = None
    cached_tokens: int | None = None
    completion_tokens: int | None = None
    actual_cost_usd: float | None = None


@dataclass
class GatewayDecisionTrace:
    strategy: str  # "gated_effective_cost" | "naive_cheapest"
    tier: str
    policy_name: str
    estimated_input_tokens: int
    estimated_output_tokens: int
    expected_cache_hit_rate: float
    sticky_provider_id: str | None = None
    evaluated_candidates: list[CandidateEvaluation] = field(default_factory=list)
    ranked_failover_chain: list[str] = field(default_factory=list)
    selected_provider_id: str | None = None
    final_provider_id: str | None = None
    attempts: list[RouteAttempt] = field(default_factory=list)
    failover_count: int = 0
    recovered_via_failover: bool = False
    decision_latency_ms: float = 0.0
    total_attempt_latency_ms: float = 0.0
    actual_cost_usd: float | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def compute_effective_cost_usd(
    provider: ProviderProfile,
    input_tokens: int,
    output_tokens: int,
    cache_hit_rate: float,
) -> tuple[float, float]:
    """
    Compute effective request cost in USD and blended USD per 1M total tokens:
      C_eff = (T_in*(1-r)*P_in + T_in*r*P_cache + T_out*P_out) / 1e6
    """
    r = min(1.0, max(0.0, float(cache_hit_rate)))
    t_in = max(0, int(input_tokens))
    t_out = max(0, int(output_tokens))
    cost_usd = (
        t_in * (1.0 - r) * provider.price_input_per_1m
        + t_in * r * provider.price_cached_read_per_1m
        + t_out * provider.price_output_per_1m
    ) / 1_000_000.0
    total_tokens = t_in + t_out
    per_1m = (cost_usd * 1_000_000.0 / total_tokens) if total_tokens > 0 else provider.price_input_per_1m
    return round(cost_usd, 8), round(per_1m, 6)


def compute_actual_cost_usd(
    provider: ProviderProfile,
    prompt_tokens: int | None,
    cached_tokens: int | None,
    completion_tokens: int | None,
) -> float | None:
    """Compute exact actual cost in USD when token breakdown is known; returns None if unavailable."""
    if prompt_tokens is None and completion_tokens is None:
        return None
    p_tok = max(0, int(prompt_tokens or 0))
    c_tok = min(p_tok, max(0, int(cached_tokens or 0)))
    uncached = max(0, p_tok - c_tok)
    comp = max(0, int(completion_tokens or 0))
    cost = (
        uncached * provider.price_input_per_1m
        + c_tok * provider.price_cached_read_per_1m
        + comp * provider.price_output_per_1m
    ) / 1_000_000.0
    return round(cost, 8)


class CircuitBreaker:
    """In-memory per-provider circuit breaker with deterministic clock support."""

    def __init__(
        self,
        failure_threshold: int = 2,
        cooldown_seconds: float = 60.0,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.failure_threshold = max(1, int(failure_threshold))
        self.cooldown_seconds = max(0.0, float(cooldown_seconds))
        self._clock = clock or time.monotonic
        self._failures: dict[str, int] = {}
        self._open_until: dict[str, float] = {}
        self._last_error: dict[str, str] = {}

    def is_open(self, provider_id: str, now: float | None = None) -> bool:
        t = self._clock() if now is None else now
        until = self._open_until.get(provider_id)
        if until is None:
            return False
        if t >= until:
            # Cooldown expired -> half-open/closed reset
            self._open_until.pop(provider_id, None)
            self._failures[provider_id] = 0
            return False
        return True

    def remaining_cooldown_s(self, provider_id: str, now: float | None = None) -> float:
        t = self._clock() if now is None else now
        until = self._open_until.get(provider_id)
        if until is None or t >= until:
            return 0.0
        return round(until - t, 2)

    def record_failure(self, provider_id: str, error: str = "", now: float | None = None) -> bool:
        """Records a provider failure; returns True if circuit is now OPEN."""
        t = self._clock() if now is None else now
        count = self._failures.get(provider_id, 0) + 1
        self._failures[provider_id] = count
        if error:
            self._last_error[provider_id] = error
        if count >= self.failure_threshold:
            self._open_until[provider_id] = t + self.cooldown_seconds
            return True
        return False

    def record_success(self, provider_id: str) -> None:
        self._failures[provider_id] = 0
        self._open_until.pop(provider_id, None)
        self._last_error.pop(provider_id, None)

    def snapshot(self, now: float | None = None) -> dict[str, dict[str, Any]]:
        t = self._clock() if now is None else now
        keys = set(self._failures) | set(self._open_until)
        out: dict[str, dict[str, Any]] = {}
        for pid in sorted(keys):
            opened = self.is_open(pid, now=t)
            out[pid] = {
                "state": "open" if opened else "closed",
                "consecutive_failures": self._failures.get(pid, 0),
                "remaining_cooldown_s": self.remaining_cooldown_s(pid, now=t),
                "last_error": self._last_error.get(pid),
            }
        return out


class GatewayRouter:
    """
    Two-stage multi-provider LLM router:
      1. Hard Gates (circuit breaker, P90 latency, TTFT, quantization transparency/allowlist, region, capabilities)
      2. Effective Cache-Aware Cost ranking (with optional prefix-cache stickiness & latency tie-breaking)
      3. Ordered Failover with per-step auditable trace.

    Also supports `strategy="naive_cheapest"` for honest A/B baseline comparison.
    """

    def __init__(
        self,
        providers: list[ProviderProfile],
        policies: dict[str, RoutingPolicy] | None = None,
        tier_default_policies: dict[str, str] | None = None,
        circuit_breaker: CircuitBreaker | None = None,
        telemetry: ProviderTelemetryStore | None = None,
        strategy: str = "gated_effective_cost",
    ) -> None:
        if strategy not in ("gated_effective_cost", "naive_cheapest"):
            raise ValueError(f"Unsupported gateway strategy: {strategy}")
        self.providers = list(providers)
        self._provider_map = {p.id: p for p in self.providers}
        self.policies = policies or {"default": RoutingPolicy(name="default")}
        self.tier_default_policies = tier_default_policies or {}
        self.circuit_breaker = circuit_breaker or CircuitBreaker()
        self.telemetry = telemetry
        self.strategy = strategy

    @classmethod
    def from_dict(
        cls,
        cfg: dict[str, Any],
        strategy: str = "gated_effective_cost",
        circuit_breaker: CircuitBreaker | None = None,
        telemetry: ProviderTelemetryStore | None = None,
    ) -> "GatewayRouter":
        providers = [ProviderProfile.from_dict(p) for p in cfg.get("providers", [])]
        policies = {
            str(name): RoutingPolicy.from_dict(str(name), body or {})
            for name, body in (cfg.get("policies") or {}).items()
        }
        tier_defaults = {str(k): str(v) for k, v in (cfg.get("tier_default_policies") or {}).items()}
        cb_cfg = cfg.get("circuit_breaker") or {}
        cb = circuit_breaker or CircuitBreaker(
            failure_threshold=int(cb_cfg.get("failure_threshold", 2)),
            cooldown_seconds=float(cb_cfg.get("cooldown_seconds", 60.0)),
        )
        if telemetry is None and cfg.get("telemetry"):
            t_cfg = cfg["telemetry"]
            telemetry = ProviderTelemetryStore(
                window_size=int(t_cfg.get("window_size", 20)),
                min_latency_samples=int(t_cfg.get("min_latency_samples", 3)),
                min_quality_samples=int(t_cfg.get("min_quality_samples", 3)),
                max_gatekeeper_fail_rate=float(t_cfg.get("max_gatekeeper_fail_rate", 0.40)),
                path=t_cfg.get("persist_path"),
            )
        return cls(
            providers=providers,
            policies=policies,
            tier_default_policies=tier_defaults,
            circuit_breaker=cb,
            telemetry=telemetry,
            strategy=strategy,
        )

    @classmethod
    def from_yaml(
        cls,
        path: str | Path,
        strategy: str = "gated_effective_cost",
        circuit_breaker: CircuitBreaker | None = None,
        telemetry: ProviderTelemetryStore | None = None,
    ) -> "GatewayRouter":
        return cls.from_dict(
            load_yaml_file(path),
            strategy=strategy,
            circuit_breaker=circuit_breaker,
            telemetry=telemetry,
        )

    def record_quality_feedback(self, provider_id: str, gatekeeper_passed: bool) -> bool:
        """
        Records gatekeeper quality outcome into telemetry store.
        Returns True if quality degradation tripped the circuit breaker.
        """
        if self.telemetry is None:
            return False
        self.telemetry.record_quality(provider_id, gatekeeper_passed=gatekeeper_passed)
        if self.strategy == "gated_effective_cost":
            degraded, fail_rate = self.telemetry.is_quality_degraded(provider_id)
            if degraded:
                # Immediately open circuit on confirmed quality collapse
                while not self.circuit_breaker.is_open(provider_id):
                    self.circuit_breaker.record_failure(
                        provider_id,
                        error=f"quality_degraded(gatekeeper_fail_rate={fail_rate})",
                    )
                return True
        return False

    def get_provider(self, provider_id: str) -> ProviderProfile | None:
        return self._provider_map.get(provider_id)

    def _resolve_policy(self, request: RoutingRequest) -> RoutingPolicy:
        if request.policy_name and request.policy_name in self.policies:
            return self.policies[request.policy_name]
        default_name = self.tier_default_policies.get(request.tier)
        if default_name and default_name in self.policies:
            return self.policies[default_name]
        return next(iter(self.policies.values()))

    def _evaluate_hard_gates(
        self,
        provider: ProviderProfile,
        policy: RoutingPolicy,
        request: RoutingRequest,
    ) -> tuple[bool, list[str], str, float, str, float | None]:
        reasons: list[str] = []
        circuit_open = self.circuit_breaker.is_open(provider.id)
        circuit_state = "open" if circuit_open else "closed"

        effective_p90 = provider.p90_latency_ms
        p90_source = "static_config"
        live_gk_fail_rate: float | None = None
        if self.telemetry is not None:
            stats = self.telemetry.get_stats(provider.id)
            if stats.live_p90_latency_ms is not None:
                effective_p90 = stats.live_p90_latency_ms
                p90_source = "live_telemetry"
            live_gk_fail_rate = stats.gatekeeper_fail_rate
            degraded, _ = self.telemetry.is_quality_degraded(provider.id)
            if degraded:
                reasons.append(
                    f"quality_degraded(gatekeeper_fail_rate={live_gk_fail_rate}>{self.telemetry.max_gatekeeper_fail_rate})"
                )

        if not provider.enabled:
            reasons.append("provider_disabled")
        if circuit_open:
            rem = self.circuit_breaker.remaining_cooldown_s(provider.id)
            reasons.append(f"circuit_open(cooldown_remaining={rem}s)")
        if policy.max_p90_latency_ms is not None and effective_p90 > policy.max_p90_latency_ms:
            reasons.append(f"p90_latency_ms({effective_p90}>{policy.max_p90_latency_ms},{p90_source})")
        if (
            policy.max_ttft_ms is not None
            and provider.ttft_ms is not None
            and provider.ttft_ms > policy.max_ttft_ms
        ):
            reasons.append(f"ttft_ms({provider.ttft_ms}>{policy.max_ttft_ms})")
        if policy.require_declared_quantization and provider.quantization in ("", "unknown", "none"):
            reasons.append("quantization_undeclared")
        elif policy.allowed_quantizations and provider.quantization not in policy.allowed_quantizations:
            reasons.append(f"quantization_disallowed({provider.quantization})")
        if policy.require_declared_region and provider.region in ("", "unknown", "none"):
            reasons.append("region_undeclared")
        elif policy.allowed_regions and provider.region not in policy.allowed_regions:
            reasons.append(f"region_disallowed({provider.region})")
        if (policy.require_json_mode or request.require_json_mode) and not provider.supports_json_mode:
            reasons.append("json_mode_unsupported")
        min_ctx = max(policy.min_context_window, int(request.min_context_window or 0))
        if provider.context_window < min_ctx:
            reasons.append(f"context_window({provider.context_window}<{min_ctx})")

        return (len(reasons) == 0), reasons, circuit_state, effective_p90, p90_source, live_gk_fail_rate

    def _effective_cache_rate_for(self, provider: ProviderProfile, request: RoutingRequest) -> float:
        """
        Models prefix-cache locality: if the session already warmed KV cache on `sticky_provider_id`,
        switching to a different provider loses prefix cache hits (effective cache hit rate -> 0.0)
        unless `cache_shared_across_providers` is explicitly True.
        """
        base_rate = min(1.0, max(0.0, float(request.expected_cache_hit_rate)))
        if (
            request.sticky_provider_id
            and not request.cache_shared_across_providers
            and provider.id != request.sticky_provider_id
        ):
            return 0.0
        return base_rate

    def plan(self, request: RoutingRequest) -> GatewayDecisionTrace:
        t0 = time.perf_counter()
        policy = self._resolve_policy(request)
        pool = [p for p in self.providers if request.tier in p.tiers]

        evaluations: list[CandidateEvaluation] = []
        passing: list[CandidateEvaluation] = []

        for prov in pool:
            passed_gates, reasons, circuit_state, eff_p90, p90_src, gk_fail_rate = self._evaluate_hard_gates(
                prov, policy, request
            )
            eff_cache_rate = self._effective_cache_rate_for(prov, request)
            eff_cost, eff_per_1m = compute_effective_cost_usd(
                prov,
                request.estimated_input_tokens,
                request.estimated_output_tokens,
                eff_cache_rate,
            )
            ev = CandidateEvaluation(
                provider_id=prov.id,
                vendor=prov.vendor,
                model=prov.model,
                passed_hard_gates=passed_gates,
                reject_reasons=reasons,
                nominal_input_price_per_1m=prov.price_input_per_1m,
                effective_cache_hit_rate=eff_cache_rate,
                effective_cost_usd=eff_cost,
                effective_cost_per_1m=eff_per_1m,
                p90_latency_ms=eff_p90,
                ttft_ms=prov.ttft_ms,
                quantization=prov.quantization,
                region=prov.region,
                circuit_state=circuit_state,
                p90_source=p90_src,
                live_gatekeeper_fail_rate=gk_fail_rate,
            )
            evaluations.append(ev)
            if passed_gates:
                passing.append(ev)

        if self.strategy == "naive_cheapest":
            # Legacy baseline: ignore hard gates & cache cost, pick single lowest nominal input price
            enabled_evals = [e for e in evaluations if "provider_disabled" not in e.reject_reasons]
            enabled_evals.sort(key=lambda e: (e.nominal_input_price_per_1m, e.provider_id))
            ranked = [enabled_evals[0].provider_id] if enabled_evals else []
        else:
            # Gated Effective Cost: only hard-gate passers, ranked by effective cost with latency tie-breaker
            if passing:
                passing.sort(key=lambda e: (e.effective_cost_usd, e.p90_latency_ms, e.provider_id))
                best_cost = passing[0].effective_cost_usd
                tol = max(0.0, policy.tie_breaker_cost_pct) / 100.0
                if best_cost > 0 and tol > 0:
                    near_best = [e for e in passing if e.effective_cost_usd <= best_cost * (1.0 + tol)]
                    rest = [e for e in passing if e.effective_cost_usd > best_cost * (1.0 + tol)]
                    near_best.sort(key=lambda e: (e.p90_latency_ms, e.effective_cost_usd, e.provider_id))
                    passing = near_best + rest
                ranked = [e.provider_id for e in passing]
                if not policy.allow_failover and ranked:
                    ranked = ranked[:1]
            else:
                ranked = []

        decision_ms = round((time.perf_counter() - t0) * 1000.0, 4)
        trace = GatewayDecisionTrace(
            strategy=self.strategy,
            tier=request.tier,
            policy_name=policy.name,
            estimated_input_tokens=request.estimated_input_tokens,
            estimated_output_tokens=request.estimated_output_tokens,
            expected_cache_hit_rate=request.expected_cache_hit_rate,
            sticky_provider_id=request.sticky_provider_id,
            evaluated_candidates=evaluations,
            ranked_failover_chain=ranked,
            selected_provider_id=ranked[0] if ranked else None,
            decision_latency_ms=decision_ms,
        )
        if not ranked:
            trace.error = f"No eligible provider in tier '{request.tier}' under policy '{policy.name}'"
        return trace

    async def execute_with_failover(
        self,
        request: RoutingRequest,
        invoke_fn: Callable[[ProviderProfile], Awaitable[dict[str, Any]]],
    ) -> tuple[dict[str, Any] | None, GatewayDecisionTrace]:
        """
        Executes `invoke_fn(provider)` across the planned failover chain.
        `invoke_fn` should return a dict optionally containing:
          - prompt_tokens / cached_tokens / completion_tokens
          - simulated_latency_ms (optional override for offline deterministic benchmarks)
          - any caller payload (e.g. raw API response)
        Raising any Exception marks that attempt failed and advances to the next candidate.
        """
        trace = self.plan(request)
        if not trace.ranked_failover_chain:
            return None, trace

        total_attempt_ms = 0.0
        for idx, pid in enumerate(trace.ranked_failover_chain):
            prov = self._provider_map[pid]
            t0 = time.perf_counter()
            try:
                resp = await invoke_fn(prov)
                elapsed_ms = float(resp.get("simulated_latency_ms", round((time.perf_counter() - t0) * 1000.0, 3)))
                total_attempt_ms += elapsed_ms
                prompt_tok = resp.get("prompt_tokens")
                cached_tok = resp.get("cached_tokens")
                comp_tok = resp.get("completion_tokens")
                actual_cost = compute_actual_cost_usd(prov, prompt_tok, cached_tok, comp_tok)

                if self.strategy == "gated_effective_cost":
                    self.circuit_breaker.record_success(pid)
                if self.telemetry is not None:
                    self.telemetry.record_transport(pid, latency_ms=elapsed_ms, ok=True)

                trace.attempts.append(
                    RouteAttempt(
                        attempt_index=idx,
                        provider_id=pid,
                        model=prov.model,
                        status="ok",
                        latency_ms=round(elapsed_ms, 3),
                        prompt_tokens=int(prompt_tok) if prompt_tok is not None else None,
                        cached_tokens=int(cached_tok) if cached_tok is not None else None,
                        completion_tokens=int(comp_tok) if comp_tok is not None else None,
                        actual_cost_usd=actual_cost,
                    )
                )
                trace.final_provider_id = pid
                trace.failover_count = idx
                trace.recovered_via_failover = idx > 0
                trace.total_attempt_latency_ms = round(total_attempt_ms, 3)
                trace.actual_cost_usd = actual_cost
                return resp, trace
            except Exception as exc:  # noqa: BLE001
                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
                sim_ms = getattr(exc, "simulated_latency_ms", None)
                if sim_ms is not None:
                    elapsed_ms = float(sim_ms)
                total_attempt_ms += elapsed_ms

                if self.strategy == "gated_effective_cost":
                    self.circuit_breaker.record_failure(pid, error=str(exc))
                if self.telemetry is not None:
                    self.telemetry.record_transport(pid, latency_ms=elapsed_ms, ok=False, error=str(exc))

                trace.attempts.append(
                    RouteAttempt(
                        attempt_index=idx,
                        provider_id=pid,
                        model=prov.model,
                        status="failed",
                        latency_ms=round(elapsed_ms, 3),
                        error=str(exc),
                    )
                )
                trace.failover_count = idx + 1

        trace.total_attempt_latency_ms = round(total_attempt_ms, 3)
        trace.error = f"All {len(trace.ranked_failover_chain)} provider attempt(s) failed"
        return None, trace
