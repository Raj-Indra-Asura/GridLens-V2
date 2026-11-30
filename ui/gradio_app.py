from __future__ import annotations

import gradio as gr
import plotly.graph_objects as go

from domain.models import ForecastMethod, ScenarioRequest
from engine.compare import compare_scenarios
from engine.fixtures import load_tariffs
from engine.forecast import run_forecast
from engine.oracle import solve_optimal_dispatch
from engine.scenario_engine import run_scenario
from llm.conversation import SessionRegistry
from llm.provider import PROVIDER_DESCRIPTIONS, PROVIDER_MODELS, build_provider_from_settings
from llm.verified_planner import generate_verified_plan
from rag.answer import answer_question
from ui.charts import (
    battery_soc_figure,
    citations_markdown,
    comparison_table_markdown,
    demand_generation_grid_figure,
    forecast_figure,
    kpi_summary_markdown,
    warnings_markdown,
)

_SESSIONS = SessionRegistry()


def _run(
    scenario_id: str,
    horizon_hours: int,
    battery_capacity_kwh: float,
    battery_power_kw: float,
    solar_capacity_kwp: float,
    tariff_id: str,
    allow_export: bool,
):
    if not scenario_id or not scenario_id.strip():
        raise gr.Error("scenario_id must not be blank")
    request = ScenarioRequest(
        scenario_id=scenario_id.strip(),
        horizon_hours=int(horizon_hours),
        battery_capacity_kwh=float(battery_capacity_kwh),
        battery_power_kw=float(battery_power_kw),
        solar_capacity_kwp=float(solar_capacity_kwp),
        tariff_id=tariff_id,
        allow_export=allow_export,
    )
    result = run_scenario(request)
    session = _SESSIONS.get_or_create("default")
    session.remember_scenario(result)
    return (
        demand_generation_grid_figure(result),
        battery_soc_figure(result),
        kpi_summary_markdown(result),
        warnings_markdown(result),
    )


def _forecast(
    site: str,
    horizon_hours: int,
    method: str,
    as_of_hour_index: int = 0,
):
    result = run_forecast(
        site=site,
        horizon_hours=int(horizon_hours),
        method=ForecastMethod(method),
        as_of_hour_index=int(as_of_hour_index),
    )
    status = f"Forecast generated: {len(result.points)} hours using {result.method.value}"
    return forecast_figure(result), status


def _compare(
    base_id: str,
    candidate_id: str,
    battery_capacity_diff: float = 0.0,
):
    base_result = run_scenario(ScenarioRequest(scenario_id=base_id, horizon_hours=24))
    candidate_result = run_scenario(
        ScenarioRequest(
            scenario_id=candidate_id,
            horizon_hours=24,
            battery_capacity_kwh=max(0.0, 200.0 + float(battery_capacity_diff)),
        )
    )
    comparison = compare_scenarios(base_result, candidate_result)
    return comparison_table_markdown(comparison)


def _ask(
    question: str,
    provider: str = "Local (Offline)",
    model: str = "local-deterministic",
    api_key: str = "",
):
    session = _SESSIONS.get_or_create("default")
    result = answer_question(
        question=question,
        scenario_result=session.last_scenario,
        provider_name=provider,
        model_name=model,
        api_key=api_key.strip() or None,
    )
    return result.answer, citations_markdown(result.citations)


def _run_verifier_and_oracle(
    scenario_id: str,
    horizon_hours: int,
    battery_capacity_kwh: float,
    battery_power_kw: float,
    tariff_id: str,
    max_retries: int,
    provider: str = "Local (Offline)",
    api_key: str = "",
):
    req = ScenarioRequest(
        scenario_id=(scenario_id or "verified-demo").strip(),
        horizon_hours=int(horizon_hours),
        battery_capacity_kwh=float(battery_capacity_kwh),
        battery_power_kw=float(battery_power_kw),
        tariff_id=tariff_id,
        symmetric_efficiency=True,
    )
    greedy = run_scenario(req)
    oracle = solve_optimal_dispatch(req)
    prov = None
    if provider != "Local (Offline)" and api_key.strip():
        prov = build_provider_from_settings(provider_name=provider, api_key=api_key.strip())
    vplan = generate_verified_plan(req, provider=prov, max_retries=int(max_retries))

    raw_round = vplan.rounds[0] if vplan.rounds else None
    raw_vcount = vplan.raw_violation_count
    raw_lines = [
        f"### 🔴 Raw LLM Attempt 0 — {raw_vcount} Physical Violation(s)",
    ]
    if raw_round and raw_round.violations:
        for v in raw_round.violations[:6]:
            raw_lines.append(f"- **Hour {v.hour_index} (`{v.rule}`)**: {v.message}")
    elif raw_vcount == 0:
        raw_lines.append("- Passed all 5 physical invariants on the first attempt.")
    raw_md = "\n".join(raw_lines)

    ver_cost = vplan.verification.totals.total_cost if (vplan.verification and vplan.verification.totals) else 0.0
    oracle_cost = oracle.verification.totals.total_cost if oracle.verification.totals else 0.0
    regret = ((ver_cost - oracle_cost) / max(abs(oracle_cost), 1e-6)) * 100.0
    status_badge = "🟢 VALID (0 Violations)" if vplan.valid else f"🔴 INVALID ({vplan.final_violation_count} Violations)"

    summary_md = (
        f"### {status_badge}\n\n"
        f"| Strategy | 24h Cost ($) | Emissions (kg CO2e) | Physics Violations | Regret vs. Oracle |\n"
        f"| :--- | :---: | :---: | :---: | :---: |\n"
        f"| **Greedy Baseline** | ${greedy.totals.total_cost:,.2f} | {greedy.totals.total_emissions_kg:,.1f} | 0 | "
        f"{((greedy.totals.total_cost - oracle_cost) / max(abs(oracle_cost), 1e-6)) * 100:.2f}% |\n"
        f"| **GridLens Verified LLM** (`{vplan.model}`, {vplan.repair_rounds_used} repair round(s)) | "
        f"**${ver_cost:,.2f}** | {vplan.verification.totals.total_emissions_kg:,.1f} | **{vplan.final_violation_count}** | **{regret:.2f}%** |\n"
        f"| **LP Mathematical Oracle (HiGHS)** | **${oracle_cost:,.2f}** | "
        f"{oracle.verification.totals.total_emissions_kg:,.1f} | **0** | **0.00%** |\n"
    )

    hours = [r.hour_index for r in oracle.verification.records]
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=hours,
            y=[r.soc_fraction * 100 for r in oracle.verification.records],
            name="LP Oracle SoC (%)",
            mode="lines+markers",
            line={"color": "#1D4ED8", "width": 2.5},
        )
    )
    if vplan.verification and vplan.verification.records:
        fig.add_trace(
            go.Scatter(
                x=hours,
                y=[r.soc_fraction * 100 for r in vplan.verification.records],
                name="Verified LLM SoC (%)",
                mode="lines",
                line={"color": "#059669", "width": 2.2},
            )
        )
    fig.add_trace(
        go.Scatter(
            x=hours,
            y=[r.soc_fraction * 100 for r in greedy.records],
            name="Greedy Baseline SoC (%)",
            mode="lines",
            line={"color": "#64748B", "dash": "dash"},
        )
    )
    fig.add_trace(
        go.Bar(
            x=hours,
            y=[r.tariff_rate_per_kwh * 200 for r in greedy.records],
            name="Tariff Rate (scaled x200)",
            opacity=0.22,
            marker_color="#DC2626",
        )
    )
    fig.update_layout(
        title="Battery SoC Trajectory vs. Tariff Window (Verified LLM vs. LP Oracle vs. Greedy)",
        xaxis_title="Hour",
        yaxis_title="State of Charge (%)",
        yaxis_range=[0, 105],
        template="plotly_white",
        legend={"orientation": "h", "yanchor": "bottom", "y": 1.02, "xanchor": "right", "x": 1.0},
    )
    return raw_md, summary_md, fig


def build_app() -> gr.Blocks:
    tariff_ids = sorted(load_tariffs().keys())
    with gr.Blocks(title="GridLens") as demo:
        gr.Markdown("# ⚡ GridLens v2 — Verified Microgrid Physics, LP Oracle & AI Planner")
        gr.Markdown(
            "Verify AI-generated battery schedules against deterministic energy physics, benchmark "
            "against the SciPy HiGHS LP Oracle, and explore live solar scenarios fully offline."
        )

        with gr.Tabs():
            with gr.TabItem("🛡️ Physics Verifier & Repair Loop"):
                with gr.Row():
                    with gr.Column(scale=1):
                        ver_id = gr.Textbox(label="Scenario ID", value="tou-verified-demo")
                        ver_horizon = gr.Slider(6, 72, value=24, step=1, label="Horizon (hours)")
                        ver_cap = gr.Slider(50, 500, value=200, step=10, label="Battery Capacity (kWh)")
                        ver_pwr = gr.Slider(10, 200, value=50, step=5, label="Battery Power (kW)")
                        ver_tariff = gr.Dropdown(
                            choices=tariff_ids,
                            value="time-of-use-a" if "time-of-use-a" in tariff_ids else tariff_ids[0],
                            label="Tariff",
                        )
                        ver_retries = gr.Slider(0, 5, value=3, step=1, label="Max Repair Rounds")
                        ver_provider = gr.Dropdown(
                            choices=list(PROVIDER_MODELS.keys()),
                            value="Local (Offline)",
                            label="Planner Provider",
                        )
                        ver_key = gr.Textbox(label="API Key (optional)", type="password")
                        ver_button = gr.Button("Run Verifier + Repair Loop + LP Oracle", variant="primary")
                    with gr.Column(scale=2):
                        ver_raw_out = gr.Markdown(label="Raw LLM Attempt 0")
                        ver_summary_out = gr.Markdown(label="Verified Repair vs LP Oracle")
                        ver_chart = gr.Plot(label="SoC & Tariff Comparison")

                ver_button.click(
                    fn=_run_verifier_and_oracle,
                    inputs=[ver_id, ver_horizon, ver_cap, ver_pwr, ver_tariff, ver_retries, ver_provider, ver_key],
                    outputs=[ver_raw_out, ver_summary_out, ver_chart],
                )

            with gr.TabItem("⚡ Scenario"):
                with gr.Row():
                    with gr.Column(scale=1):
                        scenario_id = gr.Textbox(label="Scenario ID", value="baseline")
                        horizon_hours = gr.Slider(1, 168, value=24, step=1, label="Horizon (hours)")
                        battery_capacity_kwh = gr.Slider(0, 1000, value=200, step=10, label="Battery capacity (kWh)")
                        battery_power_kw = gr.Slider(0, 500, value=50, step=5, label="Battery power (kW)")
                        solar_capacity_kwp = gr.Slider(0, 1000, value=150, step=10, label="Solar capacity (kWp)")
                        tariff_id = gr.Dropdown(choices=tariff_ids, value=tariff_ids[0], label="Tariff")
                        allow_export = gr.Checkbox(value=True, label="Allow grid export")
                        run_button = gr.Button("Run scenario", variant="primary")
                    with gr.Column(scale=2):
                        kpi_output = gr.Markdown(label="KPI summary")
                        warnings_output = gr.Markdown(label="Warnings")
                        demand_chart = gr.Plot(label="Demand / generation / grid")
                        soc_chart = gr.Plot(label="Battery state of charge")

                run_button.click(
                    fn=_run,
                    inputs=[
                        scenario_id, horizon_hours, battery_capacity_kwh,
                        battery_power_kw, solar_capacity_kwp, tariff_id, allow_export,
                    ],
                    outputs=[demand_chart, soc_chart, kpi_output, warnings_output],
                )

            with gr.TabItem("📈 Forecast"):
                with gr.Row():
                    with gr.Column(scale=1):
                        fc_site = gr.Textbox(label="Site", value="campus-microgrid-a")
                        fc_horizon = gr.Slider(1, 168, value=48, step=1, label="Forecast horizon (hours)")
                        fc_method = gr.Dropdown(
                            choices=[m.value for m in ForecastMethod],
                            value=ForecastMethod.SEASONAL_NAIVE.value,
                            label="Method",
                        )
                        fc_as_of = gr.Number(value=0, label="As of hour index")
                        fc_button = gr.Button("Generate forecast", variant="primary")
                    with gr.Column(scale=2):
                        fc_status = gr.Markdown()
                        fc_chart = gr.Plot(label="Forecasted demand & solar")

                fc_button.click(
                    fn=_forecast,
                    inputs=[fc_site, fc_horizon, fc_method, fc_as_of],
                    outputs=[fc_chart, fc_status],
                )

            with gr.TabItem("⚖️ Compare"):
                with gr.Row():
                    with gr.Column(scale=1):
                        cmp_base = gr.Textbox(label="Base Scenario ID", value="no-battery")
                        cmp_cand = gr.Textbox(label="Candidate Scenario ID", value="with-battery")
                        cmp_diff = gr.Slider(-200, 800, value=300, step=50, label="Battery Capacity Delta (kWh)")
                        cmp_button = gr.Button("Compare scenarios", variant="primary")
                    with gr.Column(scale=2):
                        cmp_output = gr.Markdown()

                cmp_button.click(
                    fn=_compare,
                    inputs=[cmp_base, cmp_cand, cmp_diff],
                    outputs=[cmp_output],
                )

            with gr.TabItem("📚 Docs Q&A"):
                with gr.Row():
                    with gr.Column(scale=1):
                        ask_input = gr.Textbox(
                            label="Question",
                            value="How is battery round-trip efficiency modeled?",
                            lines=3,
                        )
                        default_provider = "Local (Offline)"
                        provider_dropdown = gr.Dropdown(
                            choices=list(PROVIDER_MODELS.keys()),
                            value=default_provider,
                            label="LLM Provider",
                        )
                        model_dropdown = gr.Dropdown(
                            choices=PROVIDER_MODELS[default_provider],
                            value=PROVIDER_MODELS[default_provider][0],
                            label="Model",
                            allow_custom_value=True,
                        )
                        api_key_input = gr.Textbox(
                            label="API Key (optional)",
                            placeholder="Leave blank to use environment variable or offline fallback",
                            type="password",
                        )
                        provider_info = gr.Markdown(
                            value=PROVIDER_DESCRIPTIONS[default_provider]
                        )
                        ask_button = gr.Button("Ask", variant="primary")
                    with gr.Column(scale=2):
                        ask_answer = gr.Markdown(label="Answer")
                        ask_sources = gr.Markdown(label="Citations & Sources")

                def _on_provider_change(provider_choice: str):
                    models = PROVIDER_MODELS.get(provider_choice, ["local-deterministic"])
                    default_model = models[0] if models else ""
                    desc = PROVIDER_DESCRIPTIONS.get(provider_choice, "")
                    return gr.update(choices=models, value=default_model), desc

                provider_dropdown.change(
                    fn=_on_provider_change,
                    inputs=[provider_dropdown],
                    outputs=[model_dropdown, provider_info],
                )

                ask_button.click(
                    fn=_ask,
                    inputs=[ask_input, provider_dropdown, model_dropdown, api_key_input],
                    outputs=[ask_answer, ask_sources],
                )

    return demo


def main() -> None:
    build_app().launch(theme=gr.themes.Soft())


if __name__ == "__main__":
    main()