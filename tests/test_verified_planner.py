"""Week 3 tests for the test-time compute Generate -> Verify -> Repair loop."""
from __future__ import annotations

import json

from domain.models import DispatchPlan, HourlyAction, ScenarioRequest
from llm.provider import CompletionRequest, CompletionResponse, LLMProvider
from llm.verified_planner import extract_json_payload, generate_verified_plan


class _ScriptedProvider(LLMProvider):
    name = "scripted-mock"

    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self._idx = 0
        self.model = "scripted-v1"

    def complete(self, request: CompletionRequest) -> CompletionResponse:
        text = self._responses[min(self._idx, len(self._responses) - 1)]
        self._idx += 1
        return CompletionResponse(
            text=text,
            model=self.model,
            provider=self.name,
            prompt_tokens_estimate=100,
            completion_tokens_estimate=50,
        )


def _valid_plan_json(scenario_id: str, horizon: int) -> str:
    plan = DispatchPlan(
        scenario_id=scenario_id,
        actions=[HourlyAction(hour_index=h, charge_kwh=0.0, discharge_kwh=0.0) for h in range(horizon)],
    )
    return json.dumps(plan.model_dump())


def _invalid_soc_plan_json(scenario_id: str, horizon: int) -> str:
    actions = [HourlyAction(hour_index=h, charge_kwh=0.0, discharge_kwh=0.0) for h in range(horizon)]
    actions[0] = HourlyAction(hour_index=0, charge_kwh=0.0, discharge_kwh=999.0)
    return json.dumps(DispatchPlan(scenario_id=scenario_id, actions=actions).model_dump())


def test_extract_json_payload_handles_markdown_fences():
    raw = 'Here is your plan:\n```json\n{"scenario_id": "x", "actions": []}\n```\nEnjoy!'
    parsed = extract_json_payload(raw)
    assert parsed["scenario_id"] == "x"


def test_first_try_valid_json_succeeds_with_zero_repairs():
    req = ScenarioRequest(scenario_id="first-try", horizon_hours=4)
    prov = _ScriptedProvider([_valid_plan_json("first-try", 4)])
    res = generate_verified_plan(req, provider=prov, max_retries=3)
    assert res.valid is True
    assert res.repair_rounds_used == 0
    assert res.raw_violation_count == 0
    assert res.final_violation_count == 0
    assert res.used_fallback is False


def test_invalid_physics_repaired_on_retry_two():
    req = ScenarioRequest(scenario_id="repair-2", horizon_hours=4)
    prov = _ScriptedProvider(
        [
            _invalid_soc_plan_json("repair-2", 4),
            _invalid_soc_plan_json("repair-2", 4),
            _valid_plan_json("repair-2", 4),
        ]
    )
    res = generate_verified_plan(req, provider=prov, max_retries=3)
    assert res.valid is True
    assert res.raw_violation_count > 0
    assert res.final_violation_count == 0
    assert res.repair_rounds_used == 2
    assert res.used_fallback is False


def test_malformed_json_recovered_on_retry_one():
    req = ScenarioRequest(scenario_id="bad-json", horizon_hours=4)
    prov = _ScriptedProvider(
        [
            "Sure! Here is a non-JSON explanation without braces.",
            f"```json\n{_valid_plan_json('bad-json', 4)}\n```",
        ]
    )
    res = generate_verified_plan(req, provider=prov, max_retries=3)
    assert res.valid is True
    assert res.rounds[0].parse_error is not None
    assert res.repair_rounds_used == 1
    assert res.final_violation_count == 0


def test_exhausted_retries_falls_back_safely_or_reports_invalid():
    req = ScenarioRequest(scenario_id="exhausted", horizon_hours=4)
    prov = _ScriptedProvider([_invalid_soc_plan_json("exhausted", 4)])

    # With fallback_to_greedy=True, safely falls back to valid schedule
    res_fb = generate_verified_plan(req, provider=prov, max_retries=2, fallback_to_greedy=True)
    assert res_fb.used_fallback is True
    assert res_fb.valid is True
    assert res_fb.final_violation_count == 0

    # With fallback_to_greedy=False, reports invalid cleanly
    prov2 = _ScriptedProvider([_invalid_soc_plan_json("exhausted", 4)])
    res_no_fb = generate_verified_plan(req, provider=prov2, max_retries=2, fallback_to_greedy=False)
    assert res_no_fb.used_fallback is False
    assert res_no_fb.valid is False
    assert res_no_fb.final_violation_count > 0
