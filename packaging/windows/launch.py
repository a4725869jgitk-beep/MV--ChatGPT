"""Startup for the portable Windows edition."""

from contextlib import redirect_stderr, redirect_stdout
import ctypes
from ctypes import wintypes
from datetime import datetime
import faulthandler
import os
from pathlib import Path
import sys
from tempfile import gettempdir
import traceback


APP_FOLDER = "WhiteDragonMVStudio"
PACKAGE = Path(__file__).resolve().parents[1]


def user_folder() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / APP_FOLDER


def configure() -> None:
    os.environ["WDMV_BUNDLED_TOOLS_DIR"] = str(PACKAGE / "bin")
    # Load the optional CPU dependencies behind the libraries shipped with Studio.
    stems = user_folder() / "stems-cp313"
    if (stems / ".ready").is_file():
        sys.path.append(str(stems))


def signal_window_ready(name: str) -> None:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenEventW.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
    kernel.OpenEventW.restype = wintypes.HANDLE
    kernel.SetEvent.argtypes = (wintypes.HANDLE,)
    kernel.SetEvent.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL
    event = kernel.OpenEventW(0x0002, False, name)  # EVENT_MODIFY_STATE
    if not event:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if not kernel.SetEvent(event):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel.CloseHandle(event)


def run(args: list[str], log=None) -> int:
    configure()
    if args[:1] == ["--cli"]:
        from wdmv_studio.cli import main

        sys.argv[1:] = args[1:]
        return main()
    startup_event = os.environ.pop("WDMV_STARTUP_EVENT", None)
    safe_startup = args[:1] == ["--safe-startup"]
    if safe_startup:
        args = args[1:]
        print("使用簡化介面啟動。")
    if len(args) > 1:
        raise ValueError("請指定一個 .wdmv 專案。")
    if sys.platform == "win32":
        plugins = PACKAGE / "runtime" / "Lib" / "site-packages" / "PySide6" / "plugins"
        platforms = plugins / "platforms"
        if not (platforms / "qwindows.dll").is_file():
            raise FileNotFoundError("缺少 Windows 介面元件 qwindows.dll。請完整解壓縮 ZIP。")
        os.environ["QT_PLUGIN_PATH"] = str(plugins)
        os.environ["QT_QPA_PLATFORM_PLUGIN_PATH"] = str(platforms)
        os.environ["QT_QPA_PLATFORM"] = "windows"
        set_app_id = ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID
        set_app_id(ctypes.c_wchar_p("WhiteDragon.MVStudio"))
    print("正在載入 Qt 與工作台元件。")
    from PySide6.QtCore import qInstallMessageHandler

    def report_qt_message(_kind, _context, message):
        print(f"[Qt] {message}", file=log, flush=True)

    previous_handler = qInstallMessageHandler(report_qt_message) if log is not None else None

    def window_ready(_app, view):
        pixmap = view.canvas.pixmap()
        visible = view.isVisible() and pixmap is not None and not pixmap.isNull()
        if visible:
            print("工作台視窗已顯示。")
            if startup_event and sys.platform == "win32":
                try:
                    signal_window_ready(startup_event)
                except OSError:
                    traceback.print_exc()
        else:
            print("工作台未完成顯示第一個畫面。")

    try:
        from wdmv_studio.studio_window import launch_workbench

        print("正在建立工作台視窗。")
        return launch_workbench(Path(args[0]) if args else None, on_ready=window_ready,
                                safe_startup=safe_startup)
    finally:
        if log is not None:
            qInstallMessageHandler(previous_handler)


def open_startup_log(filename):
    for root in (user_folder(), Path(gettempdir()) / APP_FOLDER):
        folder = root / "logs"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            return (folder / filename).open("w", encoding="utf-8", buffering=1)
        except OSError as error:
            last_error = error
    raise last_error


def main() -> int:
    args = sys.argv[1:]
    if args[:1] == ["--cli"]:
        return run(args)
    filename = "startup-safe.log" if args[:1] == ["--safe-startup"] else "startup.log"
    try:
        output = open_startup_log(filename)
    except OSError:
        traceback.print_exc()
        return 1
    with output, redirect_stdout(output), redirect_stderr(output):
        try:
            faulthandler.enable(file=output)
            started = datetime.now().astimezone().isoformat(timespec="seconds")
            print(f"{started} WhiteDragon MV Studio 啟動中。Python {sys.version.split()[0]}")
            return run(args, log=output)
        except Exception:
            traceback.print_exc()
            return 1
        finally:
            faulthandler.disable()


if __name__ == "__main__":
    raise SystemExit(main())
