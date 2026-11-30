# Week 4 Implementation Guide: MCP Open Protocol, UI/API & Portfolio Launch

> **Reference-code note:** The source listings below are the completed reference implementation. The `[NEW]`/`[MODIFIED]` tags and before/after trees describe the original curriculum's intended sequence, not checkoutable snapshots. The historical starter and changed-file diffs are not available here; checkpoints are guided code-reading tasks, not patches to apply.

---

## 1. Historical Context and Current Reference State

### Historical State Described by the Roadmap (Not Included Here)

```text
GridLens/ (After Week 3)
├── app/main.py                   # /health, /api/scenarios/{run,compare}, /api/forecast, /api/explain
├── ui/gradio_app.py              # Scenario, Forecast, Compare, Ask GridLens tabs
├── README.md                     # Legacy RAG-first README
├── requirements.txt              # Missing scipy, mcp, matplotlib
└── tests/                        # Historical test counts are not verifiable here
```

### New Repository State (After Week 4)
```text
GridLens/ (After Week 4 — Final Complete Repository)
├── mcp_server.py                 # [NEW] Official MCP Python SDK v2 server exposing 5 deterministic tools
├── app/main.py                   # [MODIFIED] +POST /verify, POST /optimize, POST /plan/verified
├── ui/gradio_app.py              # [MODIFIED] +Primary 'Physics Verifier & Repair Loop' tab + secondary 'Docs Q&A' tab
├── requirements.txt              # [MODIFIED] +scipy, mcp>=2.0.0, matplotlib
├── docs/limitations.md           # [MODIFIED] Updated with v2 symmetric physics, real Open-Meteo data, honest RAG scope
├── README.md                     # [MODIFIED] Rewritten portfolio README with benchmark table & embedded Figs 3 & 4
└── tests/
    └── test_mcp_server.py        # [NEW] MCP tool registration/invocation + new FastAPI route tests
```

---

## 2. Exact New Files Created in Week 4

### `[NEW]` `mcp_server.py` (159 lines)

```python
"""Week 4: Model Context Protocol (MCP) Server for GridLens (Official MCP SDK v2).

Exposes GridLens's deterministic physics engine, verifier, LP oracle, scenario
comparator, and live Open-Meteo solar irradiance adapter over JSON-RPC stdio so
external AI hosts (Claude Desktop, VS Code Copilot, MCP Inspector, or custom
agents) can invoke verified energy math directly.

Run locally:
    python mcp_server.py
"""
from __future__ import annotations

from mcp.server.mcpserver import MCPServer

from domain.models import DispatchPlan, HourlyAction, ScenarioRequest
from engine.compare import compare_scenarios as _compare_scenarios
from engine.oracle import solve_optimal_dispatch as _solve_optimal_dispatch
from engine.scenario_engine import run_scenario as _run_scenario
from engine.verifier import verify_dispatch_plan as _verify_dispatch_plan
from integrations.weather import OpenMeteoAdapter

mcp = MCPServer("GridLens")
_weather_adapter = OpenMeteoAdapter()


@mcp.tool()
def simulate_scenario(
    scenario_id: str = "mcp-sim",
    site: str = "campus-microgrid-a",
    horizon_hours: int = 24,
    battery_capacity_kwh: float = 200.0,
    battery_power_kw: float = 50.0,
    battery_round_trip_efficiency: float = 0.90,
    initial_soc_fraction: float = 0.5,
    solar_capacity_kwp: float = 150.0,
    solar_derate: float = 0.85,
    tariff_id: str = "flat-standard",
    allow_export: bool = True,
    symmetric_efficiency: bool = True,
) -> dict:
    """Run a deterministic greedy microgrid simulation and return hourly KPIs and totals."""
    req = ScenarioRequest(
        scenario_id=scenario_id,
        site=site,
        horizon_hours=horizon_hours,
        battery_capacity_kwh=battery_capacity_kwh,
        battery_power_kw=battery_power_kw,
        battery_round_trip_efficiency=battery_round_trip_efficiency,
        initial_soc_fraction=initial_soc_fraction,
        solar_capacity_kwp=solar_capacity_kwp,
        solar_derate=solar_derate,
        tariff_id=tariff_id,
        allow_export=allow_export,
        symmetric_efficiency=symmetric_efficiency,
    )
    return _run_scenario(req).model_dump(mode="json")


@mcp.tool()
def verify_dispatch_plan(
    scenario_id: str,
    actions: list[dict],
    site: str = "campus-microgrid-a",
    horizon_hours: int = 24,
    battery_capacity_kwh: float = 200.0,
    battery_power_kw: float = 50.0,
    battery_round_trip_efficiency: float = 0.90,
    initial_soc_fraction: float = 0.5,
    solar_capacity_kwp: float = 150.0,
    tariff_id: str = "time-of-use-a",
    allow_export: bool = True,
    min_soc_fraction: float = 0.0,
) -> dict:
    """Audit a proposed hourly battery schedule against all 5 physical invariants.

    Each item in ``actions`` must be ``{"hour_index": int, "charge_kwh": float, "discharge_kwh": float}``.
    Returns ``valid``, structured ``violations``, hourly ``records``, and ``totals``.
    """
    req = ScenarioRequest(
        scenario_id=scenario_id,
        site=site,
        horizon_hours=horizon_hours,
        battery_capacity_kwh=battery_capacity_kwh,
        battery_power_kw=battery_power_kw,
        battery_round_trip_efficiency=battery_round_trip_efficiency,
        initial_soc_fraction=initial_soc_fraction,
        solar_capacity_kwp=solar_capacity_kwp,
        tariff_id=tariff_id,
        allow_export=allow_export,
    )
    plan = DispatchPlan(
        scenario_id=scenario_id,
        actions=[HourlyAction(**a) for a in actions],
    )
    return _verify_dispatch_plan(req, plan, min_soc_fraction=min_soc_fraction).model_dump(mode="json")


@mcp.tool()
def solve_optimal_schedule(
    scenario_id: str = "mcp-oracle",
    site: str = "campus-microgrid-a",
    horizon_hours: int = 24,
    battery_capacity_kwh: float = 200.0,
    battery_power_kw: float = 50.0,
    battery_round_trip_efficiency: float = 0.90,
    initial_soc_fraction: float = 0.5,
    solar_capacity_kwp: float = 150.0,
    tariff_id: str = "time-of-use-a",
    allow_export: bool = True,
    carbon_weight: float = 0.0,
    min_soc_fraction: float = 0.0,
) -> dict:
    """Compute the globally optimal LP battery schedule via SciPy HiGHS and cross-verify physics."""
    req = ScenarioRequest(
        scenario_id=scenario_id,
        site=site,
        horizon_hours=horizon_hours,
        battery_capacity_kwh=battery_capacity_kwh,
        battery_power_kw=battery_power_kw,
        battery_round_trip_efficiency=battery_round_trip_efficiency,
        initial_soc_fraction=initial_soc_fraction,
        solar_capacity_kwp=solar_capacity_kwp,
        tariff_id=tariff_id,
        allow_export=allow_export,
    )
    return _solve_optimal_dispatch(
        req,
        carbon_weight=carbon_weight,
        min_soc_fraction=min_soc_fraction,
    ).model_dump(mode="json")


@mcp.tool()
def compare_scenarios(
    base_scenario: dict,
    candidate_scenario: dict,
) -> dict:
    """Run two microgrid scenarios and compute exact Python KPI deltas (cost, emissions, renewables)."""
    base_res = _run_scenario(ScenarioRequest(**base_scenario))
    cand_res = _run_scenario(ScenarioRequest(**candidate_scenario))
    return _compare_scenarios(base_res, cand_res).model_dump(mode="json")


@mcp.tool()
def get_live_solar_forecast(
    latitude: float,
    longitude: float,
    hours: int = 24,
) -> dict:
    """Fetch live hourly solar irradiance (W/m^2) and STC-derated kWh/kWp potential from Open-Meteo."""
    return _weather_adapter.fetch_hourly_solar(
        latitude=latitude,
        longitude=longitude,
        hours=hours,
    ).model_dump(mode="json")


if __name__ == "__main__":
    mcp.run()
```

### `tests/test_mcp_server.py` (136 lines)

Current runnable tests: [`tests/test_mcp_server.py`](../../tests/test_mcp_server.py). The suite includes an actual stdio client/server handshake and a `tools/list` schema check.

## 3. Guided Implementation Checkpoints

The historical `GridLens-main` starter is not included in this checkout, so these old unified diffs cannot serve as a reproducible patch series. Trace the finished reference instead:

1. Follow `mcp_server.py` tool functions into their engine functions and confirm the adapters contain no duplicate battery calculations.
2. Follow `POST /verify`, `POST /optimize`, and `POST /plan/verified` in `app/main.py` into the same shared engine/planner code.
3. Compare the UI's Verifier tab with the typed API results in `ui/gradio_app.py` and `domain/models.py`.
4. Configure a local MCP host using the tested examples in `learning-notes.md`, then run `python -m pytest -q tests/test_mcp_server.py`.

## 4. Exact Verification Command, Output & Exit Code

```bash
pytest -q
```

**Observed Output (Exit Code: `0`):**
```text
........................................................................ [ 48%]
........................................................................ [ 96%]
......                                                                   [100%]
154 passed (runtime varies by environment)
```
