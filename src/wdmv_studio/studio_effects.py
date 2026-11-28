"""Shared rules for the Studio's CPU preview and offline compositor."""

from functools import lru_cache
from math import exp, pi, sin
from random import Random

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageOps

from .studio_edit import content_length, content_start
from .timebase import SECOND

RENDER_EFFECTS = {
    "bloom", "halo", "rays", "lens", "soft", "pulse", "stars", "snow", "petals", "rain", "sparks",
    "spectrum", "linear", "ring", "bands", "zoom", "pan", "parallax", "shake", "vignette", "scanlines",
    "glitch", "film", "pixel", "grade", "fade", "cut", "cross", "reveal", "slide", "scatter",
}
MEDIA_EFFECTS = {"zoom", "pan", "parallax", "shake", "cross", "reveal", "slide", "scatter"}
STATIC_EFFECTS = {"halo", "bloom", "vignette", "scanlines", "soft", "cut", "grade", "pixel", "rays", "lens"}


def limit(value, low=0., high=1.):
    return min(high, max(low, value))


@lru_cache(maxsize=10)
def radial(size, x, y, radius, inverse=False):
    w, h = size
    scale = max(1, min(w, h) / 256)
    x0 = np.arange(round(w / scale), dtype="float32")[None, :] / (w / scale)
    y0 = np.arange(round(h / scale), dtype="float32")[:, None] / (h / scale)
    distance = np.sqrt(((x0 - x) * w / h)**2 + (y0 - y)**2) / radius
    alpha = np.minimum(1, np.maximum(0, (distance - .22) / .78))
    if not inverse:
        alpha = 1 - alpha
    return Image.fromarray(np.rint(alpha**2 * 255).astype("uint8")).resize(size, Image.Resampling.BILINEAR)


def tint(frame, color, mask, opacity=1):
    layer = Image.new("RGBA", frame.size, color)
    layer.putalpha(mask if opacity >= 1 else mask.point(lambda a: a * opacity))
    frame.alpha_composite(layer)


def compose(frame, layer, mode):
    if mode == "normal":
        frame.alpha_composite(layer)
        return
    rgb, base = layer.convert("RGB"), frame.convert("RGB")
    function = {"screen": ImageChops.screen, "multiply": ImageChops.multiply, "add": ImageChops.add}[mode]
    blended = function(base, rgb)
    blended.putalpha(layer.getchannel("A"))
    frame.alpha_composite(blended)


def transition(phase, length, amount=1.0):
    return 1 - amount * (1 - limit(float(phase / max(1, min(400_000, length / 2)))))


def apply_effect(frame, effect, strength, time, phase, duration, seed, bands):
    if strength <= 0:
        return
    w, h = frame.size
    params = effect.get("params", {})
    kind = effect["type"]
    color = params.get("color", "#e2cdff")
    if kind in {"halo", "bloom", "lens"}:
        opacity = min(strength, 1) * (.22 if kind == "bloom" else .36)
        tint(frame, color, radial(frame.size, .70, .265, .31), opacity)
        if kind == "lens":
            for x, y in ((.45, .6), (.32, .72), (.22, .83)):
                tint(frame, color, radial(frame.size, x, y, .07), opacity * .45)
        return
    if kind == "vignette":
        tint(frame, "#090711", radial(frame.size, .5, .5, max(1, w/h) * .65, True), limit(strength))
        return
    if kind in {"soft", "pixel", "grade", "pulse", "glitch"}:
        if kind == "soft":
            modified = frame.filter(ImageFilter.GaussianBlur(max(1, round(h * .005))))
        elif kind == "pixel":
            modified = frame.resize((max(8, w // 9), max(8, h // 9))).resize(frame.size, Image.Resampling.NEAREST)
        elif kind == "grade":
            modified = ImageEnhance.Color(frame).enhance(.4)
        elif kind == "pulse":
            modified = ImageEnhance.Brightness(frame).enhance(1 + .28 * sin(time*pi))
        else:
            rgb = frame.convert("RGB")
            r, g, b = rgb.split()
            dx = round(sin(time * 12) * w * .008)
            modified = Image.merge("RGB", (ImageChops.offset(r, dx, 0), g, ImageChops.offset(b, -dx, 0))).convert("RGBA")
        frame.paste(Image.blend(frame, modified, limit(strength)))
        return
    layer = Image.new("RGBA", frame.size)
    draw = ImageDraw.Draw(layer)
    alpha = round(255 * limit(strength))
    if kind in {"stars", "snow", "petals", "rain", "sparks", "film"}:
        rng = Random(seed + (int(time * 24) if kind == "film" else 0))
        count = int(limit(params.get("count", 70), 1, 450))
        speed = params.get("speed", 1)
        drop = {"stars": .011, "snow": .046, "petals": .076, "rain": .34, "sparks": -.12, "film": 0}[kind]
        for _ in range(count):
            a, b, r, f = [rng.random() for _ in range(4)]
            x = (a + sin(time*.73+b*2*pi)*.04) * w
            y = ((b + time * drop * speed) % 1) * h
            rad = max(1, h * (.001 + .004 * r)) * params.get("particle_size", 1)
            shade = f"{color}{round(alpha * (.16+.55*f)):02x}"
            if kind in {"rain", "sparks"}:
                draw.line((x, y, x - rad * 2, y - rad * 5), fill=shade, width=max(1, round(rad / 2)))
            elif kind == "petals":
                draw.polygon([(x-rad,y),(x,y-rad*.7),(x+rad,y),(x,y+rad*.7)],fill=shade)
            else:
                draw.ellipse((x-rad,y-rad,x+rad,y+rad),fill=shade)
    elif kind == "scanlines":
        for y in range(0, h, max(3, round(h/200))):
            draw.line((0,y,w,y),fill=(26,20,43,round(alpha*.25)))
    elif kind == "fade":
        remain = duration - phase
        ratio = min(1, float(min(phase, remain) / 700_000))
        draw.rectangle((0,0,w,h),fill=(11,10,23,round(alpha*(1-ratio))))
    elif kind in {"spectrum", "linear", "ring", "bands"}:
        values = [limit(value * 5) for value in bands]
        if kind == "ring":
            cx, cy = w/2, h/2
            for i in range(36):
                angle=i*pi/18
                start=h*.22
                end=start+h*.13*values[min(len(values)-1, i*len(values)//36)]
                draw.line((cx+start*sin(angle),cy+start*sin(angle+pi/2),cx+end*sin(angle),cy+end*sin(angle+pi/2)),
                          fill=f"{color}{alpha:02x}", width=max(1, w//450))
        else:
            for i, level in enumerate(values):
                x=(i+.5) * w / len(values)
                draw.line((x,h*.94,x,h*(.94-.19*level)),fill=f"{color}{alpha:02x}",width=max(1,round(w/(len(values)*3))))
    elif kind == "rays":
        x,y=w*.70,h*.265
        for i in range(1,11):
            angle=i*pi/5
            draw.line((x,y,x+h*.37*sin(angle),y+h*.37*sin(angle+pi/2)),
                      fill=f"{color}{round(alpha*.20):02x}",width=max(1,h//480))
    frame.alpha_composite(layer)


def transform_media(image, clip, size, at, value, opacity, effects):
    w,h = size
    blend = clip.get("blend", "normal")
    crop = clip.get("crop") or [0,0,0,0]
    iw,ih = image.size
    if any(crop):
        x0,y0,x1,y1 = round(iw*crop[0]),round(ih*crop[1]),round(iw*(1-crop[2])),round(ih*(1-crop[3]))
        image = image.crop((x0,y0,max(x0+1,x1),max(y0+1,y1)))
        iw,ih=image.size
    if clip.get("flip_x"):
        image = ImageOps.mirror(image)
    if clip.get("flip_y"):
        image = ImageOps.flip(image)
    fit = max if clip.get("fit") == "cover" else min
    scale = fit(w/iw,h/ih) * value("scale")
    x,y = value("x"),value("y")
    phase = at - content_start(clip)
    length = content_length(clip)
    for effect, amount in effects:
        kind = effect["type"]
        if kind == "zoom":
            scale *= 1 + float(phase/length)*.15*amount
        elif kind in {"pan", "parallax"}:
            x += (float(phase/length)-.5)*.16*amount
        elif kind == "shake":
            x += sin(float(phase/SECOND)*29)*.012*amount
            y += sin(float(phase/SECOND)*34)*.009*amount
        elif kind in {"cross","reveal","slide","scatter"}:
            p=transition(phase,length,limit(amount))
            if kind=="slide":
                x += 1-p
            elif kind=="cross":
                opacity *= p
            elif kind=="reveal":
                mask=Image.new("L",image.size)
                ImageDraw.Draw(mask).rectangle((0,0,round(iw*p),ih),fill=255)
                if p>=1:
                    mask=None
                if mask is not None:
                    image=image.copy()
                    image.putalpha(ImageChops.multiply(image.getchannel("A"),mask))
            else:
                opacity*=p*p
    dw,dh=max(1,round(iw*scale)),max(1,round(ih*scale))
    # Clip oversized transformations to a bounded surface before compositing.
    if dw * dh > 36_000_000:
        raise ValueError("素材縮放後超出可合成的圖幅")
    image = image.resize((dw,dh),Image.Resampling.BICUBIC)
    shape = clip.get("mask", "none")
    if shape != "none":
        mask=Image.new("L",image.size)
        pen=ImageDraw.Draw(mask)
        area=(0,0,dw-1,dh-1)
        if shape=="ellipse":
            pen.ellipse(area,fill=255)
        else:
            pen.rounded_rectangle(area,round(min(dw,dh)*.12),fill=255)
        feather=clip.get("feather",0)
        if feather:
            mask=mask.filter(ImageFilter.GaussianBlur(min(dw,dh)*feather))
        image.putalpha(ImageChops.multiply(image.getchannel("A"),mask))
    if opacity < 1:
        image.putalpha(image.getchannel("A").point(lambda a: round(a * opacity)))
    if value("rotation"):
        image=image.rotate(-value("rotation"),Image.Resampling.BICUBIC,expand=True)
    overlay=Image.new("RGBA",size)
    overlay.alpha_composite(image,(round(w*x-image.width/2),round(h*y-image.height/2)))
    return overlay,blend
