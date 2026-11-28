import subprocess
import wave
from contextlib import ExitStack
from pathlib import Path

import numpy as np

from .media import MEDIA_CREATION_FLAGS, ffmpeg
from .studio import StudioDocument
from .studio_edit import content_length, content_start
from .timebase import RATE, ExportRange, first_sample


def open_pcm(source: Path, scratch: Path, index: int, stack: ExitStack, filters=()):
    if source.suffix.lower() == ".wav" and not filters:
        try:
            handle = stack.enter_context(wave.open(str(source), "rb"))
            if (handle.getnchannels(), handle.getsampwidth(), handle.getframerate()) == (2, 2, RATE):
                return handle
        except wave.Error:
            pass
    target = scratch / f"audio-{index}.wav"
    audio_filters = ["-af", ",".join(filters)] if filters else []
    subprocess.run(
        [*ffmpeg(), "-protocol_whitelist", "file,pipe", "-format_whitelist",
         "wav,mp3,flac,mov,mp4,m4a,aac,ogg,matroska,webm,avi", "-i", str(source), "-vn",
         "-map", "0:a:0", *audio_filters, "-ar", str(RATE), "-ac", "2", "-c:a", "pcm_s16le", str(target)],
        check=True, capture_output=True, timeout=360, creationflags=MEDIA_CREATION_FLAGS,
    )
    return stack.enter_context(wave.open(str(target), "rb"))


def track_filters(track: dict) -> list[str]:
    filters = []
    eq = track.get("eq_db") or {}
    for name, filter_name, frequency in (("low", "bass", 150), ("mid", "equalizer", 950), ("high", "treble", 3500)):
        gain = eq.get(name, 0)
        if gain:
            filters.append(f"{filter_name}=f={frequency}:g={gain:.6f}")
    return filters


def mix_audio(studio: StudioDocument, selection: ExportRange, output: Path, scratch: Path,
              *, checkpoint=None, exact_end=False) -> int:
    tracks = {t["id"]: t for t in studio.data["tracks"] if t["kind"] == "audio" and not t.get("muted")}
    if any(t.get("solo") for t in tracks.values()):
        tracks = {k: t for k, t in tracks.items() if t.get("solo")}
    assets = {a["id"]: a for a in studio.data["assets"]}
    clips = [c for c in studio.data["clips"] if c["track_id"] in tracks and c.get("source_id")
             and c["start_us"] < selection.end_us and c["end_us"] > selection.start_us]
    master = studio.data.get("master_audio") or {}
    master_gain = float(master.get("gain", 1))
    inputs = {}
    clipped = 0
    with ExitStack() as stack:
        for clip in clips:
            asset_id = clip["source_id"]
            key = (clip["track_id"], asset_id)
            filters = track_filters(tracks[key[0]])
            if key not in inputs:
                inputs[key] = open_pcm(studio.asset_path(assets[asset_id]), scratch, len(inputs), stack, filters)
        writer = stack.enter_context(wave.open(str(output), "wb"))
        writer.setparams((2, 2, RATE, 0, "NONE", "not compressed"))
        padded_end = selection.end_sample if exact_end else selection.start_sample + selection.padded_samples
        for at in range(selection.start_sample, padded_end, RATE):
            if checkpoint is not None:
                checkpoint()
            end = min(at + RATE, padded_end)
            block = np.zeros((end - at, 2), dtype=np.float32)
            for clip in clips:
                begin = first_sample(clip["start_us"])
                finish = first_sample(clip["end_us"])
                lo, hi = max(at, begin), min(end, finish, selection.end_sample)
                if hi <= lo:
                    continue
                handle = inputs[(clip["track_id"], clip["source_id"])]
                source_sample = first_sample(clip["source_in_us"]) + lo - begin
                amount = min(hi - lo, handle.getnframes() - source_sample)
                if amount <= 0:
                    continue
                handle.setpos(source_sample)
                pcm = np.frombuffer(handle.readframes(amount), dtype="<i2").reshape(-1, 2)
                weight = np.full(len(pcm), 1, dtype=np.float32)
                indices = np.arange(lo, lo + len(pcm))
                origin = content_start(clip)
                if clip.get("fade_in_us"):
                    np.minimum(weight, (indices - first_sample(origin)) / first_sample(clip["fade_in_us"]), out=weight)
                if clip.get("fade_out_us"):
                    content_end = first_sample(origin + content_length(clip))
                    np.minimum(weight, (content_end - indices) / first_sample(clip["fade_out_us"]), out=weight)
                np.maximum(weight, 0, out=weight)
                track = tracks[clip["track_id"]]
                gain = float(clip.get("gain", 1)) * float(track.get("gain", 1))
                pan = min(1, max(-1, float(track.get("pan", 0))))
                balance = np.array([1 - max(0, pan), 1 + min(0, pan)], dtype=np.float32)
                block[lo - at:lo - at + len(pcm)] += pcm * (weight * gain)[:, None] * balance
            block *= master_gain
            ratio = master.get("ratio", 1)
            if ratio > 1:
                threshold = 32767 * 10**(master.get("threshold_db", -12) / 20)
                envelope = np.max(np.abs(block), axis=1)
                reduced = threshold + np.maximum(0, envelope - threshold) / ratio
                scale = np.divide(reduced, envelope, out=np.ones(len(block)), where=envelope > threshold)
                block *= scale[:, None]
            if master.get("limiter_db") is not None:
                ceiling = 32767 * 10**(master["limiter_db"] / 20)
                block = np.clip(block, -ceiling, ceiling)
            clipped += int(np.count_nonzero((block > 32767) | (block < -32768)))
            writer.writeframesraw(np.rint(block).clip(-32768, 32767).astype("<i2").tobytes())
    return clipped
