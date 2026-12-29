import pytest

from iota_macro import Timeline, ms, us


def test_atomic_extend():
    source = Timeline()
    source.press("A")
    source.press("UP")
    dest = Timeline()
    with dest.hold("DOWN"):
        before = dest.duration
        with pytest.raises(ValueError):
            dest.extend(source)
        assert dest.duration == before
    assert len(dest._snapshot()) == 2
    dest.extend(source)
    source.press("B")
    assert dest.duration == ms(200)
    assert len(dest._snapshot()) == 6


def test_cursor_and_scopes():
    t = Timeline()
    with t.hold("A") as h:
        t.wait_until(ms(400))
        t.wait_until(ms(200))
        assert h.set("B") is None
        with pytest.raises(RuntimeError):
            Timeline().extend(t)
    assert t.duration == ms(400)
    with pytest.raises(ValueError):
        t.extend(t)
    with pytest.raises(RuntimeError):
        h.set()
    with pytest.raises(ValueError):
        t.wait_until(us(-1))


def test_same_tick():
    t = Timeline()
    t.press("A")
    t.press("A")
    assert [(tick, bool(state.buttons)) for tick, state in t._snapshot()] == [
        (0, True),
        (100000, False),
        (100000, True),
        (200000, False),
    ]
