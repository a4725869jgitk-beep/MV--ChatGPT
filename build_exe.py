"""Build a Windows x64 portable ZIP and optional installer from verified inputs."""

from argparse import ArgumentParser
from hashlib import file_digest
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZipFile

from src.wdmv_studio.stem_model import BUNDLED_STEMS_DIR, MODEL_FILENAME, MODEL_SHA256, MODEL_URL, SEPARATOR_VERSION


ROOT = Path(__file__).resolve().parent
WINDOWS = ROOT / "packaging" / "windows"
PYTHON_NAME = "python-3.13.12-embed-amd64.zip"
PYTHON_SHA = "76f238f606250c87c6beac75dccd35ee99070a13490555936abb6cb64ecce3d0"
PYTHON_URL = "https://www.python.org/ftp/python/3.13.12/" + PYTHON_NAME
ZIG_NAME = "zig-x86_64-windows-0.14.1"
ZIG_SHA = "554f5378228923ffd558eac35e21af020c73789d87afeabf4bfd16f2e6feed2c"
ZIG_URL = "https://ziglang.org/download/0.14.1/" + ZIG_NAME + ".zip"
FFMPEG_NAME = "ffmpeg-9.0.2-essentials_build"
FFMPEG_REVISION = "946fcce07b"
FFMPEG_SHA = "60f467265b1e312373dbcd92200c2618a74850f98d3d078e94296bb3fa2047ba"
FFMPEG_URL = "https://github.com/GyanD/codexffmpeg/releases/download/9.0.2/" + FFMPEG_NAME + ".zip"
WHEEL_PLATFORM = ("--platform", "win_amd64", "--implementation", "cp", "--python-version", "3.13", "--abi", "cp313")
STEM_VC_DLLS = ("msvcp140.dll", "msvcp140_1.dll")
WHEELS = {
    "cffi-2.0.0-cp313-cp313-win_amd64.whl": "19f705ada2530c1167abacb171925dd886168931e0a7b78f5bffcae5c6b5be75",
    "numpy-2.3.5-cp313-cp313-win_amd64.whl": "00dc4e846108a382c5869e77c6ed514394bdeb3403461d25a829711041217d5b",
    "pillow-12.0.0-cp313-cp313-win_amd64.whl": "4cf7fed4b4580601c4345ceb5d4cbf5a980d030fd5ad07c4d2ec589f95f09905",
    "pip-26.0.1-py3-none-any.whl": "bdb1b08f4274833d62c1aa29e20907365a2ceb950410df15fc9521bad440122b",
    "pycparser-2.23-py3-none-any.whl": "e5c6e8d3fbad53479cab09ac03729e0a9faf2bee3db8208a550daf5af81a5934",
    "PySide6_Essentials-6.8.3-cp39-abi3-win_amd64.whl": "3c0fae5550aff69f2166f46476c36e0ef56ce73d84829eac4559770b0c034b07",
    "shiboken6-6.8.3-cp39-abi3-win_amd64.whl": "bca3a94513ce9242f7d4bbdca902072a1631888e0aa3a8711a52cc5dbe93588f",
    "sounddevice-0.5.3-py3-none-win_amd64.whl": "f55ad20082efc2bdec06928e974fbcae07bc6c405409ae1334cefe7d377eb687",
}


def digest(path: Path) -> str:
    with path.open("rb") as data:
        return file_digest(data, "sha256").hexdigest()


def check(path: Path, expected: str) -> None:
    if not path.is_file():
        raise FileNotFoundError(f"缺少打包檔案 {path.name}")
    if digest(path) != expected:
        raise ValueError(f"{path.name} 的 SHA-256 不符")


def required_files(folder: Path, names) -> None:
    missing = [name for name in names if not (folder / name).is_file()]
    if missing:
        raise FileNotFoundError(f"{folder.name} 缺少 {', '.join(missing)}")


def fetch(url: str, path: Path, expected: str) -> None:
    if not path.exists():
        print(f"下載 {path.name}", flush=True)
        with TemporaryDirectory(dir=path.parent, prefix=".download-") as stage:
            candidate = Path(stage) / path.name
            with urlopen(url, timeout=90) as response, candidate.open("xb") as output:
                shutil.copyfileobj(response, output)
            check(candidate, expected)
            os.replace(candidate, path)
    check(path, expected)


def copy_member(archive: ZipFile, name: str, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with archive.open(name) as source, path.open("xb") as output:
        shutil.copyfileobj(source, output)


def unpack(path: Path, folder: Path, expected: str) -> None:
    check(path, expected)
    with ZipFile(path) as archive:
        for entry in archive.infolist():
            member = PurePosixPath(entry.filename.rstrip("/"))
            if member.is_absolute() or not member.parts or any(
                part == ".." or "\\" in part or ":" in part for part in member.parts
            ):
                raise ValueError(f"封存檔包含無效路徑 {entry.filename}")
            if not entry.is_dir():
                copy_member(archive, entry.filename, folder.joinpath(*member.parts))


def prepare_inputs(cache: Path) -> None:
    cache.mkdir(parents=True, exist_ok=True)
    fetch(PYTHON_URL, cache / PYTHON_NAME, PYTHON_SHA)
    fetch(ZIG_URL, cache / (ZIG_NAME + ".zip"), ZIG_SHA)
    fetch(FFMPEG_URL, cache / (FFMPEG_NAME + ".zip"), FFMPEG_SHA)
    fetch(MODEL_URL, cache / MODEL_FILENAME, MODEL_SHA256)
    wheel_dir = cache / "wheels"
    wheel_dir.mkdir(exist_ok=True)
    if not all((wheel_dir / name).is_file() for name in WHEELS):
        with TemporaryDirectory(dir=cache, prefix=".wheels-") as stage:
            requirements = Path(stage) / "requirements.txt"
            entries = []
            for filename, sha256 in WHEELS.items():
                package, version, *_ = filename.split("-")
                entries.append(f"{package.replace('_', '-')}=={version} --hash=sha256:{sha256}")
            requirements.write_text("\n".join(entries) + "\n", encoding="ascii")
            subprocess.run(
                [sys.executable, "-m", "pip", "--isolated", "download", "--disable-pip-version-check",
                 "--require-hashes", "--no-deps", "--only-binary=:all:", *WHEEL_PLATFORM,
                 "--index-url", "https://pypi.org/simple", "--dest", str(wheel_dir),
                 "-r", str(requirements)],
                check=True,
            )
    for filename, sha256 in WHEELS.items():
        check(wheel_dir / filename, sha256)


def compile_launcher(zig: Path, build: Path) -> Path:
    resource = build / "launcher.res"
    launcher = build / "WhiteDragonMVStudio.exe"
    subprocess.run([str(zig), "rc", "/I", str(ROOT / "src" / "wdmv_studio"), "/FO",
                    str(resource), str(WINDOWS / "launcher.rc")], check=True)
    subprocess.run(
        [str(zig), "cc", "-target", "x86_64-windows-gnu", "-municode", "-Wl,--subsystem,windows",
         "-O2", "-s", "-Wall", "-Wextra", "-Werror", "-o", str(launcher),
         str(WINDOWS / "launcher.c"), str(resource), "-luser32"],
        check=True,
    )
    return launcher


def install_ffmpeg(archive_path: Path, output: Path) -> None:
    check(archive_path, FFMPEG_SHA)
    targets = {
        "bin/ffmpeg.exe": "bin/ffmpeg.exe",
        "bin/ffprobe.exe": "bin/ffprobe.exe",
        "LICENSE": "licenses/FFmpeg/LICENSE.txt",
        "README.txt": "licenses/FFmpeg/BUILD_README.txt",
    }
    with ZipFile(archive_path) as archive:
        names = set(archive.namelist())
        missing = [name for name in targets if f"{FFMPEG_NAME}/{name}" not in names]
        if missing:
            raise ValueError(f"FFmpeg 封存檔缺少 {', '.join(missing)}")
        for name, path in targets.items():
            copy_member(archive, f"{FFMPEG_NAME}/{name}", output / path)


def install_cpu_stems(cache: Path, application: Path) -> None:
    folder = application / BUNDLED_STEMS_DIR
    cpu = folder / "cpu"
    folder.mkdir()
    model = cache / MODEL_FILENAME
    check(model, MODEL_SHA256)
    shutil.copy2(model, folder / MODEL_FILENAME)
    subprocess.run([
        sys.executable, "-m", "pip", "--isolated", "--disable-pip-version-check", "install",
        "--require-hashes", "--no-deps", "--only-binary=:all:", "--no-compile", *WHEEL_PLATFORM,
        "--index-url", "https://pypi.org/simple", "--target", str(cpu),
        "-r", str(WINDOWS / "stem-requirements.txt"),
        "-r", str(WINDOWS / "stem-requirements-cpu.txt"),
    ], check=True)
    # The worker imports modules directly. Pip's generated command wrappers
    # refer to the build machine's interpreter and are not part of the runtime.
    for scripts in (cpu / "bin", cpu / "Scripts"):
        if scripts.is_dir():
            shutil.rmtree(scripts)
    required_files(cpu, ("audio_separator/separator/separator.py", "audioread/__init__.py",
                         "onnxruntime/__init__.py", "torch/__init__.py"))
    (cpu / ".ready").write_text(f"Audio Separator {SEPARATOR_VERSION} cpu\n", encoding="ascii")


def assemble(cache: Path, launcher: Path, output: Path, version: str) -> None:
    output.mkdir()
    runtime, application = output / "runtime", output / "app"
    unpack(cache / PYTHON_NAME, runtime, PYTHON_SHA)
    (runtime / "python313._pth").write_text(
        "python313.zip\n.\nLib\\site-packages\n..\\app\n", encoding="ascii"
    )
    site_packages = runtime / "Lib" / "site-packages"
    for name, expected in WHEELS.items():
        unpack(cache / "wheels" / name, site_packages, expected)
    # The standalone separator worker needs these DLLs before it imports any Qt modules.
    for name in STEM_VC_DLLS:
        shutil.copy2(site_packages / "PySide6" / name, runtime / name)
    portaudio = site_packages / "_sounddevice_data" / "portaudio-binaries"
    (portaudio / "libportaudio64bit-asio.dll").unlink()
    shutil.copytree(ROOT / "src" / "wdmv_studio", application / "wdmv_studio",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    install_cpu_stems(cache, application)
    for name in ("launch.py", "install_stems.py", "stem-requirements.txt",
                 "stem-requirements-cpu.txt", "stem-requirements-gpu.txt"):
        shutil.copy2(WINDOWS / name, application)
    for name in ("wdmv.cmd", "Start-Studio.cmd", "Start-Diagnostics.cmd", "Enable-Audio-Separation.cmd"):
        shutil.copy2(WINDOWS / name, output)
    start = (WINDOWS / "Start-Here.txt").read_text(encoding="utf-8")
    (output / "Start-Here.txt").write_text(start.format(version=version), encoding="utf-8")
    shutil.copy2(launcher, output)
    for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
        shutil.copy2(ROOT / name, output)
    shutil.copytree(ROOT / "licenses", output / "licenses")
    install_ffmpeg(cache / (FFMPEG_NAME + ".zip"), output)
    required_files(output, ("runtime/python.exe", "runtime/LICENSE.txt", "app/launch.py",
                            "app/install_stems.py", "app/stem-requirements.txt",
                            "app/stem-requirements-cpu.txt", "app/stem-requirements-gpu.txt",
                            f"app/{BUNDLED_STEMS_DIR}/{MODEL_FILENAME}", f"app/{BUNDLED_STEMS_DIR}/cpu/.ready",
                            "runtime/Lib/site-packages/PySide6/plugins/platforms/qwindows.dll",
                            "app/wdmv_studio/WhiteDragon.ico", "WhiteDragonMVStudio.exe",
                            "Start-Studio.cmd", "bin/ffmpeg.exe", "bin/ffprobe.exe",
                            "licenses/FFmpeg/LICENSE.txt", "licenses/FFmpeg/BUILD_README.txt"))
    (output / "Build-Info.json").write_text(json.dumps({
        "name": "WhiteDragon MV Studio",
        "release": version,
        "architecture": "x86_64",
        "python": {PYTHON_NAME: PYTHON_SHA},
        "ffmpeg": {"build": FFMPEG_NAME, "url": FFMPEG_URL, "sha256": FFMPEG_SHA,
                   "source": f"https://github.com/FFmpeg/FFmpeg/commit/{FFMPEG_REVISION}"},
        "compiler": {ZIG_NAME: ZIG_SHA},
        "wheels": WHEELS,
        "audio_separator": {"version": SEPARATOR_VERSION, "backend": "cpu", "model": MODEL_FILENAME,
                            "url": MODEL_URL, "sha256": MODEL_SHA256},
    }, indent=2) + "\n", encoding="utf-8")


def pack(folder: Path, zip_path: Path) -> None:
    with ZipFile(zip_path, "x", compression=ZIP_DEFLATED, compresslevel=6) as archive:
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(folder.parent).as_posix())
    with ZipFile(zip_path) as archive:
        failure = archive.testzip()
        if failure:
            raise ValueError(f"無法重新讀取 ZIP 項目 {failure}")


def compile_installer(payload: Path, candidate: Path, version: str) -> None:
    compiler = shutil.which("ISCC.exe")
    if compiler is None:
        for variable in ("ProgramFiles(x86)", "ProgramFiles"):
            folder = os.environ.get(variable)
            if folder:
                executable = Path(folder) / "Inno Setup 6" / "ISCC.exe"
                if executable.is_file():
                    compiler = str(executable)
                    break
    if compiler is None:
        raise FileNotFoundError("請安裝 Inno Setup 6，或將 ISCC.exe 所在目錄加入 PATH")
    numeric_version = re.match(r"[0-9]+\.[0-9]+\.[0-9]+", version).group()
    subprocess.run(
        [compiler, f"/DAppVersion={version}", f"/DAppVersionNumber={numeric_version}",
         f"/DSrcDir={payload}", f"/O{candidate.parent}", f"/F{candidate.stem}",
         str(ROOT / "installer.iss")],
        check=True,
    )
    required_files(candidate.parent, (candidate.name,))


def release_version(value: str) -> str:
    if len(value) > 48 or not re.fullmatch(r"v?[0-9]+\.[0-9]+\.[0-9]+[A-Za-z0-9.-]*", value):
        raise ValueError("版本須為 v1.0.0、0.5.7a0 等版本號")
    return value.removeprefix("v")


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    default_version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--version", default=default_version, help="打包輸出的版本號")
    parser.add_argument("--installer", action="store_true", help="同時產生 Inno Setup 安裝檔")
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("請在 Windows x64 執行打包")
    try:
        version = release_version(args.version)
        cache = ROOT / "build" / "windows-inputs"
        dist = ROOT / "dist"
        dist.mkdir(exist_ok=True)
        prepare_inputs(cache)
        with TemporaryDirectory(dir=dist, prefix=".package-") as location:
            build = Path(location)
            unpack(cache / (ZIG_NAME + ".zip"), build, ZIG_SHA)
            launcher = compile_launcher(build / ZIG_NAME / "zig.exe", build)
            output = build / "WhiteDragon-MV-Studio"
            assemble(cache, launcher, output, version)
            name = f"WhiteDragon-MV-Studio-v{version}-Windows-x64"
            zip_candidate = build / f"{name}.zip"
            pack(output, zip_candidate)
            candidates = [zip_candidate]
            if args.installer:
                setup_candidate = build / f"{name}-Setup.exe"
                compile_installer(output, setup_candidate, version)
                candidates.append(setup_candidate)
            for candidate in candidates:
                published = dist / candidate.name
                os.replace(candidate, published)
                print(f"{published}\nSHA-256 {digest(published)}")
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"打包失敗。{error}\n")


if __name__ == "__main__":
    main()
