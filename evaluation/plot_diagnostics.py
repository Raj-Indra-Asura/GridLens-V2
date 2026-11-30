"""Week 3: Automated Empirical Diagnostic & Benchmark Plot Generator.

Produces all 4 diagnostic figures in ``docs/figures/`` (both publication-ready
PNGs via Matplotlib and interactive HTML via Plotly):
  1. fig1_energy_balance_residuals.png — 100 random feasible plans flat at 0.00 kWh
  2. fig2_soc_and_tariff_overlay.png   — LP Oracle vs Greedy SoC over time-of-use-a tariff
  3. fig3_hallucination_vs_repair.png  — Offline simulator proposal vs verified pipeline
  4. fig4_cost_carbon_pareto.png       — Exact Cost-vs-Carbon Pareto Frontier
"""
from __future__ import annotations

import json
import math
import random
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import plotly.graph_objects as go

from domain.models import DispatchPlan, HourlyAction, ScenarioRequest
from engine.oracle import compute_pareto_frontier, solve_optimal_dispatch
from engine.scenario_engine import run_scenario
from engine.verifier import verify_dispatch_plan
from evaluation.stress_benchmark import run_benchmark

ROOT = Path(__file__).resolve().parent.parent
FIG_DIR = ROOT / "docs" / "figures"
BENCHMARK_JSON = ROOT / "docs" / "benchmark_results.json"


def plot_fig1_energy_balance_residuals() -> Path:
    rng = random.Random(42)
    req = ScenarioRequest(scenario_id="residual-audit", horizon_hours=24)
    eta = math.sqrt(req.battery_round_trip_efficiency)
    residuals = []
    for trial in range(100):
        soc = req.initial_soc_fraction * req.battery_capacity_kwh
        actions = []
        for h in range(24):
            mode = rng.choice(["charge", "discharge", "idle"])
            if mode == "charge":
                c = rng.uniform(0.0, max(0.0, min(req.battery_power_kw, (req.battery_capacity_kwh - soc) / eta)))
                d = 0.0
                soc += c * eta
            elif mode == "discharge":
                d = rng.uniform(0.0, max(0.0, min(req.battery_power_kw, soc * eta)))
                c = 0.0
                soc -= d / eta
            else:
                c, d = 0.0, 0.0
            actions.append(HourlyAction(hour_index=h, charge_kwh=round(c, 6), discharge_kwh=round(d, 6)))
        res = verify_dispatch_plan(req, DispatchPlan(scenario_id=f"mc-{trial}", actions=actions))
        residuals.append(res.max_abs_energy_balance_error_kwh)

    fig, ax = plt.subplots(figsize=(9, 4.2), dpi=150)
    ax.plot(range(1, 101), residuals, color="#0F766E", linewidth=2.0, label="Max |Energy Balance Residual| (kWh)")
    ax.axhline(1e-6, color="#DC2626", linestyle="--", linewidth=1.2, label="Tolerance Threshold (1e-6 kWh)")
    ax.set_ylim(-2e-7, 1.5e-6)
    ax.set_xlabel("Random Feasible 24-Hour Dispatch Plan Trial (#)")
    ax.set_ylabel("Max Absolute Residual (kWh)")
    ax.set_title("Fig 1: Energy Conservation Residual Across 100 Random Feasible Plans (Flat at 0.00 kWh)")
    ax.grid(alpha=0.25)
    ax.legend(loc="upper right")
    plt.tight_layout()
    out_png = FIG_DIR / "fig1_energy_balance_residuals.png"
    fig.savefig(out_png)
    plt.close(fig)

    pfig = go.Figure()
    pfig.add_trace(go.Scatter(x=list(range(1, 101)), y=residuals, mode="lines", name="Max |Residual| (kWh)"))
    pfig.update_layout(title="Fig 1: Energy Balance Residuals (100 Random Plans)", template="plotly_white")
    pfig.write_html(FIG_DIR / "fig1_energy_balance_residuals.html", include_plotlyjs="cdn")
    return out_png


def plot_fig2_soc_and_tariff_overlay() -> Path:
    req = ScenarioRequest(
        scenario_id="tou-overlay",
        horizon_hours=24,
        tariff_id="time-of-use-a",
        battery_capacity_kwh=200.0,
        battery_power_kw=50.0,
        initial_soc_fraction=0.5,
        symmetric_efficiency=True,
    )
    greedy = run_scenario(req)
    oracle = solve_optimal_dispatch(req)

    hours = [r.hour_index for r in greedy.records]
    greedy_soc = [r.soc_fraction * 100 for r in greedy.records]
    oracle_soc = [r.soc_fraction * 100 for r in oracle.verification.records]
    tariffs = [r.tariff_rate_per_kwh for r in greedy.records]

    fig, ax1 = plt.subplots(figsize=(9.5, 4.6), dpi=150)
    ax1.step(hours, oracle_soc, where="mid", color="#1D4ED8", linewidth=2.4, label=f"LP Oracle SoC (%) — Cost ${oracle.verification.totals.total_cost:.2f}")
    ax1.step(hours, greedy_soc, where="mid", color="#64748B", linestyle="--", linewidth=1.8, label=f"Greedy Baseline SoC (%) — Cost ${greedy.totals.total_cost:.2f}")
    ax1.set_xlabel("Hour of Day (0–23)")
    ax1.set_ylabel("Battery State of Charge (%)")
    ax1.set_ylim(-5, 108)
    ax1.axvspan(16, 21, color="#FEE2E2", alpha=0.45, label="Peak Tariff Window ($0.32/kWh)")
    ax1.grid(alpha=0.25)

    ax2 = ax1.twinx()
    ax2.step(hours, tariffs, where="mid", color="#DC2626", linewidth=1.6, alpha=0.85, label="Tariff Rate ($/kWh)")
    ax2.set_ylabel("Tariff Rate ($/kWh)", color="#DC2626")
    ax2.set_ylim(0, 0.40)

    lines1, labels1 = ax1.get_legend_handles_labels()
    lines2, labels2 = ax2.get_legend_handles_labels()
    ax1.legend(lines1 + lines2, labels1 + labels2, loc="upper left", fontsize=8.5)
    ax1.set_title("Fig 2: LP Oracle Arbitrage vs. Greedy Baseline Under Time-of-Use Tariff")
    plt.tight_layout()
    out_png = FIG_DIR / "fig2_soc_and_tariff_overlay.png"
    fig.savefig(out_png)
    plt.close(fig)

    pfig = go.Figure()
    pfig.add_trace(go.Scatter(x=hours, y=oracle_soc, mode="lines+markers", name="LP Oracle SoC (%)"))
    pfig.add_trace(go.Scatter(x=hours, y=greedy_soc, mode="lines", line={"dash": "dash"}, name="Greedy SoC (%)"))
    pfig.update_layout(title="Fig 2: Battery SoC vs Time-of-Use Tariff", template="plotly_white")
    pfig.write_html(FIG_DIR / "fig2_soc_and_tariff_overlay.html", include_plotlyjs="cdn")
    return out_png


def plot_fig3_hallucination_vs_repair(report: dict) -> Path:
    summary = report["summary"]
    labels = [s["provider"] for s in summary]
    raw_rates = [s["raw_violation_rate_pct"] for s in summary]
    ver_rates = [s["verified_violation_rate_pct"] for s in summary]

    x = range(len(labels))
    width = 0.34

    fig, ax = plt.subplots(figsize=(8.8, 4.6), dpi=150)
    b1 = ax.bar([i - width / 2 for i in x], raw_rates, width, color="#DC2626", label="Offline Simulator (Attempt 0)")
    b2 = ax.bar([i + width / 2 for i in x], ver_rates, width, color="#059669", label="Verified Pipeline (repair + fallback)")

    for bar in b1:
        h = bar.get_height()
        ax.annotate(f"{h:.1f}%", (bar.get_x() + bar.get_width() / 2, h), ha="center", va="bottom", fontweight="bold", fontsize=10)
    for bar in b2:
        h = bar.get_height()
        ax.annotate(f"{h:.1f}%", (bar.get_x() + bar.get_width() / 2, h + 1.5), ha="center", va="bottom", fontweight="bold", color="#059669", fontsize=10)

    ax.set_xticks(list(x))
    ax.set_xticklabels(labels)
    ax.set_ylim(0, 128)
    ax.set_ylabel("Physical Violation Rate (%) Across 40 Stress Cases")
    ax.set_title("Fig 3: Offline Simulator Proposal vs. Verified Pipeline Violation Rate")
    ax.grid(axis="y", alpha=0.25)
    ax.legend(loc="upper right")
    plt.tight_layout()
    out_png = FIG_DIR / "fig3_hallucination_vs_repair.png"
    fig.savefig(out_png)
    plt.close(fig)

    pfig = go.Figure(
        data=[
            go.Bar(name="Offline Simulator (Attempt 0)", x=labels, y=raw_rates, marker_color="#DC2626"),
            go.Bar(name="Verified Pipeline (repair + fallback)", x=labels, y=ver_rates, marker_color="#059669"),
        ]
    )
    pfig.update_layout(barmode="group", title="Fig 3: Offline Simulator vs Verified Pipeline Violation Rate (%)", template="plotly_white")
    pfig.write_html(FIG_DIR / "fig3_hallucination_vs_repair.html", include_plotlyjs="cdn")
    return out_png


def plot_fig4_cost_carbon_pareto(report: dict) -> Path:
    req = ScenarioRequest(
        scenario_id="pareto-curve",
        horizon_hours=24,
        tariff_id="time-of-use-a",
        battery_capacity_kwh=250.0,
        battery_power_kw=60.0,
        symmetric_efficiency=True,
    )
    weights = [0.0, 0.15, 0.30, 0.50, 0.70, 0.85, 1.0]
    frontier = compute_pareto_frontier(req, weights=weights, carbon_price_per_kg=1.0)
    greedy = run_scenario(req)

    f_costs = [f.verification.totals.total_cost for f in frontier]
    f_ems = [f.verification.totals.total_emissions_kg for f in frontier]

    fig, ax = plt.subplots(figsize=(8.8, 4.6), dpi=150)
    ax.plot(f_costs, f_ems, marker="o", color="#1D4ED8", linewidth=2.2, label="LP Oracle Pareto Frontier (lambda in [0, 1])")
    ax.scatter([greedy.totals.total_cost], [greedy.totals.total_emissions_kg], color="#D97706", s=110, zorder=5, label="Greedy Baseline")
    ax.margins(x=0.08, y=0.14)
    ax.annotate("Min Cost\n(lambda=0)", (f_costs[0], f_ems[0]), textcoords="offset points", xytext=(10, -14), fontsize=8.5)
    ax.annotate("Min Carbon\n(lambda=1)", (f_costs[-1], f_ems[-1]), textcoords="offset points", xytext=(10, 2), fontsize=8.5)
    ax.annotate("Greedy", (greedy.totals.total_cost, greedy.totals.total_emissions_kg), textcoords="offset points", xytext=(8, -4), fontsize=8.5, color="#B45309")

    ax.set_xlabel("Total 24-Hour Operating Cost ($)")
    ax.set_ylabel("Total Grid Carbon Emissions (kg CO2e)")
    ax.set_title("Fig 4: Cost-vs-Carbon Pareto Frontier (LP Oracle vs. Greedy Dispatch)")
    ax.grid(alpha=0.25)
    ax.legend(loc="upper right")
    plt.tight_layout()
    out_png = FIG_DIR / "fig4_cost_carbon_pareto.png"
    fig.savefig(out_png)
    plt.close(fig)

    pfig = go.Figure()
    pfig.add_trace(go.Scatter(x=f_costs, y=f_ems, mode="lines+markers", name="LP Oracle Pareto Frontier"))
    pfig.add_trace(go.Scatter(x=[greedy.totals.total_cost], y=[greedy.totals.total_emissions_kg], mode="markers", marker={"size": 12}, name="Greedy Baseline"))
    pfig.update_layout(title="Fig 4: Cost-vs-Carbon Pareto Frontier", xaxis_title="Cost ($)", yaxis_title="Emissions (kg CO2e)", template="plotly_white")
    pfig.write_html(FIG_DIR / "fig4_cost_carbon_pareto.html", include_plotlyjs="cdn")
    return out_png


def generate_all_plots() -> list[Path]:
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    if BENCHMARK_JSON.exists():
        report = json.loads(BENCHMARK_JSON.read_text())
    else:
        report = run_benchmark()

    paths = [
        plot_fig1_energy_balance_residuals(),
        plot_fig2_soc_and_tariff_overlay(),
        plot_fig3_hallucination_vs_repair(report),
        plot_fig4_cost_carbon_pareto(report),
    ]
    return paths


if __name__ == "__main__":
    generated = generate_all_plots()
    for p in generated:
        print("Generated:", p)
