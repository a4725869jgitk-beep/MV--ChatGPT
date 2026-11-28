"""Install the optional CPU audio separation components into the user's Studio data."""

from hashlib import file_digest
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from urllib.request import urlopen

from launch import user_folder
from wdmv_studio.stem_model import MODEL_FILENAME, MODEL_SHA256

MODEL_URL = "https://download.pytorch.org/torchaudio/models/" + MODEL_FILENAME
MAX_MODEL = 400 * 1024 * 1024


def valid_model(path: Path) -> bool:
    if not path.is_file():
        return False
    with path.open("rb") as handle:
        return file_digest(handle, "sha256").hexdigest() == MODEL_SHA256


def install_model(path: Path) -> None:
    if valid_model(path):
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    # Leave earlier files readable until the downloaded weights pass verification.
    with tempfile.TemporaryDirectory(prefix="download-", dir=path.parent) as location:
        candidate = Path(location) / path.name
        with urlopen(MODEL_URL, timeout=90) as connection, candidate.open("xb") as output:
            count = 0
            while block := connection.read(1024 * 1024):
                count += len(block)
                if count > MAX_MODEL:
                    raise ValueError("音源分離權重超出大小上限")
                output.write(block)
        if not valid_model(candidate):
            raise ValueError("音源分離權重 SHA-256 與固定版本不符")
        os.replace(candidate, path)


def main() -> None:
    root = user_folder()
    root.mkdir(parents=True, exist_ok=True)
    target = root / "stems-cp313"
    if not (target / ".ready").is_file():
        with tempfile.TemporaryDirectory(prefix="stems-", dir=root) as location:
            staged = Path(location) / "modules"
            subprocess.run([
                sys.executable, "-m", "pip", "--isolated", "--disable-pip-version-check", "install",
                "--require-hashes", "--only-binary=:all:", "--no-deps",
                "--index-url", "https://pypi.org/simple", "--target", str(staged),
                "-r", str(Path(__file__).with_name("stem-requirements.txt")),
            ], check=True)
            (staged / ".ready").write_text("TorchAudio 2.9.1 CPU\n", encoding="ascii")
            try:
                staged.rename(target)
            except FileExistsError:
                if not (target / ".ready").is_file():
                    raise
    install_model(root / "models" / MODEL_FILENAME)
    print("音源分離元件已就緒。請重開 WhiteDragon MV Studio。")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"音源分離元件安裝失敗。{error}", file=sys.stderr)
        raise SystemExit(1)
