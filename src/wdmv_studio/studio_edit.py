"""Non-destructive timeline edits shared by the editor and compositor."""

from copy import deepcopy
from fractions import Fraction
from uuid import uuid4

from .studio import MAX_DURATION, TRACK_NAMES, new_track
from .timebase import RATE, SECOND, ceil_fraction, first_sample


def content_start(clip: dict) -> int:
    return clip["start_us"] - clip.get("content_offset_us", 0)


def content_length(clip: dict) -> int:
    return clip.get("content_duration_us", clip["end_us"] - clip["start_us"])


def clip_source(project: dict, clip: dict) -> dict:
    return next((a for a in project["assets"] if a["id"] == clip.get("source_id")), {})


def clip_bounds(project: dict, clip: dict, side: str, requested: int) -> tuple[int, int]:
    source = clip_source(project, clip)
    duration = source.get("duration_us")
    timed = source.get("kind") in ("audio", "video") and type(duration) is int and duration > 0
    start, end = clip["start_us"], clip["end_us"]
    fps = project["fps"]
    frame = min(end - start, ceil_fraction(Fraction(SECOND * fps["den"], fps["num"])))
    if side == "start":
        minimum = max(0, start - clip["source_in_us"]) if timed else 0
        return max(minimum, min(requested, end - frame)), end
    media_end = start + duration - clip["source_in_us"] if timed else MAX_DURATION
    maximum = min(MAX_DURATION, max(end, media_end))
    return start, max(start + frame, min(requested, maximum))


def slice_clip(clip: dict, start: int, end: int, source: dict) -> None:
    old_start = clip["start_us"]
    offset = start - content_start(clip)
    duration = content_length(clip)
    if offset < 0:
        for key in clip["keyframes"]:
            key["offset_us"] -= offset
        for word in (clip.get("caption") or {}).get("words", []):
            word["start_us"] -= offset
            word["end_us"] -= offset
        duration -= offset
        offset = 0
    duration = max(duration, offset + end - start)
    kind = source.get("kind")
    if start != old_start and kind in ("audio", "video"):
        nominal = max(0, clip["source_in_us"] + start - old_start)
        sample = first_sample(clip["source_in_us"]) + first_sample(start) - first_sample(old_start)
        if kind == "audio" and first_sample(nominal) != sample:
            nominal = sample * SECOND // RATE
        clip["source_in_us"] = max(0, min(nominal, MAX_DURATION))
    clip.update(start_us=start, end_us=end, content_offset_us=offset, content_duration_us=duration)


def sync_scenes(project: dict, clip: dict) -> None:
    for scene in project["scenes"]:
        if scene.get("clip_id") == clip["id"]:
            scene.update(start_us=clip["start_us"], end_us=clip["end_us"])


def resize_clip(project: dict, clip: dict, side: str, requested: int) -> bool:
    start, end = clip_bounds(project, clip, side, requested)
    if (start, end) == (clip["start_us"], clip["end_us"]):
        return False
    slice_clip(clip, start, end, clip_source(project, clip))
    project["duration_us"] = max(project["duration_us"], end)
    sync_scenes(project, clip)
    return True


def move_clip(project: dict, clip: dict, requested: int) -> bool:
    length = clip["end_us"] - clip["start_us"]
    start = max(0, min(requested, project["duration_us"] - length))
    return shift_clip(project, clip, start - clip["start_us"])


def shift_clip(project: dict, clip: dict, change: int) -> bool:
    if not change:
        return False
    clip["start_us"] += change
    clip["end_us"] += change
    if caption := clip.get("caption"):
        for key in ("singing_start_us", "singing_end_us", "animation_start_us", "animation_end_us"):
            if type(caption.get(key)) is int:
                caption[key] += change
    sync_scenes(project, clip)
    return True


def split_clip(project: dict, clip: dict, at: int) -> dict | None:
    if not clip["start_us"] < at < clip["end_us"]:
        return None
    source = clip_source(project, clip)
    right = deepcopy(clip)
    right.update(id=uuid4().hex, split_origin_id=clip.get("split_origin_id", clip["id"]))
    slice_clip(clip, clip["start_us"], at, source)
    slice_clip(right, at, right["end_us"], source)
    index = project["clips"].index(clip)
    project["clips"].insert(index + 1, right)
    sync_scenes(project, clip)
    for scene in [s for s in project["scenes"] if s.get("clip_id") == clip["id"]]:
        after = deepcopy(scene)
        after.update(id=uuid4().hex, clip_id=right["id"], start_us=at, end_us=right["end_us"],
                     name=scene["name"] + " · 2")
        right["label"] = after["name"]
        project["scenes"].insert(project["scenes"].index(scene) + 1, after)
    return right


def delete_clip(project: dict, clip: dict) -> None:
    key = clip["id"]
    project["clips"] = [c for c in project["clips"] if c["id"] != key]
    for scene in project["scenes"]:
        if scene.get("clip_id") == key:
            scene.pop("clip_id")
    groups = project.get("stem_groups")
    if groups:
        sibling = next((c for c in project["clips"] if same_split_source(c, clip)), None)
        kept = []
        for group in groups:
            roles = [role for role in ("original", "vocals", "backing") if group.get(role) == key]
            if roles and sibling is None:
                continue
            for role in roles:
                group[role] = sibling["id"]
            kept.append(group)
        project["stem_groups"] = kept


def same_split_source(a: dict, b: dict) -> bool:
    return (a.get("split_origin_id", a["id"]), a.get("source_id"), a["track_id"]) == (
        b.get("split_origin_id", b["id"]), b.get("source_id"), b["track_id"]
    )


def accepts_asset(track: dict, asset: dict) -> bool:
    allowed = {"audio"} if asset["kind"] == "audio" else {"background", "video", "character", "decorations"}
    return track["kind"] in allowed and not (track.get("locked") or track.get("hidden"))


def asset_track(project: dict, asset: dict, track_id: str | None, create: bool) -> dict:
    tracks = project["tracks"]
    if track_id is not None and not create:
        track = next((row for row in tracks if row["id"] == track_id), None)
        if track is None or not accepts_asset(track, asset):
            raise ValueError("請選擇可編輯且相容的軌道")
        return track
    kind = "character" if asset["kind"] == "image" else asset["kind"]
    if kind == "audio":
        at = next((i for i, row in enumerate(tracks) if row["kind"] != "audio"), len(tracks))
    elif kind == "character":
        at = next((i for i, row in enumerate(tracks) if row["kind"] == "video" and not row.get("hidden")),
                  len(tracks))
    else:
        at = next((i for i, row in enumerate(tracks) if row["kind"] == "video"), min(1, len(tracks)))
    available = tracks[:at] if kind == "character" else tracks
    if not create:
        track = next((row for row in available if row["kind"] == kind and accepts_asset(row, asset)), None)
        if track is not None:
            return track
    base = TRACK_NAMES[kind]
    names = {row["name"] for row in tracks}
    name = next(candidate for candidate in [base, *(f"{base} {i}" for i in range(2, len(names) + 2))]
                if candidate not in names)
    track = new_track(kind, name)
    tracks.insert(at, track)
    return track


def ripple_clips(project: dict, affected: set[str], at: int, length: int) -> None:
    clips = [clip for clip in project["clips"] if clip["track_id"] in affected and clip["end_us"] > at]
    if any(clip["end_us"] + length > MAX_DURATION for clip in clips):
        raise ValueError("插入後的片段超出專案長度上限")
    for clip in clips:
        right = split_clip(project, clip, at) if clip["start_us"] < at else clip
        shift_clip(project, right, length)
        project["duration_us"] = max(project["duration_us"], right["end_us"])


def overwrite_clips(project: dict, track_id: str, start: int, end: int) -> None:
    for clip in list(project["clips"]):
        if clip["track_id"] != track_id or clip["start_us"] >= end or clip["end_us"] <= start:
            continue
        middle = split_clip(project, clip, start) if clip["start_us"] < start else clip
        if middle["end_us"] > end:
            split_clip(project, middle, end)
        delete_clip(project, middle)


def asset_span(asset: dict, requested: int) -> tuple[int, int]:
    start = max(0, min(requested, MAX_DURATION - 1))
    length = asset.get("duration_us")
    if type(length) is not int or length <= 0:
        length = 5 * SECOND
    return start, min(MAX_DURATION, start + length)


def place_asset(project: dict, asset: dict, at_us: int, *, track_id: str | None = None, mode="place") -> dict:
    if mode == "append":
        at_us = max((event["end_us"] for lane in ("clips", "scenes") for event in project[lane]), default=0)
        if at_us >= MAX_DURATION:
            raise ValueError("專案末尾已達長度上限")
    start, end = asset_span(asset, at_us)
    track = asset_track(project, asset, track_id, create=mode == "new")
    if mode in ("insert", "target"):
        affected = {row["id"] for row in project["tracks"] if not row.get("locked")}
        ripple_clips(project, affected if mode == "insert" else {track["id"]}, start, end - start)
    elif mode == "overwrite":
        overwrite_clips(project, track["id"], start, end)
    clip = {
        "id": uuid4().hex, "track_id": track["id"], "source_id": asset["id"], "label": asset["name"],
        "start_us": start, "end_us": end, "source_in_us": 0, "time_lock": "absolute",
        "transform": {"x": .5, "y": .5, "scale": 1, "rotation": 0, "opacity": 1},
        "gain": 1, "fade_in_us": 0, "fade_out_us": 0, "keyframes": [], "effects": [],
    }
    project["duration_us"] = max(project["duration_us"], end)
    project["clips"].append(clip)
    return clip


def asset_uses(project: dict, asset_id: str) -> tuple[list[dict], list[dict]]:
    return ([clip for clip in project["clips"] if clip.get("source_id") == asset_id],
            [scene for scene in project["scenes"] if scene.get("reference_id") == asset_id])


def remove_asset(project: dict, asset_id: str) -> None:
    clips, scenes = asset_uses(project, asset_id)
    locked = {track["id"] for track in project["tracks"] if track.get("locked")}
    if any(clip["track_id"] in locked for clip in clips):
        raise ValueError("此素材仍用在鎖定軌道，請先解除鎖定")
    for clip in clips:
        delete_clip(project, clip)
    for scene in scenes:
        scene["reference_id"] = None
    if project.get("stem_groups"):
        project["stem_groups"] = [group for group in project["stem_groups"] if group.get("source_id") != asset_id]
    project["assets"] = [asset for asset in project["assets"] if asset["id"] != asset_id]
