"""Regras de contagem e ocupação (camada de domínio).

Regras:
1. Cruzar uma cerca no sentido ENTRADA soma 1 em ``entries`` e na ocupação da
   sala; no sentido SAÍDA soma 1 em ``exits`` e subtrai 1 da ocupação.
2. Ocupação nunca fica negativa (``clamp_occupancy_at_zero``): uma saída com a
   sala vazia é registrada, mas não gera ocupação negativa.
3. Cerca entre duas salas monitoradas (``outside_room_id``) gera uma
   *transferência*: entra em uma, sai da outra. Transferências não contam no
   total geral de pessoas que entraram no evento (a pessoa já foi contada).
4. Ajustes manuais (correções do operador) valem como entrada/saída normal.
5. O "desde o início" é a sessão atual; zerar abre nova sessão e preserva o
   histórico anterior no banco.
6. O estado é reconstruído a partir do banco ao reiniciar o servidor.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import asdict, dataclass

from app.config import ConfigStore
from app.storage.repository import EventRecord, Repository

log = logging.getLogger(__name__)

SOURCE_CAMERA = "camera"
SOURCE_TRANSFER = "transfer"
SOURCE_MANUAL = "manual"
SOURCE_SIMULATED = "simulado"

Listener = Callable[[dict], None]


@dataclass
class RoomStats:
    entries: int = 0
    exits: int = 0
    occupancy: int = 0
    peak: int = 0


class OccupancyService:
    HISTORY_LIMIT = 5000

    def __init__(self, repository: Repository, config_store: ConfigStore, clock: Callable[[], float] = time.time):
        self._repo = repository
        self._config = config_store
        self._clock = clock
        self._lock = threading.RLock()
        self._listeners: list[Listener] = []
        self._rooms: dict[str, RoomStats] = {}
        self._total_entries = 0
        self._total_exits = 0
        self._peak_present = 0
        self._history: deque[tuple[float, int, int]] = deque(maxlen=self.HISTORY_LIMIT)
        self._recent: deque[EventRecord] = deque(maxlen=50)
        self._session = None

    # ----------------------------------------------------------------- ciclo
    def start(self) -> None:
        """Retoma a sessão aberta (reconstruindo contadores) ou abre uma nova."""
        with self._lock:
            session = self._repo.current_session()
            if session is None:
                session = self._repo.start_session(self._config.config.event_name, self._clock())
            self._session = session
            self._reset_state()
            for event in self._repo.events(session.id):
                self._apply(event)
            log.info("Sessão %s retomada com %d entradas", session.id, self._total_entries)

    def reset(self, event_name: str | None = None) -> None:
        name = event_name or self._config.config.event_name
        with self._lock:
            self._session = self._repo.start_session(name, self._clock())
            self._reset_state()
        self._notify(None)

    def simulate(self, hours: float, event_name: str | None = None, seed: int | None = None) -> int:
        """Abre uma sessão de demonstração com ``hours`` horas de dados até agora.

        A contagem anterior continua salva no banco (como no "Zerar").
        Retorna quantos eventos foram gerados.
        """
        from app.domain.simulation import generate_events

        name = event_name or self._config.config.event_name
        now = self._clock()
        start = now - hours * 3600
        rooms = [(r.id, r.capacity) for r in self._config.config.rooms]
        with self._lock:
            self._session = self._repo.start_session(name, start)
            self._reset_state()
            events = generate_events(rooms, start, now, seed)
            for ts, room_id, direction in events:
                self._record(ts, room_id, direction, SOURCE_SIMULATED)
        self._notify(None)
        return len(events)

    def rename_event(self, event_name: str) -> None:
        with self._lock:
            self._repo.rename_session(self._session.id, event_name)
        self._notify(None)

    def refresh(self) -> None:
        """Reenvia o estado (ex.: após criar/renomear salas)."""
        self._notify(None)

    def subscribe(self, listener: Listener) -> None:
        self._listeners.append(listener)

    # -------------------------------------------------------------- comandos
    def register_crossing(
        self,
        room_id: str,
        direction: str,
        *,
        outside_room_id: str | None = None,
        fence_id: str | None = None,
        camera_id: str | None = None,
        track_id: int | None = None,
    ) -> list[EventRecord]:
        """Registra um cruzamento de cerca vindo da câmera."""
        ts = self._clock()
        records: list[EventRecord] = []
        with self._lock:
            source = SOURCE_TRANSFER if outside_room_id else SOURCE_CAMERA
            records.append(self._record(ts, room_id, direction, source, fence_id, camera_id, track_id))
            if outside_room_id:
                opposite = "out" if direction == "in" else "in"
                records.append(self._record(ts, outside_room_id, opposite, source, fence_id, camera_id, track_id))
        for record in records:
            self._notify(record)
        return records

    def adjust(self, room_id: str, delta: int) -> list[EventRecord]:
        """Correção manual do operador: +n entradas ou -n saídas."""
        if delta == 0:
            return []
        ts = self._clock()
        direction = "in" if delta > 0 else "out"
        with self._lock:
            records = [self._record(ts, room_id, direction, SOURCE_MANUAL) for _ in range(abs(delta))]
        for record in records:
            self._notify(record)
        return records

    # ---------------------------------------------------------------- leitura
    def snapshot(self) -> dict:
        with self._lock:
            config = self._config.config
            rooms = []
            for room in config.rooms:
                stats = self._rooms.get(room.id, RoomStats())
                rooms.append(
                    {
                        "id": room.id,
                        "name": room.name,
                        "capacity": room.capacity,
                        **asdict(stats),
                        "load": round(stats.occupancy / room.capacity, 3) if room.capacity else None,
                    }
                )
            present = sum(r["occupancy"] for r in rooms)
            return {
                "event_name": config.event_name,
                "session": {"id": self._session.id, "started_at": self._session.started_at},
                "server_time": self._clock(),
                "totals": {
                    "present": present,
                    "entries": self._total_entries,
                    "exits": self._total_exits,
                    "peak_present": self._peak_present,
                },
                "rooms": rooms,
            }

    def history(self, max_points: int = 300) -> list[dict]:
        with self._lock:
            points = list(self._history)
        if len(points) > max_points:
            step = len(points) / max_points
            points = [points[int(i * step)] for i in range(max_points - 1)] + [points[-1]]
        return [{"ts": ts, "present": present, "entries": entries} for ts, present, entries in points]

    def recent_events(self, limit: int = 20) -> list[dict]:
        with self._lock:
            events = list(self._recent)[-limit:]
        return [self.event_to_dict(e) for e in reversed(events)]

    def event_to_dict(self, event: EventRecord) -> dict:
        room = self._config.config.room(event.room_id)
        data = asdict(event)
        data["room_name"] = room.name if room else event.room_id
        return data

    @property
    def session_id(self) -> int:
        return self._session.id

    # ---------------------------------------------------------------- interno
    def _reset_state(self) -> None:
        self._rooms.clear()
        self._total_entries = self._total_exits = self._peak_present = 0
        self._history.clear()
        self._recent.clear()
        self._history.append((self._session.started_at, 0, 0))

    def _record(self, ts, room_id, direction, source, fence_id=None, camera_id=None, track_id=None) -> EventRecord:
        event = self._repo.add_event(self._session.id, ts, room_id, direction, source, fence_id, camera_id, track_id)
        self._apply(event)
        return event

    def _apply(self, event: EventRecord) -> None:
        stats = self._rooms.setdefault(event.room_id, RoomStats())
        clamp = self._config.config.counting.clamp_occupancy_at_zero
        external = event.source != SOURCE_TRANSFER
        if event.direction == "in":
            stats.entries += 1
            stats.occupancy += 1
            if external:
                self._total_entries += 1
        else:
            stats.exits += 1
            stats.occupancy = max(0, stats.occupancy - 1) if clamp else stats.occupancy - 1
            if external:
                self._total_exits += 1
        stats.peak = max(stats.peak, stats.occupancy)
        present = sum(max(0, s.occupancy) for s in self._rooms.values())
        self._peak_present = max(self._peak_present, present)
        self._history.append((event.ts, present, self._total_entries))
        self._recent.append(event)

    def _notify(self, event: EventRecord | None) -> None:
        message = {"type": "update", "snapshot": self.snapshot()}
        if event is not None:
            message["event"] = self.event_to_dict(event)
        for listener in list(self._listeners):
            try:
                listener(message)
            except Exception:  # um listener com defeito não pode derrubar a contagem
                log.exception("Falha ao notificar listener")
