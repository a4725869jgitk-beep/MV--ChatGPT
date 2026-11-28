"""Editable Studio documents."""

from dataclasses import dataclass
from fractions import Fraction
import json
from math import isfinite
import re
import os
from pathlib import Path, PureWindowsPath
import tempfile
from uuid import uuid4

from .timebase import RATE, SECOND, ExportRange

TRACK_NAMES = {
    "audio": "音訊", "lyrics": "歌詞", "video": "影片", "character": "角色立繪",
    "decorations": "裝飾", "particles": "粒子", "lights": "光影",
    "adjustment": "調整圖層", "background": "背景",
}
EXTRA_AUDIO_TRACKS = (
    ("track-vocal-1", "人聲 1"), ("track-vocal-2", "人聲 2"), ("track-audio-2", "音訊 2"),
)
MAX_DURATION = 7200 * SECOND
SUPPORTED_ASSETS = {"audio", "video", "image"}
MAX_DOCUMENT_BYTES = 4_000_000
MAX_CONTENT_TIME = (1 << 53) - 1


def new_track(kind: str, name: str | None = None, *, track_id: str | None = None) -> dict:
    return {
        "id": track_id or uuid4().hex, "kind": kind, "name": name or TRACK_NAMES[kind], "gain": 1,
        "hidden": False, "locked": False, "muted": False, "solo": False, "group_id": None,
    }


def ensure_audio_tracks(tracks: list[dict]) -> None:
    existing_ids = {track["id"] for track in tracks}
    additions = [new_track("audio", name, track_id=track_id)
                 for track_id, name in EXTRA_AUDIO_TRACKS if track_id not in existing_ids]
    first_audio = next((i for i, track in enumerate(tracks) if track["kind"] == "audio"), -1)
    tracks[first_audio + 1:first_audio + 1] = additions


def integer(value: object, field: str, lower: int, upper: int) -> int:
    if type(value) is not int or not lower <= value <= upper:
        raise ValueError(f"{field} must be an integer in [{lower}, {upper}]")
    return value


def numeric(value, label, low, high):
    if type(value) not in (int, float) or not isfinite(value) or not low <= value <= high:
        raise ValueError(f"{label} 數值超出範圍")
    return value


def color(value, label):
    if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        raise ValueError(f"{label} 色彩需要六位 hex")


def index_rows(value: list, label: str) -> dict:
    if not isinstance(value, list):
        raise ValueError(f"{label} 必須是清單")
    rows = {}
    for row in value:
        key = row.get("id") if isinstance(row, dict) else None
        if not isinstance(key, str) or not key or len(key) > 96 or key in rows:
            raise ValueError(f"{label} 的 ID 遺漏或重複")
        rows[key] = row
    return rows


@dataclass
class StudioDocument:
    path: Path
    data: dict

    @classmethod
    def blank(cls, path: Path) -> "StudioDocument":
        order = ("audio", "lyrics", "adjustment", "lights", "particles", "decorations",
                 "character", "video", "background")
        tracks = [new_track(kind, track_id="track-" + kind) for kind in order]
        ensure_audio_tracks(tracks)
        size = {"width":1920, "height":1080}
        return cls(path, {
            "kind":"studio", "schema_version":1, "title":path.stem, "sample_rate":RATE,
            "fps":{"num":60, "den":1}, "canvas":size,
            "export":{**size, "fps_num":60, "fps_den":1, "container":"mp4", "codec":"h264",
                      "bitrate_kbps":12000, "audio_kbps":192},
            "duration_us":24*SECOND, "tracks":tracks, "clips":[], "assets":[], "scenes":[],
            "styles":[{"id":"moon", "name":"月色銀白", "size":48, "y":.83, "fill":"#f6eeff",
                       "outline":"#1c1530", "accent":"#d0b4ff"}],
            "style_id":"moon", "random_seed":20261124,
            "rhythm":{"raw_taps":[], "grid":{"bpm":120, "numerator":4, "denominator":4,
                                            "downbeat_us":0, "segments":[], "beat_us":[]}}
        })

    @classmethod
    def load(cls, path: Path) -> "StudioDocument":
        source = path.resolve(strict=True)
        with source.open("rb") as handle:
            content = handle.read(MAX_DOCUMENT_BYTES + 1)
        if len(content) > MAX_DOCUMENT_BYTES:
            raise ValueError("專案檔過大")
        document = cls(source, json.loads(content))
        document.validate()
        return document

    @property
    def duration_us(self) -> int:
        return self.data["duration_us"]

    @property
    def fps(self) -> Fraction:
        fps = self.data["fps"]
        return Fraction(fps["num"], fps["den"])

    @property
    def width(self) -> int:
        return self.data["export"]["width"]

    @property
    def height(self) -> int:
        return self.data["export"]["height"]

    def validate(self) -> None:
        raw = self.data
        if not isinstance(raw, dict) or raw.get("kind") != "studio" or type(raw.get("schema_version")) is not int or raw["schema_version"] != 1:
            raise ValueError("需要版本 1 的 Studio 專案檔")
        integer(raw.get("sample_rate"), "sample_rate", RATE, RATE)
        length = integer(raw.get("duration_us"), "duration_us", 1, MAX_DURATION)
        if not isinstance(raw.get("title"), str) or not raw["title"]:
            raise ValueError("專案名稱必須有文字")
        for part in ("canvas", "export"):
            for name in ("width", "height"):
                integer(raw[part].get(name), f"{part}.{name}", 160, 8192)
        integer(raw["fps"]["num"], "fps.num", 1, 120_000)
        integer(raw["fps"]["den"], "fps.den", 1, 1001)
        if not 1 <= self.fps <= 120:
            raise ValueError("FPS 須介於 1 與 120")
        tracks = index_rows(raw["tracks"], "軌道")
        assets = index_rows(raw["assets"], "素材")
        for track in tracks.values():
            if track.get("kind") not in TRACK_NAMES or not isinstance(track.get("name"), str):
                raise ValueError("軌道類型或名稱有誤")
            numeric(track.get("gain", 1), "軌道音量", 0, 3)
            numeric(track.get("pan", 0), "聲像", -1, 1)
            for name in ("low", "mid", "high"):
                numeric((track.get("eq_db") or {}).get(name, 0), "EQ "+name, -24, 24)
        master = raw.get("master_audio") or {}
        numeric(master.get("gain", 1), "主音量", 0, 3)
        numeric(master.get("ratio", 1), "壓縮比", 1, 20)
        numeric(master.get("threshold_db", -12), "壓縮門檻", -80, 0)
        if master.get("limiter_db") is not None:
            numeric(master["limiter_db"], "限制器", -30, 0)
        for asset in assets.values():
            if asset.get("kind") not in SUPPORTED_ASSETS or not isinstance(asset.get("name"), str):
                raise ValueError("素材類型或名稱有誤")
        for clip in index_rows(raw["clips"], "片段").values():
            if clip.get("track_id") not in tracks or (clip.get("source_id") is not None and clip["source_id"] not in assets):
                raise ValueError("片段的軌道或素材參照有誤")
            start = integer(clip.get("start_us"), "start_us", 0, length - 1)
            integer(clip.get("end_us"), "end_us", start + 1, length)
            integer(clip.get("source_in_us"), "source_in_us", 0, MAX_DURATION)
            integer(clip.get("content_offset_us", 0), "內容時間", 0, MAX_CONTENT_TIME)
            integer(clip.get("content_duration_us", clip["end_us"] - start), "內容長度", 1, MAX_CONTENT_TIME)
            seed = clip.get("split_origin_id", clip["id"])
            if not isinstance(seed, str) or len(seed) > 96:
                raise ValueError("截斷來源識別碼有誤")
            if not isinstance(clip.get("transform"), dict) or any(
                not isinstance(clip.get(key), list) for key in ("effects", "keyframes")
            ):
                raise ValueError("片段變換、特效或關鍵影格有誤")
            if not isinstance(clip.get("label"), str):
                raise ValueError("片段名稱必須是文字")
            numeric(clip.get("gain", 1), "片段音量", 0, 3)
            numeric(clip.get("feather", 0), "羽化", 0, .25)
            for name, minimum, maximum, default in (("x",-2,3,.5),("y",-2,3,.5),("scale",.05,8,1),
                                                    ("rotation",-360,360,0),("opacity",0,1,1)):
                numeric(clip["transform"].get(name, default), name, minimum, maximum)
            for key in ("fade_in_us", "fade_out_us"):
                integer(clip.get(key, 0), key, 0, length)
            if clip.get("blend", "normal") not in {"normal","screen","multiply","add"} or (
                clip.get("mask", "none") not in {"none","ellipse","round"}
            ):
                raise ValueError("混合模式或遮罩有誤")
            if clip.get("crop") is not None:
                crop = clip["crop"]
                if not isinstance(crop,list) or len(crop)!=4:
                    raise ValueError("裁切需要四邊")
                for value in crop:
                    numeric(value, "裁切", 0, .99)
                if crop[0]+crop[2] >= .99 or crop[1]+crop[3] >= .99:
                    raise ValueError("裁切須保留可見範圍")
            for frame in clip["keyframes"]:
                key = frame.get("path")
                bounds = {"x":(-2,3), "y":(-2,3), "scale":(.05,8), "rotation":(-360,360), "opacity":(0,1)}
                if key not in bounds:
                    raise ValueError("關鍵影格屬性有誤")
                numeric(frame.get("value"), key, *bounds[key])
                integer(frame.get("offset_us"), "關鍵影格", 0, MAX_CONTENT_TIME)
            for effect in clip["effects"]:
                params = effect.get("params") or {}
                numeric(params.get("strength", .65), "特效強度", 0, 2)
                integer(params.get("count", 70), "粒子數", 1, 450)
                numeric(params.get("particle_size", 1), "粒子尺寸", .1, 4)
                numeric(params.get("speed",1), "特效速度", 0, 8)
                if "color" in params:
                    color(params["color"], "特效")
                driver = effect.get("driver") or {}
                if driver.get("source","none") not in {"none","peak","rms","low","mid","high","onset"}:
                    raise ValueError("音訊驅動訊號有誤")
                integer(driver.get("lag_us",0), "音訊反應延遲", 0, 3*SECOND)
                for key in ("attack_ms","release_ms","smooth_ms"):
                    numeric(driver.get(key,0), key, 0, 2000)
                for key, high in (("gain",10),("threshold",1),("maximum",1)):
                    numeric(driver.get(key, 0 if key=="threshold" else 1), key, 0, high)
            caption = clip.get("caption")
            if caption is not None and (
                not isinstance(caption, dict) or not isinstance(caption.get("text"), str)
                or not isinstance(caption.get("words"), list)
            ):
                raise ValueError("字幕資料有誤")
            if caption:
                if caption.get("color"):
                    color(caption["color"], "演唱者")
                for word in caption["words"]:
                    if not isinstance(word.get("text"), str):
                        raise ValueError("逐字字幕需要文字")
                    start_word = integer(word.get("start_us"), "逐字起點", 0, MAX_CONTENT_TIME)
                    integer(word.get("end_us"), "逐字終點", start_word, MAX_CONTENT_TIME)
        clips = {c["id"]: c for c in raw["clips"]}
        for scene in index_rows(raw["scenes"], "分鏡").values():
            start = integer(scene.get("start_us"), "分鏡起點", 0, length-1)
            end = integer(scene.get("end_us"), "分鏡終點", start+1, length)
            if scene.get("clip_id"):
                shot = clips.get(scene["clip_id"])
                if not shot or tracks[shot["track_id"]]["kind"] != "video" or (
                    shot["start_us"], shot["end_us"]
                ) != (start, end):
                    raise ValueError("分鏡與影片片段時間需一致")
        for style in index_rows(raw["styles"], "樣式").values():
            numeric(style.get("size"), "字幕尺寸", 8, 256)
            numeric(style.get("y"), "字幕位置", -1, 2)
            for key in ("fill","outline","accent"):
                color(style.get(key), "字幕")
        if not isinstance(raw["rhythm"].get("grid"), dict) or not isinstance(raw["rhythm"].get("raw_taps"), list):
            raise ValueError("需要分開的原始拍點及節奏網格")

    def asset_path(self, asset: dict) -> Path:
        raw = asset.get("relative_path")
        if not isinstance(raw, str) or not raw or ":" in raw:
            raise ValueError(f"素材需要專案目錄內的相對路徑。{asset['name']}")
        win = PureWindowsPath(raw)
        if win.anchor or any(part in ("..", ".") for part in win.parts):
            raise ValueError(f"素材路徑超出專案目錄。{asset['name']}")
        root = self.path.parent.resolve(strict=True)
        path = root.joinpath(*win.parts).resolve(strict=True)
        if not path.is_file() or not path.is_relative_to(root):
            raise ValueError(f"素材路徑超出專案目錄。{asset['name']}")
        return path

    def selection(self, start: int = 0, end: int | None = None) -> ExportRange:
        return ExportRange(start, self.duration_us if end is None else min(end, self.duration_us), self.fps)

    def save(self) -> None:
        self.validate()
        raw = json.dumps(self.data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        if len(raw.encode("utf-8")) > MAX_DOCUMENT_BYTES:
            raise ValueError("專案檔過大")
        txn = None
        try:
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=self.path.parent,
                                             delete=False, prefix=".wdmv-") as handle:
                txn = Path(handle.name)
                handle.write(raw)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(txn, self.path)
        finally:
            if txn is not None:
                txn.unlink(missing_ok=True)


def stamp(us: int) -> str:
    seconds, ms = divmod(us // 1000, 1000)
    hours, tail = divmod(seconds, 3600)
    minutes, sec = divmod(tail, 60)
    return f"{hours:02}:{minutes:02}:{sec:02},{ms:03}"


def subtitles(studio: StudioDocument) -> str:
    lines = sorted((clip for clip in studio.data["clips"] if clip.get("caption")),
                   key=lambda clip: clip["start_us"])
    return "\n".join(
        f"{idx}\n{stamp(clip['start_us'])} --> {stamp(clip['end_us'])}\n{clip['caption']['text']}\n"
        for idx, clip in enumerate(lines, 1)
    )
