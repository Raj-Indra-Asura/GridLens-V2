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
