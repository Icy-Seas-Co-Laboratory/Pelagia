from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from ..config import CoreConfig
from ..observability import configure_core_logging
from ..services.context import AppContext
from ..storage.output import OutputStore
from ..version import __version__
from .routes import assets, auth, collections, curation, detections, exports, frame, health, ingestion, jobs, kvstore, live, live_preview, live_sandbox, logs, models, processing, processing_status, registry, roi_refinement, runs, segmentation, system, telemetry, workers
from .routes import v2


def create_app(config: CoreConfig | None = None):
    """Create the FastAPI app.

    FastAPI is optional during early development; importing this module raises a
    clear error if the dependency has not been installed.
    """
    try:
        from fastapi import FastAPI, Request
        from fastapi.middleware.cors import CORSMiddleware
        from fastapi.responses import JSONResponse
    except ImportError as exc:
        raise RuntimeError("Install FastAPI to run the Pelagia API.") from exc

    resolved_config = config or CoreConfig.load()
    core_logger = configure_core_logging(resolved_config)
    core_logger.info("Starting Pelagia API")
    context = AppContext.from_config(resolved_config)

    @asynccontextmanager
    async def lifespan(_app):
        stop_dispatcher = asyncio.Event()

        async def dispatch_processing_submissions() -> None:
            # The durable table is the source of truth.  This loop only reduces
            # time-to-planning; a restarted process reclaims expired claims.
            if context.repository is None or not hasattr(context.repository, "claim_processing_submission"):
                return
            from ..services.processing_queue import ProcessingSubmissionService

            service = ProcessingSubmissionService(context)
            while not stop_dispatcher.is_set():
                try:
                    # A small fair burst supplies several workers immediately.
                    # Each claim still commits only one page and is reordered by
                    # last_planned_at, so concurrent submissions round-robin.
                    dispatched = await asyncio.to_thread(service.dispatch, limit=4)
                except Exception:  # leave the durable row for the next pass
                    if stop_dispatcher.is_set():
                        return
                    core_logger.exception("Processing submission dispatcher pass failed")
                    dispatched = 0
                try:
                    await asyncio.wait_for(stop_dispatcher.wait(), timeout=0.05 if dispatched else 0.5)
                except TimeoutError:
                    pass

        dispatcher_task = asyncio.create_task(dispatch_processing_submissions())

        async def maintain_output() -> None:
            store = OutputStore(resolved_config.logging)
            while not stop_dispatcher.is_set():
                try:
                    await asyncio.to_thread(store.prune)
                except Exception:
                    core_logger.exception("Output compression and retention maintenance failed")
                try:
                    await asyncio.wait_for(stop_dispatcher.wait(), timeout=resolved_config.logging.cleanup_interval_seconds)
                except TimeoutError:
                    pass

        output_task = asyncio.create_task(maintain_output())

        async def recover_oracle_jobs() -> None:
            if (
                context.repository is None
                or not hasattr(context.repository, "connect")
                or not hasattr(context.repository, "schema")
            ):
                return
            from ..services.oracle_job_recovery import OracleJobRecoveryWatcher

            watcher = OracleJobRecoveryWatcher(
                context.repository, oracle_config=resolved_config.oracle,
            )
            interval = max(1.0, float(resolved_config.oracle.recovery_poll_seconds))
            try:
                while not stop_dispatcher.is_set():
                    try:
                        context.refresh_oracle_config()
                        if watcher.oracle_config != context.config.oracle:
                            watcher.close()
                            watcher = OracleJobRecoveryWatcher(context.repository, oracle_config=context.config.oracle)
                        released = await asyncio.to_thread(watcher.poll_once)
                        if released:
                            core_logger.info(
                                "Released %s Oracle Builder dependency-waiting jobs", released,
                            )
                    except Exception:
                        if stop_dispatcher.is_set():
                            break
                        core_logger.exception("Oracle Builder recovery watcher pass failed")
                    try:
                        await asyncio.wait_for(stop_dispatcher.wait(), timeout=interval)
                    except TimeoutError:
                        pass
            finally:
                watcher.close()

        oracle_recovery_task = asyncio.create_task(recover_oracle_jobs())
        try:
            yield
        finally:
            stop_dispatcher.set()
            # Closing the pool rejects queued acquisitions immediately. Awaiting
            # background ``to_thread`` calls first can otherwise delay shutdown
            # for the full database pool timeout when PostgreSQL is unavailable.
            # Always join the tasks even if another owned resource fails close.
            try:
                context.close()
            finally:
                await asyncio.gather(dispatcher_task, output_task, oracle_recovery_task)

    app = FastAPI(
        title="Pelagia",
        version=__version__,
        lifespan=lifespan,
        root_path=resolved_config.api.root_path,
    )
    from ..storage.blob_store import ProjectPayloadStoreUnavailable
    from ..storage.postgres import ProjectAssetsFinalized

    @app.exception_handler(ProjectAssetsFinalized)
    async def project_assets_finalized(_request: Request, exc: ProjectAssetsFinalized):
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.exception_handler(ProjectPayloadStoreUnavailable)
    async def project_payload_store_unavailable(_request: Request, exc: ProjectPayloadStoreUnavailable):
        return JSONResponse(status_code=503, content={"detail": str(exc)})

    exposed_headers = [
        "X-Pelagia-Frame-Id",
        "X-Pelagia-Payload-Kind",
        "X-Pelagia-Source-Width",
        "X-Pelagia-Source-Height",
        "X-Pelagia-Image-Width",
        "X-Pelagia-Image-Height",
        "X-Pelagia-Scale-X",
        "X-Pelagia-Scale-Y",
        "X-Pelagia-Width",
        "X-Pelagia-Height",
        "X-Pelagia-Resize-Width",
        "X-Pelagia-Resize-Height",
        "X-Pelagia-Scale",
    ]
    app.state.config = resolved_config
    app.state.context = context
    for route_module in (
        health,
        auth,
        system,
        ingestion,
        exports,
        segmentation,
        runs,
        jobs,
        processing,
        processing_status,
        workers,
        frame,
        assets,
        detections,
        collections,
        live,
        live_preview,
        live_sandbox,
        kvstore,
        logs,
        models,
        curation,
        roi_refinement,
        registry,
        telemetry,
        v2,
    ):
        if route_module.router is not None:
            app.include_router(route_module.router)
        for extra_router in getattr(route_module, "routers", []):
            if extra_router is not None:
                app.include_router(extra_router)
    cors_app = CORSMiddleware(
        app,
        allow_origin_regex=resolved_config.api.cors_allow_origin_regex,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=exposed_headers,
    )
    cors_app.state = app.state
    return cors_app
