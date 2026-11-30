# ⚡ GridLens — Deterministic Microgrid Physics Verifier, LP Oracle & MCP Server

**GridLens stops AI agents from hallucinating impossible battery schedules.**<br>
It wraps any LLM in a strict deterministic physics verifier (5 non-negotiable energy invariants), grades every schedule against a provably optimal **SciPy HiGHS Linear Programming Oracle**, tests reliability across a **40-case adversarial benchmark** (including real Open-Meteo solar irradiance data), and exposes every capability over the **Model Context Protocol (MCP)**.

> **Core Principle:** AI proposes strategy; Python enforces physics. Every $\text{kWh}$, state-of-charge bound, dollar, and $\text{kg CO}_2$ is verified deterministically before acceptance.

---

## 40-Case Adversarial Stress Benchmark Results

Evaluated across 40 stratified stress cases (**10 Cloud Shocks** using real downloaded Open-Meteo ERA5 solar data from Dhaka, San Francisco, Berlin, and Austin; **10 Tariff Arbitrage Spikes**; **10 Boundary Edge Cases**; **10 Multi-Objective Cost-vs-Carbon Conflicts**):

**These results use deterministic offline simulator providers, not hosted LLMs.** The 0.0% final violation rate includes safe fallbacks; the table reports model repair and fallback rates separately. See the [Week 3 notes](roadmap/week-03-test-time-repair-and-benchmark/learning-notes.md) for the optional real-provider benchmark.

| Planner / Provider | Raw Violation Rate | Verified Violation Rate | Repair Recovery (no fallback) | Fallback Rate | Mean Greedy Cost | Mean Verified Cost | Mean LP Oracle Cost | Mean Verified Regret |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `offline-sim-70b` | 97.5% | **0.0%** | 43.6% | 55.0% | $313.83 | $309.66 | $285.92 | 8.98% |
| `offline-sim-8b` | 97.5% | **0.0%** | 43.6% | 55.0% | $313.83 | $309.66 | $285.92 | 8.98% |

![Fig 3: Offline simulator proposal vs. verified pipeline violation rate](docs/figures/fig3_hallucination_vs_repair.png)

![Fig 4: Cost-vs-Carbon Pareto Frontier](docs/figures/fig4_cost_carbon_pareto.png)

---

## System Architecture

```text
  External AI Hosts (Claude Desktop / VS Code / Agents)     Web Browser / REST Clients
                         │                                      │               │
                         ▼                                      ▼               ▼
                mcp_server.py (MCP v2)                 ui/gradio_app.py    app/main.py (FastAPI)
                         └──────────────────┬───────────────────┴───────────────┘
                                            ▼
             ┌──────────────────────────────────────────────────────────────┐
             │                  Core Deterministic Engine                   │
             │  • engine/verifier.py       (5 symmetric physics invariants) │
             │  • engine/oracle.py         (SciPy HiGHS LP + Pareto solver) │
             │  • engine/scenario_engine.py (hourly microgrid simulation)   │
             │  • llm/verified_planner.py  (Generate -> Verify -> Repair)   │
             │  • integrations/weather.py  (Open-Meteo live hourly solar)   │
             └──────────────────────────────────────────────────────────────┘
```

---

## Embedded Learning Roadmap

The [`roadmap/`](roadmap/README.md) contains a Week 0 orientation and four guided weeks. This checkout is the completed reference implementation, not the historical starter repository or a set of week-by-week Git snapshots. Start with [`roadmap/week-00-orientation.md`](roadmap/week-00-orientation.md) for setup, workflow, and the runnable exercises; each later week includes learning notes, a reference walkthrough, and a checkpoint.

- **Week 1:** [`roadmap/week-01-physics-and-verifier/`](roadmap/week-01-physics-and-verifier/) — Physics audit, symmetric $\sqrt{\eta}$ efficiency, and deterministic verifier (`engine/verifier.py`)
- **Week 2:** [`roadmap/week-02-lp-oracle-and-live-solar/`](roadmap/week-02-lp-oracle-and-live-solar/) — SciPy HiGHS LP Oracle (`engine/oracle.py`), real Open-Meteo datasets (`data/real/`), and live hourly solar (`integrations/weather.py`)
- **Week 3:** [`roadmap/week-03-test-time-repair-and-benchmark/`](roadmap/week-03-test-time-repair-and-benchmark/) — Test-time compute repair loop (`llm/verified_planner.py`), 40-case benchmark, and 4 diagnostic figures (`docs/figures/`)
- **Week 4:** [`roadmap/week-04-mcp-protocol-ui-and-portfolio/`](roadmap/week-04-mcp-protocol-ui-and-portfolio/) — Official MCP SDK v2 server (`mcp_server.py`), FastAPI endpoints, Gradio Verifier tab, and portfolio launch

---

## Quickstart (Runs 100% Offline, Zero API Keys Required)

```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Run the full test suite (154 tests)
pytest -q

# 3. Reproduce the 40-case benchmark and all 4 diagnostic figures
python -m evaluation.stress_benchmark
python -m evaluation.plot_diagnostics

# 4. Launch services
uvicorn app.main:app --reload       # FastAPI REST API (http://127.0.0.1:8000/docs)
python -m ui.gradio_app             # Gradio UI (Verifier + LP Oracle + Docs Q&A)
python mcp_server.py                # MCP Server over stdio (5 tools)
```

### Key REST Endpoints (`app/main.py`)
- `POST /verify` — Audit any `DispatchPlan` against all 5 physical invariants
- `POST /optimize` — Compute the globally optimal HiGHS LP schedule (+ optional `carbon_weight`)
- `POST /plan/verified` — Run the Generate $\to$ Verify $\to$ Repair loop with full round telemetry
- `POST /api/scenarios/run`, `POST /api/scenarios/compare`, `GET /api/forecast`, `POST /api/explain`

### MCP Server Tools (`mcp_server.py`)
1. `simulate_scenario`
2. `verify_dispatch_plan`
3. `solve_optimal_schedule`
4. `compare_scenarios`
5. `get_live_solar_forecast`

To connect from VS Code, install the project dependencies into `.venv`, then add this to `.vscode/mcp.json`:

```json
{
  "servers": {
    "gridlens": {
      "type": "stdio",
      "command": "${workspaceFolder}/.venv/bin/python",
      "args": ["${workspaceFolder}/mcp_server.py"]
    }
  }
}
```

On Windows, use `${workspaceFolder}\\.venv\\Scripts\\python.exe` as the command. Claude Desktop and MCP Inspector examples are in the [Week 4 learning notes](roadmap/week-04-mcp-protocol-ui-and-portfolio/learning-notes.md).

---

## Real-World Solar Datasets (`data/real/`)

Four real 336-hour (June 1–14, 2024) historical hourly irradiance and weather datasets from the [Open-Meteo Historical Weather API](https://open-meteo.com/en/docs/historical-weather-api) (ERA5 reanalysis, CC BY 4.0) are bundled in `data/real/` for San Francisco, Austin, Dhaka, and Berlin. See [`data/real/PROVENANCE.md`](data/real/PROVENANCE.md) for exact URLs and STC temperature-derating formulas.

## License

MIT License — see [`LICENSE`](LICENSE).
