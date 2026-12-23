"""The backend's HTTP API (FastAPI). It only listens locally.

It also serves the web client's build from the same origin, without CORS.
"""

import asyncio
import json
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from loguru import logger
from fastapi.staticfiles import StaticFiles
from pipecat.transports.smallwebrtc.request_handler import (
    ConnectionMode,
    IceCandidate,
    SmallWebRTCPatchRequest,
    SmallWebRTCRequest,
    SmallWebRTCRequestHandler,
)

from eclipse import connection
from eclipse.config import Config
from eclipse.delegation import DelegationManager, create_delegated_agent
from eclipse.supervisor import Supervisor, Wait


CLIENT = Path(__file__).resolve().parents[2] / "client" / "dist"
"""The client's build (`npm run build` in `client/`)."""


def create_app(
    config: Config,
    *,
    wait: Wait = asyncio.sleep,
    now: Callable[[], float] = time.monotonic,
    client: Path | None = None,
) -> FastAPI:
    supervisor = Supervisor(config, wait=wait, now=now)
    # The Delegations belong to the process: they go on without a connection and with the assistant Asleep.
    delegations = DelegationManager(create_delegated_agent(config.delegated_agent))
    conversation = connection.Conversation(supervisor, config, delegations)
    # MULTIPLE: with SINGLE, Pipecat rejects the new connection (400) instead of replacing the previous one.
    signalling = SmallWebRTCRequestHandler(connection_mode=ConnectionMode.MULTIPLE)
    connections: set[asyncio.Task] = set()

    @asynccontextmanager
    async def lifespan(_app):
        yield
        await signalling.close()
        await supervisor.close()
        await delegations.close()

    app = FastAPI(title=config.product_name, lifespan=lifespan)
    app.state.supervisor = supervisor
    app.state.conversation = conversation
    app.state.delegations = delegations

    @app.get("/api/state")
    async def state() -> dict:
        return {
            "state": supervisor.state,
            "reason": supervisor.change.reason,
            "accepts_voice": supervisor.accepts_voice,
        }

    @app.get("/api/delegations")
    async def list_delegations() -> dict:
        """This boot's Delegations: the app takes those in progress from another boot as cancelled."""
        return delegations.for_the_app()

    @app.post("/api/sleep")
    async def sleep() -> dict:
        await supervisor.sleep()
        return {"state": supervisor.state}

    @app.post("/api/retry")
    async def retry() -> dict:
        supervisor.retry()
        return {"state": supervisor.state}

    @app.post("/api/press")
    async def press() -> dict:
        """The push-to-talk global key (`ptt press`): it acts on the Active device."""
        return {"active_device": await conversation.press()}

    @app.post("/api/release")
    async def release() -> dict:
        """The push-to-talk global key (`ptt release`)."""
        return {"active_device": await conversation.release()}

    @app.post("/api/offer")
    async def offer(request: dict) -> dict:
        async def on_connection(new):
            task = asyncio.create_task(conversation.serve(new))
            connections.add(task)
            task.add_done_callback(connections.discard)

        return await signalling.handle_web_request(
            SmallWebRTCRequest.from_dict(request), on_connection
        )

    @app.patch("/api/offer")
    async def ice_candidates(request: dict) -> dict:
        """Trickle ICE: the client sends its candidates as it discovers them."""
        await signalling.handle_patch_request(
            SmallWebRTCPatchRequest(
                pc_id=request["pc_id"],
                candidates=[IceCandidate(**c) for c in request.get("candidates", [])],
            )
        )
        return {"status": "ok"}

    client = client or CLIENT

    @app.get("/manifest.webmanifest")
    async def manifest() -> JSONResponse:
        """The PWA manifest the build generates, with the product name and `source_url`.

        That way a rebrand only changes `product_name`, without rebuilding the client.
        """
        file = client / "manifest.webmanifest"
        data = json.loads(file.read_text()) if file.is_file() else {}
        data["name"] = data["short_name"] = config.product_name
        data["source_url"] = str(config.source_url)
        return JSONResponse(data, media_type="application/manifest+json")

    # Last: the API routes go before the client's files.
    if client.is_dir():
        app.mount("/", StaticFiles(directory=client, html=True), name="client")
    else:
        logger.warning(f"No está el build del cliente en {client}: `npm run build` en client/")

    return app
