"""CPU composition for the desktop preview and Studio export."""

from fractions import Fraction
from functools import lru_cache
import os
from pathlib import Path
from random import Random

from PIL import Image, ImageColor, ImageDraw, ImageFont, ImageOps

from .studio import StudioDocument
from .studio_analysis import AudioAnalysis
from .studio_edit import content_length, content_start
from .studio_effects import (
    MEDIA_EFFECTS, RENDER_EFFECTS, STATIC_EFFECTS, apply_effect, compose, limit, transform_media,
)
from .studio_video import VideoIndex, VideoReader
from .timebase import SECOND


# BT.709 primaries and limited-range Y'CbCr planes. The source buffer is SDR.
_Y = (0.2126, 0.7152, 0.0722)
_RGB_TO_YUV = (
    *[coefficient * 219 / 255 for coefficient in _Y], 16,
    *[(basis - coefficient) * 224 / (255 * 2 * (1 - _Y[2]))
      for basis, coefficient in zip((0, 0, 1), _Y)], 128,
    *[(basis - coefficient) * 224 / (255 * 2 * (1 - _Y[0]))
      for basis, coefficient in zip((1, 0, 0), _Y)], 128,
)


def to_yuv420(image: Image.Image) -> bytes:
    y, u, v = image.convert("RGB", _RGB_TO_YUV).split()
    half = (image.width // 2, image.height // 2)
    return y.tobytes() + u.resize(half, Image.Resampling.BOX).tobytes() + v.resize(
        half, Image.Resampling.BOX
    ).tobytes()


@lru_cache(maxsize=32)
def font(size: int):
    if os.name == "nt":
        directory = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        candidates = [directory / name for name in ("msjh.ttc", "meiryo.ttc", "seguisb.ttf")]
    else:
        candidates = [Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
                      Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")]
    for name in candidates:
        if name.is_file():
            return ImageFont.truetype(str(name), size, index=3 if name.name.startswith("NotoSansCJK") else 0)
    return ImageFont.load_default(size=size)


def RGBA(value: str, alpha: float) -> tuple[int, int, int, int]:
    return (*ImageColor.getrgb(value)[:3], round(255 * max(0, min(alpha, 1))))


def eased(clip: dict, prop: str, us: Fraction) -> float:
    keyframes = sorted((k for k in clip["keyframes"] if k.get("path") == prop), key=lambda k: k["offset_us"])
    offset = us - content_start(clip)
    left = (0, clip["transform"].get(prop, {"x": .5, "y": .5, "scale": 1, "rotation": 0, "opacity": 1}[prop]))
    for key in keyframes:
        right = key["offset_us"]
        if right <= offset:
            left = (right, key["value"])
            continue
        duration = right - left[0]
        t = float(max(0, min(1, (offset - left[0]) / duration))) if duration else 1
        ease = key.get("ease")
        if ease == "step":
            t = 0
        elif ease == "in":
            t *= t
        elif ease == "out":
            t = 1 - (1 - t) ** 2
        elif ease == "in-out":
            t = t * t * (3 - 2 * t)
        return left[1] + (key["value"] - left[1]) * t
    return left[1]


@lru_cache(maxsize=4)
def backdrop(w: int, h: int) -> Image.Image:
    image = Image.new("RGBA", (w, h))
    draw = ImageDraw.Draw(image)
    shore = int(h * .56)
    for y in range(h):
        t = y / h
        color = (int(19 + 64 * t), int(18 + 53 * t), int(39 + 77 * t)) if y < shore else (
            int(32 - 13 * t), int(47 - 22 * t), int(73 - 29 * t))
        draw.line((0, y, w, y), fill=color)
    rng = Random(20261124)
    for _ in range(116):
        x, y = int(rng.random() * w), int(rng.random() * shore)
        shade = 95 + int(rng.random() * 85)
        draw.point((x, y), fill=(shade, shade - 5, shade + 30))
    cx, cy, radius = int(w * .70), int(h * .265), int(h * .072)
    draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill="#ece0fa")
    for n, color in enumerate(("#414261", "#35334c", "#252438")):
        bottom = shore + n * h * .009
        points = [(i * w / 12, bottom - h * rng.uniform(.007, .068)) for i in range(13)]
        draw.polygon([(0, bottom), *points, (w, bottom)], fill=color)
    for i in range(78):
        t = i / 78
        brightness = int(98 - t * 62 + rng.random() * 24)
        v, half = rng.random() * .027 * h, rng.random() * (.04 + .12 * t) * h
        y = shore + h * t * .415
        draw.line((cx - half + v, y, cx + half + v, y), fill=(brightness, brightness, brightness + 28))
    return image


class StudioRenderer:
    def __init__(self, document: StudioDocument, size: tuple[int, int] | None = None,
                 analysis: AudioAnalysis | None = None):
        self.document = document
        self.size = size or (document.width, document.height)
        self.analysis = analysis
        self.assets = {a["id"]: a for a in document.data["assets"]}
        self.styles = {s["id"]: s for s in document.data["styles"]}
        self.images: dict[str, Image.Image] = {}
        self.indexes: dict[str, VideoIndex] = {}
        self.readers: dict[str, VideoReader] = {}
        self.last_image = None
        self.last_yuv = None
        self.last_signature = None
        visible = [t for t in document.data["tracks"] if t["kind"] != "audio" and not t.get("hidden")]
        if any(t.get("solo") for t in visible):
            visible = [t for t in visible if t.get("solo")]
        self.clips = [clip for layer in reversed(visible) for clip in document.data["clips"]
                      if clip["track_id"] == layer["id"]]

    def close(self) -> None:
        for reader in self.readers.values():
            reader.close()
        self.readers.clear()

    def load_image(self, key: str) -> Image.Image:
        if key not in self.images:
            with Image.open(self.document.asset_path(self.assets[key])) as source:
                if source.width * source.height > 64_000_000:
                    raise ValueError("圖片超出 6400 萬像素")
                self.images[key] = ImageOps.exif_transpose(source).convert("RGBA")
        return self.images[key]

    def load_video(self, key, clip, when):
        if clip["id"] not in self.readers:
            path = self.document.asset_path(self.assets[key])
            if key not in self.indexes:
                self.indexes[key] = VideoIndex.load(path)
            self.readers[clip["id"]] = VideoReader(path, self.indexes[key], self.size)
        at = when + Fraction(clip.get("source_in_us", 0) - clip["start_us"], SECOND)
        return self.readers[clip["id"]].frame(at)

    def effects(self, clip, when, opacity):
        for effect in clip["effects"]:
            if not effect.get("enabled", True):
                continue
            driver = effect.get("driver") or {}
            mix = self.analysis.amount(driver, when) if self.analysis else 1.0
            yield effect, opacity * limit(effect.get("params", {}).get("strength", .65), 0, 2) * mix

    def dynamic(self, clip):
        caption = clip.get("caption") or {}
        return (
            any(clip.get(key) for key in ("keyframes", "fade_in_us", "fade_out_us"))
            or bool(caption.get("words") or caption.get("animation_start_us") is not None)
            or any(e.get("enabled", True) and (e["type"] not in STATIC_EFFECTS or
                       (e.get("driver") or {}).get("source", "none") != "none") for e in clip["effects"])
        )

    def image_at(self, when: Fraction) -> Image.Image:
        us = when * SECOND
        active = [clip for clip in self.clips if clip["start_us"] <= us < clip["end_us"]]
        active_ids = {c["id"] for c in active}
        for key in self.readers.keys() - active_ids:
            self.readers.pop(key).close()
        videos = {}
        for clip in active:
            asset = self.assets.get(clip.get("source_id"))
            if asset and asset["kind"] == "video":
                videos[clip["id"]] = self.load_video(asset["id"], clip, when)
        signature = None if any(self.dynamic(c) for c in active) else tuple(
            (c["id"], self.readers[c["id"]].cursor) if c["id"] in videos else c["id"] for c in active
        )
        if signature is not None and signature == self.last_signature:
            return self.last_image
        frame = Image.new("RGBA", self.size, "#100f19")
        layers = {}
        for clip in reversed(active):
            if clip.get("caption"):
                layers[clip["id"]] = len(layers)
        seed = self.document.data.get("random_seed", 0)
        band_sources = ("low", "mid", "high")
        for clip in active:
            def value(prop):
                return eased(clip, prop, us)

            phase, length = us - content_start(clip), content_length(clip)
            opacity = limit(value("opacity"))
            if clip.get("fade_in_us"):
                opacity *= limit(float(phase / clip["fade_in_us"]))
            if clip.get("fade_out_us"):
                opacity *= limit(float((length - phase) / clip["fade_out_us"]))
            effects = list(self.effects(clip, when, opacity))
            asset = self.assets.get(clip.get("source_id"))
            image = None
            if clip.get("builtin") == "moon":
                image = backdrop(*self.size)
            elif asset and asset["kind"] == "image":
                image = self.load_image(asset["id"])
            elif asset and asset["kind"] == "video":
                image = videos[clip["id"]]
            if image is not None and opacity:
                layer, blend = transform_media(image, clip, self.size, us, value, opacity, effects)
                compose(frame, layer, blend)
            if clip.get("caption"):
                self.caption(frame, clip, us, opacity, layers[clip["id"]])
            for effect, strength in effects:
                kind = effect["type"]
                if kind in MEDIA_EFFECTS | {"cut"}:
                    continue
                bands = [self.analysis.amount({"source": source}, when) for source in band_sources] if self.analysis else [0.] * 3
                identifier = sum(ord(ch) for ch in clip.get("split_origin_id", clip["id"]))
                apply_effect(frame, effect, strength, float(phase / SECOND), phase, length, seed + identifier, bands)
        self.last_signature = signature
        self.last_image = frame.convert("RGB")
        self.last_yuv = None
        return self.last_image

    def caption(self, frame, clip, us, opacity, lane):
        caption = clip["caption"]
        style = self.styles.get(caption.get("style_id")) or next(iter(self.styles.values()), {
            "size": 48, "y": .83, "fill": "#f0d8f9", "outline": "#1e1928", "accent": "#e7c2ff",
        })
        w, h = frame.size
        size = max(9, round(style["size"] * h / 1080 * eased(clip, "scale", us)))
        typeface = font(size)
        overlay = Image.new("RGBA", frame.size)
        draw = ImageDraw.Draw(overlay)
        x = w * eased(clip, "x", us)
        lane = caption.get("lane") if caption.get("lane") is not None else lane
        y = h * (style["y"] + eased(clip, "y", us) - .5) - size * lane * 2.6
        fill = caption.get("color") or {"男聲": "#cbe4fb", "和聲": "#d0f6e8"}.get(caption.get("singer"), style["fill"])
        lines = caption["text"].split("\n")
        elapsed = us - content_start(clip)
        words = caption["words"]
        mode = caption.get("karaoke", "fill")
        stroke = max(1, round(size * .075))
        animation_window = caption.get("animation_start_us"), caption.get("animation_end_us")
        if all(t is not None for t in animation_window) and animation_window[0] <= us < animation_window[1]:
            t = (us - animation_window[0]) / max(1, animation_window[1] - animation_window[0])
            if caption.get("animation") == "fade":
                opacity *= float(t)
            elif caption.get("animation") == "lift":
                y += size * (1 - float(t))
        if words and mode == "typewriter":
            lines = "".join(word["text"] for word in words if word["start_us"] <= elapsed).split("\n")
        for idx, line in enumerate(lines):
            baseline = y + (idx - (len(lines) - 1) / 2) * size * 1.24
            draw.text((x, baseline), line, font=typeface, anchor="mm", fill=RGBA(fill, opacity),
                      stroke_width=stroke, stroke_fill=RGBA(style["outline"], opacity))
        if words and mode in ("fill", "sweep") and len(lines) == 1:
            full_width = typeface.getlength(caption["text"])
            width = 0
            prefix = ""
            for word in words:
                if elapsed < word["start_us"]:
                    break
                lead = typeface.getlength(prefix)
                prefix += word["text"]
                tail = typeface.getlength(prefix)
                width = tail
                if mode == "sweep" and word["end_us"] > word["start_us"] and elapsed < word["end_us"]:
                    width = lead + (tail-lead)*float((elapsed-word["start_us"])/(word["end_us"]-word["start_us"]))
                    break
            if width > 0:
                light = Image.new("RGBA", frame.size)
                ImageDraw.Draw(light).text((x, y), caption["text"], font=typeface, anchor="mm",
                                           fill=RGBA(style["accent"], opacity))
                left, right = max(0, round(x-full_width/2)), min(w, round(x-full_width/2+width))
                if right > left:
                    overlay.alpha_composite(light.crop((left,0,right,h)), (left,0))
        shift = max(0, len(lines) - 1) * .60
        if caption.get("translation"):
            draw.text((x, y + size * (.95 + shift)), caption["translation"],
                      font=font(max(9, round(size * .55))), anchor="mm", fill=RGBA("#e1d7ef", opacity),
                      stroke_width=1, stroke_fill=RGBA(style["outline"], opacity))
        if caption.get("ruby"):
            draw.text((x, y - size * (.88 + shift)), caption["ruby"],
                      font=font(max(9, round(size * .43))), anchor="mm", fill=RGBA(style["accent"], opacity))
        angle = eased(clip, "rotation", us)
        if angle:
            overlay = overlay.rotate(-angle, Image.Resampling.BICUBIC, center=(x, y))
        frame.alpha_composite(overlay)

    def yuv_at(self, when: Fraction) -> bytes:
        image = self.image_at(when)
        if self.last_yuv is None:
            self.last_yuv = to_yuv420(image)
        return self.last_yuv
