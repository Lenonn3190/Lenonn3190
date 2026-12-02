from app.domain.counter import OccupancyService
from app.storage.repository import Repository
from tests.conftest import FakeClock


def room(snapshot, room_id):
    return next(r for r in snapshot["rooms"] if r["id"] == room_id)


def test_entries_and_exits_update_occupancy(service):
    for _ in range(3):
        service.register_crossing("auditorio", "in")
    service.register_crossing("auditorio", "out")
    snap = service.snapshot()
    aud = room(snap, "auditorio")
    assert (aud["entries"], aud["exits"], aud["occupancy"], aud["peak"]) == (3, 1, 2, 3)
    assert snap["totals"] == {"present": 2, "entries": 3, "exits": 1, "peak_present": 3}
    assert aud["load"] == round(2 / 3, 3)


def test_occupancy_never_negative(service):
    service.register_crossing("auditorio", "out")
    aud = room(service.snapshot(), "auditorio")
    assert aud["occupancy"] == 0
    assert aud["exits"] == 1


def test_transfer_between_rooms_does_not_inflate_total(service):
    service.register_crossing("foyer", "in")  # chegou ao evento
    service.register_crossing("auditorio", "in", outside_room_id="foyer")  # foyer -> auditório
    snap = service.snapshot()
    assert room(snap, "foyer")["occupancy"] == 0
    assert room(snap, "auditorio")["occupancy"] == 1
    assert snap["totals"]["entries"] == 1
    assert snap["totals"]["present"] == 1


def test_manual_adjust(service):
    service.adjust("auditorio", 2)
    service.adjust("auditorio", -1)
    assert room(service.snapshot(), "auditorio")["occupancy"] == 1


def test_state_is_restored_after_restart(tmp_path, store):
    path = tmp_path / "restart.db"
    repo = Repository(path)
    first = OccupancyService(repo, store, clock=FakeClock())
    first.start()
    first.register_crossing("auditorio", "in")
    first.register_crossing("auditorio", "in")
    repo.close()

    repo = Repository(path)
    second = OccupancyService(repo, store, clock=FakeClock(5_000))
    second.start()
    assert second.snapshot()["totals"]["entries"] == 2
    assert second.session_id == first.session_id
    repo.close()


def test_reset_starts_new_session(service):
    service.register_crossing("auditorio", "in")
    old_session = service.session_id
    service.reset("Outro Evento")
    snap = service.snapshot()
    assert service.session_id != old_session
    assert snap["totals"]["entries"] == 0


def test_listeners_receive_updates_and_failures_are_isolated(service):
    received = []
    service.subscribe(lambda msg: (_ for _ in ()).throw(RuntimeError("boom")))
    service.subscribe(received.append)
    service.register_crossing("auditorio", "in", fence_id="f1", track_id=7)
    assert received[-1]["event"]["track_id"] == 7
    assert received[-1]["event"]["room_name"] == "Auditório"


def test_history_is_downsampled(service):
    for _ in range(50):
        service.register_crossing("auditorio", "in")
    points = service.history(max_points=10)
    assert len(points) == 10
    assert points[-1]["entries"] == 50


def test_service_type():
    assert OccupancyService.HISTORY_LIMIT > 0
