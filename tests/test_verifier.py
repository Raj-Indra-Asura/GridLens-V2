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
