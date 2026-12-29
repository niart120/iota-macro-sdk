"""Time on the local IOTA monotonic clock, in whole microseconds."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from typing import overload


def _integer(value: int) -> None:
    if type(value) is not int:
        raise TypeError("expected integer microseconds")


def _factor(value: float) -> Fraction:
    if type(value) not in (int, float):
        raise TypeError("expected int or float")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("expected finite value")
    return Fraction(Decimal(str(value)))


@dataclass(frozen=True, order=True, slots=True)
class Duration:
    us: int

    def __post_init__(self):
        _integer(self.us)

    @property
    def ms(self) -> float:
        return self.us / 1000

    @property
    def s(self) -> float:
        return self.us / 1_000_000

    def __add__(self, other: Duration) -> Duration:
        return Duration(self.us + _duration(other))

    def __sub__(self, other: Duration) -> Duration:
        return Duration(self.us - _duration(other))

    def __mul__(self, factor: float) -> Duration:
        return Duration(round(self.us * _factor(factor)))

    __rmul__ = __mul__

    @overload
    def __truediv__(self, divisor: Duration) -> float: ...
    @overload
    def __truediv__(self, divisor: float) -> Duration: ...
    def __truediv__(self, divisor: Duration | float) -> Duration | float:
        if isinstance(divisor, Duration):
            return self.us / divisor.us
        return Duration(round(self.us / _factor(divisor)))


def _duration(value: Duration) -> int:
    if not isinstance(value, Duration):
        raise TypeError("expected Duration")
    return value.us


def _delay(value: Duration, *, positive: bool = False) -> int:
    n = _duration(value)
    if n < 0 or (positive and not n):
        raise ValueError("invalid duration")
    return n


@dataclass(frozen=True, order=True, slots=True)
class Timestamp:
    us: int

    def __post_init__(self):
        _integer(self.us)
        if self.us < 0:
            raise ValueError("negative timestamp")

    @classmethod
    def from_us(cls, value: int) -> Timestamp:
        return cls(value)

    def __add__(self, other: Duration) -> Timestamp:
        return Timestamp(self.us + _duration(other))

    @overload
    def __sub__(self, other: Duration) -> Timestamp: ...
    @overload
    def __sub__(self, other: Timestamp) -> Duration: ...
    def __sub__(self, other: Duration | Timestamp) -> Duration | Timestamp:
        if isinstance(other, Timestamp):
            return Duration(self.us - other.us)
        return Timestamp(self.us - _duration(other))


def _timestamp(value: Timestamp) -> int:
    if not isinstance(value, Timestamp):
        raise TypeError("expected Timestamp")
    return value.us


def s(value: float) -> Duration:
    return Duration(round(_factor(value) * 1_000_000))


def ms(value: float) -> Duration:
    return Duration(round(_factor(value) * 1000))


def us(value: int) -> Duration:
    return Duration(value)


def now() -> Timestamp:
    """Read QPC on Windows, including CPython 3.12 where monotonic_ns uses GetTickCount64."""
    return Timestamp(time.perf_counter_ns() // 1000)


def _wait_until(at: Timestamp) -> None:
    _timestamp(at)
    while (remaining := at - now()).us > 0:
        time.sleep(remaining.s)
