"""Application FastAPI de Nexus."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from functools import partial
from importlib.metadata import version
from secrets import token_hex  # not `nexus.secrets`

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.orm.exc import StaleDataError

from nexus import backup, live, migrate, nodes
from nexus import now as now_view
from nexus.adapters import claude_code, codex, hermes
from nexus.adapters.registry import AdapterRegistry
from nexus.approvals import api as approvals_api
from nexus.approvals.service import ApprovalNotFound
from nexus.auth import tokens
from nexus.auth.deps import Authenticated
from nexus.auth.tickets import TicketStore
from nexus.chats import api as chats_api
from nexus.chats import api_gestures as chats_api_gestures
from nexus.chats import api_send as chats_api_send
from nexus.chats import channel as chats_channel
from nexus.chats import loop as chats_loop
from nexus.chats import retry_ledger as chats_retry_ledger
from nexus.chats import store as chats_store
from nexus.chats import turns as chats_turns
from nexus.chats.settings import gateway_enabled
from nexus.clock import now
from nexus.config import Settings
from nexus.conversations import api as conversations_api
from nexus.conversations import loop as conv_loop
from nexus.conversations import models as conv_models
from nexus.cron_hermes.section import CronReader
from nexus.db import make_engine
from nexus.events import api as events_api
from nexus.events.service import EventNotFound
from nexus.hosts import HostCheckMiddleware
from nexus.inbox import api as inbox_api
from nexus.logs import AccessLogMiddleware
from nexus.permissions import Forbidden
from nexus.planning import api as planning_api
from nexus.runs import api as runs_api
from nexus.runs import supervisor
from nexus.runs.service import RunNotFound
from nexus.tasks import api as tasks_api
from nexus.tasks import timeline_api
from nexus.tasks.rules import RuleViolation
from nexus.tasks.service import TaskNotFound
from nexus.validation import french_errors

log = logging.getLogger("nexus")

FIRST_NODES_READ_SECONDS = 1.0
CONVERSATIONS_STOP_SECONDS = 30.0


def create_app(
    settings: Settings | None = None, nodes_runner: nodes.Runner | None = None
) -> FastAPI:
    """Return the Nexus API with route-template access logging and managed startup.

    Omitted settings are read from the environment; invalid values raise ValueError.
    The optional nodes_runner takes no arguments and returns Tailscale status JSON;
    by default, the configured Tailscale executable supplies it.

    The app's lifespan creates the data directory, migrates and backs up the database,
    and starts periodic backups and node refreshes. Startup filesystem, migration,
    and backup errors propagate; expected Tailscale failures yield unknown node states.
    Shutdown cancels the periodic tasks and disposes of the database engine.
    """
    settings = settings or Settings.from_env()
    nodes_runner = nodes_runner or partial(nodes.run_tailscale, settings.tailscale_bin)

    async def refresh_nodes(app: FastAPI) -> list[nodes.NodeState]:
        # Hors de la boucle événementielle : un Tailscale lent ne bloque pas l'API.
        app.state.nodes = await asyncio.to_thread(nodes.probe, nodes_runner)
        return app.state.nodes

    async def nodes_loop(app: FastAPI, first_read: asyncio.Task) -> None:
        # Une seule lecture à la fois : on attend la première avant de rafraîchir.
        try:
            await first_read
        except Exception:
            # La lecture attendue ne lève jamais (probe rend « unknown ») : ceci est un vrai bug.
            log.exception("première lecture de l'état des nœuds échouée")
        while True:
            await asyncio.sleep(settings.nodes_refresh_seconds)
            try:
                await refresh_nodes(app)
            except Exception:
                log.exception("lecture de l'état des nœuds échouée")

    async def backup_loop() -> None:
        while True:
            await asyncio.sleep(settings.backup_interval_hours * 3600)
            try:
                # Hors de la boucle événementielle : une copie lente ne bloque pas l'API.
                await asyncio.to_thread(
                    backup.backup, settings.db_path, settings.backup_dir, settings.backup_keep
                )
            except Exception:
                log.exception("sauvegarde de nexus.db échouée")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # FTS5 is required (ADR-025): fail closed before anything touches the disk.
        conv_models.require_fts5()
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        # A crash during a backup may have left a partial copy that still holds the conversation
        # index: removed before any new copy (ADR-025, D10).
        backup.remove_partials(settings.backup_dir)
        # Réversibilité (ROADMAP, règle 5) : copie de la base existante avant toute migration.
        # Elle tient lieu de sauvegarde de démarrage : une seconde copie ferait tourner la
        # rotation et pourrait effacer ce point de retour (ex. NEXUS_BACKUP_KEEP=1).
        before_migration = settings.db_path.is_file() and migrate.pending(settings.db_url)
        if before_migration:
            backup.backup(settings.db_path, settings.backup_dir, settings.backup_keep)
        migrate.upgrade(settings.db_url)
        # Random per process, derived from nothing: a cursor from another run (restart, restored
        # base) is never trusted by the live endpoint (#25).
        app.state.live_instance = token_hex(8)
        # Same lifetime as the instance: a ticket from a previous run is refused (#57).
        app.state.ws_tickets = TicketStore()
        app.state.engine = make_engine(settings.db_url)
        app.state.sessionmaker = sessionmaker(app.state.engine, expire_on_commit=False)
        # The diagnostic write (last_used_at) gets its own engine with a short busy timeout:
        # a locked database delays an authenticated request by a fraction of a second (#58).
        app.state.touch_engine = make_engine(settings.db_url, timeout=tokens.TOUCH_BUSY_TIMEOUT)
        app.state.touch_sessionmaker = sessionmaker(app.state.touch_engine, expire_on_commit=False)
        # Reads nothing until a source root is set; its loop still purges (ADR-025, PR 2).
        app.state.conversations = conv_loop.Conversations(app.state.sessionmaker, settings)
        if not before_migration:
            backup.backup(settings.db_path, settings.backup_dir, settings.backup_keep)
        # Réponse immédiate (unknown) tant que la première lecture n'a pas abouti ; on lui
        # laisse une seconde pour que le cas normal serve d'emblée l'état réel.
        app.state.nodes = nodes.pending_snapshot()
        first_read = asyncio.create_task(refresh_nodes(app))
        await asyncio.wait({first_read}, timeout=FIRST_NODES_READ_SECONDS)
        # Runs that were being watched when the previous process stopped: tracking is lost, and
        # nothing is relaunched on its own (ADR-023, D3).
        tasks: list[asyncio.Task] = []
        app.state.chat_worker = None
        try:
            supervisor.mark_lost(app.state.sessionmaker)
            # Chat messages still queued never left: failed, before the first request (N20).
            chats_store.mark_restart(app.state.sessionmaker)
            # Messages being sent may have left: unknown, never sent again (G17).
            chats_turns.restart_in_flight(app.state.sessionmaker)
            if gateway_enabled(settings):
                # Sends the queued messages and waits for the answers; off, nothing runs and
                # no `attach` is ever launched (G25, D19).
                app.state.chat_worker = chats_loop.ChatWorker(
                    app.state.sessionmaker, settings, observe=app.state.chat_channel.record)
                app.state.chat_worker.start()
            tasks = [
                asyncio.create_task(backup_loop()),
                asyncio.create_task(nodes_loop(app, first_read)),
                asyncio.create_task(supervisor.loop(app.state.sessionmaker, app.state.adapters)),
                asyncio.create_task(conv_loop.loop(app.state.conversations,
                                                   settings.conv_poll_seconds)),
            ]
            yield
        finally:
            # Also when startup fails above: the first read and the engines are always released.
            for task in tasks:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            # Codex processes live in their own process groups: they would outlive the server.
            await asyncio.to_thread(app.state.adapters.close_all)
            first_read.cancel()
            # Its own failure was already logged by nodes_loop: it must not mask the shutdown.
            with suppress(asyncio.CancelledError, Exception):
                await first_read
            # Cancelling the task does not stop a pass running in its thread: it is asked to stop
            # and awaited, so the engines are never disposed under a write (plan PR 2, A14).
            # Same for the chat worker: its sockets are closed and its writes ended before.
            if app.state.chat_worker is not None:
                await app.state.chat_worker.stop()
            conversations = getattr(app.state, "conversations", None)
            if conversations is not None and not await asyncio.to_thread(
                    conversations.stop, CONVERSATIONS_STOP_SECONDS):
                log.warning("passe des conversations encore en cours à l'arrêt")
                # The pass checks the flag at every batch: wait for its end, without a timeout.
                await asyncio.to_thread(conversations.stop, None)
            app.state.engine.dispose()
            app.state.touch_engine.dispose()

    app = FastAPI(title="Nexus", version=version("nexus"), lifespan=lifespan)
    # Journal d'accès sans valeur reçue (ADR-006) : gabarit de route, jamais le chemin réel.
    app.add_middleware(AccessLogMiddleware)
    # CORS for the REST API (#47): the exact NEXUS_ALLOWED_ORIGINS list, never `*`;
    # no credentials (the token travels in Authorization). Added before the Host check
    # so that HostCheck stays outermost: a foreign Host is refused before a preflight
    # can be answered (ADR-020, D6).
    app.add_middleware(
        CORSMiddleware,
        allow_origins=tuple(sorted(settings.allowed_origins)),
        allow_methods=("GET", "POST", "PATCH", "PUT", "DELETE"),
        allow_headers=("authorization", "content-type", "x-nexus-actor"),
        allow_credentials=False,
        allow_private_network=True,
        max_age=600,
    )
    # Added after the log so that it is outermost: a foreign Host (DNS rebinding) reaches nothing,
    # neither a route nor the database (ADR-020, D6). The log then does not see its refusals.
    # The IP addresses of NEXUS_HOST are admitted as `Host` without being declared twice
    # (ADR-021, D11); a MagicDNS name still has to be declared in NEXUS_ALLOWED_HOSTS.
    app.add_middleware(
        HostCheckMiddleware, allowed_hosts=settings.allowed_hosts | settings.host_literals
    )
    app.state.settings = settings
    # Hermes cron jobs, read at the Planning's request (PR A3a): None when off; a refused folder
    # stops here with a fixed message, a missing one only makes the section `unavailable`.
    app.state.cron = CronReader.configured(settings.cron)
    app.state.chat_channel = chats_channel.ChannelProbe()  # `attach` at most once a minute (G12)
    app.state.chat_retries = chats_retry_ledger.RetryLedger()  # retries of the hour (PR 4a, H2)
    # Empty by default: no executor is wired in this build (ADR-023, lot B), dispatching is a 409.
    app.state.adapters = AdapterRegistry()
    codex.register_configured(app.state.adapters, settings)
    hermes.register_configured(app.state.adapters, settings)
    claude_code.register_configured(app.state.adapters, settings)
    app.include_router(tasks_api.router)
    app.include_router(timeline_api.router)
    app.include_router(events_api.router)
    app.include_router(approvals_api.router)
    app.include_router(runs_api.router)
    app.include_router(now_view.router)
    # Humans only (ADR-028 I2): what waits for Loïc, refused to an agent before any read.
    app.include_router(inbox_api.router)
    # Humans only too (ADR-028 I2): what comes, in Paris days.
    app.include_router(planning_api.router)
    # Humans only (ADR-025 D11): the router refuses an agent before any read.
    app.include_router(conversations_api.router)
    # The native chat (ADR-027): humans only too; reads, then writes (fixed paths first).
    app.include_router(chats_api.router)
    app.include_router(chats_api_send.router)
    app.include_router(chats_api_gestures.router)
    # WebSocket: single-use ticket (#57); POST /api/ws-ticket itself requires a token.
    app.include_router(live.router)

    @app.exception_handler(RequestValidationError)
    def _invalid(_request: Request, exc: RequestValidationError) -> JSONResponse:
        # Jamais la valeur reçue dans la réponse : elle peut contenir un secret (ADR-006),
        # et la validation a lieu avant le masquage.
        return JSONResponse(status_code=422, content={"detail": french_errors(exc.errors())})

    @app.exception_handler(StaleDataError)
    def _stale(request: Request, _exc: StaleDataError) -> JSONResponse:
        # Verrou optimiste : la tâche a changé depuis sa lecture (autre requête, agent…).
        # Journal du conflit (#154) : la méthode et le gabarit de route, jamais le chemin réel,
        # le corps ni le message de l'exception (ADR-006).
        route = getattr(request.scope.get("route"), "path", "?")
        log.warning("conflit de version : %s %s", request.method, route)
        return JSONResponse(status_code=409, content={"detail": {
            "code": "concurrent_update",
            "message": "la tâche vient d'être modifiée par ailleurs : recharge-la et réessaie",
        }})

    @app.exception_handler(RuleViolation)
    def _rule_violation(_request: Request, exc: RuleViolation) -> JSONResponse:
        return JSONResponse(
            status_code=409, content={"detail": {"code": exc.code, "message": exc.message}}
        )

    @app.exception_handler(Forbidden)
    def _forbidden(_request: Request, exc: Forbidden) -> JSONResponse:
        return JSONResponse(
            status_code=403, content={"detail": {"code": exc.code, "message": exc.message}}
        )

    @app.exception_handler(TaskNotFound)
    @app.exception_handler(EventNotFound)
    @app.exception_handler(ApprovalNotFound)
    @app.exception_handler(RunNotFound)
    def _not_found(_request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(
            status_code=404, content={"detail": {"code": "not_found", "message": str(exc)}}
        )

    @app.get("/api/health")
    def health() -> dict:
        try:
            with app.state.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            db_status = "ok"
        except Exception:
            log.exception("nexus.db injoignable")
            db_status = "unknown"
        backups = backup.list_backups(settings.backup_dir)
        last = backup.backup_time(backups[-1]).isoformat() if backups else None
        measured_at = now().isoformat()
        return {
            "version": app.version,
            "db": {"status": db_status, "source": "nexus.db", "measured_at": measured_at},
            "backup": {"last_at": last, "count": len(backups), "source": "nexus.db/backups",
                       "measured_at": measured_at},
        }

    @app.get("/api/nodes", dependencies=Authenticated)
    async def list_nodes() -> list[dict]:
        """État des nœuds (lecture seule), chacun avec sa source et sa fraîcheur."""
        return [s.to_dict() for s in app.state.nodes]

    return app
