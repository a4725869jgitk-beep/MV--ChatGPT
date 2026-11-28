from dataclasses import dataclass
from fractions import Fraction

RATE = 48_000
SECOND = 1_000_000


def ceil_fraction(value: Fraction) -> int:
    return -(-value.numerator // value.denominator)


def first_sample(time_us: int) -> int:
    return -(-(time_us * RATE) // SECOND)


@dataclass(frozen=True)
class ExportRange:
    start_us: int
    end_us: int
    fps: Fraction

    def __post_init__(self) -> None:
        if self.fps <= 0 or self.start_us < 0:
            raise ValueError("FPS must be positive and the start must be non-negative")
        if Fraction(self.end_us, SECOND) <= self.origin:
            raise ValueError("The selection ends before its first audio sample")

    @property
    def start_sample(self) -> int:
        return first_sample(self.start_us)

    @property
    def end_sample(self) -> int:
        return first_sample(self.end_us)

    @property
    def origin(self) -> Fraction:
        return Fraction(self.start_sample, RATE)

    @property
    def step(self) -> Fraction:
        return 1 / self.fps

    @property
    def frame_count(self) -> int:
        return ceil_fraction((Fraction(self.end_us, SECOND) - self.origin) * self.fps)

    @property
    def padded_samples(self) -> int:
        return ceil_fraction(self.frame_count * self.step * RATE)

    def frame_time(self, frame: int) -> Fraction:
        return self.origin + frame * self.step

    def frame_starting_at_or_after(self, time_us: int) -> int:
        return ceil_fraction((Fraction(time_us, SECOND) - self.origin) * self.fps)
