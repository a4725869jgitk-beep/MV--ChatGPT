import sys
from fractions import Fraction

import numpy as np

from .clock import Anchor, AudioClock, Transport
from .timebase import RATE


class NativeAudio:
    """PortAudio endpoint adapter. The Windows path selects WASAPI shared."""

    def __init__(self, pcm: np.ndarray):
        self.pcm = pcm
        self.clock = AudioClock()
        self.stream = None
        self.transport = None
        self.underruns = 0

    @staticmethod
    def _device(sd):
        if sys.platform != "win32":
            return None
        for backend in sd.query_hostapis():
            if backend["name"] == "Windows WASAPI" and backend["default_output_device"] >= 0:
                return backend["default_output_device"]
        raise RuntimeError("找不到 Windows WASAPI 輸出裝置")

    def start(self, sample: int, speed: Fraction, loop: tuple[int, int] | None) -> None:
        import sounddevice as sd

        self.stop()
        device = self._device(sd)
        rate = RATE
        try:
            sd.check_output_settings(device=device, channels=2, dtype="int16", samplerate=rate)
        except sd.PortAudioError:
            rate = round(sd.query_devices(device, "output")["default_samplerate"])
            sd.check_output_settings(device=device, channels=2, dtype="int16", samplerate=rate)
        low, high = loop if loop is not None else (0, len(self.pcm))
        sample = min(max(sample, low), high - 1)
        self.transport = Transport(sample, high, rate, speed, low if loop else None)
        transport = self.transport
        epoch = self.clock.epoch
        self.underruns = 0
        output_frame = 0
        step = transport.step

        def output(outdata, frames, timing, status):
            nonlocal output_frame
            if status.output_underflow:
                self.underruns += 1
                outdata.fill(0)
                raise sd.CallbackAbort
            dac_time = timing.outputBufferDacTime
            positions = sample + (
                (np.arange(frames, dtype=np.int64) + output_frame) * step.numerator
                // step.denominator
            )
            if loop is not None:
                positions = low + (positions - low) % (high - low)
            valid = int(np.searchsorted(positions, high)) if loop is None else frames
            outdata[:valid] = self.pcm[positions[:valid]]
            if valid < frames:
                outdata[valid:].fill(0)
            self.clock.push(Anchor(epoch, dac_time, output_frame, frames))
            output_frame += frames
            if valid < frames:
                raise sd.CallbackStop

        stream = sd.OutputStream(
            samplerate=rate, device=device, channels=2, dtype="int16", callback=output,
        )
        try:
            stream.start()
        except BaseException:
            stream.close()
            raise
        self.stream = stream

    def position(self) -> int | None:
        if self.stream is None or self.transport is None:
            return None
        return self.clock.sample_at(self.stream.time, self.transport)

    def stop(self) -> None:
        stream, self.stream = self.stream, None
        self.clock.reset()
        if stream is not None:
            try:
                stream.abort()
            finally:
                stream.close()
