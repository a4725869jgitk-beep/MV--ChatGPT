"""Editable starting points for the Studio's existing renderer."""

from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from .studio import StudioDocument


EFFECT_NAMES = {
    "halo": "光暈", "bloom": "輝光", "rays": "光束", "lens": "鏡頭光暈", "soft": "柔焦",
    "pulse": "曝光脈衝", "stars": "星塵", "snow": "雪花", "petals": "花瓣", "rain": "雨滴",
    "sparks": "火花", "spectrum": "頻譜", "linear": "線形頻譜", "ring": "環形頻譜",
    "bands": "三頻段", "zoom": "緩慢推近", "pan": "平移", "parallax": "視差",
    "shake": "鏡頭震動", "vignette": "暗角", "scanlines": "掃描線", "glitch": "RGB 分離",
    "film": "電影顆粒", "pixel": "像素化", "grade": "低飽和度", "fade": "黑幕淡入淡出",
    "cross": "交叉淡化", "reveal": "遮罩揭示", "slide": "滑動", "scatter": "淡入轉場",
}


SUBTITLE_PRESETS = (
    dict(id="moon", name="月色銀白", size=48, y=.83, fill="#f6eeff", outline="#1c1530", accent="#d0b4ff"),
    dict(id="preset-prism", name="紫金高亮", size=52, y=.82, fill="#f2e4ff", outline="#261631", accent="#f9d476"),
    dict(id="preset-film", name="電影白字", size=44, y=.88, fill="#fff8eb", outline="#181719", accent="#eabf87"),
    dict(id="preset-karaoke", name="卡拉 OK 金色", size=56, y=.79, fill="#fff8ee", outline="#241939", accent="#ffd14c"),
    dict(id="preset-neon", name="霓虹紫粉", size=52, y=.82, fill="#eedbff", outline="#1a0f2c", accent="#f7a5e9"),
    dict(id="preset-minimal", name="極簡白字", size=42, y=.84, fill="#ffffff", outline="#171722", accent="#ced9f2"),
    dict(id="preset-vertical", name="直式安全區", size=46, y=.73, fill="#ffffff", outline="#1c1730", accent="#cab2ee"),
)


@dataclass(frozen=True)
class Template:
    name: str
    style_id: str
    size: tuple[int, int] = (1920, 1080)
    effects: tuple[tuple[str, float], ...] = ()


TEMPLATES = (
    Template("星芒稜鏡", "preset-prism", effects=(("stars", .52), ("ring", .65))),
    Template("白龍・月夜", "moon", effects=(("halo", .58), ("stars", .3))),
    Template("電影敘事", "preset-film", effects=(("vignette", .42), ("film", .16))),
    Template("卡拉 OK", "preset-karaoke"),
    Template("電子音樂", "preset-neon", effects=(("linear", .8), ("pulse", .3))),
    Template("極簡歌詞", "preset-minimal"),
    Template("直式短影音", "preset-vertical", size=(1080, 1920)),
)


def set_default_style(project: dict, style: dict) -> None:
    # Older projects already use the first style as the unstyled captions' fallback.
    project["styles"] = [style.copy(), *(s for s in project["styles"] if s["id"] != style["id"])]
    project["style_id"] = style["id"]


def template_project(path: Path, template: Template) -> StudioDocument:
    document = StudioDocument.blank(path)
    project = document.data
    width, height = template.size
    size = {"width": width, "height": height}
    project["canvas"].update(size)
    project["export"].update(size)
    style = next(s for s in SUBTITLE_PRESETS if s["id"] == template.style_id)
    set_default_style(project, style)
    if template.effects:
        project["clips"].append({
            "id": uuid4().hex,
            "track_id": "track-adjustment",
            "label": f"{template.name} · 特效",
            "start_us": 0,
            "end_us": document.duration_us,
            "source_in_us": 0,
            "transform": {"x": .5, "y": .5, "scale": 1, "rotation": 0, "opacity": 1},
            "effects": [{"type": kind, "params": {"strength": strength}}
                        for kind, strength in template.effects],
            "keyframes": [],
        })
    document.validate()
    return document
