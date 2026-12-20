"""FastAPI application foundation.

Only a non-sensitive health endpoint is exposed in Phase 1. No model client,
checkpoint database, agent graph, skill module or network probe is initialized.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.util import find_spec
import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.security import ALLOWED_CORS_ORIGINS
from starlette.responses import JSONResponse


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    # Phase 2 initializes the graph and AsyncSqliteSaver here, never at import
    # time. The foundation owns no persistent or network resources yet.
    application.state.lifespan_active = True
    try:
        yield
    finally:
        application.state.lifespan_active = False


def create_app() -> FastAPI:
    application = FastAPI(
        title="Axon Backend",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=list(ALLOWED_CORS_ORIGINS),
        allow_credentials=False,
        allow_methods=["GET"],
        allow_headers=["Authorization"],
    )

    @application.get("/health")
    async def health() -> JSONResponse:
        active = getattr(application.state, "lifespan_active", False)
        return JSONResponse(
            {
                "status": "ok" if active else "starting",
                "runtime_ready": False,
                "phase": "foundation",
                "gemini_configured": bool(os.environ.get("GEMINI_API_KEY")),
                "local_llm": "not_checked",
                "fastembed": "available" if find_spec("fastembed") else "not_installed",
                "skills": [],
                "skill_registry": "not_implemented",
            },
            status_code=200 if active else 503,
        )

    return application


app = create_app()
