"""FastAPI lifespan owns graph, audit and authenticated local transport."""
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.util import find_spec
import os
import logging
from pathlib import Path

import aiosqlite
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from starlette.responses import JSONResponse

from app.agents.graph import GraphService, build_graph
from app.api.transport import Transport, QueryRedactor, install_routes
from app.config import ModelRouter, build_model_router
from app.memory.audit import AuditStore
from app.security import ALLOWED_CORS_ORIGINS, verify_session_token
from app.settings.models import ModelSettingsManager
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
    session_token: str | None = None,
    ssh_setup_root: Path | None = None,
    model_settings: ModelSettingsManager | None = None,
) -> FastAPI:
    if model_settings is not None and ssh_setup_root is None:
        raise ValueError("Model settings are desktop-only.")

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        # Construct all graph/checkpoint resources here, never on import.
        root = Path(workspace_root or _DEFAULT_WORKSPACE).resolve()
        database = Path(checkpoint_path or root / "axon.sqlite").resolve()
        database.parent.mkdir(parents=True, exist_ok=True)
        root.mkdir(parents=True, exist_ok=True)
        for directory in ("documents", "projects"):
            child = root / directory
            child.mkdir(exist_ok=True)
            if child.is_symlink() or child.is_junction() or not child.is_dir():
                raise ValueError("Workspace directories must not be linked.")
        # DEV_MODE uses the same authentication as normal local development:
        # supply a SESSION_TOKEN manually when Tauri is not running.
        application.state.session_token = session_token if session_token is not None else os.environ.get("SESSION_TOKEN")
        desktop_settings = await model_settings.start() if model_settings is not None else None
        effective_router = router if router is not None else build_model_router(desktop_settings)
        application.state.desktop_gemini_configured = bool(desktop_settings and desktop_settings.gemini_api_key)
        effective_registry = registry if registry is not None else SkillRegistry(github_enabled=ssh_setup_root is not None)
        async with aiosqlite.connect(database, timeout=5) as checkpoint_connection:
            await _configure_sqlite(checkpoint_connection)
            async with aiosqlite.connect(database, timeout=5) as audit_connection:
                await _configure_sqlite(audit_connection)
                checkpointer = AsyncSqliteSaver(checkpoint_connection)
                await checkpointer.setup()
                audit = AuditStore(audit_connection)
                await audit.setup()
                if ssh_setup_root is not None:
                    application.state.ssh_audit = audit
                if model_settings is not None:
                    application.state.model_settings_audit = audit
                graph_service = GraphService(
                    build_graph(effective_router, effective_registry, audit, checkpointer, root, getattr(application.state, 'github_sync', None)),
                    effective_registry, audit, root,
                )
                application.state.graph_service = graph_service
                application.state.model_router = effective_router
                application.state.skill_registry = effective_registry
                application.state.core_graph_ready = True
                application.state.lifespan_active = True
                async with aiosqlite.connect(database, timeout=5) as transport_connection:
                    await _configure_sqlite(transport_connection)
                    transport = Transport(graph_service, transport_connection, root, database)
                    await transport.setup()
                    application.state.transport = transport
                    redactor = QueryRedactor()
                    loggers = [logging.getLogger("uvicorn.access"), logging.getLogger("uvicorn.error")]
                    for logger in loggers:
                        logger.addFilter(redactor)
                    try:
                        yield
                    finally:
                        application.state.lifespan_active = False
                        application.state.core_graph_ready = False
                        await transport.close()
                        await graph_service.close()
                        if hasattr(application.state, "github_sync"):
                            application.state.github_sync.disconnect()
                        for logger in loggers:
                            logger.removeFilter(redactor)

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
        allow_methods=["GET", "POST"] if ssh_setup_root is not None else ["GET"],
        allow_headers=["Authorization", "Content-Type"] if ssh_setup_root is not None else ["Authorization"],
    )

    @application.get("/health")
    async def health() -> JSONResponse:
        active = getattr(application.state, "lifespan_active", False)
        availability = application.state.model_router.availability() if active else {}
        skills = application.state.skill_registry.metadata() if active else []
        return JSONResponse(
            {
                "status": "ok" if active else "starting",
                "runtime_ready": bool(active and verify_session_token(application.state.session_token, application.state.session_token)),
                "core_graph_ready": bool(getattr(application.state, "core_graph_ready", False)),
                "phase": "transport",
                "gemini_configured": (active and application.state.desktop_gemini_configured
                                      if model_settings is not None else bool(os.environ.get("GEMINI_API_KEY"))),
                "local_llm": availability.get("local_llm", "not_checked"),
                "fastembed": "available" if find_spec("fastembed") else "not_installed",
                "skills": skills,
                "skill_registry": "metadata_ready" if active else "not_initialized",
            },
            status_code=200 if active else 503,
        )

    install_routes(application)
    if ssh_setup_root is not None:
        from app.api.ssh_setup import install_ssh_routes
        install_ssh_routes(application, ssh_setup_root)
        from app.api.github_sync import install_github_routes
        install_github_routes(application, Path(workspace_root or _DEFAULT_WORKSPACE).resolve())
    if model_settings is not None:
        from app.api.model_settings import install_model_settings_routes
        install_model_settings_routes(application, model_settings)
    return application


app = create_app()
