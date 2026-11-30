"""Week 4 tests for MCP server tool registration/invocation and new FastAPI endpoints."""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from fastapi.testclient import TestClient
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

import mcp_server
from app.main import app


def test_mcp_server_exposes_wire_schema_over_stdio():
    async def inspect_server():
        root = Path(__file__).resolve().parents[1]
        server = StdioServerParameters(
            command=sys.executable,
            args=["mcp_server.py"],
            cwd=root,
        )
        async with (
            stdio_client(server) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session,
        ):
            await session.initialize()
            tools = await session.list_tools()
            tool = next(item for item in tools.tools if item.name == "verify_dispatch_plan")
            wire_schema = tool.model_dump(by_alias=True)
            assert "inputSchema" in wire_schema
            assert "input_schema" not in wire_schema

            result = await session.call_tool(
                "simulate_scenario",
                {"scenario_id": "stdio-smoke", "horizon_hours": 2},
            )
            assert result.is_error is not True
            payload = json.loads(result.content[0].text)
            assert payload["scenario_id"] == "stdio-smoke"
            assert len(payload["records"]) == 2

    asyncio.run(inspect_server())


def test_mcp_server_registers_all_five_tools():
    tools = asyncio.run(mcp_server.mcp.list_tools())
    names = {t.name for t in tools}
    expected = {
        "simulate_scenario",
        "verify_dispatch_plan",
        "solve_optimal_schedule",
        "compare_scenarios",
        "get_live_solar_forecast",
    }
    assert expected.issubset(names)
    for t in tools:
        if t.name in expected:
            assert t.description
            assert isinstance(t.input_schema, dict)


def test_mcp_tools_execute_end_to_end():
    sim = mcp_server.simulate_scenario(scenario_id="mcp-test-sim", horizon_hours=6)
    assert sim["scenario_id"] == "mcp-test-sim"
    assert len(sim["records"]) == 6

    oracle = mcp_server.solve_optimal_schedule(scenario_id="mcp-test-opt", horizon_hours=6)
    assert oracle["solver_status"] == "optimal"
    assert oracle["verification"]["valid"] is True

    actions = oracle["plan"]["actions"]
    ver = mcp_server.verify_dispatch_plan(
        scenario_id="mcp-test-opt",
        actions=actions,
        horizon_hours=6,
    )
    assert ver["valid"] is True
    assert ver["violations"] == []

    cmp_res = mcp_server.compare_scenarios(
        base_scenario={"scenario_id": "b", "horizon_hours": 6, "battery_capacity_kwh": 0.0},
        candidate_scenario={"scenario_id": "c", "horizon_hours": 6, "battery_capacity_kwh": 200.0},
    )
    assert cmp_res["base_scenario_id"] == "b"
    assert "total_cost" in cmp_res["kpi_deltas"]


def test_fastapi_verify_optimize_and_verified_plan_endpoints():
    client = TestClient(app)

    opt_resp = client.post(
        "/optimize",
        json={
            "scenario": {
                "scenario_id": "api-opt",
                "horizon_hours": 6,
                "tariff_id": "time-of-use-a",
            },
            "carbon_weight": 0.0,
        },
    )
    assert opt_resp.status_code == 200
    opt_data = opt_resp.json()
    assert opt_data["solver_status"] == "optimal"
    assert opt_data["verification"]["valid"] is True

    ver_resp = client.post(
        "/verify",
        json={
            "scenario": {
                "scenario_id": "api-opt",
                "horizon_hours": 6,
                "tariff_id": "time-of-use-a",
            },
            "plan": opt_data["plan"],
        },
    )
    assert ver_resp.status_code == 200
    assert ver_resp.json()["valid"] is True

    plan_resp = client.post(
        "/plan/verified",
        json={
            "scenario": {
                "scenario_id": "api-vplan",
                "horizon_hours": 6,
                "tariff_id": "time-of-use-a",
            },
            "max_retries": 3,
        },
    )
    assert plan_resp.status_code == 200
    plan_data = plan_resp.json()
    assert plan_data["valid"] is True
    assert plan_data["final_violation_count"] == 0
