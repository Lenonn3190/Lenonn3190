from app.vision.geometry import Direction, LineCrossingCounter, segments_intersect, signed_distance

# Cerca vertical em x=100 (de cima para baixo). Olhando de p1 para p2 (para baixo),
# o lado direito da pessoa é a esquerda da tela.
A, B = (100.0, 0.0), (100.0, 200.0)


def make(inside_side: int = -1, hysteresis: float = 5.0) -> LineCrossingCounter:
    # inside_side=-1 ("left" de p1→p2) = lado direito da tela (x > 100)
    return LineCrossingCounter(A, B, inside_side, hysteresis)


def walk(counter, track_id, xs, y=100.0):
    return [r for x in xs if (r := counter.update(track_id, (float(x), y))) is not None]


def test_signed_distance_sides():
    assert signed_distance((50, 100), A, B) > 0  # esquerda da tela = direita de p1→p2
    assert signed_distance((150, 100), A, B) < 0


def test_segments_intersect():
    assert segments_intersect((0, 0), (10, 10), (0, 10), (10, 0))
    assert not segments_intersect((0, 0), (1, 1), (5, 5), (6, 7))


def test_entry_and_exit():
    counter = make()
    assert walk(counter, 1, range(40, 170, 10)) == [Direction.IN]
    assert walk(counter, 2, range(170, 40, -10)) == [Direction.OUT]


def test_inverted_inside_side():
    counter = make(inside_side=1)
    assert walk(counter, 1, range(40, 170, 10)) == [Direction.OUT]


def test_jitter_inside_dead_zone_is_ignored():
    counter = make(hysteresis=8.0)
    # Para em cima da linha oscilando ±5 px: nada deve ser contado.
    assert walk(counter, 1, [60, 80, 95, 104, 97, 105, 96, 103]) == []


def test_jitter_does_not_double_count():
    counter = make(hysteresis=8.0)
    assert walk(counter, 1, [60, 90, 104, 97, 106, 99, 130, 160]) == [Direction.IN]


def test_crossing_outside_segment_is_ignored():
    counter = make()
    # Passa ao lado da cerca (y=300, abaixo de p2): não é a porta.
    assert walk(counter, 1, range(40, 170, 10), y=300.0) == []


def test_track_starting_on_one_side_needs_real_crossing():
    counter = make()
    assert walk(counter, 1, [150, 160, 170]) == []


def test_forget_and_retain():
    counter = make()
    counter.update(1, (50.0, 100.0))
    counter.update(2, (50.0, 100.0))
    counter.retain({2})
    # Trilha 1 esquecida: reaparecer do outro lado não conta.
    assert counter.update(1, (150.0, 100.0)) is None
    assert counter.update(2, (150.0, 100.0)) is Direction.IN


def test_person_first_seen_on_top_of_the_fence_is_counted():
    from app.vision.geometry import LineCrossingCounter

    fence = LineCrossingCounter((0.0, 100.0), (200.0, 100.0), inside_side=1, hysteresis=10.0)
    assert fence.update(1, (100.0, 95.0)) is None  # surgiu dentro da zona morta, do lado de fora
    assert fence.update(1, (100.0, 120.0)) is Direction.IN


def test_end_tolerance_counts_who_scrapes_the_fence_end():
    from app.vision.geometry import LineCrossingCounter

    for tolerance, expected in ((0.0, None), (15.0, Direction.IN)):
        fence = LineCrossingCounter((0.0, 100.0), (200.0, 100.0), 1, 5.0, tolerance)
        fence.update(1, (210.0, 60.0))
        assert fence.update(1, (210.0, 140.0)) is expected
