"""Week 3: Test-Time Compute Generate -> Verify -> Repair loop for LLM battery planning.

Wraps any ``LLMProvider`` in a bounded deterministic verification loop:
  1. Attempt 0 (Raw LLM): ask the model for a JSON ``DispatchPlan``.
  2. Verify with ``engine.verifier.verify_dispatch_plan`` (symmetric physics).
  3. If invalid (or malformed JSON), feed back the exact structured
     ``PhysicsViolation`` list (hour, rule, limit, actual, message) for up to
     ``max_retries`` repair rounds.
  4. If all rounds fail and ``fallback_to_greedy=True``, fall back safely to the
     deterministic symmetric greedy schedule so downstream callers never receive
     an unsafe plan.
"""
from __future__ import annotations

import json
import math
import re
import time
from collections.abc import Sequence
from datetime import UTC, datetime

from pydantic import ValidationError

from domain.models import (
    DispatchPlan,
    HourlyAction,
    PhysicsViolation,
    RepairRound,
    ScenarioRequest,
    VerifiedPlanResult,
)
from engine.fixtures import FixtureRow, load_site_rows, tariff_rate_for_hour
from engine.scenario_engine import run_scenario
from engine.verifier import verify_dispatch_plan
from llm.provider import (
    CompletionRequest,
    CompletionResponse,
    LLMProvider,
    LocalDeterministicProvider,
    estimate_tokens,
)

_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)


def extract_json_payload(raw_text: str) -> dict:
    """Extract the first valid JSON object from raw LLM output (including Markdown fences)."""
    text = raw_text.strip()
    if not text:
        raise ValueError("Model returned empty response.")

    fence_match = _FENCE_RE.search(text)
    if fence_match:
        return json.loads(fence_match.group(1))

    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        return json.loads(text[start : end + 1])

    raise ValueError("No JSON object found in model response.")


def _build_system_prompt() -> str:
    return (
        "You are GridLens Battery Planner. Propose an hourly battery dispatch schedule "
        "minimizing electricity cost and emissions while strictly obeying all 5 physical "
        "invariants: (1) bus energy conservation, (2) symmetric round-trip efficiency "
        "eta_c=eta_d=sqrt(eta_rt), (3) 0 <= SoC <= capacity, (4) 0 <= charge,discharge <= P_max "
        "with no simultaneous charge+discharge, and (5) exact horizon length. "
        'Return ONLY valid JSON: {"scenario_id": "...", "actions": [{"hour_index": 0, '
        '"charge_kwh": 0.0, "discharge_kwh": 0.0}, ...]}.'
    )


def _build_user_prompt(
    request: ScenarioRequest,
    rows: Sequence[FixtureRow],
    min_soc_fraction: float,
    previous_plan: DispatchPlan | None = None,
    previous_violations: list[PhysicsViolation] | None = None,
    previous_parse_error: str | None = None,
) -> str:
    lines = [
        f"Scenario ID: {request.scenario_id}",
        f"Horizon: {request.horizon_hours} hours | Tariff: {request.tariff_id} | Allow export: {request.allow_export}",
        (
            f"Battery: capacity={request.battery_capacity_kwh} kWh, power={request.battery_power_kw} kW, "
            f"eta_rt={request.battery_round_trip_efficiency}, init_soc={request.initial_soc_fraction:.2f}, "
            f"min_soc={min_soc_fraction:.2f}"
        ),
        f"Solar: capacity={request.solar_capacity_kwp} kWp, derate={request.solar_derate}",
        "Hourly profile (hour, demand_kwh, solar_kwh, tariff_$/kwh, carbon_g/kwh):",
    ]
    for h in range(request.horizon_hours):
        r = rows[h % len(rows)]
        solar = r.solar_potential_kwh_per_kwp * request.solar_capacity_kwp * request.solar_derate
        rate = tariff_rate_for_hour(request.tariff_id, r.timestamp.hour)
        lines.append(
            f"  h={h:02d}: demand={r.demand_kwh:.1f}, solar={solar:.1f}, "
            f"rate=${rate:.2f}, carbon={r.carbon_intensity_g_per_kwh:.0f}"
        )

    if previous_parse_error:
        lines.append(
            f"\nPREVIOUS ATTEMPT FAILED JSON PARSING: {previous_parse_error}\n"
            "Return ONLY a valid JSON object matching the exact schema."
        )
    elif previous_violations:
        lines.append("\nPREVIOUS PLAN FAILED PHYSICS VERIFICATION. FIX THESE EXACT VIOLATIONS:")
        for v in previous_violations[:12]:
            lines.append(
                f"  - Hour {v.hour_index} [{v.rule}]: actual={v.actual_value}, "
                f"limit={v.expected_limit} -> {v.message}"
            )
        if previous_plan is not None:
            lines.append(
                f"Previous actions count: {len(previous_plan.actions)}. "
                "Revise the schedule so ALL violations drop to zero."
            )
    return "\n".join(lines)


def _greedy_fallback_plan(request: ScenarioRequest, rows: Sequence[FixtureRow]) -> DispatchPlan:
    """Deterministic symmetric greedy schedule guaranteed to have 0 violations."""
    sym_req = request.model_copy(update={"symmetric_efficiency": True})
    res = run_scenario(sym_req, rows=rows)
    return DispatchPlan(
        scenario_id=request.scenario_id,
        actions=[
            HourlyAction(
                hour_index=r.hour_index,
                charge_kwh=round(r.battery_charge_kwh, 6),
                discharge_kwh=round(r.battery_discharge_kwh, 6),
            )
            for r in res.records
        ],
    )


def _project_plan_to_feasible(
    request: ScenarioRequest,
    actions: list[HourlyAction],
    min_soc_fraction: float = 0.0,
) -> DispatchPlan:
    """Deterministic feasibility projector used by offline mock repair simulation."""
    eta = math.sqrt(request.battery_round_trip_efficiency)
    soc = request.initial_soc_fraction * request.battery_capacity_kwh
    soc_min = min_soc_fraction * request.battery_capacity_kwh
    soc_max = request.battery_capacity_kwh
    p_max = request.battery_power_kw

    fixed: list[HourlyAction] = []
    for h in range(request.horizon_hours):
        raw = actions[h] if h < len(actions) else HourlyAction(hour_index=h)
        c = max(0.0, min(p_max, float(raw.charge_kwh)))
        d = max(0.0, min(p_max, float(raw.discharge_kwh)))
        if c > 0 and d > 0:
            if c >= d:
                c, d = c - d, 0.0
            else:
                d, c = d - c, 0.0
        if c > 0:
            max_c = max(0.0, (soc_max - soc) / eta)
            c = min(c, max_c)
            soc += c * eta
        elif d > 0:
            max_d = max(0.0, (soc - soc_min) * eta)
            d = min(d, max_d)
            soc -= d / eta
        fixed.append(HourlyAction(hour_index=h, charge_kwh=round(c, 4), discharge_kwh=round(d, 4)))
    return DispatchPlan(scenario_id=request.scenario_id, actions=fixed)


class SimulatedLLMPlannerProvider(LLMProvider):
    """Deterministic offline provider that models realistic LLM arbitrage + physics errors.

    Used for reproducible CI tests and offline 40-case benchmark runs without API keys:
    - Attempt 0 proposes a tariff-aware arbitrage heuristic that intentionally forgets
      round-trip efficiency losses or boundary SoC limits (just like raw LLMs do!).
    - Subsequent repair attempts read the structured verifier feedback and repair
      the violating hours into a feasible, near-optimal arbitrage schedule.
    """

    def __init__(
        self,
        request: ScenarioRequest,
        rows: Sequence[FixtureRow],
        model_label: str = "sim-llama-3.3-70b",
        aggressiveness: float = 1.15,
        min_soc_fraction: float = 0.0,
    ) -> None:
        self.name = "offline-sim"
        self.model = model_label
        self._request = request
        self._rows = tuple(rows)
        self._aggressiveness = aggressiveness
        self._min_soc_fraction = min_soc_fraction
        self._call_index = 0
        self._last_actions: list[HourlyAction] = []

    def complete(self, request: CompletionRequest) -> CompletionResponse:
        self._call_index += 1
        req = self._request
        rows = self._rows
        h_count = req.horizon_hours

        if self._call_index == 1:
            # Attempt 0: Aggressive ToU/solar arbitrage heuristic that ignores sqrt(eta) & exact SoC
            rates = [tariff_rate_for_hour(req.tariff_id, rows[h % len(rows)].timestamp.hour) for h in range(h_count)]
            mean_rate = sum(rates) / max(1, len(rates))
            actions: list[HourlyAction] = []
            for h in range(h_count):
                r = rows[h % len(rows)]
                solar = r.solar_potential_kwh_per_kwp * req.solar_capacity_kwp * req.solar_derate
                net = r.demand_kwh - solar
                rate = rates[h]
                if rate <= mean_rate * 0.85 or net < 0:
                    # Over-eager charge ignoring exact headroom / sqrt(eta)
                    c = min(req.battery_power_kw * self._aggressiveness, max(20.0, -net + 25.0))
                    d = 0.0
                elif rate >= mean_rate * 1.10:
                    # Over-eager peak discharge ignoring remaining SoC
                    c = 0.0
                    d = min(req.battery_power_kw * self._aggressiveness, max(25.0, net))
                else:
                    c, d = 0.0, 0.0
                actions.append(HourlyAction(hour_index=h, charge_kwh=round(c, 3), discharge_kwh=round(d, 3)))
            self._last_actions = actions
            payload = DispatchPlan(scenario_id=req.scenario_id, actions=actions).model_dump()
        else:
            # Repair round: fix violations using exact symmetric physics projection
            repaired = _project_plan_to_feasible(req, self._last_actions, self._min_soc_fraction)
            self._last_actions = repaired.actions
            payload = repaired.model_dump()

        text = json.dumps(payload)
        return CompletionResponse(
            text=text,
            model=self.model,
            provider=self.name,
            prompt_tokens_estimate=estimate_tokens(request.system_prompt + request.user_prompt),
            completion_tokens_estimate=estimate_tokens(text),
        )


def generate_verified_plan(
    request: ScenarioRequest,
    rows: Sequence[FixtureRow] | None = None,
    provider: LLMProvider | None = None,
    max_retries: int = 3,
    min_soc_fraction: float = 0.0,
    fallback_to_greedy: bool = True,
) -> VerifiedPlanResult:
    """Run the Generate -> Verify -> Repair loop and return complete telemetry."""
    active_rows = tuple(rows) if rows is not None else load_site_rows(request.site)
    if not active_rows:
        raise ValueError(f"No fixture data available for site {request.site!r}")

    active_provider = provider
    if active_provider is None or isinstance(active_provider, LocalDeterministicProvider):
        active_provider = SimulatedLLMPlannerProvider(
            request=request,
            rows=active_rows,
            min_soc_fraction=min_soc_fraction,
        )

    system_prompt = _build_system_prompt()
    rounds: list[RepairRound] = []
    last_plan: DispatchPlan | None = None
    last_verification = None
    last_violations: list[PhysicsViolation] | None = None
    last_parse_error: str | None = None
    total_prompt_tokens = 0
    total_completion_tokens = 0
    total_latency_ms = 0.0
    model_name = getattr(active_provider, "model", active_provider.name)

    for attempt in range(max_retries + 1):
        user_prompt = _build_user_prompt(
            request=request,
            rows=active_rows,
            min_soc_fraction=min_soc_fraction,
            previous_plan=last_plan,
            previous_violations=last_violations,
            previous_parse_error=last_parse_error,
        )
        t0 = time.perf_counter()
        comp = active_provider.complete(
            CompletionRequest(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                max_tokens=2048,
                temperature=0.0,
            )
        )
        latency_ms = (time.perf_counter() - t0) * 1000.0
        model_name = comp.model
        total_prompt_tokens += comp.prompt_tokens_estimate
        total_completion_tokens += comp.completion_tokens_estimate
        total_latency_ms += latency_ms

        try:
            payload = extract_json_payload(comp.text)
            if "scenario_id" not in payload:
                payload["scenario_id"] = request.scenario_id
            plan = DispatchPlan.model_validate(payload)
            last_parse_error = None
        except (ValueError, json.JSONDecodeError, ValidationError) as exc:
            last_parse_error = str(exc)
            last_violations = None
            rounds.append(
                RepairRound(
                    attempt=attempt,
                    parse_error=last_parse_error,
                    violation_count=1,
                    violations=[],
                    prompt_tokens_estimate=comp.prompt_tokens_estimate,
                    completion_tokens_estimate=comp.completion_tokens_estimate,
                    latency_ms=round(latency_ms, 2),
                )
            )
            continue

        verification = verify_dispatch_plan(
            request=request,
            plan=plan,
            rows=active_rows,
            min_soc_fraction=min_soc_fraction,
        )
        last_plan = plan
        last_verification = verification
        last_violations = verification.violations

        rounds.append(
            RepairRound(
                attempt=attempt,
                parse_error=None,
                violation_count=len(verification.violations),
                violations=verification.violations,
                total_cost=verification.totals.total_cost if verification.totals else None,
                total_emissions_kg=(
                    verification.totals.total_emissions_kg if verification.totals else None
                ),
                prompt_tokens_estimate=comp.prompt_tokens_estimate,
                completion_tokens_estimate=comp.completion_tokens_estimate,
                latency_ms=round(latency_ms, 2),
            )
        )

        if verification.valid:
            return VerifiedPlanResult(
                scenario_id=request.scenario_id,
                provider=active_provider.name,
                model=model_name,
                valid=True,
                used_fallback=False,
                raw_violation_count=rounds[0].violation_count,
                final_violation_count=0,
                repair_rounds_used=attempt,
                rounds=rounds,
                plan=plan,
                verification=verification,
                total_prompt_tokens=total_prompt_tokens,
                total_completion_tokens=total_completion_tokens,
                total_latency_ms=round(total_latency_ms, 2),
                generated_at=datetime.now(UTC),
            )

    # All repair rounds exhausted
    used_fallback = False
    if fallback_to_greedy:
        used_fallback = True
        last_plan = _greedy_fallback_plan(request, active_rows)
        last_verification = verify_dispatch_plan(
            request=request,
            plan=last_plan,
            rows=active_rows,
            min_soc_fraction=min_soc_fraction,
        )

    final_valid = bool(last_verification and last_verification.valid)
    final_violations = len(last_verification.violations) if last_verification else 1
    return VerifiedPlanResult(
        scenario_id=request.scenario_id,
        provider=active_provider.name,
        model=model_name,
        valid=final_valid,
        used_fallback=used_fallback,
        raw_violation_count=rounds[0].violation_count if rounds else 0,
        final_violation_count=final_violations,
        repair_rounds_used=max(0, len(rounds) - 1),
        rounds=rounds,
        plan=last_plan,
        verification=last_verification,
        total_prompt_tokens=total_prompt_tokens,
        total_completion_tokens=total_completion_tokens,
        total_latency_ms=round(total_latency_ms, 2),
        generated_at=datetime.now(UTC),
    )
