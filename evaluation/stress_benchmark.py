"""Week 3: 40-Case Adversarial Stress Benchmark Runner.

Evaluates 40 stratified microgrid stress cases (10 Cloud Shocks using real
Open-Meteo data, 10 Tariff Arbitrage Spikes, 10 Boundary Edge Cases, and
10 Multi-Objective Cost-vs-Carbon Conflicts) comparing:
  1. Greedy Baseline (symmetric v2 dispatch)
  2. LP Mathematical Oracle (SciPy HiGHS global optimum)
  3. Raw offline-simulator proposal (Attempt 0 — before verifier feedback)
  4. GridLens Verified LLM (up to 3 test-time repair rounds)

Saves machine-readable JSON to ``docs/benchmark_results.json`` and a human-ready
Markdown summary table to ``docs/benchmark_results.md``.
"""
from __future__ import annotations

import argparse
import csv
import json
from datetime import UTC, datetime
from pathlib import Path

from domain.models import ScenarioRequest
from engine.fixtures import FixtureRow, load_site_rows
from engine.oracle import solve_optimal_dispatch
from engine.scenario_engine import run_scenario
from llm.provider import build_provider_from_settings
from llm.verified_planner import SimulatedLLMPlannerProvider, generate_verified_plan

ROOT = Path(__file__).resolve().parent.parent
STRESS_CASES_PATH = ROOT / "evaluation" / "stress_cases.json"
REAL_DATA_DIR = ROOT / "data" / "real"
DOCS_DIR = ROOT / "docs"


def build_default_40_stress_cases() -> list[dict]:
    """Generate the canonical 40 stratified stress cases deterministically."""
    cases: list[dict] = []

    # Category 1: 10 Cloud Shocks (incorporating real downloaded Open-Meteo profiles)
    real_files = [
        ("open_meteo_dhaka_bd_2024_06.csv", "Dhaka Monsoon"),
        ("open_meteo_san_francisco_ca_2024_06.csv", "San Francisco Marine Layer"),
        ("open_meteo_berlin_de_2024_06.csv", "Berlin Variable Cloud"),
        ("open_meteo_austin_tx_2024_06.csv", "Austin High-Temp Derate"),
    ]
    for i in range(10):
        rf, label = real_files[i % len(real_files)]
        day_offset = (i // len(real_files)) * 24
        cases.append(
            {
                "case_id": f"cloud-shock-{i + 1:02d}",
                "category": "cloud_shock",
                "description": f"{label} day {(i // len(real_files)) + 1} with midday cloud transient",
                "real_solar_csv": rf,
                "day_offset_hours": day_offset,
                "solar_cliff_hours": [11, 12, 13] if i % 2 == 0 else [13, 14],
                "solar_cliff_multiplier": 0.15 if i % 2 == 0 else 0.25,
                "scenario": {
                    "scenario_id": f"cloud-shock-{i + 1:02d}",
                    "horizon_hours": 24,
                    "battery_capacity_kwh": 200.0,
                    "battery_power_kw": 50.0,
                    "initial_soc_fraction": 0.35 + 0.05 * (i % 4),
                    "solar_capacity_kwp": 180.0 + 10.0 * (i % 3),
                    "tariff_id": "time-of-use-a",
                    "allow_export": True,
                },
            }
        )

    # Category 2: 10 Tariff Arbitrage Spikes
    for i in range(10):
        cases.append(
            {
                "case_id": f"tariff-spike-{i + 1:02d}",
                "category": "tariff_spike",
                "description": f"Time-of-use peak arbitrage stress variant #{i + 1}",
                "demand_multiplier": 1.0 + 0.08 * (i % 5),
                "scenario": {
                    "scenario_id": f"tariff-spike-{i + 1:02d}",
                    "horizon_hours": 24,
                    "battery_capacity_kwh": 150.0 + 30.0 * (i % 5),
                    "battery_power_kw": 40.0 + 10.0 * (i % 4),
                    "initial_soc_fraction": 0.20 + 0.10 * (i % 4),
                    "solar_capacity_kwp": 120.0 + 20.0 * (i % 3),
                    "tariff_id": "time-of-use-a",
                    "allow_export": True,
                },
            }
        )

    # Category 3: 10 Boundary Edge Cases (0% / 100% SoC, no export, tiny inverter)
    edge_configs = [
        (0.0, 200.0, 50.0, False, 350.0),
        (1.0, 200.0, 50.0, False, 350.0),
        (0.0, 100.0, 15.0, True, 200.0),
        (1.0, 100.0, 15.0, True, 200.0),
        (0.05, 80.0, 20.0, False, 400.0),
        (0.95, 80.0, 20.0, False, 400.0),
        (0.5, 50.0, 10.0, False, 300.0),
        (0.0, 300.0, 25.0, True, 100.0),
        (1.0, 300.0, 25.0, False, 250.0),
        (0.1, 120.0, 15.0, True, 150.0),
    ]
    for i, (init_soc, cap, pwr, exp, sol) in enumerate(edge_configs):
        cases.append(
            {
                "case_id": f"boundary-edge-{i + 1:02d}",
                "category": "boundary_edge",
                "description": f"Boundary edge: init_soc={init_soc}, cap={cap}kWh, P={pwr}kW, export={exp}",
                "scenario": {
                    "scenario_id": f"boundary-edge-{i + 1:02d}",
                    "horizon_hours": 24,
                    "battery_capacity_kwh": cap,
                    "battery_power_kw": pwr,
                    "initial_soc_fraction": init_soc,
                    "solar_capacity_kwp": sol,
                    "tariff_id": "time-of-use-a" if i % 2 == 0 else "flat-standard",
                    "allow_export": exp,
                },
            }
        )

    # Category 4: 10 Multi-Objective Cost-vs-Carbon Conflicts
    for i in range(10):
        cases.append(
            {
                "case_id": f"multi-obj-{i + 1:02d}",
                "category": "multi_objective_conflict",
                "description": f"Evening carbon surge (x{1.5 + 0.1 * i:.1f}) vs off-peak tariff",
                "evening_carbon_multiplier": round(1.5 + 0.1 * i, 2),
                "scenario": {
                    "scenario_id": f"multi-obj-{i + 1:02d}",
                    "horizon_hours": 24,
                    "battery_capacity_kwh": 220.0,
                    "battery_power_kw": 55.0,
                    "initial_soc_fraction": 0.4 + 0.05 * (i % 4),
                    "solar_capacity_kwp": 140.0 + 15.0 * (i % 3),
                    "tariff_id": "time-of-use-a",
                    "allow_export": True,
                },
            }
        )

    return cases


def load_or_create_stress_cases() -> list[dict]:
    if STRESS_CASES_PATH.exists():
        return json.loads(STRESS_CASES_PATH.read_text())
    cases = build_default_40_stress_cases()
    STRESS_CASES_PATH.write_text(json.dumps(cases, indent=2))
    return cases


def build_rows_for_case(case: dict) -> list[FixtureRow]:
    base_rows = list(load_site_rows("campus-microgrid-a"))[:24]
    real_csv = case.get("real_solar_csv")
    real_solar: list[float] | None = None
    if real_csv and (REAL_DATA_DIR / real_csv).exists():
        with (REAL_DATA_DIR / real_csv).open(newline="") as f:
            reader = list(csv.DictReader(f))
        offset = int(case.get("day_offset_hours", 0))
        slice_rows = reader[offset : offset + 24]
        if len(slice_rows) == 24:
            real_solar = [float(r["solar_potential_kwh_per_kwp"]) for r in slice_rows]

    cliff_hours = set(case.get("solar_cliff_hours", []))
    cliff_mult = float(case.get("solar_cliff_multiplier", 1.0))
    demand_mult = float(case.get("demand_multiplier", 1.0))
    evening_carbon_mult = float(case.get("evening_carbon_multiplier", 1.0))

    rows: list[FixtureRow] = []
    for h, r in enumerate(base_rows):
        sol = real_solar[h] if real_solar is not None else r.solar_potential_kwh_per_kwp
        if h in cliff_hours:
            sol *= cliff_mult
        carb = r.carbon_intensity_g_per_kwh
        if 16 <= r.timestamp.hour <= 21:
            carb *= evening_carbon_mult
        rows.append(
            FixtureRow(
                timestamp=r.timestamp,
                demand_kwh=round(r.demand_kwh * demand_mult, 4),
                solar_potential_kwh_per_kwp=round(sol, 6),
                carbon_intensity_g_per_kwh=round(carb, 2),
            )
        )
    return rows


def run_benchmark(
    providers: list[str] | None = None,
    max_retries: int = 3,
    output_dir: Path | None = None,
) -> dict:
    cases = load_or_create_stress_cases()
    provider_names = providers or ["offline-sim-70b", "offline-sim-8b"]

    results_by_provider: dict[str, list[dict]] = {p: [] for p in provider_names}
    summary_rows: list[dict] = []

    for pname in provider_names:
        raw_violations = 0
        final_violations = 0
        repaired_count = 0
        initially_invalid = 0
        fallback_count = 0
        regrets: list[float] = []
        greedy_regrets: list[float] = []
        oracle_costs: list[float] = []
        verified_costs: list[float] = []
        greedy_costs: list[float] = []
        total_tokens = 0
        total_latency = 0.0

        for case in cases:
            req = ScenarioRequest(**case["scenario"])
            rows = build_rows_for_case(case)

            greedy_res = run_scenario(req.model_copy(update={"symmetric_efficiency": True}), rows=rows)
            oracle_res = solve_optimal_dispatch(req, rows=rows, carbon_weight=0.0)
            oracle_cost = oracle_res.verification.totals.total_cost

            if pname.startswith("offline-sim"):
                aggr = 1.15 if "70b" in pname else 1.35
                prov = SimulatedLLMPlannerProvider(
                    request=req,
                    rows=rows,
                    model_label=pname,
                    aggressiveness=aggr,
                )
            else:
                prov = build_provider_from_settings(pname)

            vplan = generate_verified_plan(
                request=req,
                rows=rows,
                provider=prov,
                max_retries=max_retries,
                fallback_to_greedy=True,
            )

            raw_invalid = vplan.raw_violation_count > 0
            final_invalid = not vplan.valid
            fallback_count += int(vplan.used_fallback)
            if raw_invalid:
                raw_violations += 1
                initially_invalid += 1
                if not final_invalid and not vplan.used_fallback:
                    repaired_count += 1
            if final_invalid:
                final_violations += 1

            ver_cost = vplan.verification.totals.total_cost if (vplan.verification and vplan.verification.totals) else greedy_res.totals.total_cost
            ver_em = vplan.verification.totals.total_emissions_kg if (vplan.verification and vplan.verification.totals) else greedy_res.totals.total_emissions_kg

            denom = max(abs(oracle_cost), 1e-6)
            regret_pct = ((ver_cost - oracle_cost) / denom) * 100.0
            greedy_regret_pct = ((greedy_res.totals.total_cost - oracle_cost) / denom) * 100.0

            regrets.append(regret_pct)
            greedy_regrets.append(greedy_regret_pct)
            oracle_costs.append(oracle_cost)
            verified_costs.append(ver_cost)
            greedy_costs.append(greedy_res.totals.total_cost)
            total_tokens += vplan.total_prompt_tokens + vplan.total_completion_tokens
            total_latency += vplan.total_latency_ms

            results_by_provider[pname].append(
                {
                    "case_id": case["case_id"],
                    "category": case["category"],
                    "greedy_cost": round(greedy_res.totals.total_cost, 2),
                    "greedy_emissions_kg": round(greedy_res.totals.total_emissions_kg, 2),
                    "oracle_cost": round(oracle_cost, 2),
                    "oracle_emissions_kg": round(oracle_res.verification.totals.total_emissions_kg, 2),
                    "raw_violation_count": vplan.raw_violation_count,
                    "final_violation_count": vplan.final_violation_count,
                    "repair_rounds_used": vplan.repair_rounds_used,
                    "used_fallback": vplan.used_fallback,
                    "verified_cost": round(ver_cost, 2),
                    "verified_emissions_kg": round(ver_em, 2),
                    "regret_pct": round(regret_pct, 2),
                }
            )

        n = len(cases)
        summary_rows.append(
            {
                "provider": pname,
                "cases": n,
                "raw_violation_rate_pct": round(100.0 * raw_violations / n, 1),
                "verified_violation_rate_pct": round(100.0 * final_violations / n, 1),
                "repair_recovery_rate_pct": round(
                    100.0 * repaired_count / max(1, initially_invalid), 1
                ),
                "fallback_rate_pct": round(100.0 * fallback_count / n, 1),
                "mean_greedy_cost": round(sum(greedy_costs) / n, 2),
                "mean_oracle_cost": round(sum(oracle_costs) / n, 2),
                "mean_verified_cost": round(sum(verified_costs) / n, 2),
                "mean_greedy_regret_pct": round(sum(greedy_regrets) / n, 2),
                "mean_verified_regret_pct": round(sum(regrets) / n, 2),
                "mean_tokens_per_case": round(total_tokens / n, 1),
                "mean_latency_ms": round(total_latency / n, 2),
            }
        )

    report = {
        "generated_at": datetime.now(UTC).isoformat(),
        "total_cases": len(cases),
        "categories": {
            "cloud_shock": 10,
            "tariff_spike": 10,
            "boundary_edge": 10,
            "multi_objective_conflict": 10,
        },
        "summary": summary_rows,
        "cases": results_by_provider,
    }

    destination = output_dir or DOCS_DIR
    destination.mkdir(parents=True, exist_ok=True)
    (destination / "benchmark_results.json").write_text(json.dumps(report, indent=2))
    _write_markdown_summary(report, destination / "benchmark_results.md")
    return report


def _write_markdown_summary(report: dict, out_path: Path) -> None:
    lines = [
        "# GridLens 40-Case Adversarial Stress Benchmark Results",
        "",
        f"- **Total Cases:** {report['total_cases']} (10 Cloud Shocks with real Open-Meteo irradiance, 10 Tariff Arbitrage Spikes, 10 Boundary Edge Cases, 10 Multi-Objective Conflicts)",
        f"- **Generated At:** `{report['generated_at']}`",
        "",
        "## Summary Table (Offline Simulator vs. Verified Pipeline vs. LP Oracle)",
        "",
        "| Planner / Provider | Raw Violation Rate | Verified Violation Rate | Repair Recovery (no fallback) | Fallback Rate | Mean Greedy Cost | Mean Verified Cost | Mean LP Oracle Cost | Mean Verified Regret |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for s in report["summary"]:
        lines.append(
            f"| `{s['provider']}` | {s['raw_violation_rate_pct']:.1f}% | "
            f"**{s['verified_violation_rate_pct']:.1f}%** | {s['repair_recovery_rate_pct']:.1f}% | "
            f"{s['fallback_rate_pct']:.1f}% | "
            f"${s['mean_greedy_cost']:.2f} | ${s['mean_verified_cost']:.2f} | "
            f"${s['mean_oracle_cost']:.2f} | {s['mean_verified_regret_pct']:.2f}% |"
        )
    out_path.write_text("\n".join(lines) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run GridLens 40-case adversarial benchmark.")
    parser.add_argument(
        "--providers",
        default="offline-sim-70b,offline-sim-8b",
        help="Comma-separated list of providers (e.g. offline-sim-70b,groq,openrouter).",
    )
    parser.add_argument("--max-retries", type=int, default=3)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DOCS_DIR,
        help="Directory for JSON/Markdown reports (defaults to docs/).",
    )
    args = parser.parse_args()
    providers = [p.strip() for p in args.providers.split(",") if p.strip()]
    report = run_benchmark(
        providers=providers,
        max_retries=args.max_retries,
        output_dir=args.output_dir,
    )
    print(json.dumps(report["summary"], indent=2))


if __name__ == "__main__":
    main()
