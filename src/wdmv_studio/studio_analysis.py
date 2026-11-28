"""Fixed-grid analysis of a project mix for repeatable audio-driven rendering."""

from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
import wave

import numpy as np

from .timebase import RATE

HOP = 800
WINDOW = 2048
SOURCES = ("peak", "rms", "low", "mid", "high", "onset")
BANDS = ((20, 180), (180, 2200), (2200, 12000))


@dataclass
class AudioAnalysis:
    values: np.ndarray
    origin_sample: int = 0

    @classmethod
    def from_wave(cls, path: Path, origin_sample=0) -> "AudioAnalysis":
        window = np.hanning(WINDOW)
        frequencies = np.fft.rfftfreq(WINDOW, 1 / RATE)
        bands = [(frequencies >= low) & (frequencies < high) for low, high in BANDS]
        result = []
        prior = 0.0
        previous = np.zeros(WINDOW - HOP)
        with wave.open(str(path), "rb") as stream:
            while (raw := stream.readframes(HOP)):
                audio = np.frombuffer(raw, dtype="<i2").reshape(-1, 2).astype(np.float32) / 32768
                count = len(audio)
                mono = np.pad(audio.mean(axis=1), (0, HOP - count))
                samples = np.concatenate((previous, mono))
                previous = samples[HOP:]
                peak = np.abs(audio).max()
                rms = np.sqrt(np.mean(audio**2))
                power = 2 * np.abs(np.fft.rfft(samples * window)) ** 2 / (np.sum(window**2) * WINDOW)
                level = [np.sqrt(np.sum(power[band])) for band in bands]
                onset = max(0, float(rms) - prior)
                prior = float(rms)
                result.append([peak, rms, *level, onset])
        return cls(np.array(result, dtype=np.float32).reshape(-1, len(SOURCES)), origin_sample)

    def amount(self, driver: dict, time: Fraction) -> float:
        source = driver.get("source", "none")
        if source == "none":
            return 1.0
        if source not in SOURCES or not len(self.values):
            return 0.0
        sample = (time - Fraction(driver.get("lag_us", 0), 1_000_000)) * RATE
        # Values describe the preceding sample window and are applied once it ends.
        bin_index = int((sample - self.origin_sample) // HOP) - 1
        if bin_index < 0:
            return 0.0
        bin_index = min(bin_index, len(self.values) - 1)
        column = SOURCES.index(source)
        limit = max(driver.get("attack_ms", 0), driver.get("release_ms", 0), driver.get("smooth_ms", 0))
        lookback = min(120, 1 + round(limit * 6 * RATE / (HOP * 1000)))
        signal = self.values[max(0, bin_index + 1 - lookback):bin_index + 1, column]
        value = float(signal[0])
        for observation in signal[1:]:
            millis = max(driver.get("smooth_ms", 0), driver.get("attack_ms" if observation > value else "release_ms", 0))
            alpha = 1 if not millis else 1 - np.exp(-HOP * 1000 / (RATE * millis))
            value += float(alpha) * (float(observation) - value)
        value = max(0, min(1, (value - driver.get("threshold", 0)) * driver.get("gain", 1)))
        return min(driver.get("maximum", 1), 1 - value if driver.get("invert") else value)
