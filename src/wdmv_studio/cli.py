import argparse
import json
import os
import sys
from subprocess import CalledProcessError
from zipfile import BadZipFile
from pathlib import Path

from .studio import StudioDocument, subtitles


def main() -> int:
    if os.name == "nt":
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(prog="wdmv", description="WhiteDragon MV Studio")
    commands = parser.add_subparsers(dest="command", required=True)
    studio = commands.add_parser("studio", help="Open an editable project in the Studio workbench")
    studio.add_argument("project", type=Path, nargs="?", help="Existing project or a path for an empty project")
    movie = commands.add_parser("render-studio", help="Render a Studio project")
    movie.add_argument("project", type=Path)
    movie.add_argument("output", type=Path)
    movie.add_argument("--start-us", type=int, default=0)
    movie.add_argument("--end-us", type=int)
    subs = commands.add_parser("subtitles", help="Export Studio captions as SRT")
    subs.add_argument("project", type=Path)
    subs.add_argument("output", type=Path)
    stems = commands.add_parser("stems", help="Separate vocals and accompaniment locally")
    stems.add_argument("input", type=Path)
    stems.add_argument("output_directory", type=Path)
    stems.add_argument("--weights", type=Path)
    stems.add_argument("--start-us", type=int, default=0)
    stems.add_argument("--end-us", type=int)
    for name in ("pack", "unpack"):
        bundle = commands.add_parser(name, help=f"{name.capitalize()} a portable Studio project")
        bundle.add_argument("source", type=Path)
        bundle.add_argument("output", type=Path)
    frame = commands.add_parser("frame", help="Export one composited PNG")
    frame.add_argument("project", type=Path)
    frame.add_argument("output", type=Path)
    frame.add_argument("--time-us", type=int, default=0)
    audio = commands.add_parser("mix", help="Export the project mix as WAV")
    audio.add_argument("project", type=Path)
    audio.add_argument("output", type=Path)
    audio.add_argument("--start-us", type=int, default=0)
    audio.add_argument("--end-us", type=int)
    args = parser.parse_args()
    try:
        if args.command == "studio":
            from .studio_window import launch_workbench

            return launch_workbench(args.project)
        elif args.command == "render-studio":
            from .studio_export import render_studio

            print(json.dumps(render_studio(StudioDocument.load(args.project), args.output,
                                          args.start_us, args.end_us), indent=2))
        elif args.command in ("pack", "unpack"):
            from .portable import pack_project, unpack_project

            if args.command == "pack":
                pack_project(StudioDocument.load(args.source), args.output)
                print(args.output)
            else:
                print(unpack_project(args.source, args.output))
        elif args.command in ("frame", "mix"):
            from .studio_export import export_audio, export_frame

            project = StudioDocument.load(args.project)
            if args.command == "frame":
                export_frame(project, args.output, args.time_us)
            else:
                clipped = export_audio(project, args.output, args.start_us, args.end_us)
                print(json.dumps({"clipped_samples": clipped}))
        elif args.command == "stems":
            from .stems import split_file

            def progress(done, total):
                print(f"分離 {done}/{total}", file=sys.stderr, flush=True)

            result = split_file(args.input, args.output_directory, weights=args.weights,
                                start_us=args.start_us, end_us=args.end_us, progress=progress)
            print(json.dumps(result, ensure_ascii=False, indent=2))
        elif args.command == "subtitles":
            if args.output.suffix.lower() != ".srt":
                raise ValueError("請選擇 .srt 輸出")
            text = subtitles(StudioDocument.load(args.project))
            with args.output.open("x", encoding="utf-8") as handle:
                handle.write(text)
    except CalledProcessError as exc:
        stderr = (exc.stderr or b"").decode("utf-8", errors="replace").strip()
        parser.exit(1, f"wdmv: 媒體處理失敗。{stderr[-500:]}\n")
    except (ImportError, OSError, RuntimeError, ValueError, KeyError, TypeError, BadZipFile) as exc:
        parser.exit(1, f"wdmv: {exc}\n")
    return 0
