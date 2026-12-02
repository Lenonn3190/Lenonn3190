from app.vision.detectors import Detection
from app.vision.tracker import CentroidTracker


def det(x, y, size=20):
    return Detection((x - size // 2, y - size // 2, size, size))


def test_keeps_id_while_moving():
    tracker = CentroidTracker(max_distance=50, max_disappeared=3, min_hits=2)
    ids = set()
    for x in range(0, 200, 10):
        tracker.update([det(x, 100)])
        ids |= {t.id for t in tracker.tracks}
    assert ids == {1}


def test_min_hits_before_confirmation():
    tracker = CentroidTracker(max_distance=50, max_disappeared=3, min_hits=3)
    tracker.update([det(10, 10)])
    tracker.update([det(12, 10)])
    assert tracker.confirmed() == []
    tracker.update([det(14, 10)])
    assert [t.id for t in tracker.confirmed()] == [1]


def test_track_removed_after_disappearing():
    tracker = CentroidTracker(max_distance=50, max_disappeared=2, min_hits=1)
    tracker.update([det(10, 10)])
    for _ in range(3):
        tracker.update([])
    assert tracker.tracks == []


def test_two_people_crossing_keep_their_ids():
    """Duas pessoas em sentidos opostos: a predição de velocidade evita troca de IDs."""
    tracker = CentroidTracker(max_distance=60, max_disappeared=5, min_hits=1)
    for step in range(21):
        a = det(10 * step, 100)
        b = det(200 - 10 * step, 112)
        tracker.update([a, b])
    by_id = {t.id: t.center[0] for t in tracker.tracks}
    assert by_id[1] > 150  # o 1 continuou indo para a direita
    assert by_id[2] < 50  # o 2 continuou indo para a esquerda


def test_far_detection_creates_new_track():
    tracker = CentroidTracker(max_distance=30, max_disappeared=5, min_hits=1)
    tracker.update([det(10, 10)])
    tracker.update([det(300, 300)])
    assert sorted(t.id for t in tracker.tracks) == [1, 2]
