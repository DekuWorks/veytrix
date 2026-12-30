"""Read-only model posture and an authenticated, bounded connectivity probe."""

from __future__ import annotations

from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from veytrix_api.db import get_db
from veytrix_api.language_status import language_state, run_probe
from veytrix_api.model_router import PERSONAS, RouteDecision, route_task
from veytrix_api.settings import Settings

router = APIRouter(prefix="/inference", tags=["inference"])


class InferencePosture(BaseModel):
    cursor_subscription_runs_agents: bool = False
    paid_inference_enabled: bool
    monthly_ceiling_usd: Decimal
    spent_usd: Decimal
    ollama_configured: bool
    personas: dict[str, str]
    execution_permitted: bool = False
    order_submitted: bool = False
    auto_purchase: bool = False


class LanguagePosture(BaseModel):
    """Shared desk model. No key and no order field."""

    claude: str
    connected: bool
    credential_present: bool
    speech_origin: str
    orders: str = "simulated"
    alpaca_paper: str = "disconnected"
    live: str = "disabled"
    error_class: str | None = None
    last_verified_at: str | None = None
    last_attempt_at: str | None = None
    model: str | None = None
    estimated_reserved_usd_24h: Decimal = Decimal(0)
    estimated_budget_usd_24h: Decimal = Decimal("0.05")
    budget_remaining_calls: int = 0
    alpaca_checked_at: str | None = None
    alpaca_error_class: str | None = None
    probe_performed: bool = False
    probe_error_class: str | None = None
    probe_skipped_reason: str | None = None
    execution_permitted: bool = False
    order_submitted: bool = False


class InferenceRequest(BaseModel):
    agent_code: str = Field(min_length=1, max_length=32)
    task: str = Field(min_length=1, max_length=64)
    provider: str = Field(default="none", min_length=1, max_length=32)


class InferenceResponse(BaseModel):
    agent_code: str
    persona: str
    task: str
    provider: str
    allowed: bool
    reason: str
    estimated_usd: Decimal
    paid: bool
    execution_permitted: bool = False
    order_submitted: bool = False


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _decide(request: Request, body: InferenceRequest) -> RouteDecision:
    settings = _settings(request)
    return route_task(
        agent_code=body.agent_code,
        task=body.task,
        provider=body.provider,
        paid_inference_enabled=settings.paid_inference_enabled,
        monthly_ceiling_usd=settings.ai_monthly_ceiling_usd,
        spent_usd=Decimal("0"),
        ollama_configured=bool(settings.ollama_url),
    )


@router.get("/posture", response_model=InferencePosture)
def inference_posture(request: Request) -> InferencePosture:
    settings = _settings(request)
    return InferencePosture(
        paid_inference_enabled=settings.paid_inference_enabled,
        monthly_ceiling_usd=settings.ai_monthly_ceiling_usd,
        spent_usd=Decimal("0"),
        ollama_configured=bool(settings.ollama_url),
        personas=dict(PERSONAS),
    )


@router.get("/language", response_model=LanguagePosture)
def language_posture(db: Session = Depends(get_db)) -> LanguagePosture:
    """Read shared evidence for the current key. GET never calls a provider."""

    try:
        return LanguagePosture(**language_state(db))
    except SQLAlchemyError:
        raise HTTPException(status_code=503, detail="Provider status is unavailable.") from None


@router.post("/language/probe", response_model=LanguagePosture)
def language_probe(db: Session = Depends(get_db)) -> LanguagePosture:
    """Existing owner authentication and same-origin write checks apply."""

    try:
        result = run_probe(db)
        db.commit()
        return LanguagePosture(**result)
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(status_code=503, detail="Provider status is unavailable.") from None


@router.post("/route", response_model=InferenceResponse)
def inference_route(body: InferenceRequest, request: Request) -> InferenceResponse:
    decision = _decide(request, body)
    return InferenceResponse(
        agent_code=decision.agent_code,
        persona=decision.persona,
        task=decision.task,
        provider=decision.provider,
        allowed=decision.allowed,
        reason=decision.reason,
        estimated_usd=decision.estimated_usd,
        paid=decision.paid,
    )
