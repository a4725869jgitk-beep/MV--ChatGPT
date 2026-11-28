"""Portable Studio projects and non-destructive local imports."""

from contextlib import suppress
from copy import deepcopy
from pathlib import Path, PurePosixPath, PureWindowsPath
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
from uuid import uuid4
from zipfile import ZIP_STORED, ZIP_DEFLATED, ZipFile

from PIL import Image

from .media import MEDIA_CREATION_FLAGS, ffmpeg, probe
from .studio import MAX_DOCUMENT_BYTES, MAX_DURATION, StudioDocument, TRACK_NAMES
from .studio_edit import place_asset
from .studio_video import VIDEO_FORMATS
from .timebase import RATE, SECOND

ARCHIVE_LIMIT = 1024**3
MEDIA_PATTERNS = {
    "image": {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"},
    "video": {".mp4", ".mov", ".avi", ".webm", ".mkv", ".m4v", ".mts", ".m2ts"},
    "audio": {".wav", ".mp3", ".flac", ".m4a", ".aac", ".ogg", ".opus"},
}
NAME = re.compile(r"media/[A-Za-z0-9_-]{1,96}(?:\.[A-Za-z0-9]{1,7})?\Z")


def media_info(source: Path) -> tuple[str, int]:
    suffix = source.suffix.lower()
    kind = next((key for key, values in MEDIA_PATTERNS.items() if suffix in values), None)
    if kind == "image":
        with Image.open(source) as image:
            if image.width * image.height > 64_000_000:
                raise ValueError("圖片超出 6400 萬像素")
            image.verify()
        return kind, 0
    if kind is None:
        raise ValueError(f"這個素材格式尚未支援。{source.name}")
    if suffix == ".mp3":
        # MP3 without a VBR duration header may have an inaccurate bitrate estimate.
        result = subprocess.run(
            [*ffmpeg(), "-nostats", "-progress", "pipe:1", "-protocol_whitelist", "file,pipe",
             "-format_whitelist", "mp3", "-i", str(source), "-map", "0:a:0", "-ar", str(RATE),
             "-ac", "2", "-c:a", "pcm_s16le", "-t", str(MAX_DURATION // SECOND + 1), "-f", "null", "-"],
            capture_output=True, check=True, timeout=360, creationflags=MEDIA_CREATION_FLAGS,
        )
        final_time = next((line.partition(b"=")[2] for line in reversed(result.stdout.splitlines())
                           if line.startswith(b"out_time_us=")), b"")
        if not final_time.isdigit():
            raise ValueError(f"無法確認 MP3 的實際長度。{source.name}")
        duration_us = int(final_time)
    else:
        info = probe(source, "-format_whitelist", VIDEO_FORMATS + ",wav,mp3,flac,aac,ogg",
                     "-show_streams", "-show_format")
        if not any(stream["codec_type"] == kind for stream in info["streams"]):
            raise ValueError(f"找不到{TRACK_NAMES[kind]}串流。{source.name}")
        duration_us = round(float(info["format"]["duration"]) * SECOND)
    if not 0 < duration_us <= MAX_DURATION:
        raise ValueError("素材長度超出專案範圍")
    return kind, duration_us


def import_media(document: StudioDocument, source: Path, at_us: int | None = None) -> tuple[dict, dict | None]:
    source = source.resolve(strict=True)
    kind, length = media_info(source)
    project_root = document.path.parent.resolve(strict=True)
    folder = project_root / "media"
    folder.mkdir(exist_ok=True)
    if folder.resolve(strict=True) != folder:
        raise ValueError("素材目錄的實際位置需要在專案下")
    asset_id = uuid4().hex
    destination = folder / f"{asset_id}{source.suffix.lower()}"
    staged = deepcopy(document.data)
    asset = {"id": asset_id, "kind": kind, "name": source.name, "duration_us": length,
             "relative_path": destination.relative_to(project_root).as_posix()}
    staged["assets"].append(asset)
    clip = place_asset(staged, asset, at_us) if at_us is not None else None
    StudioDocument(document.path, staged).validate()
    with source.open("rb") as handle, destination.open("xb") as outfile:
        try:
            shutil.copyfileobj(handle, outfile)
        except BaseException:
            outfile.close()
            destination.unlink(missing_ok=True)
            raise
    document.data = staged
    return asset, clip


def insert_media(document: StudioDocument, source: Path, at_us: int) -> dict:
    _, clip = import_media(document, source, at_us)
    return clip


def link_shot(document: StudioDocument, source: Path, start: int, scene_id=None) -> dict:
    if source.suffix.lower() not in {".mp4", ".m4v"}:
        raise ValueError("分鏡使用 MP4／M4V")
    existing = next((scene for scene in document.data["scenes"] if scene["id"] == scene_id), None)
    if existing is not None:
        prior = next((clip for clip in document.data["clips"] if clip["id"] == existing.get("clip_id")), None)
        if prior is not None and any(t["id"] == prior["track_id"] and t.get("locked")
                                     for t in document.data["tracks"]):
            raise ValueError("請先解除分鏡影片軌鎖定")
        start = existing["start_us"]
    original_duration = document.duration_us
    clip = insert_media(document, source, start)
    p = document.data
    if existing is not None:
        scene = next(s for s in p["scenes"] if s["id"] == scene_id)
        prior = next((row for row in p["clips"] if row["id"] == scene.get("clip_id")), None)
        p["duration_us"] = original_duration
        if prior is not None:
            p["clips"].remove(clip)
            prior["source_id"] = clip["source_id"]
            prior["source_in_us"] = 0
            clip = prior
        clip["end_us"] = scene["end_us"]
        clip["label"] = scene["name"]
    else:
        scene = {"id":uuid4().hex, "name":source.stem, "start_us":clip["start_us"],
                 "end_us":clip["end_us"], "transition":"cut", "notes":"", "reference_id":None}
        p["scenes"].append(scene)
    scene["clip_id"] = clip["id"]
    clip["effects"] = [effect for effect in clip["effects"] if not effect.get("scene_transition")]
    if scene["transition"] != "cut":
        clip["effects"].append({"type":scene["transition"], "enabled":True,
                                "params":{"strength":1}, "scene_transition":True})
    document.validate()
    return scene


def save_new_project(document: StudioDocument, destination: Path, history=()) -> StudioDocument:
    """Publish the first save with all media needed by the project and its undo history."""
    root = destination.parent.resolve(strict=True)
    saved = StudioDocument(root / destination.name, {**document.data, "title": destination.stem})
    saved.validate()
    assets = {asset["relative_path"]: asset for state in (document.data, *history) for asset in state["assets"]}
    copied, created_folders = [], []
    try:
        for reference, asset in assets.items():
            source = document.asset_path(asset)
            relative = PureWindowsPath(reference)
            folder = root
            for part in relative.parts[:-1]:
                folder = folder / part
                try:
                    folder.mkdir()
                except FileExistsError:
                    pass
                else:
                    created_folders.append(folder)
                if folder.resolve(strict=True) != folder or not folder.is_dir():
                    raise ValueError("素材目錄的實際位置需要在專案下")
            path = folder / relative.name
            with source.open("rb") as reader, path.open("xb") as writer:
                copied.append(path)
                shutil.copyfileobj(reader, writer)
        saved.save()
    except BaseException:
        for path in reversed(copied):
            with suppress(OSError):
                path.unlink()
        for folder in reversed(created_folders):
            with suppress(OSError):
                folder.rmdir()
        raise
    return saved


def archive_entries(document: StudioDocument):
    data = deepcopy(document.data)
    files = {}
    for asset in data["assets"]:
        path = document.asset_path(asset)
        name = "media/" + asset["id"] + path.suffix.lower()
        if not NAME.fullmatch(name) or name in files:
            raise ValueError("便攜專案素材 ID 或副檔名有誤")
        files[name] = path
        asset["relative_path"] = name
        asset.pop("fixture", None)
    contents = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
    if len(contents) > MAX_DOCUMENT_BYTES or len(files) >= 4096:
        raise ValueError("便攜專案超出資料量上限")
    if len(contents) + sum(path.stat().st_size for path in files.values()) > ARCHIVE_LIMIT:
        raise ValueError("便攜專案大於 1 GB")
    return contents, files


def pack_project(document: StudioDocument, output: Path) -> None:
    contents, files = archive_entries(document)
    from .studio_export import output_path, publish

    target = output_path(output)
    with tempfile.TemporaryDirectory(prefix=".wdmv-pack-", dir=target.parent) as folder:
        candidate = Path(folder) / target.name
        with ZipFile(candidate, "x", compression=ZIP_STORED, allowZip64=False) as archive:
            archive.writestr("project.wdmv", contents)
            for name, path in files.items():
                archive.write(path, name)
        publish(candidate, target)


def unpack_project(source: Path, destination: Path) -> Path:
    target = destination.parent.resolve(strict=True) / destination.name
    if os.path.lexists(target):
        raise FileExistsError(f"目的資料夾已存在。{target}")
    with ZipFile(source) as archive:
        entries = archive.infolist()
        seen = set()
        if len(entries) > 4096 or sum(entry.file_size for entry in entries) > ARCHIVE_LIMIT:
            raise ValueError("便攜專案超出資料量上限")
        for entry in entries:
            name = entry.filename
            mode = entry.external_attr >> 16
            if (name != "project.wdmv" and not NAME.fullmatch(name)) or name.casefold() in seen or (
                entry.is_dir() or stat.S_ISLNK(mode) or entry.flag_bits & 1
                or entry.compress_type not in {ZIP_STORED, ZIP_DEFLATED}
            ):
                raise ValueError("便攜專案有不支援的檔案或路徑")
            seen.add(name.casefold())
        if "project.wdmv" not in seen or archive.getinfo("project.wdmv").file_size > MAX_DOCUMENT_BYTES:
            raise ValueError("便攜專案缺少有效的 .wdmv")
        with tempfile.TemporaryDirectory(prefix=".wdmv-bundle-", dir=target.parent) as temporary:
            ready = Path(temporary) / "project"
            (ready / "media").mkdir(parents=True)
            for entry in entries:
                path = ready.joinpath(*PurePosixPath(entry.filename).parts)
                with archive.open(entry) as reader, path.open("xb") as writer:
                    shutil.copyfileobj(reader, writer)
            handle = StudioDocument.load(ready / "project.wdmv")
            for asset in handle.data["assets"]:
                handle.asset_path(asset)
            # Reserve the chosen directory before installing the files.
            target.mkdir()
            try:
                shutil.move(ready / "media", target / "media")
                shutil.move(ready / "project.wdmv", target / "project.wdmv")
            except BaseException:
                shutil.rmtree(target)
                raise
    return target / "project.wdmv"
