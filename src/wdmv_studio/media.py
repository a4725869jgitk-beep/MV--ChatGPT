import json
import os
import subprocess
from pathlib import Path

MEDIA_CREATION_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def tool_directories():
    for key in ("WDMV_TOOLS_DIR", "WDMV_BUNDLED_TOOLS_DIR"):
        folder = os.environ.get(key)
        if folder:
            yield Path(folder).expanduser()
    yield from (Path(folder.strip('"')) for folder in os.get_exec_path() if folder)
    if os.name == "nt":
        for key, parts in (("LOCALAPPDATA", ("Microsoft", "WinGet", "Links")),
                           ("ProgramFiles", ("WinGet", "Links"))):
            folder = os.environ.get(key)
            if folder:
                yield Path(folder).joinpath(*parts)


def executable(name: str) -> str:
    suffix = ".exe" if os.name == "nt" else ""
    for folder in tool_directories():
        if not folder.is_absolute():
            continue
        candidate = folder / (name + suffix)
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate.resolve(strict=True))
    raise RuntimeError(f"找不到 {name}。請將 FFmpeg 的 bin 路徑加入 PATH 或設定 WDMV_TOOLS_DIR。")


def ffmpeg() -> list[str]:
    return [executable("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin", "-xerror"]


def probe(path: Path, *options: str) -> dict:
    result = subprocess.run(
        [executable("ffprobe"), "-v", "error", "-protocol_whitelist", "file,pipe",
         *options, "-of", "json", str(path)],
        capture_output=True, check=True, timeout=360, creationflags=MEDIA_CREATION_FLAGS,
    )
    return json.loads(result.stdout)


def output_streams(path: Path) -> tuple[dict, dict, dict]:
    metadata = probe(path, "-show_streams", "-show_format")
    video = [stream for stream in metadata["streams"] if stream["codec_type"] == "video"]
    audio = [stream for stream in metadata["streams"] if stream["codec_type"] == "audio"]
    if len(video) != 1 or len(audio) != 1:
        raise ValueError("Expected one video stream and one audio stream")
    return video[0], audio[0], metadata["format"]
