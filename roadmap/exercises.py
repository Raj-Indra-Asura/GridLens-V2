"""Small, runnable calculations used by the GridLens learning roadmap."""
from __future__ import annotations

import math

import numpy as np
from scipy.optimize import linprog


def week1_hand_worked_example() -> list[dict[str, float]]:
    """Reproduce the three-hour battery table in Week 1 learning notes."""
    eta = math.sqrt(0.90)
    soc = 50.0
    inputs = (
        (60.0, 0.0, 40.0, 0.0),
        (50.0, 80.0, 10.0, 0.0),
        (90.0, 10.0, 0.0, 45.0),
    )
    results = []

    for hour, (demand, solar, charge, discharge) in enumerate(inputs):
        soc_change = eta * charge - discharge / eta
        soc += soc_change
        net_bus = demand + charge - solar - discharge
        imports = max(0.0, net_bus)
        exports = max(0.0, -net_bus)
        heat_loss = charge * (1.0 - eta) + discharge * (1.0 / eta - 1.0)
        results.append(
            {
                "hour": float(hour),
                "soc_change_kwh": soc_change,
                "soc_kwh": soc,
                "grid_import_kwh": imports,
                "grid_export_kwh": exports,
                "heat_loss_kwh": heat_loss,
                "cost": imports * 0.18 - exports * 0.06,
            }
        )
    return results


def week2_two_hour_lp_inputs() -> tuple[np.ndarray, np.ndarray, np.ndarray, list[tuple]]:
    """Build the 12-variable, 4-equality LP from Week 2's tiny example."""
    hours = 2
    variables_per_hour = 6
    eta = math.sqrt(0.90)
    capacity_kwh = 50.0
    power_kw = 50.0
    import_rates = (0.12, 0.32)
    export_credit = 0.08

    def idx(hour: int, variable: int) -> int:
        return hour * variables_per_hour + variable

    # Per-hour variable order: charge, discharge, import, export, curtailment, SoC.
    objective = np.zeros(hours * variables_per_hour)
    bounds: list[tuple[float, float | None]] = []
    for hour in range(hours):
        objective[idx(hour, 0)] = 1e-6
        objective[idx(hour, 1)] = 1e-6
        objective[idx(hour, 2)] = import_rates[hour]
        objective[idx(hour, 3)] = -export_credit
        bounds.extend(
            [
                (0.0, power_kw),
                (0.0, power_kw),
                (0.0, None),
                (0.0, None),
                (0.0, 0.0),
                (0.0, capacity_kwh),
            ]
        )

    equalities = np.zeros((2 * hours, hours * variables_per_hour))
    right_hand_side = np.array([50.0, 0.0, 50.0, 0.0])
    for hour in range(hours):
        bus_row = 2 * hour
        soc_row = bus_row + 1
        equalities[bus_row, idx(hour, 0)] = -1.0
        equalities[bus_row, idx(hour, 1)] = 1.0
        equalities[bus_row, idx(hour, 2)] = 1.0
        equalities[bus_row, idx(hour, 3)] = -1.0
        equalities[bus_row, idx(hour, 4)] = -1.0

        equalities[soc_row, idx(hour, 0)] = -eta
        equalities[soc_row, idx(hour, 1)] = 1.0 / eta
        equalities[soc_row, idx(hour, 5)] = 1.0
        if hour:
            equalities[soc_row, idx(hour - 1, 5)] = -1.0

    return objective, equalities, right_hand_side, bounds


def solve_week2_two_hour_example():
    """Solve the Week 2 toy LP with the same HiGHS method used by the app."""
    objective, equalities, rhs, bounds = week2_two_hour_lp_inputs()
    return linprog(
        c=objective,
        A_eq=equalities,
        b_eq=rhs,
        bounds=bounds,
        method="highs",
    )


def week3_metric_example() -> dict[str, float]:
    """Calculate benchmark rates and mean valid-plan regret for four toy cases."""
    cases = (
        {"raw_valid": False, "final_valid": True, "plan_cost": 14.0, "oracle_cost": 10.0, "used_fallback": False},
        {"raw_valid": True, "final_valid": True, "plan_cost": 10.0, "oracle_cost": 10.0, "used_fallback": False},
        {"raw_valid": False, "final_valid": False, "plan_cost": None, "oracle_cost": 20.0, "used_fallback": False},
        {"raw_valid": True, "final_valid": True, "plan_cost": 20.0, "oracle_cost": 20.0, "used_fallback": False},
    )
    initially_invalid = sum(not case["raw_valid"] for case in cases)
    repaired = sum(
        not case["raw_valid"] and case["final_valid"] and not case["used_fallback"]
        for case in cases
    )
    regrets = [
        (case["plan_cost"] - case["oracle_cost"]) / abs(case["oracle_cost"]) * 100.0
        for case in cases
        if case["final_valid"]
    ]
    return {
        "raw_violation_rate_pct": 100.0
        * sum(not case["raw_valid"] for case in cases)
        / len(cases),
        "final_violation_rate_pct": 100.0
        * sum(not case["final_valid"] for case in cases)
        / len(cases),
        "repair_recovery_rate_pct": 100.0 * repaired / initially_invalid,
        "fallback_rate_pct": 100.0
        * sum(case["used_fallback"] for case in cases)
        / len(cases),
        "mean_verified_regret_pct": sum(regrets) / len(regrets),
    }
