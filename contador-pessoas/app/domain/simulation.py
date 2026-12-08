"""Dados de demonstração: gera um dia de entradas e saídas para ver os gráficos.

O público chega aos poucos, tem um pico no meio do período e vai embora no
fim. Cada pessoa fica um tempo aleatório numa sala; salas com lotação maior
recebem mais gente, e a lotação nunca é ultrapassada.
"""

from __future__ import annotations

import random


def generate_events(
    rooms: list[tuple[str, int | None]],
    start: float,
    end: float,
    seed: int | None = None,
) -> list[tuple[float, str, str]]:
    """Retorna ``[(ts, room_id, "in"|"out"), ...]`` em ordem de horário.

    ``rooms``: pares (id, lotação). Sem lotação, a sala comporta 60 pessoas.
    """
    if not rooms or end <= start:
        return []
    rng = random.Random(seed)
    duration = end - start
    capacity = {rid: cap or 60 for rid, cap in rooms}
    ids = list(capacity)
    weights = [capacity[r] for r in ids]
    # Quantas pessoas no total: ~1,3x a lotação somada (há rotatividade).
    total_people = max(5, int(sum(weights) * 1.3))

    # Horários de chegada: curva em sino com pico a 40% do período.
    arrivals = sorted(
        start + min(max(rng.gauss(0.4, 0.2), 0.0), 0.97) * duration for _ in range(total_people)
    )
    events: list[tuple[float, str, str]] = []
    leaving: list[tuple[float, str]] = []  # quem ainda está na sala: (horário de saída, sala)
    occupancy = dict.fromkeys(ids, 0)
    for ts in arrivals:
        # Libera quem já saiu antes desta chegada.
        leaving.sort()
        while leaving and leaving[0][0] <= ts:
            _, rid = leaving.pop(0)
            occupancy[rid] -= 1
        free = [r for r in ids if occupancy[r] < capacity[r]]
        if not free:
            continue
        room = rng.choices(free, weights=[capacity[r] for r in free])[0]
        occupancy[room] += 1
        events.append((ts, room, "in"))
        stay = duration * rng.uniform(0.15, 0.6)
        leave_at = ts + stay
        # Quem passaria do fim vai embora na última meia hora (ou fica, 30%).
        if leave_at > end:
            if rng.random() < 0.3:
                continue
            leave_at = end - rng.uniform(0, min(1800.0, duration * 0.1))
            leave_at = max(leave_at, ts + 60)
            if leave_at > end:
                continue
        leaving.append((leave_at, room))
        events.append((leave_at, room, "out"))
    events.sort(key=lambda e: e[0])
    return events
