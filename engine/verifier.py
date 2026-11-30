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
