import pytest
from fastapi.testclient import TestClient

from app.config import AppConfig, ConfigStore
from app.main import create_app
from tests.conftest import base_config


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    data = base_config()
    data["server"] = {"database_path": str(tmp_path / "api.db")}
    store = ConfigStore(tmp_path / "config.yaml", AppConfig.model_validate(data))
    app = create_app(store, start_cameras=False)
    with TestClient(app) as c:
        yield c


def test_stats_and_config(client):
    assert client.get("/api/stats").json()["event_name"] == "Evento Teste"
    cfg = client.get("/api/config").json()
    assert [r["id"] for r in cfg["rooms"]] == ["auditorio", "foyer"]


def test_rename_event_is_persisted(client, tmp_path):
    assert client.put("/api/settings", json={"event_name": "  Feira 2027 "}).status_code == 200
    assert client.get("/api/stats").json()["event_name"] == "Feira 2027"
    assert "Feira 2027" in (tmp_path / "config.yaml").read_text(encoding="utf-8")


def test_room_crud_and_protection(client):
    created = client.post("/api/rooms", json={"name": "Sala VIP", "capacity": 10}).json()
    assert created["id"] == "sala-vip"
    assert client.put("/api/rooms/sala-vip", json={"name": "VIP", "capacity": 12}).status_code == 200
    # Sala com cerca não pode ser excluída
    assert client.delete("/api/rooms/auditorio").status_code == 409
    assert client.delete("/api/rooms/sala-vip").status_code == 204
    assert client.delete("/api/rooms/sala-vip").status_code == 404
    assert client.post("/api/rooms", json={"name": "Salão Nobre Ação"}).json()["id"] == "salao-nobre-acao"


def test_fence_crud_and_validation(client):
    body = {"name": "Porta 2", "camera_id": "cam-1", "room_id": "foyer", "p1": [0.1, 0.2], "p2": [0.9, 0.2]}
    fence = client.post("/api/fences", json=body).json()
    assert fence["id"].startswith("cerca-")
    body["inside_side"] = "right"
    assert client.put(f"/api/fences/{fence['id']}", json=body).json()["inside_side"] == "right"

    bad = {**body, "p2": [1.5, 0.2]}
    assert client.post("/api/fences", json=bad).status_code == 422
    ghost_room = {**body, "room_id": "nao-existe"}
    response = client.post("/api/fences", json=ghost_room)
    assert response.status_code == 422 and "sala inexistente" in response.json()["detail"]

    assert client.delete(f"/api/fences/{fence['id']}").status_code == 204


def test_adjust_reset_and_export(client):
    client.post("/api/rooms/auditorio/adjust", json={"delta": 2})
    assert client.get("/api/stats").json()["totals"]["present"] == 2
    csv_text = client.get("/api/export.csv").text
    assert csv_text.count("entrada") == 2
    snap = client.post("/api/reset", json={"event_name": "Dia 2"}).json()
    assert snap["totals"]["entries"] == 0 and snap["event_name"] == "Dia 2"
    assert client.post("/api/rooms/auditorio/adjust", json={"delta": 0}).status_code == 422


def test_websocket_sends_initial_snapshot(client):
    with client.websocket_connect("/ws") as ws:
        message = ws.receive_json()
        assert message["type"] == "init"
        assert message["snapshot"]["event_name"] == "Evento Teste"
        client.post("/api/rooms/foyer/adjust", json={"delta": 1})
        update = ws.receive_json()
        assert update["type"] == "update" and update["event"]["room_id"] == "foyer"


def test_admin_token_required_when_configured(client, monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "segredo")
    assert client.put("/api/settings", json={"event_name": "X"}).status_code == 401
    ok = client.put("/api/settings", json={"event_name": "X"}, headers={"X-Admin-Token": "segredo"})
    assert ok.status_code == 200
    assert client.get("/api/stats").status_code == 200  # leitura continua aberta


def test_dashboard_is_served(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "Contador de Pessoas" in response.text


def test_change_camera_source(client, tmp_path, monkeypatch):
    import app.api.routes as routes

    fake = [{"source": "1", "size": [640, 480], "in_use": False}]
    monkeypatch.setattr(routes, "list_webcams", lambda skip=frozenset(): fake)
    assert client.get("/api/webcams").json()["webcams"][0]["source"] == "1"
    assert client.get("/api/config").json()["cameras"][0]["source"] == "synthetic"
    assert client.put("/api/cameras/cam-1/source", json={"source": "1"}).json()["source"] == "1"
    assert client.get("/api/config").json()["cameras"][0]["source"] == "1"
    assert "source: '1'" in (tmp_path / "config.yaml").read_text()
    assert client.put("/api/cameras/cam-1/source", json={"source": "rtsp://x"}).status_code == 422
    assert client.put("/api/cameras/nao-existe/source", json={"source": "0"}).status_code == 404


def test_simulate_creates_demo_session(client):
    before = client.get("/api/stats").json()["session"]["id"]
    result = client.post("/api/simulate", json={"hours": 3}).json()
    assert result["session"]["id"] != before
    assert result["events"] > 0
    assert result["totals"]["entries"] > 0 and result["totals"]["peak_present"] > 0
    # Lotação respeitada (auditório = 3)
    auditorio = next(r for r in result["rooms"] if r["id"] == "auditorio")
    assert auditorio["peak"] <= 3
    assert len(client.get("/api/history").json()) > 10
    assert client.get("/api/events").json()[0]["source"] == "simulado"
    assert client.post("/api/simulate", json={"hours": 50}).status_code == 422
