"""FastAPI application: HTTP surface over the deterministic engine.

The API layer never computes physics itself; it validates input via Pydantic,
calls the deterministic engine / verifier / LP oracle / verified planner, and
returns typed JSON responses with X-Request-ID tracing.
"""
from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import get_settings
from app.logging_config import RequestLoggingMiddleware, configure_logging
from app.schemas import ScenarioCompareRequest
from domain.models import (
    ExplanationRequest,
    ExplanationResult,
    ForecastMethod,
    ForecastResult,
    OptimizeRequest,
    OracleResult,
    ScenarioComparison,
    ScenarioRequest,
    ScenarioResult,
    VerificationResult,
    VerifiedPlanRequest,
    VerifiedPlanResult,
    VerifyPlanRequest,
)
from engine.compare import compare_scenarios
from engine.forecast import run_forecast
from engine.oracle import solve_optimal_dispatch
from engine.scenario_engine import run_scenario
from engine.verifier import verify_dispatch_plan
from llm.provider import build_provider_from_settings
from llm.verified_planner import generate_verified_plan
from rag.answer import answer_question

configure_logging()
settings = get_settings()

app = FastAPI(
    title="GridLens API",
    description="Deterministic microgrid physics verifier, LP oracle, and verified AI planner.",
    version="2.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_allow_origins),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(RequestLoggingMiddleware)


@app.exception_handler(Exception)
async def generic_exception_handler(request: Request, exc: Exception):
    req_id = getattr(request.state, "request_id", None)
    base_headers = {"X-Request-ID": req_id} if req_id else {}

    if isinstance(exc, (HTTPException, StarletteHTTPException)):
        headers = dict(getattr(exc, "headers", None) or {})
        headers.update(base_headers)
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.detail},
            headers=headers or None,
        )
    if isinstance(exc, RequestValidationError):
        return JSONResponse(
            status_code=422,
            content={"detail": exc.errors()},
            headers=base_headers or None,
        )
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error"},
        headers=base_headers or None,
    )


@app.get("/health")
def health() -> dict:
    settings = get_settings()
    return {
        "status": "ok",
        "app_name": settings.app_name,
        "environment": settings.environment,
    }


def _check_horizon(horizon_hours: int, settings) -> None:
    if horizon_hours > settings.max_scenario_horizon_hours:
        raise HTTPException(
            status_code=422,
            detail=(
                f"horizon_hours={horizon_hours} exceeds the configured "
                f"maximum of {settings.max_scenario_horizon_hours}"
            ),
        )


def _run_validated(request: ScenarioRequest, settings) -> ScenarioResult:
    _check_horizon(request.horizon_hours, settings)
    try:
        return run_scenario(request)
    except (FileNotFoundError, KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/scenarios/run", response_model=ScenarioResult)
def run_scenario_endpoint(request: ScenarioRequest) -> ScenarioResult:
    settings = get_settings()
    return _run_validated(request, settings)


@app.post("/api/scenarios/compare", response_model=ScenarioComparison)
def compare_scenarios_endpoint(request: ScenarioCompareRequest) -> ScenarioComparison:
    settings = get_settings()
    base_result = _run_validated(request.base, settings)
    candidate_result = _run_validated(request.candidate, settings)
    return compare_scenarios(base_result, candidate_result)


@app.get("/api/forecast", response_model=ForecastResult)
def forecast_endpoint(
    site: str = "campus-microgrid-a",
    horizon_hours: int = 24,
    method: ForecastMethod = ForecastMethod.SEASONAL_NAIVE,
    as_of_hour_index: int = 0,
) -> ForecastResult:
    settings = get_settings()
    _check_horizon(horizon_hours, settings)
    try:
        return run_forecast(
            site=site,
            horizon_hours=horizon_hours,
            method=method,
            as_of_hour_index=as_of_hour_index,
        )
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/explain", response_model=ExplanationResult)
def explain_endpoint(request: ExplanationRequest) -> ExplanationResult:
    settings = get_settings()
    scenario_result = (
        _run_validated(request.scenario, settings) if request.scenario is not None else None
    )
    comparison_result = None
    if request.comparison is not None:
        base = _run_validated(request.comparison.base, settings)
        candidate = _run_validated(request.comparison.candidate, settings)
        comparison_result = compare_scenarios(base, candidate)

    return answer_question(
        question=request.question,
        scenario_result=scenario_result,
        comparison=comparison_result,
        top_k=request.top_k,
        similarity_threshold=request.similarity_threshold,
        settings=settings,
        provider_name=request.provider,
        model_name=request.model,
    )


# ---------------------------------------------------------------------------
# Week 4 Endpoints: Verifier, LP Oracle, and Verified Test-Time Repair Planner
# ---------------------------------------------------------------------------


@app.post("/verify", response_model=VerificationResult)
def verify_endpoint(payload: VerifyPlanRequest) -> VerificationResult:
    """Deterministically verify a proposed DispatchPlan against all 5 physical invariants."""
    settings = get_settings()
    _check_horizon(payload.scenario.horizon_hours, settings)
    try:
        return verify_dispatch_plan(
            request=payload.scenario,
            plan=payload.plan,
            min_soc_fraction=payload.min_soc_fraction,
        )
    except (FileNotFoundError, KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/optimize", response_model=OracleResult)
def optimize_endpoint(payload: OptimizeRequest) -> OracleResult:
    """Compute the globally optimal LP battery schedule via SciPy HiGHS."""
    settings = get_settings()
    _check_horizon(payload.scenario.horizon_hours, settings)
    try:
        return solve_optimal_dispatch(
            request=payload.scenario,
            carbon_weight=payload.carbon_weight,
            carbon_price_per_kg=payload.carbon_price_per_kg,
            min_soc_fraction=payload.min_soc_fraction,
        )
    except (FileNotFoundError, KeyError, ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/plan/verified", response_model=VerifiedPlanResult)
def verified_plan_endpoint(payload: VerifiedPlanRequest) -> VerifiedPlanResult:
    """Run the Generate -> Verify -> Repair loop for a microgrid scenario."""
    settings = get_settings()
    _check_horizon(payload.scenario.horizon_hours, settings)
    provider = None
    if payload.provider:
        provider = build_provider_from_settings(
            provider_name=payload.provider,
            model=payload.model,
        )
    try:
        return generate_verified_plan(
            request=payload.scenario,
            provider=provider,
            max_retries=payload.max_retries,
            min_soc_fraction=payload.min_soc_fraction,
        )
    except (FileNotFoundError, KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc