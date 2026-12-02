"""Ponto de entrada: monta a aplicação FastAPI e inicia câmeras e serviços."""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.api.hub import BroadcastHub
from app.api.routes import router
from app.config import ConfigStore
from app.domain.counter import OccupancyService
from app.storage.repository import Repository
from app.vision.pipeline import CameraManager

WEB_DIR = Path(__file__).resolve().parent.parent / "web"

log = logging.getLogger("contador")


@dataclass
class AppContext:
    config_store: ConfigStore
    repository: Repository
    service: OccupancyService
    cameras: CameraManager
    hub: BroadcastHub


def create_app(config_store: ConfigStore | None = None, start_cameras: bool = True) -> FastAPI:
    store = config_store or ConfigStore.load()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        repository = Repository(store.config.server.database_path)
        service = OccupancyService(repository, store)
        service.start()
        hub = BroadcastHub()
        hub.bind_loop(asyncio.get_running_loop())
        service.subscribe(hub.publish)
        cameras = CameraManager(store, service)
        if start_cameras:
            cameras.start()
        app.state.ctx = AppContext(store, repository, service, cameras, hub)
        log.info(
            "Evento '%s' — %d câmera(s), %d cerca(s)",
            store.config.event_name,
            len(cameras.workers),
            len(store.config.fences),
        )
        try:
            yield
        finally:
            cameras.stop()
            repository.close()

    app = FastAPI(title="Contador de Pessoas", version="1.0.0", lifespan=lifespan)
    app.include_router(router)
    app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
    return app


def run() -> None:
    import uvicorn

    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    store = ConfigStore.load()
    server = store.config.server
    uvicorn.run(create_app(store), host=server.host, port=server.port, log_level="info")


if __name__ == "__main__":
    run()
