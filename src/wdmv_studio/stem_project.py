"""Attach a complete split and build non-destructive listening views."""

from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from .stems import VOCALS, BACKING
from .studio import StudioDocument
from .studio_edit import same_split_source

LISTEN_MODES = (
    ("original", "原始混音"),
    ("vocals", "人聲"),
    ("backing", "伴奏"),
    ("both", "兩軌合聽"),
)


def source_for_clip(project: StudioDocument, clip_id: str) -> tuple[dict, dict, dict]:
    clip = next((c for c in project.data["clips"] if c["id"] == clip_id), None)
    if clip is None:
        raise ValueError("請在時間軸選取音訊片段")
    track = next(t for t in project.data["tracks"] if t["id"] == clip["track_id"])
    asset = next((a for a in project.data["assets"] if a["id"] == clip.get("source_id")), None)
    if track["kind"] != "audio" or not asset or asset["kind"] != "audio":
        raise ValueError("請選有來源檔的音訊片段")
    return clip, track, asset


def add_split(project: StudioDocument, clip_id: str, folder: Path, report: dict) -> dict:
    if report["start_sample"] != 0:
        raise ValueError("加入原片段需要整首音檔的分離結果")
    source, original_track, asset = source_for_clip(project, clip_id)
    base = project.path.parent.resolve(strict=True)
    directory = folder.resolve(strict=True)
    if not directory.is_relative_to(base):
        raise ValueError("請將分離成果放在專案資料夾內")

    staged = deepcopy(project.data)
    group = {"id": uuid4().hex, "name": source["label"], "original": source["id"], "source_id": asset["id"]}
    for part, name, filename in (("vocals", "人聲", VOCALS), ("backing", "伴奏", BACKING)):
        path = (directory / filename).resolve(strict=True)
        if not path.is_file() or not path.is_relative_to(directory):
            raise ValueError("缺少有效的分離音軌")
        label = f"{source['label']} · {name}"
        asset_id, track_id, new_id = uuid4().hex, uuid4().hex, uuid4().hex
        staged["assets"].append({
            "id": asset_id, "kind": "audio", "name": label, "duration_us": report["duration_us"],
            "relative_path": path.relative_to(base).as_posix(),
        })
        new_track = deepcopy(original_track)
        new_track.update(id=track_id, name=label, muted=True, solo=False, locked=False, group_id=group["id"])
        staged["tracks"].append(new_track)
        new_clip = deepcopy(source)
        new_clip.update(id=new_id, track_id=track_id, source_id=asset_id, label=label)
        staged["clips"].append(new_clip)
        group[part] = new_id
    staged.setdefault("stem_groups", []).append(group)
    StudioDocument(project.path, staged).validate()
    project.data = staged
    return group


def listen_document(project: StudioDocument, choice=None) -> StudioDocument:
    p = deepcopy(project.data)
    if choice is not None:
        group, mode = choice
        wanted = {group["vocals"], group["backing"]} if mode == "both" else {group[mode]}
        references = [c for c in p["clips"] if c["id"] in wanted]
        audio_tracks = {t["id"] for t in p["tracks"] if t["kind"] == "audio"}
        p["clips"] = [c for c in p["clips"] if c["track_id"] not in audio_tracks or
                      any(same_split_source(c, ref) for ref in references)]
        for t in p["tracks"]:
            if t["id"] in audio_tracks:
                t["muted"], t["solo"] = False, False
    return StudioDocument(project.path, p)
