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
