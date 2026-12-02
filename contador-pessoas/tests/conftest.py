import pytest

from app.config import AppConfig, ConfigStore
from app.domain.counter import OccupancyService
from app.storage.repository import Repository


def base_config(**overrides) -> dict:
    data = {
        "event_name": "Evento Teste",
        "rooms": [
            {"id": "auditorio", "name": "Auditório", "capacity": 3},
            {"id": "foyer", "name": "Foyer"},
        ],
        "cameras": [{"id": "cam-1", "name": "Porta", "source": "synthetic", "detector": "mog2"}],
        "fences": [
            {
                "id": "f1",
                "name": "Porta",
                "camera_id": "cam-1",
                "room_id": "auditorio",
                "p1": [0.5, 0.1],
                "p2": [0.5, 0.9],
                "inside_side": "left",
            },
        ],
    }
    data.update(overrides)
    return data


@pytest.fixture
def store(tmp_path):
    return ConfigStore(tmp_path / "config.yaml", AppConfig.model_validate(base_config()))


class FakeClock:
    def __init__(self, start: float = 1_000.0):
        self.now = start

    def __call__(self) -> float:
        self.now += 1.0
        return self.now


@pytest.fixture
def service(tmp_path, store):
    repo = Repository(tmp_path / "test.db")
    svc = OccupancyService(repo, store, clock=FakeClock())
    svc.start()
    yield svc
    repo.close()
