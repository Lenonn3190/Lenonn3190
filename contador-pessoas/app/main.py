"""Ponto de entrada: monta a aplicação FastAPI e inicia câmeras e serviços."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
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


def port_in_use(host: str, port: int) -> bool:
    """True se já existe algo escutando na porta (testa conexão e bind)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.5)
        if probe.connect_ex(("127.0.0.1", port)) == 0:
            return True
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        if sys.platform != "win32":
            # Igual ao uvicorn: ignora conexões em TIME_WAIT de uma execução anterior.
            # (No Windows, SO_REUSEADDR permitiria "roubar" a porta de outro programa.)
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((host, port))
        except OSError:
            return True
    return False


def is_contador(port: int) -> bool:
    """True se quem está na porta é outra instância deste mesmo contador."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2) as resp:
            return "cameras" in json.loads(resp.read().decode("utf-8"))
    except (OSError, ValueError):
        return False


def choose_port(host: str, preferred: int, attempts: int = 20) -> int | None:
    for port in range(preferred + 1, preferred + 1 + attempts):
        if not port_in_use(host, port):
            return port
    return None


def open_browser_when_ready(port: int) -> None:
    def wait_and_open() -> None:
        for _ in range(60):
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
                probe.settimeout(0.5)
                if probe.connect_ex(("127.0.0.1", port)) == 0:
                    webbrowser.open(f"http://localhost:{port}")
                    return
            time.sleep(0.5)

    threading.Thread(target=wait_and_open, daemon=True).start()


def run() -> None:
    import uvicorn

    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    store = ConfigStore.load()
    server = store.config.server
    open_browser = os.getenv("OPEN_BROWSER", "").lower() in ("1", "true", "sim", "yes")
    port = server.port

    if port_in_use(server.host, port):
        if is_contador(port):
            log.warning("O contador já está rodando em http://localhost:%d — abrindo o painel existente.", port)
            if open_browser:
                webbrowser.open(f"http://localhost:{port}")
            return
        alternative = choose_port(server.host, port)
        if alternative is None:
            log.error(
                "A porta %d está ocupada por outro programa e não achei porta livre até %d. "
                "Defina outra em server.port no config.yaml ou na variável PORT.",
                port,
                port + 20,
            )
            sys.exit(1)
        log.warning(
            "A porta %d está ocupada por outro programa; usando a porta %d. "
            "Para fixar uma porta, altere server.port no config.yaml.",
            port,
            alternative,
        )
        port = alternative

    print(f"\n  Painel: http://localhost:{port}\n", flush=True)
    if open_browser:
        open_browser_when_ready(port)
    uvicorn.run(create_app(store), host=server.host, port=port, log_level="info")


if __name__ == "__main__":
    run()
