import pytest

from iota_macro import Timestamp, ms, now, s, us


def test_arithmetic():
    t = Timestamp.from_us(5_000_000)
    assert s(1) == ms(1000) == us(1000000)
    assert (t + s(1)) - t == s(1)
    assert t - (t + ms(100)) == ms(-100)
    assert t - ms(500) == Timestamp(4500000)
    assert ms(10) / ms(5) == 2
    assert ms(5) / 2 == ms(2.5)
    assert 3 * us(2) == us(6)
    assert s(0.0000025) == ms(0.0015) == us(2)
    assert now() <= now()


@pytest.mark.parametrize(
    "f",
    [
        lambda: us(0.1),  # ty: ignore[invalid-argument-type]
        lambda: ms(True),
        lambda: now() + 1,  # ty: ignore[unsupported-operator]
        lambda: now() + now(),  # ty: ignore[unsupported-operator]
        lambda: s(1) - now(),  # ty: ignore[unsupported-operator]
        lambda: now() < us(1),  # ty: ignore[unsupported-operator]
    ],
)
def test_invalid(f):
    with pytest.raises(TypeError):
        f()


@pytest.mark.parametrize("n", [float("inf"), float("-inf"), float("nan")])
def test_invalid_scalars(n):
    with pytest.raises(ValueError):
        s(n)


def test_now_uses_windows_qpc_clock_and_truncates_to_microseconds(monkeypatch):
    from types import SimpleNamespace

    from iota_macro import time as sdk_time

    # On Windows CPython 3.12, monotonic_ns uses GetTickCount64, not QPC.
    fake = SimpleNamespace(monotonic_ns=lambda: 10_000_000, perf_counter_ns=lambda: 123_456_789)
    monkeypatch.setattr(sdk_time, "time", fake)
    assert sdk_time.now() == Timestamp.from_us(123_456)
