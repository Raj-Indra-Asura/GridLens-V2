"""Core Pydantic data contracts shared by the engine, API, RAG, MCP and UI layers.

Design rule:
    These models are the single source of truth for what a "scenario",
    "dispatch plan", "verification result", "oracle result", and
    "verified LLM plan" are. The deterministic engine, verifier, LP oracle,
    FastAPI layer, MCP server, RAG layer and Gradio UI all import from here.
"""
from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ForecastMethod(str, Enum):
    """Supported forecast baselines."""

    SEASONAL_NAIVE = "seasonal_naive"
    ROLLING_MEAN = "rolling_mean"


class ScenarioRequest(BaseModel):
    """Everything needed to deterministically run one scenario.

    All fields have explicit bounds so the engine never has to guess and so
    the API can reject bad input with a clear 422 error.
    """

    scenario_id: str = Field(
        ..., min_length=1, max_length=64,
        description="Caller-supplied identifier, echoed back on the result.",
    )
    site: str = Field(
        default="campus-microgrid-a",
        description="Which fixture site/profile to load demand & solar from.",
    )
    horizon_hours: int = Field(
        default=24, ge=1, le=168,
        description="Number of hourly steps to simulate (max 1 week).",
    )
    battery_capacity_kwh: float = Field(default=200.0, ge=0, le=100_000)
    battery_power_kw: float = Field(default=50.0, ge=0, le=100_000)
    battery_round_trip_efficiency: float = Field(default=0.90, gt=0, le=1.0)
    initial_soc_fraction: float = Field(default=0.5, ge=0.0, le=1.0)
    solar_capacity_kwp: float = Field(default=150.0, ge=0, le=100_000)
    solar_derate: float = Field(
        default=0.85, gt=0, le=1.0,
        description="Inverter/soiling/temperature derating factor.",
    )
    tariff_id: str = Field(default="flat-standard")
    carbon_source: str = Field(default="default-grid")
    allow_export: bool = Field(
        default=True,
        description="If False, unstored surplus solar is curtailed, not exported.",
    )
    forecast_method: ForecastMethod = Field(default=ForecastMethod.SEASONAL_NAIVE)
    symmetric_efficiency: bool = Field(
        default=False,
        description=(
            "If True, applies sqrt(eta) loss symmetrically on both charge and "
            "discharge (v2 physics). Defaults to False for legacy v1 parity."
        ),
    )

    @field_validator("scenario_id")
    @classmethod
    def _no_whitespace_only(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("scenario_id must not be blank")
        return value.strip()


class HourlyRecord(BaseModel):
    """One simulated hour of a scenario. This is the atomic, chart-ready row."""

    timestamp: datetime
    hour_index: int = Field(ge=0)
    demand_kwh: float
    solar_generation_kwh: float
    battery_charge_kwh: float = Field(ge=0)
    battery_discharge_kwh: float = Field(ge=0)
    battery_loss_kwh: float = Field(ge=0)
    soc_kwh: float = Field(ge=0)
    soc_fraction: float = Field(ge=0)
    grid_import_kwh: float = Field(ge=0)
    grid_export_kwh: float = Field(ge=0)
    curtailment_kwh: float = Field(ge=0)
    tariff_rate_per_kwh: float = Field(ge=0)
    cost: float
    carbon_intensity_g_per_kwh: float = Field(ge=0)
    emissions_kg: float
    energy_balance_error_kwh: float
    violations: list[str] = Field(default_factory=list)


class Totals(BaseModel):
    """Scenario-level KPIs, all computed in Python from the hourly records."""

    total_demand_kwh: float
    total_solar_generation_kwh: float
    total_grid_import_kwh: float
    total_grid_export_kwh: float
    total_curtailment_kwh: float
    total_cost: float
    total_emissions_kg: float
    self_consumption_ratio: float = Field(
        ge=0, le=1, description="Solar used on-site or stored / total solar."
    )
    renewable_fraction: float = Field(
        ge=0, le=1, description="Demand met by solar+battery / total demand."
    )


class Diagnostics(BaseModel):
    """Engine self-checks, surfaced so failures are never silent."""

    max_abs_energy_balance_error_kwh: float
    total_violation_count: int
    engine_version: str


class ScenarioResult(BaseModel):
    """Full, reproducible output of running one scenario."""

    scenario_id: str
    request: ScenarioRequest
    records: list[HourlyRecord]
    totals: Totals
    diagnostics: Diagnostics
    generated_at: datetime


class ForecastPoint(BaseModel):
    timestamp: datetime
    hour_index: int = Field(ge=0)
    predicted_demand_kwh: float
    predicted_solar_generation_kwh: float


class ForecastResult(BaseModel):
    site: str
    method: ForecastMethod
    horizon_hours: int = Field(ge=1, le=168)
    points: list[ForecastPoint]
    generated_at: datetime


class ScenarioComparison(BaseModel):
    """Deterministic diff between two already-computed scenario results."""

    base_scenario_id: str
    candidate_scenario_id: str
    kpi_deltas: dict[str, float]
    narrative_points: list[str]
    generated_at: datetime


class ScenarioCompareRequest(BaseModel):
    base: ScenarioRequest
    candidate: ScenarioRequest


class SourceReference(BaseModel):
    """A citation pointing back at a retrieved knowledge-base chunk (RAG)."""

    doc_id: str
    title: str
    path: str
    chunk_id: str
    score: float
    snippet: str

    model_config = ConfigDict(frozen=True)


class ExplanationRequest(BaseModel):
    """Request payload for the cited explanation endpoint."""

    question: str = Field(..., min_length=1, description="Question to answer.")
    scenario: ScenarioRequest | None = None
    comparison: ScenarioCompareRequest | None = None
    top_k: int = Field(default=4, ge=0)
    similarity_threshold: float = Field(default=0.30, ge=0.0, le=1.0)
    provider: str | None = None
    model: str | None = None

    @field_validator("question")
    @classmethod
    def _no_blank_question(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("question must not be blank")
        return value.strip()


class ExplanationResult(BaseModel):
    """Full cited explanation result."""

    question: str
    answer: str
    citations: list[SourceReference] = Field(default_factory=list)
    insufficient_evidence: bool = False
    provider: str = "none"
    generated_at: datetime


# ---------------------------------------------------------------------------
# Week 1: Deterministic Physics Verifier Contracts
# ---------------------------------------------------------------------------


class HourlyAction(BaseModel):
    """One hour of an externally proposed battery dispatch schedule."""

    hour_index: int = Field(ge=0)
    charge_kwh: float = Field(default=0.0, description="Bus-side energy drawn to charge battery (kWh).")
    discharge_kwh: float = Field(default=0.0, description="Bus-side energy delivered from battery (kWh).")


class DispatchPlan(BaseModel):
    """Complete hourly battery dispatch schedule proposed by an AI, user, or LP oracle."""

    scenario_id: str = Field(..., min_length=1, max_length=64)
    actions: list[HourlyAction] = Field(default_factory=list)


class PhysicsViolation(BaseModel):
    """Machine-readable physical invariant failure for deterministic grading and LLM repair."""

    hour_index: int
    rule: str
    expected_limit: float
    actual_value: float
    message: str


class VerificationResult(BaseModel):
    """Full physics audit outcome for a candidate DispatchPlan."""

    scenario_id: str
    valid: bool
    violations: list[PhysicsViolation] = Field(default_factory=list)
    records: list[HourlyRecord] = Field(default_factory=list)
    totals: Totals | None = None
    max_abs_energy_balance_error_kwh: float = 0.0
    generated_at: datetime


class VerifyPlanRequest(BaseModel):
    """HTTP request payload for POST /verify."""

    scenario: ScenarioRequest
    plan: DispatchPlan
    min_soc_fraction: float = Field(default=0.0, ge=0.0, le=1.0)


# ---------------------------------------------------------------------------
# Week 2: Mathematical Oracle (LP) & Live Hourly Solar Contracts
# ---------------------------------------------------------------------------


class OptimizeRequest(BaseModel):
    """HTTP request payload for POST /optimize."""

    scenario: ScenarioRequest
    carbon_weight: float = Field(default=0.0, ge=0.0, le=1.0)
    carbon_price_per_kg: float = Field(default=0.10, ge=0.0, le=10.0)
    min_soc_fraction: float = Field(default=0.0, ge=0.0, le=1.0)


class OracleResult(BaseModel):
    """Globally optimal LP battery schedule + cross-verified physics result."""

    scenario_id: str
    solver_status: str
    objective_value: float
    carbon_weight: float
    plan: DispatchPlan
    verification: VerificationResult
    generated_at: datetime


class HourlySolarPoint(BaseModel):
    """One hour of live or archived solar irradiance and derived PV potential."""

    timestamp: datetime
    shortwave_radiation_wm2: float = Field(ge=0)
    temperature_c: float
    cloud_cover_pct: float = Field(ge=0, le=100)
    solar_potential_kwh_per_kwp: float = Field(ge=0)


class HourlySolarForecast(BaseModel):
    """Live or fallback hourly solar irradiance forecast from Open-Meteo."""

    source: str
    latitude: float
    longitude: float
    fetched_at: datetime
    is_stale: bool
    points: list[HourlySolarPoint]


# ---------------------------------------------------------------------------
# Week 3: Test-Time Compute Repair Loop Contracts
# ---------------------------------------------------------------------------


class RepairRound(BaseModel):
    """Telemetry for a single Generate -> Verify -> Repair iteration."""

    attempt: int = Field(ge=0)
    parse_error: str | None = None
    violation_count: int = Field(ge=0)
    violations: list[PhysicsViolation] = Field(default_factory=list)
    total_cost: float | None = None
    total_emissions_kg: float | None = None
    prompt_tokens_estimate: int = Field(default=0, ge=0)
    completion_tokens_estimate: int = Field(default=0, ge=0)
    latency_ms: float = Field(default=0.0, ge=0.0)


class VerifiedPlanRequest(BaseModel):
    """HTTP request payload for POST /plan/verified."""

    scenario: ScenarioRequest
    max_retries: int = Field(default=3, ge=0, le=5)
    provider: str | None = None
    model: str | None = None
    min_soc_fraction: float = Field(default=0.0, ge=0.0, le=1.0)


class VerifiedPlanResult(BaseModel):
    """Complete trace of a test-time-verified LLM dispatch generation run."""

    scenario_id: str
    provider: str
    model: str
    valid: bool
    used_fallback: bool = False
    raw_violation_count: int = Field(ge=0)
    final_violation_count: int = Field(ge=0)
    repair_rounds_used: int = Field(ge=0)
    rounds: list[RepairRound] = Field(default_factory=list)
    plan: DispatchPlan | None = None
    verification: VerificationResult | None = None
    total_prompt_tokens: int = Field(default=0, ge=0)
    total_completion_tokens: int = Field(default=0, ge=0)
    total_latency_ms: float = Field(default=0.0, ge=0.0)
    generated_at: datetime