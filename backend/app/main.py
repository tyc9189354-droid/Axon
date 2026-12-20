"""FastAPI lifespan owns the Phase 2 core. Only /health is public.

The in-process graph service is not a transport endpoint. AX-032 will add the
authenticated HTTP/WebSocket execution interfaces once tools are integrated.
"""
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.util import find_spec
import os
from pathlib import Path

import aiosqlite
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from starlette.responses import JSONResponse

from app.agents.graph import GraphService, build_graph
from app.config import ModelRouter, build_model_router
from app.memory.audit import AuditStore
from app.security import ALLOWED_CORS_ORIGINS
from app.skills.registry import SkillRegistry

_DEFAULT_WORKSPACE = Path(__file__).resolve().parents[2] / "workspace"


async def _configure_sqlite(connection: aiosqlite.Connection) -> None:
    await connection.execute("PRAGMA busy_timeout=5000")
    async with connection.execute("PRAGMA journal_mode=WAL") as cursor:
        await cursor.fetchone()
    await connection.commit()


def create_app(
    *,
    router: ModelRouter | None = None,
    registry: SkillRegistry | None = None,
    checkpoint_path: str | Path | None = None,
    workspace_root: str | Path | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        # Construct all graph/checkpoint resources here, never on import.
        root = Path(workspace_root or _DEFAULT_WORKSPACE).resolve()
        database = Path(checkpoint_path or root / "axon.sqlite").resolve()
        database.parent.mkdir(parents=True, exist_ok=True)
        root.mkdir(parents=True, exist_ok=True)
        effective_router = router if router is not None else build_model_router()
        effective_registry = registry if registry is not None else SkillRegistry()
        async with aiosqlite.connect(database, timeout=5) as checkpoint_connection:
            await _configure_sqlite(checkpoint_connection)
            async with aiosqlite.connect(database, timeout=5) as audit_connection:
                await _configure_sqlite(audit_connection)
                checkpointer = AsyncSqliteSaver(checkpoint_connection)
                await checkpointer.setup()
                audit = AuditStore(audit_connection)
                await audit.setup()
                graph_service = GraphService(
                    build_graph(effective_router, effective_registry, audit, checkpointer, root),
                    effective_registry, audit,
                )
                application.state.graph_service = graph_service
                application.state.model_router = effective_router
                application.state.skill_registry = effective_registry
                application.state.core_graph_ready = True
                application.state.lifespan_active = True
                try:
                    yield
                finally:
                    application.state.lifespan_active = False
                    application.state.core_graph_ready = False
                    await graph_service.close()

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
        availability = application.state.model_router.availability() if active else {}
        skills = application.state.skill_registry.metadata() if active else []
        return JSONResponse(
            {
                "status": "ok" if active else "starting",
                "runtime_ready": False,  # No live transports or tools yet.
                "core_graph_ready": bool(getattr(application.state, "core_graph_ready", False)),
                "phase": "core",
                "gemini_configured": bool(os.environ.get("GEMINI_API_KEY")),
                "local_llm": availability.get("local_llm", "not_checked"),
                "fastembed": "available" if find_spec("fastembed") else "not_installed",
                "skills": skills,
                "skill_registry": "metadata_ready" if active else "not_initialized",
            },
            status_code=200 if active else 503,
        )

    return application


app = create_app()
