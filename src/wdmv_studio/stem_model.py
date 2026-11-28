"""Offline TorchAudio Hybrid Demucs runner for the Studio's vocal stem."""

from hashlib import file_digest
from math import pi
from pathlib import Path

import numpy as np

from .timebase import RATE

MODEL_NAME = "TorchAudio Hybrid Demucs"
MODEL_FILENAME = "hdemucs_high_trained.pt"
MODEL_SHA256 = "a004b2790d73ffeaa535db458a1a79b539dfdbafbccc31f275d07e632ebd7816"
MODEL_RATE = 44_100
SEGMENT_SAMPLES = 8 * MODEL_RATE
OVERLAP_SAMPLES = 3 * MODEL_RATE // 2


def refine_vocal_estimate(mix, prediction, window):
    import torch

    vocal = prediction[3]
    music = prediction[:3].sum(dim=0)
    n_fft = len(window)
    hop_length = n_fft // 4

    def spectrum(wave):
        return torch.stft(wave, n_fft, hop_length, window=window, pad_mode="constant", return_complex=True)

    mix_bins, voice_bins, music_bins = spectrum(mix), spectrum(vocal), spectrum(music)
    power = torch.stack((voice_bins.abs().square().mean(dim=0), music_bins.abs().square().mean(dim=0)))
    # Link the stereo channels and smooth their energy before assigning the residual.
    smoothed = torch.nn.functional.avg_pool2d(power, 3, stride=1, padding=1, count_include_pad=False)
    vocal_fraction = smoothed[0] / smoothed.sum(dim=0).clamp_min(1e-8)
    voice_bins = voice_bins + (mix_bins - voice_bins - music_bins) * vocal_fraction
    backing_bins = mix_bins - voice_bins

    cross_power = (voice_bins.conj() * backing_bins).real.mean(dim=0)
    energy = torch.stack((voice_bins.abs().square().mean(dim=0), backing_bins.abs().square().mean(dim=0), cross_power))
    voice_energy, backing_energy, aligned_energy = torch.nn.functional.avg_pool2d(
        energy, (3, 9), stride=1, padding=(1, 4), count_include_pad=False
    )
    coherence = aligned_energy.square() / (voice_energy * backing_energy).clamp_min(1e-8)
    confidence = ((coherence - .03) / .52).clamp(0, 1)
    # Move only a bounded coherent component. A negative correction returns over-subtracted sound.
    transfer = (aligned_energy / voice_energy.clamp_min(1e-7)).clamp(-.18, .3) * confidence
    voice_bins = clean_vocal_spectrum(mix_bins, voice_bins * (1 + transfer), n_fft)
    return torch.istft(voice_bins, n_fft, hop_length, window=window, length=mix.shape[-1])


def clean_vocal_spectrum(mix_bins, voice_bins, n_fft):
    import torch
    from torch.nn.functional import avg_pool2d

    backing_bins = mix_bins - voice_bins
    voice_power, backing_power, cross_power = avg_pool2d(torch.stack((
        voice_bins.abs().square().mean(dim=0),
        backing_bins.abs().square().mean(dim=0),
        (voice_bins.conj() * backing_bins).real.mean(dim=0),
    )), (3, 7), stride=1, padding=(1, 3), count_include_pad=False)
    frequencies = torch.fft.rfftfreq(n_fft, d=1 / MODEL_RATE, device=voice_bins.device)[:, None]
    vocal_band = ((frequencies - 120) / 150).clamp(0, 1) * ((4100 - frequencies) / 1400).clamp(0, 1)
    vocal_share = voice_power / (voice_power + backing_power).clamp_min(1e-8)
    coherence = cross_power.clamp_min(0) / (voice_power * backing_power).clamp_min(1e-8).sqrt()
    aligned = ((coherence - .08) / .60).clamp(0, 1)
    vocal_dominance = ((vocal_share - .45) / .49).clamp(0, 1)
    # Recover the locally phase-aligned residual and favor bins already dominated by vocals.
    projection = (cross_power / voice_power.clamp_min(1e-8)).clamp(0, .75) * ((coherence - .04) / .57).clamp(0, 1)
    transfer = .44 * vocal_dominance * (.30 + .70 * aligned)
    voice_bins = voice_bins + vocal_band * (.65 * projection * voice_bins + transfer * backing_bins)

    # Use the original phase only where opposing high-frequency stem energy largely cancels.
    backing_bins = mix_bins - voice_bins
    voice_power = voice_bins.abs().square().mean(dim=0)
    stem_power = (voice_power + backing_bins.abs().square().mean(dim=0)).clamp_min(1e-8)
    excess_ratio = 1 - mix_bins.abs().square().mean(dim=0) / stem_power
    high_band = ((frequencies - 2700) / 1650).clamp(0, 1)
    damping = .88 * high_band * avg_pool2d(
        ((excess_ratio - .035) / .32).clamp(0, 1)[None], (1, 3), stride=1, padding=(0, 1), count_include_pad=False
    )[0]
    shared_voice = mix_bins * (voice_power / stem_power)
    return voice_bins + damping * (shared_voice - voice_bins)


def estimate_vocals(samples: np.ndarray, weights: Path, progress=None) -> np.ndarray:
    import torch
    import torchaudio

    path = weights.resolve(strict=True)
    with path.open("rb") as handle:
        if file_digest(handle, "sha256").hexdigest() != MODEL_SHA256:
            raise ValueError("模型檔與這個版本的 Hybrid Demucs 權重雜湊不符")
        handle.seek(0)
        state = torch.load(handle, map_location="cpu", weights_only=True)

    # The source order matches the official TorchAudio bundle.
    model = torchaudio.models.hdemucs_high(sources=["drums", "bass", "other", "vocals"])
    model.load_state_dict(state)
    del state
    model.eval()
    torch.set_num_threads(max(1, min(6, torch.get_num_threads())))

    with torch.inference_mode():
        mix = torch.from_numpy(samples).T.to(torch.float32).div_(32768)
        signal = torchaudio.functional.resample(mix, RATE, MODEL_RATE)
        del mix
        center = signal.mean(dim=0)
        mean = center.mean()
        spread = center.std(unbiased=False).clamp(min=1e-5)
        signal.sub_(mean).div_(spread)
        del center

        length = signal.shape[-1]
        window, overlap = SEGMENT_SAMPLES, OVERLAP_SAMPLES
        stride = window - overlap
        count = max(1, (max(0, length - window) + stride - 1) // stride + 1)
        result = torch.zeros_like(signal)
        fade = torch.linspace(0.0, pi / 2, overlap + 2)[1:-1].sin().square_()
        spectral_window = torch.hann_window(4096)
        for index in range(count):
            begin = index * stride
            end = min(begin + window, length)
            part = signal[:, begin:end]
            if part.shape[-1] < window:
                part = torch.nn.functional.pad(part, (0, window - part.shape[-1]))
            region = end - begin
            prediction = model(part.unsqueeze(0))[0, :, :, :region]
            vocals = refine_vocal_estimate(part[:, :region], prediction, spectral_window)
            if index:
                vocals[:, :overlap].mul_(fade)
            if index + 1 < count:
                vocals[:, -overlap:].mul_(fade.flip(0))
            result[:, begin:end].add_(vocals)
            if progress is not None:
                progress(index + 1, count)
        result.mul_(spread)
        estimate = torchaudio.functional.resample(result, MODEL_RATE, RATE)
        estimate = estimate[:, :len(samples)]
        if estimate.shape[-1] < len(samples):
            estimate = torch.nn.functional.pad(estimate, (0, len(samples) - estimate.shape[-1]))
        return estimate.T.contiguous().numpy()
