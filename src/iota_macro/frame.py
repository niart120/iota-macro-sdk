from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from .time import Timestamp


@dataclass(frozen=True, slots=True)
class Frame:
    bgr: NDArray[np.uint8]
    captured_at: Timestamp
    generation: str

    @property
    def width(self) -> int:
        return self.bgr.shape[1]

    @property
    def height(self) -> int:
        return self.bgr.shape[0]
