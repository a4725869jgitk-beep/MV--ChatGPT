"""Read decoded video in presentation order, including variable frame rates."""

from bisect import bisect_right
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
import subprocess

from PIL import Image

from .media import MEDIA_CREATION_FLAGS, ffmpeg, probe

VIDEO_FORMATS = "mov,mp4,m4a,matroska,webm,avi,mpegts"
PROBE_TIMEOUT = 360
FAR_SEEK = 120


@dataclass(frozen=True)
class VideoIndex:
    width: int
    height: int
    time_base: Fraction
    pts: tuple[int, ...]
    keys: tuple[int, ...]

    @classmethod
    def load(cls, path: Path) -> "VideoIndex":
        result = probe(path, "-format_whitelist", VIDEO_FORMATS, "-select_streams", "v:0",
                       "-show_streams", "-show_frames", "-show_entries",
                       "stream=width,height,time_base:frame=best_effort_timestamp,key_frame")
        streams = result.get("streams", [])
        if not streams:
            raise ValueError(f"找不到影片軌。{path.name}")
        stream = streams[0]
        width, height = int(stream["width"]), int(stream["height"])
        if min(width, height) < 1 or width * height > 33_554_432:
            raise ValueError(f"影片圖幅超出支援範圍。{path.name}")
        frames = result.get("frames", [])
        pts = tuple(int(frame["best_effort_timestamp"]) for frame in frames)
        if not pts or any(a >= b for a, b in zip(pts, pts[1:])):
            raise ValueError(f"影片時間戳不連續或重複。{path.name}")
        keys = tuple(i for i, frame in enumerate(frames) if frame["key_frame"] or i == 0)
        return cls(width, height, Fraction(stream["time_base"]), pts, keys)


class VideoReader:
    def __init__(self, source: Path, index: VideoIndex, size: tuple[int, int]):
        self.source = source
        self.index = index
        ratio = min(1, max(size[0] / index.width, size[1] / index.height))
        self.size = (max(1, round(index.width * ratio)), max(1, round(index.height * ratio)))
        self.byte_count = self.size[0] * self.size[1] * 3
        self.proc = None
        self.cursor = -1
        self.image = None

    def close(self) -> None:
        if self.proc is not None:
            if self.proc.poll() is None:
                self.proc.terminate()
            self.proc.stdout.close()
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
            self.proc = None

    def start(self, target: int, seek: bool) -> None:
        self.close()
        self.image = None
        index = self.index
        ts = index.pts[target]
        seek_flags = []
        if seek:
            at = bisect_right(index.keys, target) - 1
            # Seek to an earlier key frame so that the requested PTS is still decoded.
            prior = index.pts[index.keys[max(0, at - 1)]]
            if prior > index.pts[0]:
                seconds = max(0, float(prior * index.time_base) - .010)
                seek_flags = ["-seek_timestamp", "1", "-ss", f"{seconds:.9f}"]
        w, h = self.size
        filters = f"trim=start_pts={ts},scale={w}:{h}:flags=bicubic"
        self.proc = subprocess.Popen(
            [*ffmpeg(), "-threads", "2", "-copyts", "-noautorotate", *seek_flags,
             "-protocol_whitelist", "file,pipe", "-format_whitelist", VIDEO_FORMATS,
             "-i", str(self.source), "-map", "0:v:0", "-an", "-sn", "-dn",
             "-filter_threads", "2", "-vf", filters, "-fps_mode", "passthrough",
             "-pix_fmt", "rgb24", "-threads:v", "1", "-f", "rawvideo", "pipe:1"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=MEDIA_CREATION_FLAGS,
        )
        self.cursor = target - 1

    def frame(self, when: Fraction) -> Image.Image:
        index = self.index
        needle = index.pts[0] + max(0, when) / index.time_base
        frame = max(0, bisect_right(index.pts, needle) - 1)
        if self.cursor == frame and self.image is not None:
            return self.image
        restart = self.proc is None or frame < self.cursor or frame > self.cursor + FAR_SEEK
        if restart:
            self.start(frame, seek=True)
        while self.cursor < frame:
            payload = self.proc.stdout.read(self.byte_count)
            if len(payload) != self.byte_count and restart:
                self.start(frame, seek=False)
                restart = False
                continue
            if len(payload) != self.byte_count:
                self.close()
                raise ValueError(f"影片第 {frame + 1} 格解碼失敗。{self.source.name}")
            self.cursor += 1
        self.image = Image.frombytes("RGB", self.size, payload).convert("RGBA")
        return self.image
