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


def test_frontal_camera_person_walking_toward_camera_counts_entry():
    """Câmera de frente para a porta: quem entra vem na direção da câmera, então a caixa
    cresce e os pés descem na imagem. Cerca horizontal no chão + anchor "bottom"."""
    from app.vision.geometry import Direction, LineCrossingCounter

    tracker = CentroidTracker(max_distance=120, max_disappeared=5, min_hits=2)
    # Cerca de (100, 400) a (540, 400): vetor para a direita, logo o lado de baixo
    # (perto da câmera, dentro da sala) é o lado direito (+1).
    fence = LineCrossingCounter((100.0, 400.0), (540.0, 400.0), inside_side=1, hysteresis=8.0)

    def run(frames):
        results = []
        for bbox in frames:
            tracker.update([Detection(bbox)])
            for track in tracker.confirmed():
                if (r := fence.update(track.id, track.anchor("bottom"))) is not None:
                    results.append(r)
        for _ in range(10):  # some do quadro
            tracker.update([])
        return results

    # Entrando: começa pequena no vão da porta e vem crescendo até perto da câmera.
    entering = [(300 - 2 * i, 150 + 2 * i, 40 + 4 * i, 200 + 8 * i) for i in range(30)]
    assert run(entering) == [Direction.IN]
    # Saindo: o caminho inverso (de costas para a câmera, diminuindo).
    assert run(list(reversed(entering))) == [Direction.OUT]


def test_weak_detection_keeps_a_person_but_never_creates_one():
    tracker = CentroidTracker(max_distance=50, max_disappeared=2, min_hits=1, high_score=0.45)
    tracker.update([Detection((0, 0, 20, 60), 0.3)], now=0.0)
    assert tracker.tracks == []
    tracker.update([Detection((0, 0, 20, 60), 0.8)], now=0.1)
    tracker.update([Detection((5, 0, 20, 60), 0.25)], now=0.2)
    assert [(t.id, t.disappeared) for t in tracker.tracks] == [(1, 0)]


def test_person_hidden_for_a_moment_keeps_the_same_id():
    tracker = CentroidTracker(max_distance=50, max_disappeared=2, min_hits=1, max_lost_seconds=1.5)
    for i in range(4):
        tracker.update([det(10 * i, 100)], now=i * 0.1)
    for i in range(4, 12):
        tracker.update([], now=i * 0.1)
    tracker.update([det(120, 100)], now=1.2)
    assert [t.id for t in tracker.tracks] == [1]


def test_detection_of_very_different_size_is_another_person():
    tracker = CentroidTracker(max_distance=200, max_disappeared=5, min_hits=1)
    tracker.update([Detection((100, 100, 30, 100))])
    tracker.update([Detection((100, 100, 100, 330))])
    assert sorted(t.id for t in tracker.tracks) == [1, 2]


def test_feet_stay_in_place_when_the_legs_are_not_detected():
    tracker = CentroidTracker(max_distance=100, max_disappeared=5, min_hits=1)
    tracker.update([Detection((100, 200, 32, 111))], now=0.0)
    tracker.update([Detection((100, 200, 32, 83))], now=0.13)
    (track,) = tracker.tracks
    assert track.take_path("bottom")[-1][1] > 300  # e não 283, a altura da cintura


def test_path_includes_points_from_before_confirmation():
    tracker = CentroidTracker(max_distance=50, max_disappeared=3, min_hits=3)
    for x in (10, 20, 30):
        tracker.update([det(x, 10)])
    (track,) = tracker.confirmed()
    assert [p[0] for p in track.take_path("center")] == [10, 20, 30]
    assert track.take_path("center") == []
