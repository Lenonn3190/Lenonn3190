"""Rotas HTTP e WebSocket."""

from __future__ import annotations

import asyncio
import contextlib
import csv
import io
import os
import secrets
from datetime import datetime

from fastapi import APIRouter, Depends, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import Response, StreamingResponse
from pydantic import ValidationError

from app.api.schemas import AdjustIn, CameraSourceIn, FenceIn, ResetIn, RoomIn, SettingsIn, SimulateIn
from app.check_cameras import list_webcams
from app.config import new_id, slugify

router = APIRouter()


# ---------------------------------------------------------------- dependências
def get_ctx(request: Request):
    return request.app.state.ctx


def require_admin(x_admin_token: str | None = Header(default=None)) -> None:
    """Se ADMIN_TOKEN estiver definido, rotas que alteram dados exigem o header."""
    expected = os.getenv("ADMIN_TOKEN")
    if expected and not (x_admin_token and secrets.compare_digest(x_admin_token, expected)):
        raise HTTPException(status_code=401, detail="Token de administrador inválido ou ausente")


def _update_config(ctx, mutator):
    try:
        return ctx.config_store.update(mutator)
    except ValidationError as exc:
        detail = "; ".join(err["msg"].removeprefix("Value error, ") for err in exc.errors())
        raise HTTPException(status_code=422, detail=detail) from exc


# ---------------------------------------------------------------------- leitura
@router.get("/api/health")
def health(ctx=Depends(get_ctx)):
    cameras = [w.info() for w in ctx.cameras.workers.values()]
    healthy = all(c["status"] in ("running", "starting") for c in cameras)
    return {"status": "ok" if healthy else "degraded", "cameras": cameras, "ws_clients": ctx.hub.client_count}


@router.get("/api/config")
def get_config(ctx=Depends(get_ctx)):
    config = ctx.config_store.config
    return {
        "event_name": config.event_name,
        "rooms": [r.model_dump() for r in config.rooms],
        "cameras": [
            {
                **c.model_dump(include={"id", "name", "detector", "anchor", "enabled"}),
                # Só mostra a fonte se for webcam/simulação (URLs RTSP podem ter senha).
                "source": c.source if _is_selectable(c.source) else "custom",
                **({"status": w.status, "frame_size": w.info()["frame_size"]} if (w := ctx.cameras.get(c.id)) else {}),
            }
            for c in config.cameras
        ],
        "fences": [f.model_dump() for f in config.fences],
        "auth_required": bool(os.getenv("ADMIN_TOKEN")),
    }


def _is_selectable(source: str) -> bool:
    return source.isdigit() or source == "synthetic"


@router.get("/api/webcams")
def get_webcams(ctx=Depends(get_ctx)):
    """Procura webcams pelos números 0..5 (leva alguns segundos)."""
    in_use = {
        int(w.camera.source) for w in ctx.cameras.workers.values() if w.camera.source.isdigit() and not w.stopped
    }
    return {"webcams": list_webcams(skip=in_use)}


@router.get("/api/stats")
def get_stats(ctx=Depends(get_ctx)):
    return ctx.service.snapshot()


@router.get("/api/history")
def get_history(max_points: int = 300, ctx=Depends(get_ctx)):
    return ctx.service.history(max(10, min(max_points, 2000)))


@router.get("/api/events")
def get_events(limit: int = 20, ctx=Depends(get_ctx)):
    return ctx.service.recent_events(max(1, min(limit, 50)))


@router.get("/api/export.csv")
def export_csv(ctx=Depends(get_ctx)):
    config = ctx.config_store.config
    rooms = {r.id: r.name for r in config.rooms}
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";")
    writer.writerow(["id", "data_hora", "sala", "sentido", "origem", "cerca", "camera", "trilha"])
    for e in ctx.repository.events(ctx.service.session_id):
        writer.writerow(
            [
                e.id,
                datetime.fromtimestamp(e.ts).isoformat(timespec="seconds"),
                rooms.get(e.room_id, e.room_id),
                "entrada" if e.direction == "in" else "saida",
                e.source,
                e.fence_id or "",
                e.camera_id or "",
                e.track_id if e.track_id is not None else "",
            ]
        )
    filename = f"{slugify(config.event_name)}-{datetime.now():%Y%m%d-%H%M}.csv"
    return Response(
        "﻿" + buffer.getvalue(),  # BOM para o Excel reconhecer UTF-8
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ----------------------------------------------------------------------- vídeo
def _worker_or_404(ctx, camera_id: str):
    worker = ctx.cameras.get(camera_id)
    if worker is None:
        raise HTTPException(status_code=404, detail="Câmera não encontrada ou desativada")
    return worker


@router.get("/api/cameras/{camera_id}/snapshot.jpg")
def snapshot(camera_id: str, ctx=Depends(get_ctx)):
    jpeg = _worker_or_404(ctx, camera_id).latest_jpeg()
    if jpeg is None:
        raise HTTPException(status_code=503, detail="Sem imagem ainda")
    return Response(jpeg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.get("/api/cameras/{camera_id}/stream")
async def stream(camera_id: str, request: Request, fences: bool = True, ctx=Depends(get_ctx)):
    """Stream MJPEG. ``fences=false`` omite as cercas (usado pelo editor)."""
    worker = _worker_or_404(ctx, camera_id)
    boundary = "frame"
    variant = "full" if fences else "plain"

    async def frames():
        seq = -1
        if variant == "plain":
            worker.add_plain_viewer(1)
        try:
            while not await request.is_disconnected() and not worker.stopped:
                seq, jpeg = await asyncio.to_thread(worker.wait_frame, seq, 2.0, variant)
                if jpeg is None:
                    await asyncio.sleep(0.5)
                    continue
                yield (
                    f"--{boundary}\r\nContent-Type: image/jpeg\r\nContent-Length: {len(jpeg)}\r\n\r\n".encode()
                    + jpeg
                    + b"\r\n"
                )
        finally:
            if variant == "plain":
                worker.add_plain_viewer(-1)

    return StreamingResponse(
        frames(), media_type=f"multipart/x-mixed-replace; boundary={boundary}", headers={"Cache-Control": "no-store"}
    )


# ------------------------------------------------------------------- comandos
@router.put("/api/settings", dependencies=[Depends(require_admin)])
def update_settings(body: SettingsIn, ctx=Depends(get_ctx)):
    _update_config(ctx, lambda data: data.update(event_name=body.event_name))
    ctx.service.rename_event(body.event_name)
    return {"event_name": body.event_name}


@router.put("/api/cameras/{camera_id}/source", dependencies=[Depends(require_admin)])
def update_camera_source(camera_id: str, body: CameraSourceIn, ctx=Depends(get_ctx)):
    def mutate(data):
        for camera in data["cameras"]:
            if camera["id"] == camera_id:
                camera["source"] = body.source
                return
        raise HTTPException(status_code=404, detail="Câmera não encontrada")

    _update_config(ctx, mutate)
    ctx.cameras.restart(camera_id)
    return {"id": camera_id, "source": body.source}


@router.post("/api/rooms", status_code=201, dependencies=[Depends(require_admin)])
def create_room(body: RoomIn, ctx=Depends(get_ctx)):
    existing = {r.id for r in ctx.config_store.config.rooms}
    room_id = slugify(body.name)
    if room_id in existing:
        room_id = new_id(room_id)
    room = {"id": room_id, **body.model_dump()}
    _update_config(ctx, lambda data: data["rooms"].append(room))
    ctx.service.refresh()
    return room


@router.put("/api/rooms/{room_id}", dependencies=[Depends(require_admin)])
def update_room(room_id: str, body: RoomIn, ctx=Depends(get_ctx)):
    def mutate(data):
        for room in data["rooms"]:
            if room["id"] == room_id:
                room.update(body.model_dump())
                return
        raise HTTPException(status_code=404, detail="Sala não encontrada")

    _update_config(ctx, mutate)
    ctx.service.refresh()
    return {"id": room_id, **body.model_dump()}


@router.delete("/api/rooms/{room_id}", status_code=204, dependencies=[Depends(require_admin)])
def delete_room(room_id: str, ctx=Depends(get_ctx)):
    config = ctx.config_store.config
    if config.room(room_id) is None:
        raise HTTPException(status_code=404, detail="Sala não encontrada")
    if any(room_id in (f.room_id, f.outside_room_id) for f in config.fences):
        raise HTTPException(status_code=409, detail="Remova antes as cercas ligadas a esta sala")
    _update_config(ctx, lambda data: data.update(rooms=[r for r in data["rooms"] if r["id"] != room_id]))
    ctx.service.refresh()
    return Response(status_code=204)


@router.post("/api/fences", status_code=201, dependencies=[Depends(require_admin)])
def create_fence(body: FenceIn, ctx=Depends(get_ctx)):
    fence = {"id": new_id("cerca"), **body.model_dump()}
    _update_config(ctx, lambda data: data["fences"].append(fence))
    return fence


@router.put("/api/fences/{fence_id}", dependencies=[Depends(require_admin)])
def update_fence(fence_id: str, body: FenceIn, ctx=Depends(get_ctx)):
    def mutate(data):
        for fence in data["fences"]:
            if fence["id"] == fence_id:
                fence.update(body.model_dump())
                return
        raise HTTPException(status_code=404, detail="Cerca não encontrada")

    _update_config(ctx, mutate)
    return {"id": fence_id, **body.model_dump()}


@router.delete("/api/fences/{fence_id}", status_code=204, dependencies=[Depends(require_admin)])
def delete_fence(fence_id: str, ctx=Depends(get_ctx)):
    if not any(f.id == fence_id for f in ctx.config_store.config.fences):
        raise HTTPException(status_code=404, detail="Cerca não encontrada")
    _update_config(ctx, lambda data: data.update(fences=[f for f in data["fences"] if f["id"] != fence_id]))
    return Response(status_code=204)


@router.post("/api/rooms/{room_id}/adjust", dependencies=[Depends(require_admin)])
def adjust_room(room_id: str, body: AdjustIn, ctx=Depends(get_ctx)):
    if ctx.config_store.config.room(room_id) is None:
        raise HTTPException(status_code=404, detail="Sala não encontrada")
    ctx.service.adjust(room_id, body.delta)
    return ctx.service.snapshot()


@router.post("/api/reset", dependencies=[Depends(require_admin)])
def reset(body: ResetIn, ctx=Depends(get_ctx)):
    if body.event_name and body.event_name.strip():
        name = body.event_name.strip()
        _update_config(ctx, lambda data: data.update(event_name=name))
    ctx.service.reset(ctx.config_store.config.event_name)
    return ctx.service.snapshot()


@router.post("/api/simulate", dependencies=[Depends(require_admin)])
def simulate(body: SimulateIn, ctx=Depends(get_ctx)):
    """Dados de demonstração: nova contagem com ``hours`` horas de movimento fictício."""
    if not ctx.config_store.config.rooms:
        raise HTTPException(status_code=409, detail="Crie ao menos uma sala antes de simular")
    events = ctx.service.simulate(body.hours)
    return {"events": events, **ctx.service.snapshot()}


# ------------------------------------------------------------------ websocket
@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    ctx = websocket.app.state.ctx
    await websocket.accept()
    initial = {
        "type": "init",
        "snapshot": ctx.service.snapshot(),
        "history": ctx.service.history(),
        "events": ctx.service.recent_events(),
    }
    with contextlib.suppress(WebSocketDisconnect, RuntimeError):
        await ctx.hub.serve(websocket, initial)
