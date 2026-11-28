from dataclasses import dataclass
from fractions import Fraction
from math import floor

from .timebase import RATE


@dataclass(frozen=True)
class Transport:
    start_sample: int
    end_sample: int
    device_rate: int
    speed: Fraction = Fraction(1)
    loop_start: int | None = None

    @property
    def step(self) -> Fraction:
        return RATE * self.speed / self.device_rate

    def sample_at(self, output_frame: int) -> int:
        sample = self.start_sample + floor(output_frame * self.step)
        if self.loop_start is None:
            return min(sample, self.end_sample)
        return self.loop_start + (sample - self.loop_start) % (self.end_sample - self.loop_start)


@dataclass(frozen=True)
class Anchor:
    epoch: int
    dac_time: float
    first_output_frame: int
    frames: int


class AudioClock:
    """Convert device-clock timestamps into the active transport's sample index."""

    def __init__(self):
        self.epoch = 0
        self._anchors: tuple[Anchor, ...] = ()

    def reset(self) -> int:
        self.epoch += 1
        self._anchors = ()
        return self.epoch

    def push(self, anchor: Anchor) -> None:
        if anchor.epoch == self.epoch:
            self._anchors = (*self._anchors[-7:], anchor)

    def sample_at(self, device_time: float, transport: Transport) -> int | None:
        for anchor in reversed(self._anchors):
            if anchor.epoch != self.epoch or device_time < anchor.dac_time:
                continue
            frame = floor((device_time - anchor.dac_time) * transport.device_rate)
            return transport.sample_at(anchor.first_output_frame + min(frame, anchor.frames))
        return None
