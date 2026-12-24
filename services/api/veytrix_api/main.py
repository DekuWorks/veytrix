"""FastAPI application. Importing this module boots a local or a private hosted paper desk."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from veytrix_api import __version__
from veytrix_api.auth import OwnerAuthMiddleware
from veytrix_api.db import create_db_engine
from veytrix_api.logging_config import configure_logging
from veytrix_api.middleware import CorrelationMiddleware, RateLimitMiddleware
from veytrix_api.ratelimit import ProcessLocalRateLimiter
from veytrix_api.routers import (
    agency,
    agents,
    audit,
    auth,
    comms,
    desks,
    futures,
    inference,
    market,
    paper_swaps,
    portfolio,
    providers,
    reconciliation,
    research,
    risk,
    signals,
    strategies,
    supervisor,
    system,
    treasury,
)
from veytrix_api.settings import (
    LOCAL_ORIGINS,
    Settings,
    assert_boot_allowed,
    assert_login_configured,
    get_settings,
)


def create_app(settings: Settings | None = None) -> FastAPI:
    active = settings if settings is not None else get_settings()
    assert_boot_allowed(active)
    assert_login_configured(active)
    configure_logging(active.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        app.state.engine.dispose()

    app = FastAPI(
        title="Veytrix API",
        version=__version__,
        description=(
            "Private personal research API. "
            "This service does not submit orders and is not investment advice. "
            "MAC-01 status is read from a local ledger; only its CLI runner can submit "
            "orders of at most $100 to the user's Alpaca Trading API account (paper, or live "
            "behind the runner's live gate). "
            "Paper swaps are simulated testnet fills priced from read-only market data. "
            "Only the paper-swap CLI records one. This API does not sign or broadcast. "
            "Local mode has no login. Hosted mode requires the owner login on every other route."
        ),
        docs_url=None,
        redoc_url=None,
        openapi_url="/api/v1/openapi.json",
        lifespan=lifespan,
    )
    app.state.settings = active
    app.state.engine = create_db_engine(active)
    # Hosted callers share the web-service peer, so the burst must cover the
    # configured minute budget. Local mode keeps the loopback desk burst.
    burst = active.rate_limit_per_minute if active.hosted else None
    app.state.limiter = ProcessLocalRateLimiter(active.rate_limit_per_minute, burst=burst)

    router = APIRouter(prefix="/api/v1")
    router.include_router(system.router)
    router.include_router(auth.router)
    router.include_router(agents.router)
    router.include_router(supervisor.router)
    router.include_router(agency.router)
    router.include_router(market.router)
    router.include_router(futures.router)
    router.include_router(inference.router)
    router.include_router(comms.router)
    router.include_router(desks.router)
    router.include_router(risk.router)
    router.include_router(signals.router)
    router.include_router(portfolio.router)
    router.include_router(research.router)
    router.include_router(audit.router)
    router.include_router(treasury.router)
    router.include_router(strategies.router)
    router.include_router(reconciliation.router)
    router.include_router(paper_swaps.router)
    router.include_router(providers.router)
    app.include_router(router)

    # The last middleware added runs first: correlation, then the rate limit, then sign-in.
    if active.hosted:
        app.add_middleware(OwnerAuthMiddleware, settings=active)
    app.add_middleware(RateLimitMiddleware, limiter=app.state.limiter)
    app.add_middleware(CorrelationMiddleware)
    if active.hosted:
        # The web service proxies /api on its own origin, so no cross-origin access is needed.
        return app
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(LOCAL_ORIGINS),
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Accept", "Content-Type", "X-Correlation-ID"],
        max_age=600,
    )
    return app


app = create_app()
