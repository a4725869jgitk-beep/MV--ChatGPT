from fractions import Fraction
import os
from pathlib import Path
import subprocess
import tempfile
import time

from .media import MEDIA_CREATION_FLAGS, ffmpeg, output_streams
from .studio import StudioDocument
from .studio_analysis import AudioAnalysis
from .studio_mix import mix_audio
from .studio_render import RENDER_EFFECTS, StudioRenderer
from .timebase import RATE, SECOND, ExportRange

CORE_CODECS = {".mp4": "h264", ".webm": "vp9"}


def encode(project: StudioDocument, selection: ExportRange, audio: Path, target: Path,
           stderr_path: Path, *, analysis: AudioAnalysis | None,
           bitrate_kbps: int | None = None, audio_kbps: int | None = None,
           progress=None) -> None:
    if target.suffix == ".mp4":
        rate = ["-crf", "19"] if bitrate_kbps is None else ["-b:v", f"{bitrate_kbps}k"]
        codecs = ["-c:v", "libx264", "-preset", "ultrafast", *rate, "-threads:v", "4",
                  "-c:a", "aac", "-b:a", f"{audio_kbps or 160}k", "-video_track_timescale",
                  str(project.fps.numerator), "-use_editlist", "1", "-movflags", "+faststart"]
    else:
        rate = ["-crf", "28", "-b:v", "0"] if bitrate_kbps is None else ["-b:v", f"{bitrate_kbps}k"]
        codecs = ["-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "6",
                  "-row-mt", "1", "-threads:v", "4", *rate,
                  "-c:a", "libopus", "-b:a", f"{audio_kbps or 128}k"]
    command = [
        *ffmpeg(), "-f", "rawvideo", "-pixel_format", "yuv420p", "-video_size",
        f"{project.width}x{project.height}", "-framerate", str(project.fps), "-i", "pipe:0",
        "-protocol_whitelist", "file,pipe", "-i", str(audio), "-map", "0:v:0", "-map", "1:a:0",
        "-fps_mode", "passthrough", "-color_range", "tv", "-colorspace", "bt709",
        "-color_primaries", "bt709", "-color_trc", "iec61966-2-1",
        "-avoid_negative_ts", "disabled", *codecs, str(target),
    ]
    renderer = StudioRenderer(project, analysis=analysis)
    broken_pipe = False
    with stderr_path.open("wb") as log, subprocess.Popen(
        command, stdin=subprocess.PIPE, stderr=log, creationflags=MEDIA_CREATION_FLAGS,
    ) as process:
        assert process.stdin is not None
        try:
            when = selection.origin
            step = selection.step
            for frame in range(selection.frame_count):
                if progress is not None and (frame % 12 == 0 or frame == selection.frame_count - 1):
                    progress(frame, selection.frame_count)
                process.stdin.write(renderer.yuv_at(when))
                when += step
            process.stdin.close()
            process.wait(timeout=180)
        except BrokenPipeError:
            broken_pipe = True
            process.wait(timeout=15)
        except BaseException:
            process.kill()
            process.wait()
            raise
        finally:
            renderer.close()
    if broken_pipe or process.returncode:
        detail = stderr_path.read_text(encoding="utf-8", errors="replace").strip()
        raise RuntimeError(f"FFmpeg encoding failed ({process.returncode}): {detail}")


def output_path(output: Path) -> Path:
    target = output.parent.resolve(strict=True) / output.name
    if os.path.lexists(target):
        raise FileExistsError(f"已有同名成品。{target.name}")
    return target


def publish(candidate: Path, target: Path) -> None:
    try:
        os.link(candidate, target)
    except OSError:
        if os.name != "nt" or os.path.lexists(target):
            raise
        os.rename(candidate, target)


def validate_studio_output(studio, selection, candidate, checkpoint=None):
    video, audio, container = output_streams(candidate)
    if (video["width"], video["height"]) != (studio.width, studio.height) or (
        int(audio["sample_rate"]), audio["channels"]
    ) != (RATE, 2):
        raise ValueError("成片未符合輸出設定")
    expected = selection.frame_count * selection.step
    if abs(Fraction(container["duration"]) - expected) > max(
        selection.step, Fraction(1024, RATE)
    ) + Fraction(1, 1000):
        raise ValueError("成片時間與選區不符")
    if candidate.suffix == ".mp4" and Fraction(video["avg_frame_rate"]) != studio.fps:
        raise ValueError("MP4 影格率與專案設定不符")
    command = [*ffmpeg(), "-threads", "4", "-protocol_whitelist", "file,pipe", "-i", str(candidate),
               "-map", "0:v:0", "-map", "0:a:0", "-fps_mode", "passthrough",
               "-progress", "pipe:1", "-nostats", "-f", "null", "-"]
    deadline = time.monotonic() + 900
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          creationflags=MEDIA_CREATION_FLAGS) as process:
        try:
            while True:
                if checkpoint is not None:
                    checkpoint()
                try:
                    stdout, stderr = process.communicate(timeout=0.5)
                    break
                except subprocess.TimeoutExpired:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("輸出檔解碼驗證逾時")
        except BaseException:
            process.kill()
            process.communicate()
            raise
    if process.returncode:
        raise ValueError("成片無法完整解碼。"+stderr.decode("utf-8", errors="replace").strip())
    frames = [int(line.split(b"=", 1)[1]) for line in stdout.splitlines() if line.startswith(b"frame=")]
    if not frames or frames[-1] != selection.frame_count:
        raise ValueError("成片影格數與選區不符")
    return container


def render_studio(studio: StudioDocument, output: Path, start_us=0, end_us=None, *,
                  progress=None, checkpoint=None) -> dict:
    def report(phase, done=0, total=0):
        if checkpoint is not None:
            checkpoint()
        if progress is not None:
            progress(phase, done, total)

    target = output_path(output)
    profile = studio.data["export"]
    export_fps = {"num": profile.get("fps_num", studio.fps.numerator),
                  "den": profile.get("fps_den", studio.fps.denominator)}
    studio = StudioDocument(studio.path, {**studio.data, "fps": export_fps})
    studio.validate()
    selection = studio.selection(start_us, end_us)
    if target.suffix not in CORE_CODECS:
        raise ValueError("請選擇 .mp4 或 .webm")
    if studio.width % 2 or studio.height % 2 or max(studio.width, studio.height) > 3840 or (
        studio.width * studio.height > 3840 * 2160
    ):
        raise ValueError("影片輸出需要偶數尺寸，圖幅上限為 3840×2160 像素總量")
    if profile.get("codec") != CORE_CODECS[target.suffix]:
        raise ValueError("目前 MP4 使用 H.264，WebM 使用 VP9")
    bitrate = profile.get("bitrate_kbps")
    audio_bitrate = profile.get("audio_kbps")
    if bitrate is not None and (type(bitrate) is not int or not 100 <= bitrate <= 200_000):
        raise ValueError("影片位元率超出支援範圍")
    if audio_bitrate is not None and (type(audio_bitrate) is not int or not 32 <= audio_bitrate <= 512):
        raise ValueError("音訊位元率超出支援範圍")

    assets = {a["id"]: a for a in studio.data["assets"]}
    sources = {}
    for clip in studio.data["clips"]:
        asset = assets.get(clip.get("source_id"))
        if asset:
            path = studio.asset_path(asset)
            sources[path] = path.stat()
        for effect in clip["effects"]:
            if effect.get("enabled", True) and effect["type"] not in RENDER_EFFECTS:
                raise ValueError(f"桌面無法輸出特效 {effect['type']}")

    needs_analysis = any(
        e.get("enabled", True) and (e["type"] in {"spectrum", "linear", "ring", "bands"} or
                                   (e.get("driver") or {}).get("source", "none") != "none")
        for clip in studio.data["clips"] for e in clip["effects"]
    )
    with tempfile.TemporaryDirectory(prefix=".wdmv-studio-", dir=target.parent) as folder:
        scratch = Path(folder)
        mixed = scratch / "mix.wav"
        candidate = scratch / target.name
        report("混音")
        clipping = mix_audio(studio, selection, mixed, scratch, checkpoint=checkpoint)
        analysis = None
        if needs_analysis:
            report("分析音訊")
            analysis_source = mixed
            if selection.start_sample != 0 or selection.end_us < studio.duration_us:
                analysis_source = scratch / "timeline.wav"
                analysis_dir = scratch / "analysis"
                analysis_dir.mkdir()
                mix_audio(studio, studio.selection(), analysis_source, analysis_dir, checkpoint=checkpoint)
            analysis = AudioAnalysis.from_wave(analysis_source)
        encode(
            studio, selection, mixed, candidate, scratch / "encode.log", analysis=analysis,
            bitrate_kbps=bitrate, audio_kbps=audio_bitrate,
            progress=lambda done, total: report("渲染畫格", done, total),
        )
        report("驗證成品")
        container = validate_studio_output(studio, selection, candidate, checkpoint)
        for path, before in sources.items():
            after = path.stat()
            if (before.st_size, before.st_mtime_ns, before.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino):
                raise ValueError(f"輸出期間素材有變更。{path.name}")
        report("發布成品")
        publish(candidate, target)
    return {"frames": selection.frame_count, "fps": str(studio.fps), "clipped_samples": clipping,
            "duration": container["duration"], "width": studio.width, "height": studio.height}


def export_audio(studio, output, start_us=0, end_us=None, checkpoint=None):
    target = output_path(output)
    if target.suffix != ".wav":
        raise ValueError("純音訊輸出使用 .wav")
    with tempfile.TemporaryDirectory(prefix=".wdmv-audio-", dir=target.parent) as folder:
        scratch = Path(folder)
        result = scratch / "mix.wav"
        metrics = mix_audio(studio, studio.selection(start_us, end_us), result, scratch,
                            checkpoint=checkpoint, exact_end=True)
        if checkpoint:
            checkpoint()
        publish(result, target)
    return metrics


def export_frame(studio, output, time_us=0, checkpoint=None):
    target = output_path(output)
    if target.suffix != ".png" or not 0 <= time_us < studio.duration_us:
        raise ValueError("指定專案內的時間及 .png 路徑")
    with tempfile.TemporaryDirectory(prefix=".wdmv-image-", dir=target.parent) as folder:
        scratch = Path(folder)
        analysis = None
        if any(e.get("enabled", True) and (e["type"] in {"spectrum", "linear", "ring", "bands"} or
               (e.get("driver") or {}).get("source", "none") != "none")
               for clip in studio.data["clips"] for e in clip["effects"]):
            audio = scratch / "mix.wav"
            mix_audio(studio, studio.selection(), audio, scratch, checkpoint=checkpoint)
            analysis = AudioAnalysis.from_wave(audio)
        renderer = StudioRenderer(studio, analysis=analysis)
        candidate = scratch / "frame.png"
        try:
            renderer.image_at(Fraction(time_us, SECOND)).save(candidate)
        finally:
            renderer.close()
        if checkpoint:
            checkpoint()
        publish(candidate, target)
