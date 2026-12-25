"""AgroOS Backend API — Main Application"""

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

import sentry_sdk
from alembic.config import Config
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from alembic import command
from app.agro_ai.runtime import agro_ai as agro_ai_runtime
from app.config import get_settings
from app.database.db import Base, _init_db, create_session, engine
from app.database.seed import seed_golden_path
from app.middleware.rate_limit import RouteRateLimitMiddleware
from app.routes import (
    admin,
    aggregation,
    agro_ai,
    announcements,
    attendance,
    auth,
    buyers,
    communications,
    cooperatives,
    dashboard,
    farmers,
    farm_production,
    intake,
    loans,
    marketing,
    meetings,
    organizations,
    payroll,
    plans,
    production,
    reports,
    sales,
    settlements,
    subscriptions,
    tasks,
    transactions,
    ussd,
    ussdk_hooks,
    webhooks,
    workers,
    worker_ussd,
)
from app.models import worker  # noqa: F401
from app.models import farm_production as farm_production_model  # noqa: F401
from app.models import wage_payout  # noqa: F401
from app.services.auth_service import decode_access_token
from app.services.entitlements import require_feature_to_write

logging.basicConfig(level=logging.INFO)

settings = get_settings()

# Only these routes are public when authentication is enabled.
_PUBLIC_PATHS = frozenset({
    "/",
    "/health",
    "/health/live",
    "/health/ready",
    "/auth/login",
    "/auth/signup",
    "/auth/refresh",
    "/auth/logout",
    "/auth/password-reset-request",
    "/auth/password-reset-confirm",
    "/auth/accept-invite",
    "/auth/roles",
    "/marketing/demo-bookings",
    "/plans",
    "/subscriptions/pre-checkout",
    # Provider-neutral webhook paths (canonical) + legacy Moolre aliases.
    "/webhooks/payment",
    "/webhooks/ussd",
    settings.webhook_callback_path,
    "/webhooks/moolre/payment",
    "/webhooks/moolre/ussd",
    "/ussd/callback",
    "/ussdk/loan-balance",
    "/ussdk/loan-request",
    "/ussdk/loan-repayment",
    "/ussdk/pay-dues",
    "/ussdk/pending-payment",
    "/ussdk/wallet-balance",
    "/ussdk/announcements",
    "/ussd/worker/menu",
    "/docs",
    "/redoc",
    "/openapi.json",
})

if settings.sentry_dsn:
    sentry_sdk.init(
        dsn=settings.sentry_dsn,
        environment=settings.app_env,
        send_default_pii=False,
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialise DB connections; optionally bootstrap schema on startup.

    Hosted deploys must not block here: Render fails the deploy when uvicorn
    does not bind a port quickly ("no open ports detected"). Free-tier also
    skips pre-deploy commands, so run `alembic upgrade head` as a one-off
    job (or paid pre-deploy) instead of during lifespan.
    """
    logger = logging.getLogger("agroos.startup")
    _init_db()
    runtime_settings = get_settings()
    app_env = runtime_settings.app_env.lower()
    on_render = os.getenv("RENDER", "").lower() in {"true", "1", "yes"}

    if not runtime_settings.client_address_is_reliable:
        logger.warning(
            "TRUSTED_PROXY_HOPS is not set: rate limits treat all visitors as one client "
            "and per-account login limits are off (see docs/deployment.md)"
        )

    if runtime_settings.auto_migrate_on_startup and not on_render:
        # create_all is local/dev convenience only — it contends on enum/table
        # locks when multiple Render services share one Postgres database.
        if app_env in {"development", "dev", "test"}:
            Base.metadata.create_all(bind=engine)
        if app_env != "test":
            backend_dir = Path(__file__).resolve().parent
            alembic_config = Config(str(backend_dir / "alembic.ini"))
            alembic_config.set_main_option("script_location", str(backend_dir / "alembic"))
            command.upgrade(alembic_config, "head")
    elif on_render:
        logger.info(
            "Skipping startup migrations on Render "
            "(run `alembic upgrade head` via pre-deploy or a one-off job)"
        )

    if runtime_settings.seed_demo_data and not on_render:
        db = create_session()
        try:
            seed_golden_path(db)
        finally:
            db.close()

    yield


_is_production = settings.is_production
_docs_url = None if _is_production else "/docs"
_redoc_url = None if _is_production else "/redoc"

app = FastAPI(
    title="AgroOS API",
    description=(
        "Backend API for AgroOS — Digital Infrastructure for African Farmer Cooperatives."
    ),
    version="1.0.0",
    docs_url=_docs_url,
    redoc_url=_redoc_url,
    lifespan=lifespan,
)

# Configure CORS
_dev_origins = [
    "http://localhost:5173",
    "http://localhost:5174",
    "http://127.0.0.1:5173",
]
_prod_origins = [
    "https://agro-os-amber.vercel.app",
    "https://agro-os-sylvester-bempong.vercel.app",
    "https://agroos.company",
    "https://www.agroos.company",
]
_vercel_preview_origin_regex = (
    r"^https://agro(?:-os)?-[a-z0-9-]+-sylvester-bempong\.vercel\.app$"
)
if settings.app_env.lower() in ("development", "dev"):
    _origins = ["*"]
    _allow_credentials = False
else:
    _origins = _dev_origins + _prod_origins
    if settings.cors_origins:
        _origins.extend([o.strip() for o in settings.cors_origins.split(",") if o.strip()])
    _allow_credentials = True

app.add_middleware(RouteRateLimitMiddleware)


@app.middleware("http")
async def optional_admin_auth(request: Request, call_next):
    """Fail closed for every non-public API route when authentication is enabled."""
    current_settings = get_settings()
    if not current_settings.auth_enabled or request.method == "OPTIONS":
        return await call_next(request)

    path = request.url.path
    if path in _PUBLIC_PATHS:
        return await call_next(request)

    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        return JSONResponse(status_code=401, content={"detail": "Authentication required"})

    try:
        decode_access_token(auth_header.split(" ", 1)[1])
    except HTTPException as exc:
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})

    return await call_next(request)


# Added last so it wraps everything above: without CORS headers a browser hides
# the 401s and 429s those layers return and reports a network error instead.
app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_origin_regex=_vercel_preview_origin_regex,
    allow_credentials=_allow_credentials,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(IntegrityError)
async def integrity_error(request: Request, exc: IntegrityError):
    """Answer a conflict without leaking SQL. Routes give clearer messages."""
    logging.getLogger("agroos.api").error(
        "Unhandled integrity error on %s %s",
        request.method,
        request.url.path,
        exc_info=exc,
    )
    return JSONResponse(
        status_code=409,
        content={
            "detail": "This conflicts with a record that already exists. "
            "Check the details and try again."
        },
    )


# Plan gates: reads stay open so a lapsed customer keeps access to their records.
_commerce = [Depends(require_feature_to_write("commerce"))]

# Register all routers
app.include_router(auth.router)
app.include_router(admin.router)
app.include_router(cooperatives.router)
app.include_router(subscriptions.router)
app.include_router(organizations.router)
app.include_router(farmers.router)
app.include_router(dashboard.router)
# Meetings record members' attendance. The "attendance" feature is for worker shifts.
app.include_router(
    meetings.router, dependencies=[Depends(require_feature_to_write("members"))]
)
app.include_router(intake.router, dependencies=_commerce)
app.include_router(aggregation.router, dependencies=_commerce)
app.include_router(buyers.router, dependencies=_commerce)
app.include_router(production.router)
app.include_router(reports.router)
app.include_router(communications.router)
app.include_router(sales.router, dependencies=_commerce)
app.include_router(
    settlements.router,
    dependencies=[
        Depends(
            require_feature_to_write(
                "commerce",
                # Farmers are owed calculated settlements even if the plan lapses.
                always_allowed=(
                    settlements.submit_settlement,
                    settlements.approve_settlement,
                    settlements.disburse_settlement,
                    settlements.retry_failed_settlement_lines,
                    settlements.reconcile_settlement,
                ),
            )
        )
    ],
)
app.include_router(transactions.router)
app.include_router(loans.router)
app.include_router(marketing.router)
app.include_router(plans.router)
app.include_router(webhooks.router)
app.include_router(ussd.router)
app.include_router(ussdk_hooks.router)
app.include_router(
    workers.router,
    dependencies=[
        Depends(
            require_feature_to_write("workers", always_allowed=(workers.delete_worker,))
        )
    ],
)
app.include_router(worker_ussd.router)
app.include_router(
    tasks.router, dependencies=[Depends(require_feature_to_write("tasks"))]
)
app.include_router(
    attendance.router, dependencies=[Depends(require_feature_to_write("attendance"))]
)
app.include_router(
    farm_production.router, dependencies=[Depends(require_feature_to_write("farm_production"))]
)
app.include_router(payroll.router)  # checks its plan feature itself
app.include_router(announcements.router)
app.include_router(agro_ai.router)

@app.get("/", tags=["health"])
def root():
    """API root — returns version info."""
    return {
        "message": "Welcome to AgroOS API",
        "version": "1.0.0",
        "environment": settings.app_env,
        "currency": settings.default_currency,
        "docs": _docs_url,
        "auth_enabled": settings.auth_enabled,
    }


@app.get("/health", tags=["health"])
def health_check():
    """Health check endpoint for deployment monitors."""
    model_meta = agro_ai_runtime.metadata
    require_artifact = settings.agro_ai_require_artifact or settings.is_production
    model_ready = not (require_artifact and model_meta["is_synthetic_fallback"])
    status = "healthy" if model_ready else "degraded"

    return {
        "status": status,
        "model_ready": model_ready,
        **model_meta,
    }


def _readiness_payload() -> tuple[dict, bool]:
    """Build readiness metadata and report whether all required components are ready."""
    current_settings = get_settings()
    model_meta = agro_ai_runtime.metadata
    model_source = "synthetic" if model_meta["is_synthetic_fallback"] else "artifact"
    require_artifact = (
        current_settings.agro_ai_require_artifact
        or current_settings.is_production
    )
    model_ready = not (require_artifact and model_source == "synthetic")

    database = "ok"
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception:
        logging.exception("Database readiness probe failed")
        database = "fail"

    ready = database == "ok" and model_ready
    return {
        "status": "ready" if ready else "not_ready",
        "database": database,
        "model_source": model_source,
        "model_ready": model_ready,
        **model_meta,
    }, ready


@app.get("/health/live", tags=["health"])
def health_live():
    """Liveness probe: the API process can accept requests."""
    return {"status": "ok"}


@app.get("/health/ready", tags=["health"])
def health_ready():
    """Readiness probe: database connectivity and required model are available."""
    payload, ready = _readiness_payload()
    if not ready:
        return JSONResponse(status_code=503, content=payload)
    return payload


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=8000,
        reload=settings.debug,
    )