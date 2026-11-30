# Week 1 Implementation Guide: Physics Audit & Deterministic Verifier

> **Reference-code note:** The source listings below are the completed reference implementation. The `[NEW]`/`[MODIFIED]` tags and before/after trees describe the original curriculum's intended sequence, not checkoutable snapshots. The historical starter and changed-file diffs are not available here; checkpoints are guided code-reading tasks, not patches to apply.

---

## 1. Historical Context and Current Reference State

### Historical State Described by the Roadmap (Not Included Here)

```text
Historical starter described in the original guide (not included in this checkout):
├── domain/models.py              # Only ScenarioRequest, HourlyRecord, Totals, Forecast, RAG schemas
├── engine/
│   ├── compare.py
│   ├── fixtures.py
│   ├── forecast.py
│   └── scenario_engine.py        # Legacy asymmetric efficiency (sqrt(eta) charge only), greedy-only
├── docs/limitations.md
└── tests/                        # Historical test counts are not verifiable here
```

### New Repository State (After Week 1)
```text
GridLens/ (After Week 1)
├── docs/
│   └── verifier_spec.md          # [NEW] Canonical 1-page physics contract (5 invariants + JSON schema)
├── domain/models.py              # [MODIFIED] +HourlyAction, DispatchPlan, PhysicsViolation, VerificationResult, symmetric_efficiency
├── engine/
│   ├── scenario_engine.py        # [MODIFIED] +opt-in symmetric_efficiency mode + custom rows injection
│   └── verifier.py               # [NEW] Deterministic 5-invariant physics verifier
└── tests/
    └── test_verifier.py          # [NEW] 14 physics invariant tests
```

---

## 2. Exact New Files Created in Week 1

### `[NEW]` `docs/verifier_spec.md` (87 lines)

````markdown
# GridLens Deterministic Physics Verifier Specification

**Status:** Canonical v1.0 Physics Contract  
**Scope:** Hourly microgrid battery dispatch verification (`engine/verifier.py`)

This document defines the five non-negotiable physical invariants enforced by GridLens before any AI-generated, user-supplied, or LP-optimized battery dispatch plan is accepted. No language model may override or approximate these checks.

---

## 1. Input Contract (`DispatchPlan` JSON Schema)

A candidate schedule must specify one action per hour $t \in \{0, 1, \dots, H-1\}$ where $H = \text{request.horizon\_hours}$:

```json
{
  "scenario_id": "tou-arbitrage-day1",
  "actions": [
    {"hour_index": 0, "charge_kwh": 40.0, "discharge_kwh": 0.0},
    {"hour_index": 1, "charge_kwh": 35.0, "discharge_kwh": 0.0}
  ]
}
```

- `len(actions)` MUST equal `request.horizon_hours` and `hour_index` MUST form the contiguous sequence `0, 1, ..., H-1`.
- Both `charge_kwh` ($C_t$) and `discharge_kwh` ($D_t$) are measured at the **AC bus** (outside the battery inverter) for a 1-hour step ($\Delta t = 1\text{ h}$).

---

## 2. The Five Non-Negotiable Physical Invariants

Let $\eta_{\text{rt}} \in (0, 1]$ be `battery_round_trip_efficiency`, $E_{\max} \ge 0$ be `battery_capacity_kwh`, $P_{\max} \ge 0$ be `battery_power_kw`, and $f_{\min} \in [0, 1]$ be the optional reserve floor `min_soc_fraction`.

### Invariant 1 — Bus Energy Conservation
At every hour $t$, total energy entering the microgrid AC bus must equal total energy leaving the bus within $\varepsilon = 10^{-6}\text{ kWh}$:

$$\text{Solar}_t + G^{\text{imp}}_t + D_t = \text{Demand}_t + C_t + G^{\text{exp}}_t + \text{Curt}_t$$

where:
- $\text{Solar}_t = \text{solar\_potential}_t \times \text{solar\_capacity\_kwp} \times \text{solar\_derate}$
- Net bus balance after battery dispatch is $\text{net}_t = \text{Demand}_t + C_t - \text{Solar}_t - D_t$.
- If $\text{net}_t > 0$, then $G^{\text{imp}}_t = \text{net}_t$ and $G^{\text{exp}}_t = \text{Curt}_t = 0$.
- If $\text{net}_t \le 0$, then $G^{\text{imp}}_t = 0$ and the surplus $-\text{net}_t$ routes to $G^{\text{exp}}_t$ (if `allow_export=True`) or $\text{Curt}_t$ (if `allow_export=False`).

### Invariant 2 — Symmetric Round-Trip Efficiency
Define symmetric one-way efficiencies:

$$\eta_c = \eta_d = \sqrt{\eta_{\text{rt}}}$$

- **Charging $C_t$ kWh from the bus** stores $\eta_c C_t$ kWh in internal battery energy and dissipates $(1 - \eta_c) C_t$ kWh as heat.
- **Discharging $D_t$ kWh to the bus** removes $D_t / \eta_d$ kWh from internal battery energy and dissipates $D_t (1/\eta_d - 1)$ kWh as heat.
- **State-of-Charge transition:**
  $$\text{SoC}_{t+1} = \text{SoC}_t + \eta_c C_t - \frac{D_t}{\eta_d}$$
- Over a complete charge-then-discharge cycle of stored energy $\Delta E$, bus-out / bus-in equals $\eta_c \cdot \eta_d = \eta_{\text{rt}}$ exactly (e.g., $0.90$ for $\eta_{\text{rt}} = 0.90$, fixing the legacy v1 asymmetric behavior where discharge had zero loss).

### Invariant 3 — State-of-Charge (SoC) Bounds
At every hour $t \in \{0, \dots, H-1\}$, the post-step internal state of charge must satisfy:

$$f_{\min} \cdot E_{\max} - 10^{-6} \le \text{SoC}_{t+1} \le E_{\max} + 10^{-6}$$

Violations emit `soc_underflow` (attempting to discharge more internal energy than available above the reserve floor) or `soc_overflow` (attempting to store more energy than battery capacity).

### Invariant 4 — Inverter Power Limits & Mutual Exclusion
At every hour $t$:
- Non-negativity: $C_t \ge 0$ and $D_t \ge 0$.
- Power rating cap (with $\Delta t = 1\text{ h}$): $C_t \le P_{\max} + 10^{-6}$ (`charge_power_limit`) and $D_t \le P_{\max} + 10^{-6}$ (`discharge_power_limit`).
- Mutual exclusion: A single inverter cannot simultaneously charge and discharge in the same hour:
  $$\min(C_t, D_t) \le 10^{-6} \quad (\text{rule: }\texttt{simultaneous\_charge\_discharge})$$

### Invariant 5 — Grid Export & Curtailment Rule
- If `allow_export=False`, then $G^{\text{exp}}_t = 0$ for all $t$, and all unstored surplus solar is explicitly recorded as `curtailment_kwh` ($\text{Curt}_t \ge 0$).
- If `allow_export=True`, surplus is exported at `export_credit_per_kwh` and `curtailment_kwh = 0`.

---

## 3. Structured Violation Contract (Machine-Readable Feedback)

Every failure is returned as a `PhysicsViolation` object rather than an opaque exception so both humans and LLM repair loops can localize and fix the exact hour:

```json
{
  "hour_index": 18,
  "rule": "soc_underflow",
  "expected_limit": 12.4,
  "actual_value": 45.0,
  "message": "Hour 18: discharging 45.00 kWh requires 47.43 kWh internal energy, leaving SoC at -35.03 kWh (min allowed 0.00 kWh)."
}
```
````

### `[NEW]` `engine/verifier.py` (298 lines)

```python
"""Week 1: Deterministic Physics Verifier for externally proposed battery dispatch plans.

Implements all five non-negotiable physical invariants defined in
``docs/verifier_spec.md`` using symmetric round-trip efficiency
(eta_c = eta_d = sqrt(eta_rt)) and returns structured ``PhysicsViolation``
records suitable for both automated grading and LLM test-time repair loops.
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import UTC, datetime

from domain.models import (
    DispatchPlan,
    HourlyRecord,
    PhysicsViolation,
    ScenarioRequest,
    VerificationResult,
)
from engine.fixtures import (
    FixtureRow,
    export_credit_for_tariff,
    load_site_rows,
    tariff_rate_for_hour,
)
from engine.scenario_engine import _totals_from_records

_EPS = 1e-6


def verify_dispatch_plan(
    request: ScenarioRequest,
    plan: DispatchPlan,
    rows: Sequence[FixtureRow] | None = None,
    min_soc_fraction: float = 0.0,
) -> VerificationResult:
    """Deterministically verify every hour of a candidate ``DispatchPlan``."""
    active_rows = tuple(rows) if rows is not None else load_site_rows(request.site)
    if not active_rows:
        raise ValueError(f"No fixture data available for site {request.site!r}")

    violations: list[PhysicsViolation] = []
    horizon = request.horizon_hours

    if len(plan.actions) != horizon:
        violations.append(
            PhysicsViolation(
                hour_index=-1,
                rule="horizon_length_mismatch",
                expected_limit=float(horizon),
                actual_value=float(len(plan.actions)),
                message=(
                    f"Plan contains {len(plan.actions)} hourly actions, "
                    f"but scenario horizon requires exactly {horizon}."
                ),
            )
        )
        return VerificationResult(
            scenario_id=plan.scenario_id,
            valid=False,
            violations=violations,
            records=[],
            totals=None,
            max_abs_energy_balance_error_kwh=0.0,
            generated_at=datetime.now(UTC),
        )

    eta_one_way = math.sqrt(request.battery_round_trip_efficiency)
    soc_kwh = request.initial_soc_fraction * request.battery_capacity_kwh
    min_soc_kwh = min_soc_fraction * request.battery_capacity_kwh
    max_soc_kwh = request.battery_capacity_kwh
    p_max = request.battery_power_kw

    records: list[HourlyRecord] = []
    max_abs_balance_error = 0.0

    for expected_hour, action in enumerate(plan.actions):
        hour_violations: list[str] = []

        if action.hour_index != expected_hour:
            msg = (
                f"Hour {expected_hour}: expected hour_index={expected_hour}, "
                f"got {action.hour_index}."
            )
            violations.append(
                PhysicsViolation(
                    hour_index=expected_hour,
                    rule="hour_index_sequence",
                    expected_limit=float(expected_hour),
                    actual_value=float(action.hour_index),
                    message=msg,
                )
            )
            hour_violations.append(msg)

        c_kwh = float(action.charge_kwh)
        d_kwh = float(action.discharge_kwh)

        if c_kwh < -_EPS:
            msg = f"Hour {expected_hour}: charge_kwh ({c_kwh:.3f}) cannot be negative."
            violations.append(
                PhysicsViolation(
                    hour_index=expected_hour,
                    rule="negative_charge",
                    expected_limit=0.0,
                    actual_value=c_kwh,
                    message=msg,
                )
            )
            hour_violations.append(msg)
        if d_kwh < -_EPS:
            msg = f"Hour {expected_hour}: discharge_kwh ({d_kwh:.3f}) cannot be negative."
            violations.append(
                PhysicsViolation(
                    hour_index=expected_hour,
                    rule="negative_discharge",
                    expected_limit=0.0,
                    actual_value=d_kwh,
                    message=msg,
                )
            )
            hour_violations.append(msg)

        if c_kwh > p_max + _EPS:
            msg = (
                f"Hour {expected_hour}: charge {c_kwh:.2f} kWh exceeds inverter "
                f"power limit {p_max:.2f} kW."
            )
            violations.append(
                PhysicsViolation(
                    hour_index=expected_hour,
                    rule="charge_power_limit",
                    expected_limit=p_max,
                    actual_value=c_kwh,
                    message=msg,
                )
            )
            hour_violations.append(msg)

        if d_kwh > p_max + _EPS:
            msg = (
                f"Hour {expected_hour}: discharge {d_kwh:.2f} kWh exceeds inverter "
                f"power limit {p_max:.2f} kW."
            )
            violations.append(
                PhysicsViolation(
                    hour_index=expected_hour,
                    rule="discharge_power_limit",
                    expected_limit=p_max,
                    actual_value=d_kwh,
                    message=msg,
                )
            )
            hour_violations.append(msg)

        if c_kwh > _EPS and d_kwh > _EPS:
            msg = (
                f"Hour {expected_hour}: simultaneous charge ({c_kwh:.2f} kWh) and "
                f"discharge ({d_kwh:.2f} kWh) is physically impossible."
            )
            violations.append(
                PhysicsViolation(
                    hour_index=expected_hour,
                    rule="simultaneous_charge_discharge",
                    expected_limit=0.0,
                    actual_value=min(c_kwh, d_kwh),
                    message=msg,
                )
            )
            hour_violations.append(msg)

        c_safe = max(0.0, c_kwh)
        d_safe = max(0.0, d_kwh)
        internal_added = c_safe * eta_one_way
        internal_removed = d_safe / eta_one_way
        next_soc = soc_kwh + internal_added - internal_removed

        if next_soc < min_soc_kwh - _EPS:
            max_deliverable = max(0.0, (soc_kwh - min_soc_kwh) * eta_one_way)
            msg = (
                f"Hour {expected_hour}: discharging {d_safe:.2f} kWh requires "
                f"{internal_removed:.2f} kWh internal energy, dropping SoC from "
                f"{soc_kwh:.2f} to {next_soc:.2f} kWh (min allowed {min_soc_kwh:.2f} kWh; "
                f"max deliverable {max_deliverable:.2f} kWh)."
            )
            violations.append(
                PhysicsViolation(
                    hour_index=expected_hour,
                    rule="soc_underflow",
                    expected_limit=round(max_deliverable, 4),
                    actual_value=round(d_safe, 4),
                    message=msg,
                )
            )
            hour_violations.append(msg)

        if next_soc > max_soc_kwh + _EPS:
            max_chargeable = max(0.0, (max_soc_kwh - soc_kwh) / eta_one_way)
            msg = (
                f"Hour {expected_hour}: charging {c_safe:.2f} kWh adds "
                f"{internal_added:.2f} kWh internal energy, pushing SoC from "
                f"{soc_kwh:.2f} to {next_soc:.2f} kWh (max capacity {max_soc_kwh:.2f} kWh; "
                f"max chargeable {max_chargeable:.2f} kWh)."
            )
            violations.append(
                PhysicsViolation(
                    hour_index=expected_hour,
                    rule="soc_overflow",
                    expected_limit=round(max_chargeable, 4),
                    actual_value=round(c_safe, 4),
                    message=msg,
                )
            )
            hour_violations.append(msg)

        soc_kwh = min(max(next_soc, 0.0), max_soc_kwh)
        soc_fraction = soc_kwh / max_soc_kwh if max_soc_kwh > 0 else 0.0

        row = active_rows[expected_hour % len(active_rows)]
        demand_kwh = row.demand_kwh
        solar_generation_kwh = (
            row.solar_potential_kwh_per_kwp * request.solar_capacity_kwp * request.solar_derate
        )

        net_bus = demand_kwh + c_safe - solar_generation_kwh - d_safe
        if net_bus > 0:
            grid_import_kwh = net_bus
            grid_export_kwh = 0.0
            curtailment_kwh = 0.0
        else:
            grid_import_kwh = 0.0
            surplus = -net_bus
            if request.allow_export:
                grid_export_kwh = surplus
                curtailment_kwh = 0.0
            else:
                grid_export_kwh = 0.0
                curtailment_kwh = surplus

        balance_error = (
            (solar_generation_kwh + grid_import_kwh + d_safe)
            - (demand_kwh + c_safe + grid_export_kwh + curtailment_kwh)
        )
        max_abs_balance_error = max(max_abs_balance_error, abs(balance_error))
        if abs(balance_error) > _EPS:
            msg = f"Hour {expected_hour}: bus energy balance error {balance_error:.6f} kWh."
            violations.append(
                PhysicsViolation(
                    hour_index=expected_hour,
                    rule="energy_balance_error",
                    expected_limit=0.0,
                    actual_value=balance_error,
                    message=msg,
                )
            )
            hour_violations.append(msg)

        battery_loss_kwh = c_safe * (1.0 - eta_one_way) + d_safe * (1.0 / eta_one_way - 1.0)
        tariff_rate = tariff_rate_for_hour(request.tariff_id, row.timestamp.hour)
        export_credit = export_credit_for_tariff(request.tariff_id)
        cost = grid_import_kwh * tariff_rate - grid_export_kwh * export_credit
        emissions_kg = grid_import_kwh * row.carbon_intensity_g_per_kwh / 1000.0

        records.append(
            HourlyRecord(
                timestamp=row.timestamp,
                hour_index=expected_hour,
                demand_kwh=demand_kwh,
                solar_generation_kwh=solar_generation_kwh,
                battery_charge_kwh=c_safe,
                battery_discharge_kwh=d_safe,
                battery_loss_kwh=max(0.0, battery_loss_kwh),
                soc_kwh=soc_kwh,
                soc_fraction=soc_fraction,
                grid_import_kwh=grid_import_kwh,
                grid_export_kwh=grid_export_kwh,
                curtailment_kwh=curtailment_kwh,
                tariff_rate_per_kwh=tariff_rate,
                cost=cost,
                carbon_intensity_g_per_kwh=row.carbon_intensity_g_per_kwh,
                emissions_kg=emissions_kg,
                energy_balance_error_kwh=balance_error,
                violations=hour_violations,
            )
        )

    totals = _totals_from_records(records)
    return VerificationResult(
        scenario_id=plan.scenario_id,
        valid=len(violations) == 0,
        violations=violations,
        records=records,
        totals=totals,
        max_abs_energy_balance_error_kwh=max_abs_balance_error,
        generated_at=datetime.now(UTC),
    )
```

### `[NEW]` `tests/test_verifier.py` (233 lines)

```python
"""Week 1 tests for the deterministic physics verifier and symmetric efficiency mode."""
from __future__ import annotations

import math
import random

import pytest

from domain.models import DispatchPlan, HourlyAction, ScenarioRequest
from engine.scenario_engine import run_scenario
from engine.verifier import verify_dispatch_plan


def _idle_plan(scenario_id: str, horizon: int) -> DispatchPlan:
    return DispatchPlan(
        scenario_id=scenario_id,
        actions=[HourlyAction(hour_index=h, charge_kwh=0.0, discharge_kwh=0.0) for h in range(horizon)],
    )


def test_valid_idle_plan_passes_with_zero_balance_error():
    req = ScenarioRequest(scenario_id="idle-24h", horizon_hours=24)
    result = verify_dispatch_plan(req, _idle_plan("idle-24h", 24))
    assert result.valid is True
    assert result.violations == []
    assert len(result.records) == 24
    assert result.max_abs_energy_balance_error_kwh < 1e-9
    assert result.totals is not None


def test_symmetric_round_trip_efficiency_exact_cycle_conservation():
    eta_rt = 0.90
    req = ScenarioRequest(
        scenario_id="rt-cycle",
        horizon_hours=2,
        battery_capacity_kwh=200.0,
        battery_power_kw=50.0,
        battery_round_trip_efficiency=eta_rt,
        initial_soc_fraction=0.0,
    )
    charge_bus = 40.0
    discharge_bus = charge_bus * eta_rt
    plan = DispatchPlan(
        scenario_id="rt-cycle",
        actions=[
            HourlyAction(hour_index=0, charge_kwh=charge_bus, discharge_kwh=0.0),
            HourlyAction(hour_index=1, charge_kwh=0.0, discharge_kwh=discharge_bus),
        ],
    )
    res = verify_dispatch_plan(req, plan)
    assert res.valid is True
    assert math.isclose(res.records[0].soc_kwh, charge_bus * math.sqrt(eta_rt), abs_tol=1e-6)
    assert math.isclose(res.records[1].soc_kwh, 0.0, abs_tol=1e-6)
    total_loss = sum(r.battery_loss_kwh for r in res.records)
    assert math.isclose(total_loss, charge_bus * (1.0 - eta_rt), abs_tol=1e-5)


def test_detects_soc_underflow():
    req = ScenarioRequest(
        scenario_id="underflow",
        horizon_hours=2,
        battery_capacity_kwh=100.0,
        battery_power_kw=50.0,
        initial_soc_fraction=0.1,
    )
    plan = DispatchPlan(
        scenario_id="underflow",
        actions=[
            HourlyAction(hour_index=0, charge_kwh=0.0, discharge_kwh=25.0),
            HourlyAction(hour_index=1, charge_kwh=0.0, discharge_kwh=0.0),
        ],
    )
    res = verify_dispatch_plan(req, plan)
    assert res.valid is False
    assert any(v.rule == "soc_underflow" and v.hour_index == 0 for v in res.violations)


def test_detects_soc_overflow():
    req = ScenarioRequest(
        scenario_id="overflow",
        horizon_hours=2,
        battery_capacity_kwh=100.0,
        battery_power_kw=50.0,
        initial_soc_fraction=0.95,
    )
    plan = DispatchPlan(
        scenario_id="overflow",
        actions=[
            HourlyAction(hour_index=0, charge_kwh=40.0, discharge_kwh=0.0),
            HourlyAction(hour_index=1, charge_kwh=0.0, discharge_kwh=0.0),
        ],
    )
    res = verify_dispatch_plan(req, plan)
    assert res.valid is False
    assert any(v.rule == "soc_overflow" and v.hour_index == 0 for v in res.violations)


def test_detects_charge_power_limit_breach():
    req = ScenarioRequest(scenario_id="c-limit", horizon_hours=1, battery_power_kw=30.0)
    plan = DispatchPlan(
        scenario_id="c-limit",
        actions=[HourlyAction(hour_index=0, charge_kwh=35.0, discharge_kwh=0.0)],
    )
    res = verify_dispatch_plan(req, plan)
    assert res.valid is False
    assert any(v.rule == "charge_power_limit" for v in res.violations)


def test_detects_discharge_power_limit_breach():
    req = ScenarioRequest(scenario_id="d-limit", horizon_hours=1, battery_power_kw=30.0)
    plan = DispatchPlan(
        scenario_id="d-limit",
        actions=[HourlyAction(hour_index=0, charge_kwh=0.0, discharge_kwh=40.0)],
    )
    res = verify_dispatch_plan(req, plan)
    assert res.valid is False
    assert any(v.rule == "discharge_power_limit" for v in res.violations)


def test_detects_simultaneous_charge_and_discharge():
    req = ScenarioRequest(scenario_id="simul", horizon_hours=1)
    plan = DispatchPlan(
        scenario_id="simul",
        actions=[HourlyAction(hour_index=0, charge_kwh=10.0, discharge_kwh=10.0)],
    )
    res = verify_dispatch_plan(req, plan)
    assert res.valid is False
    assert any(v.rule == "simultaneous_charge_discharge" for v in res.violations)


def test_detects_horizon_length_mismatch():
    req = ScenarioRequest(scenario_id="short", horizon_hours=6)
    plan = _idle_plan("short", 4)
    res = verify_dispatch_plan(req, plan)
    assert res.valid is False
    assert any(v.rule == "horizon_length_mismatch" for v in res.violations)


def test_detects_negative_charge_and_discharge():
    req = ScenarioRequest(scenario_id="neg", horizon_hours=2)
    plan = DispatchPlan(
        scenario_id="neg",
        actions=[
            HourlyAction(hour_index=0, charge_kwh=-5.0, discharge_kwh=0.0),
            HourlyAction(hour_index=1, charge_kwh=0.0, discharge_kwh=-3.0),
        ],
    )
    res = verify_dispatch_plan(req, plan)
    assert res.valid is False
    rules = {v.rule for v in res.violations}
    assert "negative_charge" in rules
    assert "negative_discharge" in rules


def test_detects_out_of_order_hour_index():
    req = ScenarioRequest(scenario_id="order", horizon_hours=2)
    plan = DispatchPlan(
        scenario_id="order",
        actions=[
            HourlyAction(hour_index=1, charge_kwh=0.0, discharge_kwh=0.0),
            HourlyAction(hour_index=0, charge_kwh=0.0, discharge_kwh=0.0),
        ],
    )
    res = verify_dispatch_plan(req, plan)
    assert res.valid is False
    assert any(v.rule == "hour_index_sequence" for v in res.violations)


def test_enforces_min_soc_reserve_floor():
    req = ScenarioRequest(
        scenario_id="reserve",
        horizon_hours=1,
        battery_capacity_kwh=100.0,
        initial_soc_fraction=0.25,
    )
    plan = DispatchPlan(
        scenario_id="reserve",
        actions=[HourlyAction(hour_index=0, charge_kwh=0.0, discharge_kwh=10.0)],
    )
    res = verify_dispatch_plan(req, plan, min_soc_fraction=0.20)
    assert res.valid is False
    assert any(v.rule == "soc_underflow" for v in res.violations)


def test_allow_export_false_routes_surplus_to_curtailment():
    req = ScenarioRequest(
        scenario_id="no-export",
        horizon_hours=24,
        solar_capacity_kwp=500.0,
        allow_export=False,
    )
    res = verify_dispatch_plan(req, _idle_plan("no-export", 24))
    assert res.valid is True
    assert res.totals is not None
    assert res.totals.total_grid_export_kwh == pytest.approx(0.0, abs=1e-9)
    assert res.totals.total_curtailment_kwh > 0.0


def test_symmetric_mode_in_scenario_engine_loses_more_on_discharge_than_legacy():
    legacy = run_scenario(ScenarioRequest(scenario_id="v1", horizon_hours=24, symmetric_efficiency=False))
    sym = run_scenario(ScenarioRequest(scenario_id="v2", horizon_hours=24, symmetric_efficiency=True))
    assert legacy.diagnostics.total_violation_count == 0
    assert sym.diagnostics.total_violation_count == 0
    legacy_loss = sum(r.battery_loss_kwh for r in legacy.records)
    sym_loss = sum(r.battery_loss_kwh for r in sym.records)
    assert sym_loss >= legacy_loss


def test_100_random_feasible_plans_maintain_zero_energy_balance_residual():
    rng = random.Random(42)
    req = ScenarioRequest(scenario_id="mc-balance", horizon_hours=24)
    eta = math.sqrt(req.battery_round_trip_efficiency)
    for trial in range(100):
        soc = req.initial_soc_fraction * req.battery_capacity_kwh
        actions = []
        for h in range(24):
            mode = rng.choice(["charge", "discharge", "idle"])
            if mode == "charge":
                max_c = min(req.battery_power_kw, (req.battery_capacity_kwh - soc) / eta)
                c = rng.uniform(0.0, max(0.0, max_c))
                d = 0.0
                soc += c * eta
            elif mode == "discharge":
                max_d = min(req.battery_power_kw, soc * eta)
                d = rng.uniform(0.0, max(0.0, max_d))
                c = 0.0
                soc -= d / eta
            else:
                c, d = 0.0, 0.0
            actions.append(HourlyAction(hour_index=h, charge_kwh=round(c, 6), discharge_kwh=round(d, 6)))
        res = verify_dispatch_plan(req, DispatchPlan(scenario_id=f"mc-{trial}", actions=actions))
        assert res.valid is True
        assert res.max_abs_energy_balance_error_kwh < 1e-6
```

---

## 3. Guided Implementation Checkpoints

The historical `GridLens-main` starter is not included in this checkout, so the old unified diff cannot be applied or reconstructed reliably. Use the complete reference files above and work through these checkpoints in your learner branch:

1. Trace the `DispatchPlan` and `HourlyAction` fields in `domain/models.py` and compare them with `docs/verifier_spec.md`.
2. In `engine/scenario_engine.py`, follow the opt-in `symmetric_efficiency` path and verify why the legacy default remains unchanged.
3. Read `verify_dispatch_plan()` in `engine/verifier.py` one invariant at a time; relate each violation to the test with the matching rule name in `tests/test_verifier.py`.
4. Run `python -m pytest -q tests/test_verifier.py tests/test_roadmap_exercises.py -k 'verifier or week1'` and explain each assertion before moving on.

These are guided code-reading and implementation exercises against the finished reference, not a patch series from a recoverable baseline.

## 4. Exact Verification Command, Output & Exit Code

```bash
pytest tests/test_verifier.py -v
```

**Observed Output (Exit Code: `0`):**
```text
============================= test session starts ==============================
platform linux -- Python 3.11.2, pytest-9.2.0, pluggy-1.7.0 -- /usr/bin/python3
cachedir: .pytest_cache
rootdir: /working_dir/c_028122d8cd8ac918/GridLens
configfile: pyproject.toml
plugins: anyio-4.16.0
collecting ... collected 14 items

tests/test_verifier.py::test_valid_idle_plan_passes_with_zero_balance_error PASSED [  7%]
tests/test_verifier.py::test_symmetric_round_trip_efficiency_exact_cycle_conservation PASSED [ 14%]
tests/test_verifier.py::test_detects_soc_underflow PASSED                [ 21%]
tests/test_verifier.py::test_detects_soc_overflow PASSED                 [ 28%]
tests/test_verifier.py::test_detects_charge_power_limit_breach PASSED    [ 35%]
tests/test_verifier.py::test_detects_discharge_power_limit_breach PASSED [ 42%]
tests/test_verifier.py::test_detects_simultaneous_charge_and_discharge PASSED [ 50%]
tests/test_verifier.py::test_detects_horizon_length_mismatch PASSED      [ 57%]
tests/test_verifier.py::test_detects_negative_charge_and_discharge PASSED [ 64%]
tests/test_verifier.py::test_detects_out_of_order_hour_index PASSED      [ 71%]
tests/test_verifier.py::test_enforces_min_soc_reserve_floor PASSED       [ 78%]
tests/test_verifier.py::test_allow_export_false_routes_surplus_to_curtailment PASSED [ 85%]
tests/test_verifier.py::test_symmetric_mode_in_scenario_engine_loses_more_on_discharge_than_legacy PASSED [ 92%]
tests/test_verifier.py::test_100_random_feasible_plans_maintain_zero_energy_balance_residual PASSED [100%]

============================== 14 passed in 0.13s ==============================
```
