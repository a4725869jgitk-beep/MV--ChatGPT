"""Install the optional Audio Separator runtime and model for the Windows build."""

from argparse import ArgumentParser
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from urllib.request import urlopen

from wdmv_studio.stem_model import (
    MODEL_BYTES, MODEL_URL, SEPARATOR_VERSION, addon_folder, bundled_stems_folder, default_weights, valid_model,
)

RUNTIME_CHECK = (
    "import sys\n"
    "sys.path.append(sys.argv[1])\n"
    "import audioread, onnxruntime, torch\n"
    "from audio_separator.separator import Separator\n"
)


def install_model(path: Path) -> None:
    if valid_model(path):
        return
    if path.parent == bundled_stems_folder():
        raise ValueError("內建模型的 SHA-256 不符，請完整解壓 ZIP 或重新安裝工作台")
    path.parent.mkdir(parents=True, exist_ok=True)
    # Leave earlier files readable until the downloaded weights pass verification.
    with tempfile.TemporaryDirectory(prefix="download-", dir=path.parent) as location:
        candidate = Path(location) / path.name
        with urlopen(MODEL_URL, timeout=90) as connection, candidate.open("xb") as output:
            count = 0
            while block := connection.read(1024 * 1024):
                count += len(block)
                if count > MODEL_BYTES:
                    raise ValueError("音源分離權重超出大小上限")
                output.write(block)
        if not valid_model(candidate):
            raise ValueError("音源分離權重 SHA-256 與固定版本不符")
        os.replace(candidate, path)


def main() -> None:
    parser = ArgumentParser(description="Install the Studio's optional Audio Separator components")
    parser.add_argument("--gpu", action="store_true", help="Install the NVIDIA CUDA build instead of CPU")
    mode = "gpu" if parser.parse_args().gpu else "cpu"
    root = addon_folder()
    root.mkdir(parents=True, exist_ok=True)
    target = root / mode
    requirements = Path(__file__).resolve().parent
    bundled_cpu = bundled_stems_folder() / "cpu"
    ready = (target / ".ready").is_file() or (mode == "cpu" and (bundled_cpu / ".ready").is_file())
    if not ready:
        with tempfile.TemporaryDirectory(prefix="stems-", dir=root) as location:
            staged = Path(location) / "modules"
            subprocess.run([
                sys.executable, "-m", "pip", "--isolated", "--disable-pip-version-check", "install",
                "--require-hashes", "--only-binary=:all:", "--no-deps",
                "--index-url", "https://pypi.org/simple", "--target", str(staged),
                "-r", str(requirements / "stem-requirements.txt"),
                "-r", str(requirements / f"stem-requirements-{mode}.txt"),
            ], check=True)
            subprocess.run([sys.executable, "-c", RUNTIME_CHECK, str(staged)], check=True)
            (staged / ".ready").write_text(f"Audio Separator {SEPARATOR_VERSION} {mode}\n", encoding="ascii")
            try:
                staged.rename(target)
            except FileExistsError:
                if not (target / ".ready").is_file():
                    raise
    install_model(default_weights())
    with tempfile.TemporaryDirectory(prefix="selection-", dir=root) as location:
        selection = Path(location) / "active.txt"
        selection.write_text(mode + "\n", encoding="ascii")
        os.replace(selection, root / selection.name)
    print(f"Audio Separator {SEPARATOR_VERSION} {mode.upper()} 已就緒。請重開 WhiteDragon MV Studio。")


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"音源分離元件安裝失敗。{error}", file=sys.stderr)
        raise SystemExit(1)
