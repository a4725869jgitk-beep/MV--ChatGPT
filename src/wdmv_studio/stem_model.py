"""Run Audio Separator with verified, local UVR-MDX-NET weights."""

from __future__ import annotations

from hashlib import file_digest
import importlib.metadata
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys

from typing import TYPE_CHECKING

from .media import MEDIA_CREATION_FLAGS, executable
from .timebase import RATE

if TYPE_CHECKING:
    import numpy as np


SEPARATOR_VERSION = "0.49.1"
BUNDLED_STEMS_DIR = "stem-runtime"
MODEL_NAME = "UVR-MDX-NET Voc FT"
MODEL_FILENAME = "UVR-MDX-NET-Voc_FT.onnx"
MODEL_SHA256 = "534b2070fcc7df514b13ef660dc8cbb328679c2374d04354a5c42bb14ecce111"
MODEL_BYTES = 66_762_490
MODEL_RATE = 44_100
MODEL_URL = "https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/" + MODEL_FILENAME

# The parameters for this exact UVR file from TRvlvr/application_data.
MODEL_DATA = {
    "77d07b2667ddf05b9e3175941b4454a0": {
        "compensate": 1.021,
        "mdx_dim_f_set": 3072,
        "mdx_dim_t_set": 8,
        "mdx_n_fft_scale_set": 7680,
        "primary_stem": "Vocals",
    },
}
PORTABLE_STEMS = "WDMV_PORTABLE_STEMS"
PROGRESS_FILE = "separator-progress.txt"


def data_folder() -> Path:
    local = os.environ.get("LOCALAPPDATA")
    root = Path(local) if local else Path.home()
    if not local and os.name != "nt":
        root = root / ".local" / "share"
    return root / "WhiteDragonMVStudio"


def default_weights() -> Path:
    bundled = bundled_stems_folder() / MODEL_FILENAME
    if bundled.is_file():
        return bundled
    return data_folder() / "models" / MODEL_FILENAME


def bundled_stems_folder() -> Path:
    return Path(__file__).resolve().parents[1] / BUNDLED_STEMS_DIR


def addon_folder() -> Path:
    return data_folder() / f"audio-separator-{SEPARATOR_VERSION}-cp313"


def valid_model(path: Path) -> bool:
    if not path.is_file() or path.stat().st_size != MODEL_BYTES:
        return False
    with path.open("rb") as handle:
        return file_digest(handle, "sha256").hexdigest() == MODEL_SHA256


def prepare_model_cache(weights: Path, folder: Path) -> None:
    if not valid_model(weights):
        raise ValueError(f"模型檔無效。請安裝或選取經核對的 {MODEL_FILENAME}。")
    folder.mkdir()
    model = folder / MODEL_FILENAME
    shutil.copyfile(weights, model)
    if not valid_model(model):
        raise ValueError("音源分離模型在讀取時有變更")
    # Audio Separator reads these files on model load. Seed only the entries it
    # needs so the already installed model can be loaded without a network call.
    downloads = {
        "mdx_download_list": {f"MDX-Net Model: {MODEL_NAME}": MODEL_FILENAME},
        "vr_download_list": {},
        "mdx_download_vip_list": {},
        "demucs_download_list": {},
        "mdx23c_download_list": {},
        "mdx23c_download_vip_list": {},
        "roformer_download_list": {},
    }
    for name, data in (("download_checks.json", downloads), ("mdx_model_data.json", MODEL_DATA),
                       ("vr_model_data.json", {})):
        (folder / name).write_text(json.dumps(data), encoding="utf-8")


def configure_addon() -> str:
    if os.environ.get(PORTABLE_STEMS) != "1":
        return "source"
    root = addon_folder()
    try:
        mode = (root / "active.txt").read_text(encoding="ascii").strip()
    except FileNotFoundError:
        mode = "cpu"
    if mode not in ("cpu", "gpu"):
        raise RuntimeError("音源分離模式設定無效。請執行 Enable-Audio-Separation.cmd 切回 CPU")
    runtime = root / mode
    if mode == "cpu":
        bundled = bundled_stems_folder() / "cpu"
        if (bundled / ".ready").is_file():
            runtime = bundled
    if not (runtime / ".ready").is_file():
        raise RuntimeError("找不到音源分離元件。請完整解壓或重新安裝工作台")
    sys.path.append(str(runtime))
    return mode


def separate_array(mixture: np.ndarray, cache: Path) -> tuple[np.ndarray, np.ndarray]:
    import numpy as np
    from audio_separator.separator import Separator
    from scipy.signal import resample_poly
    import torch

    torch.set_num_threads(max(1, min(6, torch.get_num_threads())))
    frames = resample_poly(mixture.astype(np.float32) / 32768, MODEL_RATE, RATE, axis=0)
    peak = float(np.abs(frames).max())
    if peak == 0:
        silence = np.zeros(mixture.shape, dtype=np.float32)
        return silence, silence.copy()
    # MDX reconstructs using the input peak. Pass unit-peak audio and restore
    # the level once after inference, including for quiet tracks.
    frames /= peak
    engine = Separator(
        log_level=logging.WARNING, model_file_dir=str(cache), output_dir=str(cache),
        sample_rate=MODEL_RATE, normalization_threshold=1.0, use_soundfile=True,
    )
    engine.load_model(MODEL_FILENAME)
    result = engine.separate_numpy(frames, MODEL_RATE)
    if set(result) != {"Vocals", "Instrumental"}:
        raise ValueError("分離引擎未回傳人聲和伴奏兩軌")
    if np.array_equal(result["Vocals"], result["Instrumental"]):
        raise ValueError("分離引擎回傳了兩個相同的音軌")
    stems = []
    for key in ("Vocals", "Instrumental"):
        stem = result[key]
        if stem.shape != frames.shape or not np.isfinite(stem).all():
            raise ValueError("分離引擎回傳了無效或未對齊的音軌")
        stem = resample_poly(stem, RATE, MODEL_RATE, axis=0)
        # Round up on both rate conversions, then keep the exact input span.
        if not len(mixture) <= len(stem) <= len(mixture) + 2:
            raise ValueError("分離引擎輸出的取樣數不符")
        stems.append(stem[:len(mixture)] * peak)
    return stems[0], stems[1]


def run_separator(mixture: np.ndarray, weights: Path, scratch: Path, checkpoint,
                  *, chunk_progress=None) -> tuple[np.ndarray, np.ndarray]:
    import numpy as np

    checkpoint()
    cache = scratch / "model"
    prepare_model_cache(weights, cache)
    np.save(scratch / "mixture.npy", mixture, allow_pickle=False)
    environment = os.environ.copy()
    environment.pop("AUDIO_SEPARATOR_MODEL_DIR", None)
    ffmpeg_directory = str(Path(executable("ffmpeg")).parent)
    environment["PATH"] = ffmpeg_directory + os.pathsep + environment.get("PATH", "")
    process_args = [sys.executable, "-m", "wdmv_studio.stem_model", str(scratch)]
    checkpoint()
    log_path = scratch / "separator.log"
    updates = scratch / PROGRESS_FILE
    updates.touch()
    last_update = b""
    with log_path.open("w+b") as log, subprocess.Popen(
        process_args, env=environment, stdin=subprocess.DEVNULL,
        stdout=log, stderr=subprocess.STDOUT, creationflags=MEDIA_CREATION_FLAGS,
    ) as process:
        try:
            while True:
                checkpoint()
                try:
                    result = process.wait(timeout=.25)
                except subprocess.TimeoutExpired:
                    result = None
                if chunk_progress is not None:
                    # The final line may still be in the process of being written.
                    complete, _, _ = updates.read_bytes().rpartition(b"\n")
                    latest = complete.rpartition(b"\n")[2]
                    if latest and latest != last_update:
                        phase, done, total = map(int, latest.split())
                        chunk_progress(phase, done, total)
                        last_update = latest
                if result is not None:
                    break
        except BaseException:
            process.kill()
            process.wait()
            raise
        if result != 0:
            log.seek(max(0, log.seek(0, os.SEEK_END) - 4096))
            detail = log.read().decode("utf-8", errors="replace").strip().splitlines()
            raise RuntimeError(f"Audio Separator 分離失敗。{detail[-1] if detail else '請重新檢查模型與元件。'}")
    checkpoint()
    vocals = np.load(scratch / "voice.npy", allow_pickle=False)
    backing = np.load(scratch / "music.npy", allow_pickle=False)
    return vocals, backing


def main() -> None:
    mode = configure_addon()
    import numpy as np

    try:
        version = importlib.metadata.version("audio-separator")
    except importlib.metadata.PackageNotFoundError:
        raise RuntimeError(f'請先安裝 audio-separator[cpu]=={SEPARATOR_VERSION} 與 audioread') from None
    if version != SEPARATOR_VERSION:
        raise RuntimeError(f"音源分離需要 audio-separator {SEPARATOR_VERSION}，目前為 {version}")
    if mode == "gpu":
        import onnxruntime
        import torch

        if torch.cuda.is_available():
            onnxruntime.preload_dlls()
    scratch = Path(sys.argv[1])
    mixture = np.load(scratch / "mixture.npy", allow_pickle=False)
    from audio_separator.separator.architectures import mdx_separator

    # The pinned MDX backend uses the iterator for both its vocal and mix passes.
    # This process runs one separation, so the hook stays local to the worker.
    with (scratch / PROGRESS_FILE).open("w", encoding="ascii", newline="\n", buffering=1) as updates:
        inference_pass = 0

        def report_chunks(chunks):
            nonlocal inference_pass
            inference_pass += 1
            total = len(chunks)
            print(inference_pass, 0, total, file=updates)
            for done, chunk in enumerate(chunks, 1):
                yield chunk
                print(inference_pass, done, total, file=updates)

        mdx_separator.tqdm = report_chunks
        vocals, backing = separate_array(mixture, scratch / "model")
    np.save(scratch / "voice.npy", vocals, allow_pickle=False)
    np.save(scratch / "music.npy", backing, allow_pickle=False)


if __name__ == "__main__":
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    try:
        main()
    except Exception as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1)
