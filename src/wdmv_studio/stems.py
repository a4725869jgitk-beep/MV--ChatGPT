"""Create non-destructive, sample-aligned vocals and accompaniment."""

from contextlib import ExitStack
from hashlib import file_digest
import importlib.metadata
import json
import os
from pathlib import Path
import tempfile
from time import monotonic
import wave

import numpy as np

from .stem_model import MODEL_NAME, MODEL_FILENAME, MODEL_RATE, MODEL_SHA256, OVERLAP_SAMPLES, SEGMENT_SAMPLES, estimate_vocals
from .studio_mix import open_pcm
from .timebase import RATE, SECOND, first_sample

VOCALS = "vocals.wav"
BACKING = "accompaniment.wav"
MANIFEST = "separation.json"
MAX_SAMPLES = 10 * 60 * RATE


def default_weights() -> Path:
    local = os.environ.get("LOCALAPPDATA")
    root = Path(local) if local else Path.home() / ".local" / "share"
    return root / "WhiteDragonMVStudio" / "models" / MODEL_FILENAME


def source_digest(path: Path) -> str:
    with path.open("rb") as handle:
        return file_digest(handle, "sha256").hexdigest()


def read_audio(source: Path, scratch: Path, start_us=0, end_us=None) -> tuple[np.ndarray, int]:
    if start_us < 0 or (end_us is not None and end_us <= start_us):
        raise ValueError("試分選區需要有效的起訖時間")
    with ExitStack() as stack:
        wav = open_pcm(source.resolve(strict=True), scratch, 0, stack)
        first = first_sample(start_us)
        stop = wav.getnframes() if end_us is None else min(wav.getnframes(), first_sample(end_us))
        count = stop - first
        if not 0 < count <= MAX_SAMPLES:
            raise ValueError("選區需在音檔內，這版的單次試分上限為 10 分鐘")
        wav.setpos(first)
        raw = wav.readframes(count)
        if len(raw) != count * 4:
            raise ValueError("音訊樣本未能完整讀取")
    return np.frombuffer(raw, dtype="<i2").reshape(-1, 2).copy(), first


def mix_consistent(mixture: np.ndarray, estimate: np.ndarray) -> tuple[np.ndarray, np.ndarray, int]:
    if estimate.shape != mixture.shape or not np.isfinite(estimate).all():
        raise ValueError("模型回傳了無效或未對齊的樣本")
    source = mixture.astype(np.int32)
    # Keep both PCM stems in range while preserving their exact integer sum.
    low = np.maximum(-32768, source - 32767)
    high = np.minimum(32767, source + 32768)
    desired = np.rint(estimate * 32768)
    vocals = np.clip(desired, low, high).astype(np.int32)
    corrected = int(np.count_nonzero(desired != vocals))
    return vocals.astype("<i2"), (source - vocals).astype("<i2"), corrected


def write_pcm(path: Path, samples: np.ndarray) -> None:
    with wave.open(str(path), "wb") as stream:
        stream.setparams((2, 2, RATE, 0, "NONE", "not compressed"))
        stream.writeframes(samples.tobytes())


def split_file(source: Path, output: Path, *, weights: Path | None = None,
               start_us=0, end_us=None, progress=None) -> dict:
    source = source.resolve(strict=True)
    target = output.parent.resolve(strict=True) / output.name
    if os.path.lexists(target):
        raise FileExistsError(f"已有同名輸出資料夾。{target}")
    if not source.is_file():
        raise ValueError("分離來源必須是本機音檔")
    weights = weights or default_weights()
    if not weights.is_file():
        raise FileNotFoundError(f"請先放入官方 Hybrid Demucs 權重。{weights}")
    digest = source_digest(source)
    start_time = monotonic()
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".wdmv-stems-") as folder:
        scratch = Path(folder)
        media = scratch / "media"
        media.mkdir()
        mixture, offset = read_audio(source, scratch, start_us, end_us)
        estimate = estimate_vocals(mixture, weights, progress)
        vocals, backing, adjusted = mix_consistent(mixture, estimate)
        del estimate
        if source_digest(source) != digest:
            raise RuntimeError("來源檔在處理期間有變更，請重新試分")
        write_pcm(media / VOCALS, vocals)
        write_pcm(media / BACKING, backing)
        for name in (VOCALS, BACKING):
            with wave.open(str(media / name), "rb") as audio:
                if audio.getparams()[:4] != (2, 2, RATE, len(mixture)):
                    raise ValueError("輸出 WAV 樣本數或格式錯誤")
        payload = {
            "source": source.name, "source_sha256": digest,
            "model": MODEL_NAME, "weights_sha256": MODEL_SHA256,
            "segment_seconds": SEGMENT_SAMPLES / MODEL_RATE, "overlap_seconds": OVERLAP_SAMPLES / MODEL_RATE,
            "residual_allocation": "bounded vocal recovery and high-frequency cancellation damping",
            "torch": importlib.metadata.version("torch"), "torchaudio": importlib.metadata.version("torchaudio"),
            "sample_rate": RATE, "channels": 2, "start_sample": offset,
            "samples_per_channel": len(mixture), "duration_us": round(len(mixture) * SECOND / RATE),
            "pcm16_adjusted_values": adjusted, "processing_seconds": round(monotonic() - start_time, 3),
            "vocals": VOCALS, "accompaniment": BACKING,
        }
        (media / MANIFEST).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        # Reserve the destination only once every file is ready. This avoids overwriting
        # an earlier result or publishing an incomplete pair as a successful split.
        target.mkdir()
        published = []
        try:
            for name in (VOCALS, BACKING, MANIFEST):
                os.rename(media / name, target / name)
                published.append(target / name)
        except OSError:
            for path in published:
                path.unlink(missing_ok=True)
            target.rmdir()
            raise
    return payload
