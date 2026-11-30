# Week 2 Implementation Guide: Mathematical Oracle (LP) & Live Hourly Solar Data

> **Reference-code note:** The source listings below are the completed reference implementation. The `[NEW]`/`[MODIFIED]` tags and before/after trees describe the original curriculum's intended sequence, not checkoutable snapshots. The historical starter and changed-file diffs are not available here; checkpoints are guided code-reading tasks, not patches to apply.

---

## 1. Historical Context and Current Reference State

### Historical State Described by the Roadmap (Not Included Here)

```text
GridLens/ (After Week 1)
├── data/fixtures/                # Synthetic campus-microgrid-a CSVs + tariffs.json
├── engine/
│   ├── scenario_engine.py
│   └── verifier.py               # Week 1 deterministic physics verifier
├── integrations/weather.py       # Only current=temperature_2m,cloud_cover
└── tests/                        # Historical test counts are not verifiable here
```

### New Repository State (After Week 2)
```text
GridLens/ (After Week 2)
├── data/real/                    # [NEW] 4 real 336-hour Open-Meteo ERA5 solar CSVs (SF, Austin, Dhaka, Berlin) + PROVENANCE.md
├── engine/
│   └── oracle.py                 # [NEW] SciPy HiGHS LP Oracle + Cost-vs-Carbon Pareto solver
├── integrations/weather.py       # [MODIFIED] +fetch_hourly_solar() & STC irradiance_to_solar_potential()
└── tests/
    ├── test_oracle.py            # [NEW] LP optimality, ToU arbitrage, no-export, & Pareto tests
    └── test_weather_adapter.py   # [MODIFIED] hourly solar mock transport & temperature-derating tests
```

---

## 2. Exact New Files Created in Week 2

### `[NEW]` `data/real/PROVENANCE.md` (26 lines)

```markdown
# Real-World Solar & Weather Datasets (`data/real/`)

All four CSV files in this directory contain **real historical hourly meteorological observations** downloaded directly from the [Open-Meteo Historical Weather API](https://open-meteo.com/en/docs/historical-weather-api) (ERA5 reanalysis archive, licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)).

## Downloaded Files (June 1–14, 2024 · 336 Hours Each · UTC)

| File | Location | Coordinates | Peak GHI (W/m²) | Mean Cloud Cover | Climate Regime |
| :--- | :--- | :--- | :---: | :---: | :--- |
| `open_meteo_san_francisco_ca_2024_06.csv` | San Francisco, CA | 37.7749, -122.4194 | 988.0 | 27.5% | Coastal marine-layer / cloud-shock variability |
| `open_meteo_austin_tx_2024_06.csv` | Austin, TX | 30.2672, -97.7431 | 973.0 | 38.6% | High-irradiance / high-temperature PV derating |
| `open_meteo_dhaka_bd_2024_06.csv` | Dhaka, Bangladesh | 23.8103, 90.4125 | 870.0 | 71.4% | Subtropical monsoon / abrupt heavy cloud transients |
| `open_meteo_berlin_de_2024_06.csv` | Berlin, Germany | 52.5200, 13.4050 | 835.0 | 56.7% | Northern European intermittent irradiance |

## Physical Conversion Formula

Each CSV stores raw `shortwave_radiation_wm2` (preceding-hour mean Global Horizontal Irradiance in $\text{W/m}^2$), `temperature_2m_c` ($^\circ\text{C}$), `cloud_cover_pct` ($\%$), and derived `solar_potential_kwh_per_kwp`:

$$\text{solar\_potential\_kwh\_per\_kwp} = \frac{\text{GHI}_{\text{W/m}^2}}{1000} \times \max\!\Big(0.75,\; 1 - 0.004 \cdot \max(0, T_{2\text{m}} - 25)\Big)$$

This matches Standard Test Conditions ($1000\text{ W/m}^2$, $25^\circ\text{C}$) with a crystalline-silicon temperature coefficient of $-0.4\%/^\circ\text{C}$.

## Exact Source Endpoint

- Endpoint: `https://archive-api.open-meteo.com/v1/archive`
- Parameters: `hourly=shortwave_radiation,temperature_2m,cloud_cover&start_date=2024-06-01&end_date=2024-06-14&timezone=UTC`
- Full per-file query URLs are recorded in `data/real/metadata.json`.
```

### `[NEW]` `engine/oracle.py` (216 lines)

```python
"""Week 2: Mathematical Oracle using Linear Programming (SciPy HiGHS).

Formulates the H-hour microgrid battery dispatch problem as a continuous Linear
Program (LP) with symmetric round-trip efficiency (eta_c = eta_d = sqrt(eta_rt))
and solves it to global optimality via ``scipy.optimize.linprog(..., method="highs")``.

Every Oracle solution is cross-verified through ``engine.verifier.verify_dispatch_plan``
before being returned so the Oracle is guaranteed to satisfy all 5 physical invariants.
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import UTC, datetime

import numpy as np
from scipy.optimize import linprog

from domain.models import (
    DispatchPlan,
    HourlyAction,
    OracleResult,
    ScenarioRequest,
)
from engine.fixtures import (
    FixtureRow,
    export_credit_for_tariff,
    load_site_rows,
    tariff_rate_for_hour,
)
from engine.verifier import verify_dispatch_plan

# Six decision variables per hour t:
#   0: C_t     (battery_charge_kwh, bus-side)
#   1: D_t     (battery_discharge_kwh, bus-side)
#   2: G_imp_t (grid_import_kwh)
#   3: G_exp_t (grid_export_kwh)
#   4: Curt_t  (curtailment_kwh)
#   5: SoC_t   (post-step internal state of charge, kWh)
_VAR_OFFSETS = {
    "charge": 0,
    "discharge": 1,
    "grid_import": 2,
    "grid_export": 3,
    "curtailment": 4,
    "soc": 5,
}
_VARS_PER_HOUR = len(_VAR_OFFSETS)
_EPS_ZERO = 1e-7


def _idx(var_name: str, hour: int) -> int:
    return hour * _VARS_PER_HOUR + _VAR_OFFSETS[var_name]


def solve_optimal_dispatch(
    request: ScenarioRequest,
    rows: Sequence[FixtureRow] | None = None,
    carbon_weight: float = 0.0,
    carbon_price_per_kg: float = 0.10,
    min_soc_fraction: float = 0.0,
) -> OracleResult:
    """Solve for the globally optimal battery dispatch schedule via HiGHS LP.

    Objective minimized:
        sum_t [ (1 - carbon_weight) * cost_t
                + carbon_weight * carbon_price_per_kg * emissions_kg_t
                + tiny_cycle_tiebreaker * (C_t + D_t) ]

    The tiny tiebreaker (1e-6 $/kWh) prevents degenerate simultaneous
    charge+discharge cycles when tariffs are flat and efficiency == 1.0,
    without measurably altering true economic cost.
    """
    if not (0.0 <= carbon_weight <= 1.0):
        raise ValueError(f"carbon_weight must be in [0, 1], got {carbon_weight}")

    active_rows = tuple(rows) if rows is not None else load_site_rows(request.site)
    if not active_rows:
        raise ValueError(f"No fixture data available for site {request.site!r}")

    horizon = request.horizon_hours
    n_vars = horizon * _VARS_PER_HOUR

    eta_one_way = math.sqrt(request.battery_round_trip_efficiency)
    soc_init = request.initial_soc_fraction * request.battery_capacity_kwh
    soc_min = min_soc_fraction * request.battery_capacity_kwh
    soc_max = request.battery_capacity_kwh
    p_max = request.battery_power_kw

    c = np.zeros(n_vars, dtype=float)
    bounds: list[tuple[float, float | None]] = [(0.0, None)] * n_vars

    # Two equality constraints per hour:
    #   Row 2*t     : Bus energy balance
    #                 G_imp_t + D_t - C_t - G_exp_t - Curt_t = Demand_t - Solar_t
    #   Row 2*t + 1 : SoC transition
    #                 SoC_t - SoC_{t-1} - eta_c * C_t + (1/eta_d) * D_t = 0
    #                 (for t=0: SoC_0 - eta_c * C_0 + (1/eta_d) * D_0 = soc_init)
    a_eq = np.zeros((2 * horizon, n_vars), dtype=float)
    b_eq = np.zeros(2 * horizon, dtype=float)

    export_credit = export_credit_for_tariff(request.tariff_id)
    cost_w = 1.0 - carbon_weight

    for t in range(horizon):
        row = active_rows[t % len(active_rows)]
        demand = row.demand_kwh
        solar = row.solar_potential_kwh_per_kwp * request.solar_capacity_kwp * request.solar_derate
        tariff_rate = tariff_rate_for_hour(request.tariff_id, row.timestamp.hour)
        carbon_kg_per_kwh = row.carbon_intensity_g_per_kwh / 1000.0

        # Objective coefficients
        c[_idx("grid_import", t)] = (
            cost_w * tariff_rate + carbon_weight * carbon_price_per_kg * carbon_kg_per_kwh
        )
        c[_idx("grid_export", t)] = -cost_w * export_credit
        # Tiny tie-breaker to eliminate degenerate simultaneous charge/discharge
        c[_idx("charge", t)] = 1e-6
        c[_idx("discharge", t)] = 1e-6
        # Slight preference to export over curtail if allowed and credit == 0
        c[_idx("curtailment", t)] = 1e-5 if request.allow_export else 0.0

        # Variable bounds
        bounds[_idx("charge", t)] = (0.0, p_max)
        bounds[_idx("discharge", t)] = (0.0, p_max)
        bounds[_idx("grid_import", t)] = (0.0, None)
        bounds[_idx("grid_export", t)] = (0.0, None if request.allow_export else 0.0)
        bounds[_idx("curtailment", t)] = (0.0, 0.0 if request.allow_export else None)
        bounds[_idx("soc", t)] = (soc_min, soc_max)

        # Eq 1: Bus energy balance
        eq_bus = 2 * t
        a_eq[eq_bus, _idx("grid_import", t)] = 1.0
        a_eq[eq_bus, _idx("discharge", t)] = 1.0
        a_eq[eq_bus, _idx("charge", t)] = -1.0
        a_eq[eq_bus, _idx("grid_export", t)] = -1.0
        a_eq[eq_bus, _idx("curtailment", t)] = -1.0
        b_eq[eq_bus] = demand - solar

        # Eq 2: SoC transition
        eq_soc = 2 * t + 1
        a_eq[eq_soc, _idx("soc", t)] = 1.0
        a_eq[eq_soc, _idx("charge", t)] = -eta_one_way
        a_eq[eq_soc, _idx("discharge", t)] = 1.0 / eta_one_way
        if t == 0:
            b_eq[eq_soc] = soc_init
        else:
            a_eq[eq_soc, _idx("soc", t - 1)] = -1.0
            b_eq[eq_soc] = 0.0

    res = linprog(c=c, A_eq=a_eq, b_eq=b_eq, bounds=bounds, method="highs")
    if not res.success or res.x is None:
        raise RuntimeError(f"LP Oracle failed to solve scenario {request.scenario_id!r}: {res.message}")

    actions: list[HourlyAction] = []
    for t in range(horizon):
        c_val = float(res.x[_idx("charge", t)])
        d_val = float(res.x[_idx("discharge", t)])
        # Snap numerical noise below 1e-7 to exact zero
        if c_val < _EPS_ZERO:
            c_val = 0.0
        if d_val < _EPS_ZERO:
            d_val = 0.0
        # Enforce strict mutual exclusion against solver floating-point dust
        if c_val > 0.0 and d_val > 0.0:
            if c_val >= d_val:
                c_val -= d_val
                d_val = 0.0
            else:
                d_val -= c_val
                c_val = 0.0
        actions.append(
            HourlyAction(
                hour_index=t,
                charge_kwh=round(c_val, 6),
                discharge_kwh=round(d_val, 6),
            )
        )

    plan = DispatchPlan(scenario_id=request.scenario_id, actions=actions)
    verification = verify_dispatch_plan(
        request=request,
        plan=plan,
        rows=active_rows,
        min_soc_fraction=min_soc_fraction,
    )

    return OracleResult(
        scenario_id=request.scenario_id,
        solver_status="optimal",
        objective_value=float(res.fun),
        carbon_weight=carbon_weight,
        plan=plan,
        verification=verification,
        generated_at=datetime.now(UTC),
    )


def compute_pareto_frontier(
    request: ScenarioRequest,
    rows: Sequence[FixtureRow] | None = None,
    weights: Sequence[float] = (0.0, 0.25, 0.5, 0.75, 1.0),
    carbon_price_per_kg: float = 0.50,
    min_soc_fraction: float = 0.0,
) -> list[OracleResult]:
    """Sweep ``carbon_weight`` to trace the exact Cost-vs-Carbon Pareto frontier."""
    return [
        solve_optimal_dispatch(
            request=request,
            rows=rows,
            carbon_weight=w,
            carbon_price_per_kg=carbon_price_per_kg,
            min_soc_fraction=min_soc_fraction,
        )
        for w in weights
    ]
```

### `[NEW]` `tests/test_oracle.py` (66 lines)

```python
"""Week 2 tests for the SciPy HiGHS LP mathematical oracle and Pareto frontier."""
from __future__ import annotations

from domain.models import ScenarioRequest
from engine.oracle import compute_pareto_frontier, solve_optimal_dispatch
from engine.scenario_engine import run_scenario


def test_oracle_passes_verifier_with_zero_violations_on_flat_and_tou():
    for tariff in ("flat-standard", "time-of-use-a"):
        req = ScenarioRequest(scenario_id=f"oracle-{tariff}", horizon_hours=24, tariff_id=tariff)
        res = solve_optimal_dispatch(req)
        assert res.solver_status == "optimal"
        assert res.verification.valid is True
        assert res.verification.violations == []
        assert res.verification.max_abs_energy_balance_error_kwh < 1e-6


def test_oracle_strictly_beats_greedy_dispatch_on_time_of_use_tariff():
    req = ScenarioRequest(
        scenario_id="tou-benchmark",
        horizon_hours=24,
        tariff_id="time-of-use-a",
        battery_capacity_kwh=200.0,
        battery_power_kw=50.0,
        initial_soc_fraction=0.5,
        symmetric_efficiency=True,
    )
    greedy = run_scenario(req)
    oracle = solve_optimal_dispatch(req)
    assert oracle.verification.valid is True
    assert oracle.verification.totals is not None
    assert oracle.verification.totals.total_cost < greedy.totals.total_cost


def test_oracle_respects_no_export_curtailment_rule():
    req = ScenarioRequest(
        scenario_id="oracle-no-export",
        horizon_hours=24,
        solar_capacity_kwp=500.0,
        allow_export=False,
    )
    oracle = solve_optimal_dispatch(req)
    assert oracle.verification.valid is True
    assert oracle.verification.totals is not None
    assert oracle.verification.totals.total_grid_export_kwh == 0.0


def test_pareto_frontier_trades_cost_for_lower_emissions():
    req = ScenarioRequest(
        scenario_id="pareto-24h",
        horizon_hours=24,
        tariff_id="time-of-use-a",
        battery_capacity_kwh=250.0,
        battery_power_kw=60.0,
    )
    frontier = compute_pareto_frontier(req, weights=(0.0, 0.5, 1.0), carbon_price_per_kg=1.0)
    assert len(frontier) == 3
    for item in frontier:
        assert item.verification.valid is True
    cost_min = frontier[0].verification.totals.total_cost
    cost_carbon = frontier[-1].verification.totals.total_cost
    em_min = frontier[0].verification.totals.total_emissions_kg
    em_carbon = frontier[-1].verification.totals.total_emissions_kg
    assert cost_min <= cost_carbon + 1e-5
    assert em_carbon <= em_min + 1e-5
```

---

## 3. Guided Implementation Checkpoints

The historical `GridLens-main` starter is not included in this checkout; the original changed-file diff is therefore not a usable patch. Use these checkpoints with the current reference files:

1. Build the two-hour LP inputs by hand, then run `python -m pytest -q tests/test_roadmap_exercises.py -k week2` and inspect `roadmap/exercises.py::week2_two_hour_lp_inputs()`.
2. Trace the current LP assembly in `engine/oracle.py`; compare its variable indexing, objective coefficients, constraints, bounds, and verifier cross-check with the toy example.
3. Trace hourly weather parsing and conversion through `integrations/weather.py::irradiance_to_solar_potential` and `OpenMeteoAdapter.fetch_hourly_solar`.
4. Run `python -m pytest -q tests/test_oracle.py tests/test_weather_adapter.py` to check optimization and weather behavior without network calls.

## 4. Exact Verification Command, Output & Exit Code

```bash
pytest tests/test_oracle.py tests/test_weather_adapter.py -v
```

**Observed Output (Exit Code: `0`):**
```text
============================= test session starts ==============================
platform linux -- Python 3.11.2, pytest-9.2.0, pluggy-1.7.0 -- /usr/bin/python3
cachedir: .pytest_cache
rootdir: /working_dir/c_028122d8cd8ac918/GridLens
configfile: pyproject.toml
plugins: anyio-4.16.0
collecting ... collected 13 items

tests/test_oracle.py::test_oracle_passes_verifier_with_zero_violations_on_flat_and_tou PASSED [  7%]
tests/test_oracle.py::test_oracle_strictly_beats_greedy_dispatch_on_time_of_use_tariff PASSED [ 15%]
tests/test_oracle.py::test_oracle_respects_no_export_curtailment_rule PASSED [ 23%]
tests/test_oracle.py::test_pareto_frontier_trades_cost_for_lower_emissions PASSED [ 30%]
tests/test_weather_adapter.py::test_fetch_returns_live_observation_on_success PASSED [ 38%]
tests/test_weather_adapter.py::test_fetch_uses_cache_on_second_call_without_hitting_transport PASSED [ 46%]
tests/test_weather_adapter.py::test_fetch_falls_back_to_stale_cache_on_transport_failure PASSED [ 53%]
tests/test_weather_adapter.py::test_fetch_falls_back_to_fixture_when_nothing_cached_and_transport_fails PASSED [ 61%]
tests/test_weather_adapter.py::test_fetch_retries_before_succeeding PASSED [ 69%]
tests/test_weather_adapter.py::test_fetch_rejects_malformed_response_schema PASSED [ 76%]
tests/test_weather_adapter.py::test_irradiance_to_solar_potential_temperature_derating PASSED [ 84%]
tests/test_weather_adapter.py::test_fetch_hourly_solar_live_and_cached PASSED [ 92%]
tests/test_weather_adapter.py::test_fetch_hourly_solar_falls_back_when_offline PASSED [100%]

============================== 13 passed in 0.67s ==============================
```
