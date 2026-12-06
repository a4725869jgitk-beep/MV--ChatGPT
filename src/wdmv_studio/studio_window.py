from copy import deepcopy
from fractions import Fraction
import os
from pathlib import Path
import re
import sys
from threading import Event
from uuid import uuid4
import tempfile
import wave

import numpy as np
from PySide6.QtCore import (
    QEventLoop, QObject, QRunnable, QSettings, QSignalBlocker, QStandardPaths, Qt, QThreadPool, QTimer, Signal,
)
from PySide6.QtGui import QIcon, QImage, QKeySequence, QPixmap
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QComboBox, QDockWidget, QDoubleSpinBox, QFileDialog,
    QFormLayout, QFrame, QGridLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMainWindow, QMenu, QMenuBar, QMessageBox, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSlider, QStackedWidget,
    QTabWidget, QToolBar, QVBoxLayout, QWidget,
)

from .native_audio import NativeAudio
from .portable import import_media, link_shot, pack_project, save_new_project
from .studio_analysis import AudioAnalysis
from .studio_controls import VolumeEditor, WORKBENCH_STYLE, step_buttons
from .studio_edit import (
    accepts_asset, asset_uses, clip_source, content_length, content_start, delete_clip, move_clip, place_asset,
    remove_asset, resize_clip, split_clip,
)
from .studio_effects import MEDIA_EFFECTS
from .studio_export import CORE_CODECS, export_audio, export_frame, render_studio
from .stem_project import LISTEN_MODES, add_split, listen_document, source_for_clip
from .stem_model import PORTABLE_STEMS
from .stems import default_weights, split_file
from .studio import MAX_DURATION, StudioDocument, TRACK_NAMES, ensure_audio_tracks, stamp
from .studio_library import StudioLibrary
from .studio_mix import mix_audio
from .studio_presets import EFFECT_NAMES, SUBTITLE_PRESETS, TEMPLATES, Template, set_default_style, template_project
from .studio_render import StudioRenderer
from .studio_timeline import StudioTimeline
from .timebase import RATE, SECOND, ceil_fraction


TRANSFORM_FIELDS = {
    "x": ("X", -2, 3), "y": ("Y", -2, 3), "scale": ("縮放", .05, 8),
    "rotation": ("旋轉", -360, 360), "opacity": ("透明度", 0, 1),
}
PROJECT_FILTER = "WhiteDragon MV 專案 (*.wdmv)"
ASSET_ACTIONS = (
    ("insert", "插入", "Ctrl+Shift+I", "在游標處插入，後移所有可編輯軌道的片段"),
    ("overwrite", "覆蓋", "Ctrl+Shift+O", "以素材覆蓋目標軌道的重疊區間"),
    ("append", "附加到專案末尾", "Ctrl+Shift+E", "接在專案最後一個片段或分鏡後"),
    ("new", "加入新軌道", "", "在游標處加入適合此素材的軌道"),
    ("target", "僅目標軌道插入", "", "在游標處插入，只後移目標軌道的片段"),
)


def first_visible_us(start: int, end: int, fps: Fraction) -> int:
    frame = ceil_fraction(Fraction(start, SECOND) * fps)
    when = ceil_fraction(frame * SECOND / fps)
    return when if when < end else start


class MixSignals(QObject):
    ready = Signal(object, object, int)
    error = Signal(str)


class PreviewMix(QRunnable):
    def __init__(self, document, revision, choice=None):
        super().__init__()
        self.document = listen_document(document, choice)
        self.revision = revision
        self.signals = MixSignals()

    def run(self):
        try:
            if self.document.duration_us > 10 * 60 * SECOND:
                raise ValueError("目前桌面監聽可預備 10 分鐘內的作品")
            with tempfile.TemporaryDirectory() as location:
                root = Path(location)
                result = root / "mix.wav"
                mix_audio(self.document, self.document.selection(), result, root)
                with wave.open(str(result), "rb") as wav:
                    pcm = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2").reshape(-1, 2)
                analysis = AudioAnalysis.from_wave(result)
            self.signals.ready.emit(pcm, analysis, self.revision)
        except Exception as error:
            self.signals.error.emit(str(error))


class StemSignals(QObject):
    progress = Signal(str, int, int)
    ready = Signal(object)
    error = Signal(str)


class BackgroundSplit(QRunnable):
    def __init__(self, clip_id, source, folder, weights):
        super().__init__()
        self.clip_id = clip_id
        self.source = source
        self.folder = folder
        self.weights = weights
        self.cancelled = Event()
        self.signals = StemSignals()

    def run(self):
        stages = ("讀取來源音訊", "載入分離模型", "核對並寫入音軌")

        def progress(stage, _total):
            self.signals.progress.emit(stages[stage], 0, 0)

        def chunk_progress(phase, done, total):
            stage = "分離人聲" if phase == 1 else "整理伴奏"
            self.signals.progress.emit(stage, done, total)

        try:
            result = split_file(self.source, self.folder, weights=self.weights, progress=progress,
                                chunk_progress=chunk_progress, cancelled=self.cancelled)
        except Exception as error:
            self.signals.error.emit(str(error))
        else:
            self.signals.ready.emit(result)


class WorkSignals(QObject):
    ready = Signal(object)
    error = Signal(str)
    progress = Signal(str)


class StudioTask(QRunnable):
    def __init__(self, function):
        super().__init__()
        self.function = function
        self.signals = WorkSignals()
        self.cancelled = Event()

    def checkpoint(self):
        if self.cancelled.is_set():
            raise RuntimeError("已取消輸出")

    def run(self):
        try:
            self.checkpoint()
            result = self.function(self)
        except Exception as error:
            self.signals.error.emit(str(error))
        else:
            self.signals.ready.emit(result)


class Workbench(QMainWindow):
    def __init__(self, document: StudioDocument | None, workspace: Path, *, safe_startup=False):
        super().__init__()
        self.workspace = workspace.resolve(strict=True)
        self.settings = QSettings(QSettings.IniFormat, QSettings.UserScope, "WhiteDragonMVStudio", "settings")
        self.set_project(document)
        self.current_us = 0
        self.audio = None
        self.pending_mix = None
        self.pending_split = None
        self.stem_weights = default_weights()
        self.revision = 0
        self.selected = None
        self.closed = False
        self.saving = False
        self.pending_import = None
        self.pending_export = None
        self.exports = []
        self.previous_edits = []
        self.next_edits = []
        self.analysis = None
        self.resize(1260, 790)
        font = self.font()
        if 0 < font.pointSizeF() < 10:
            font.setPointSize(10)
            self.setFont(font)
        if not safe_startup:
            self.setStyleSheet(WORKBENCH_STYLE)
        command_area = QWidget()
        command_area.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        command_rows = QVBoxLayout(command_area)
        command_rows.setContentsMargins(0, 0, 0, 0)
        command_rows.setSpacing(0)
        project_bar = QFrame()
        project_bar.setObjectName("projectCommands")
        commands = QHBoxLayout(project_bar)
        commands.setContentsMargins(10, 5, 10, 5)
        commands.setSpacing(7)
        command_rows.addWidget(project_bar)
        toolbar = QToolBar("專案操作", self)
        toolbar.setObjectName("projectToolbar")
        toolbar.setMovable(False)
        toolbar.setFloatable(False)
        toolbar.addWidget(command_area)
        self.addToolBar(Qt.TopToolBarArea, toolbar)
        main_menu = QMenuBar(project_bar)
        main_menu.setNativeMenuBar(False)
        main_menu.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
        commands.addWidget(main_menu)
        commands.addSpacing(7)
        self.file_menu = main_menu.addMenu("檔案")
        for label, shortcut, operation in (
            ("新增專案", QKeySequence.New, lambda: self.switch_project(None)),
            ("開啟專案…", QKeySequence.Open, self.open_project),
            ("儲存專案", QKeySequence.Save, self.save_document),
        ):
            action = self.file_menu.addAction(label, operation)
            action.setShortcut(QKeySequence(shortcut))
        self.import_button = self.command_button("匯入素材", lambda: self.start_import(), "primary")
        self.import_button.setToolTip("將圖片、影片或音訊放到游標所在的時間軸")
        commands.addWidget(self.import_button)
        self.save = self.command_button("儲存專案", self.save_document)
        self.save.setToolTip("儲存 .wdmv 專案（Ctrl+S）")
        commands.addWidget(self.save)
        self.undo = self.command_button("復原", lambda: self.restore(self.previous_edits, self.next_edits))
        self.redo = self.command_button("重做", lambda: self.restore(self.next_edits, self.previous_edits))
        self.undo.setToolTip("復原上一次編輯（Ctrl+Z）")
        self.redo.setToolTip("重做上一次復原")
        for button in (self.undo, self.redo):
            commands.addWidget(button)
        commands.addSpacing(7)
        self.autosave = QCheckBox("自動儲存")
        self.autosave.setChecked(True)
        self.autosave.setEnabled(not self.untitled)
        self.autosave.setToolTip("選定專案儲存位置後可自動寫入草稿")
        commands.addWidget(self.autosave)
        commands.addStretch()
        self.cancel_output = self.command_button("取消輸出", self.cancel_export, "danger")
        self.cancel_output.setToolTip("停止目前正在進行的輸出")
        self.cancel_output.setEnabled(False)
        commands.addWidget(self.cancel_output)
        commands.addWidget(self.command_button("輸出成品", self.enqueue_export, "primary"))
        edit_menu = main_menu.addMenu("編輯")
        self.undo_action = edit_menu.addAction("復原", self.undo.click)
        self.undo_action.setShortcut(QKeySequence(QKeySequence.Undo))
        self.redo_action = edit_menu.addAction("重做", self.redo.click)
        self.redo_action.setShortcut(QKeySequence(QKeySequence.Redo))
        section_bar = QFrame()
        section_bar.setObjectName("sectionPicker")
        section_buttons = QHBoxLayout(section_bar)
        section_buttons.setContentsMargins(10, 4, 10, 5)
        section_buttons.setSpacing(7)
        command_rows.addWidget(section_bar)

        self.draft_timer = QTimer(self)
        self.draft_timer.setSingleShot(True)
        self.draft_timer.timeout.connect(self.write_draft)
        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(4)
        self.setCentralWidget(central)
        self.canvas = QLabel()
        self.canvas.setMinimumSize(320, 180)
        self.canvas.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.canvas.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.canvas, 1)
        controls = QHBoxLayout()
        controls.setSpacing(7)
        layout.addLayout(controls)
        self.play = self.command_button("播放", self.toggle_play, "primary")
        self.play.setMinimumWidth(76)
        controls.addWidget(self.play)
        speed_label = QLabel("速度")
        self.speed = QComboBox()
        self.speed.setAccessibleName("播放速度")
        self.speed.addItems(["1×", "0.75×", "0.5×"])
        self.speed.currentIndexChanged.connect(self.change_rate)
        speed_label.setBuddy(self.speed)
        controls.addWidget(speed_label)
        controls.addWidget(self.speed)
        self.listen_label = QLabel("試聽")
        self.listen = QComboBox()
        self.listen.setAccessibleName("試聽音軌")
        self.listen.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.listen.setMinimumContentsLength(6)
        self.listen.setToolTip("選擇專案混音、原始音訊或分離後的音軌")
        self.listen.currentIndexChanged.connect(self.change_listen)
        self.listen_label.setBuddy(self.listen)
        controls.addWidget(self.listen_label)
        controls.addWidget(self.listen, 1)
        controls.addStretch()
        self.time = QLabel()
        self.time.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        controls.addWidget(self.time)
        self.seekbar = QSlider(Qt.Horizontal)
        self.seekbar.setObjectName("previewSeek")
        self.seekbar.setMinimumHeight(22)
        self.seekbar.setAccessibleName("播放位置")
        self.seekbar.setRange(0, self.document.duration_us // 1000)
        self.seekbar.sliderMoved.connect(lambda pos: self.seek(pos * 1000))
        layout.addWidget(self.seekbar)

        library_pane = QWidget()
        library_layout = QVBoxLayout(library_pane)
        library_layout.setContentsMargins(7, 4, 7, 5)
        library_layout.setSpacing(5)
        library_menu = QGridLayout()
        library_menu.setSpacing(4)
        library_layout.addLayout(library_menu)
        self.library = QStackedWidget()
        library_layout.addWidget(self.library, 1)
        self.selected_lyric_buttons = []
        self.lists = {}
        for name in ("素材庫", "歌詞", "分鏡", "特效", "樣式", "模板"):
            if name == "素材庫":
                lst = StudioLibrary()
                page = self.make_media_page(lst)
            else:
                lst = page = QListWidget()
                if name in ("特效", "樣式", "模板"):
                    page = self.make_preset_page(name, lst)
            if name == "分鏡":
                page = QWidget()
                scene_layout = QVBoxLayout(page)
                scene_layout.addWidget(self.command_button(
                    "批次匯入 MP4", lambda: self.start_import(shots=True)
                ))
                self.replace_shot = self.command_button(
                    "更換本鏡 MP4", lambda: self.start_import(shots=True, selected=True)
                )
                scene_layout.addWidget(self.replace_shot)
                self.replace_shot.setEnabled(False)
                lst.currentRowChanged.connect(lambda row: self.replace_shot.setEnabled(row >= 0))
                lst.currentRowChanged.connect(self.choose_scene)
                scene_layout.addWidget(lst)
            self.library.addWidget(page)
            self.lists[name] = lst
        self.library_buttons = QButtonGroup(self)
        for index, name in enumerate(self.lists):
            button = self.command_button(name, None, "navigation")
            button.setCheckable(True)
            button.setChecked(index == 0)
            self.library_buttons.addButton(button, index)
            library_menu.addWidget(button, index // 3, index % 3)
        self.library_buttons.idClicked.connect(self.library.setCurrentIndex)
        self.library_dock = self.make_dock("創作管理", library_pane, Qt.LeftDockWidgetArea)

        self.inspect = QTabWidget()
        self.inspect.tabBar().hide()
        self.inspect.setAccessibleName("屬性檢查器內容")
        settings = QWidget()
        form = QFormLayout(settings)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.clip_name = QLabel()
        self.clip_name.setWordWrap(True)
        form.addRow("片段", self.clip_name)
        self.inputs = {}
        self.input_rows = {}
        fields = [("start_us", "開始（秒）"), ("end_us", "結束（秒）"), ("source_in_us", "來源裁剪（秒）")]
        fields.extend((key, info[0]) for key, info in TRANSFORM_FIELDS.items())
        for key, label in fields:
            control = QDoubleSpinBox()
            control.setDecimals(6 if key.endswith("_us") else 3)
            bounds = (0, MAX_DURATION / SECOND) if key.endswith("_us") else TRANSFORM_FIELDS[key][1:]
            control.setRange(*bounds)
            control.editingFinished.connect(lambda key=key: self.edit(key))
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(4)
            for button in step_buttons(control, label, row_layout):
                button.clicked.connect(lambda _checked=False, key=key: self.edit(key))
            self.inputs[key] = control
            form.addRow(label, row)
            self.input_rows[key] = row
        self.inspect.addTab(self.scrollable_inspector(settings, "片段屬性"), "屬性")
        volume_page = self.make_volume_page()
        self.inspect.addTab(volume_page, "音量")
        self.keyframes = QListWidget()
        keys_page = QWidget()
        keys_form = QFormLayout(keys_page)
        self.key_path = QComboBox()
        for key, (label, _, _) in TRANSFORM_FIELDS.items():
            self.key_path.addItem(label, key)
        self.key_value = QDoubleSpinBox()
        self.key_value.setDecimals(3)
        self.key_path.currentIndexChanged.connect(self.refresh_key_value)
        self.key_ease = QComboBox()
        for easing, label in (("linear", "線性"), ("step", "階梯"), ("in", "Ease In"),
                              ("out", "Ease Out"), ("in-out", "Ease In Out")):
            self.key_ease.addItem(label, easing)
        keys_form.addRow("屬性", self.key_path)
        key_stepper = QHBoxLayout()
        key_stepper.setSpacing(4)
        step_buttons(self.key_value, "關鍵影格數值", key_stepper)
        keys_form.addRow("數值", key_stepper)
        keys_form.addRow("插值", self.key_ease)
        self.add_key = self.command_button("在游標新增或更新", self.set_clip_key)
        keys_form.addRow(self.add_key)
        self.keyframes.itemDoubleClicked.connect(lambda _: self.seek_key())
        keys_form.addRow(self.keyframes)
        self.drivers = QListWidget()
        self.rhythm = QListWidget()
        self.words = QListWidget()
        words_page = QWidget()
        words_layout = QVBoxLayout(words_page)
        for label, operation in (
            ("在游標加入歌詞", self.add_caption),
            ("編輯所選歌詞", self.edit_caption),
            ("記錄這句的起點", self.stamp_caption),
            ("建立逐字預排", self.prepare_words),
        ):
            button = self.command_button(label, operation)
            words_layout.addWidget(button)
            if operation != self.add_caption:
                self.selected_lyric_buttons.append(button)
        self.word_stamp_button = self.command_button("記錄所選字的起點", self.stamp_word)
        self.words.currentRowChanged.connect(lambda row: self.word_stamp_button.setEnabled(row >= 0))
        words_layout.addWidget(self.word_stamp_button)
        words_layout.addWidget(self.words)
        self.inspect.addTab(words_page, "歌詞與逐字")
        self.inspect.addTab(self.scrollable_inspector(keys_page, "關鍵影格控制"), "關鍵影格")
        self.inspect.addTab(self.drivers, "音訊反應")
        rhythm_page = QWidget()
        rhythm_layout = QVBoxLayout(rhythm_page)
        rhythm_layout.addWidget(self.command_button("記錄目前拍點", self.add_tap, "primary"))
        rhythm_layout.addWidget(self.rhythm)
        self.inspect.addTab(rhythm_page, "節奏")
        self.inspector_dock = self.make_dock("屬性檢查器", self.inspect, Qt.RightDockWidgetArea)
        self.inspector_buttons = QButtonGroup(self)
        view_menu = main_menu.addMenu("檢視")
        for index in range(self.inspect.count()):
            label = self.inspect.tabText(index)
            button = self.command_button(label, None, "section")
            button.setCheckable(True)
            button.setToolTip(f"開啟{label}面板")
            self.inspector_buttons.addButton(button, index)
            section_buttons.addWidget(button, 1)
            view_menu.addAction(label, lambda index=index: self.show_inspector(index))
        self.inspector_buttons.button(0).setChecked(True)
        self.inspector_buttons.idClicked.connect(self.show_inspector)
        self.inspect.currentChanged.connect(lambda index: self.inspector_buttons.button(index).setChecked(True))

        page = QWidget()
        timeline_layout = QVBoxLayout(page)
        timeline_layout.setContentsMargins(8, 4, 8, 4)
        toolbar = QHBoxLayout()
        timeline_layout.addLayout(toolbar)
        self.cut_button = self.command_button("截斷片段", self.cut_selected)
        self.cut_button.setToolTip("在游標處截斷（`）")
        toolbar.addWidget(self.cut_button)
        self.delete_button = self.command_button("刪除片段", self.delete_selected, "danger")
        self.delete_button.setToolTip("刪除所選片段（Delete）")
        toolbar.addWidget(self.delete_button)
        self.timeline_volume = self.command_button(
            "音量", lambda: self.show_inspector(self.inspect.indexOf(volume_page))
        )
        self.timeline_volume.setToolTip("開啟片段、軌道與主音量")
        toolbar.addWidget(self.timeline_volume)
        toolbar.addStretch()
        zoom = QComboBox()
        zoom.setAccessibleName("時間軸縮放")
        for multiplier in (1, 2, 4, 8):
            zoom.addItem(f"{multiplier}×", multiplier)
        zoom_label = QLabel("時間軸縮放")
        zoom_label.setBuddy(zoom)
        toolbar.addWidget(zoom_label)
        toolbar.addWidget(zoom)
        self.timeline = StudioTimeline()
        zoom.currentIndexChanged.connect(lambda: self.timeline.set_zoom(zoom.currentData()))
        self.timeline.selected.connect(self.select_clip)
        self.timeline.target_changed.connect(self.refresh_volume_controls)
        self.timeline.located.connect(self.seek)
        self.timeline.edited.connect(self.edit_clip_bounds)
        self.timeline.split_requested.connect(self.cut_selected)
        self.timeline.delete_requested.connect(self.delete_selected)
        self.timeline.asset_dropped.connect(lambda asset, track, at: self.place_library_asset(
            "place", asset_id=asset, track_id=track, at=at
        ))
        timeline_layout.addWidget(self.timeline)
        timeline_dock = self.make_dock("多軌時間軸", page, Qt.BottomDockWidgetArea)
        self.resizeDocks([self.library_dock, self.inspector_dock], [258, 272], Qt.Horizontal)
        view_menu.addSeparator()
        for dock in (self.library_dock, self.inspector_dock, timeline_dock):
            view_menu.addAction(dock.toggleViewAction())

        self.timer = QTimer(self)
        self.timer.setInterval(25)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        self.read_document()
        self.paint_scene()

    def set_project(self, document: StudioDocument | None, *, template: Template | None = None) -> None:
        untitled = document is None
        if document is None:
            folder = Path(tempfile.mkdtemp(prefix="untitled-", dir=self.workspace))
            path = folder / "未命名 MV.wdmv"
            document = template_project(path, template) if template else StudioDocument.blank(path)
        else:
            ensure_audio_tracks(document.data["tracks"])
        self.untitled = untitled
        self.document = document
        if not untitled:
            self.settings.setValue("directories/project", str(document.path.parent))
        self.saved_data = deepcopy(document.data)
        width, height = (document.data["canvas"][key] for key in ("width", "height"))
        ratio = min(960 / width, 580 / height)
        self.renderer = StudioRenderer(document, (round(width * ratio), round(height * ratio)))
        self.setWindowTitle(f"WhiteDragon MV Studio · {document.data['title']}")

    def last_directory(self, key: str, fallback: Path) -> Path:
        value = self.settings.value(f"directories/{key}", "", type=str)
        folder = Path(value) if value else fallback
        return folder if folder.is_absolute() and folder.is_dir() else fallback

    def project_location_hint(self) -> Path:
        if not self.untitled:
            return self.document.path
        folder = QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation)
        fallback = Path(folder) if folder else Path.home()
        return self.last_directory("project", fallback) / self.document.path.name

    def open_project(self) -> None:
        name, _ = QFileDialog.getOpenFileName(self, "開啟專案", str(self.project_location_hint().parent), PROJECT_FILTER)
        if not name:
            return
        try:
            document = StudioDocument.load(Path(name))
            if not self.untitled and document.path == self.document.path.resolve():
                return
        except (OSError, ValueError, KeyError, TypeError) as error:
            QMessageBox.warning(self, "無法開啟專案", str(error))
            return
        self.switch_project(document)

    def switch_project(self, document: StudioDocument | None, *, template: Template | None = None) -> None:
        if self.pending_import or self.pending_split:
            self.statusBar().showMessage("素材作業完成後即可切換專案")
            return
        if not self.confirm_leave_project():
            return
        if self.draft_timer.isActive():
            self.draft_timer.stop()
            self.write_draft()
        if document is not None:
            recover_draft(document, self)
        previous_renderer = self.renderer
        try:
            self.set_project(document, template=template)
        except OSError as error:
            self.statusBar().showMessage(str(error))
            return
        self.stop_playing()
        self.audio = self.analysis = None
        self.revision += 1
        self.current_us = 0
        self.selected = None
        self.timeline.target_id = None
        self.previous_edits.clear()
        self.next_edits.clear()
        previous_renderer.close()
        self.autosave.setEnabled(not self.untitled)
        self.statusBar().clearMessage()
        self.read_document()
        self.paint_scene()
        if template:
            self.statusBar().showMessage(f"已使用「{template.name}」建立新專案")

    def confirm_leave_project(self) -> bool:
        if not self.untitled and self.autosave.isChecked():
            return True
        if self.document.data == self.saved_data:
            return True
        reply = QMessageBox.question(
            self, "專案尚未儲存", "要儲存目前的編輯嗎？",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save,
        )
        return reply == QMessageBox.Discard or (reply == QMessageBox.Save and self.save_document())

    def make_dock(self, name, content, area):
        dock = QDockWidget(name, self)
        dock.setObjectName(name)
        dock.setWidget(content)
        self.addDockWidget(area, dock)
        return dock

    def command_button(self, label, action, role=None):
        button = QPushButton(label)
        if role:
            button.setProperty("role", role)
        if action is not None:
            button.clicked.connect(lambda: action())
        return button

    def show_inspector(self, index):
        self.inspect.setCurrentIndex(index)
        self.inspector_dock.show()
        self.inspector_dock.raise_()

    def scrollable_inspector(self, page, label):
        area = QScrollArea()
        area.setFrameShape(QFrame.NoFrame)
        area.setWidgetResizable(True)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        area.setAccessibleName(label)
        area.setWidget(page)
        return area

    def make_volume_page(self):
        page = QWidget()
        page.setObjectName("volumePage")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(7, 6, 7, 6)
        layout.setSpacing(6)
        self.volume_editors = {}
        for scope, label in (("clip", "片段音量"), ("track", "軌道音量"), ("master", "主音量")):
            editor = VolumeEditor(label)
            editor.changed.connect(lambda value, scope=scope: self.edit_volume(scope, value))
            self.volume_editors[scope] = editor
            layout.addWidget(editor)
            if scope == "track":
                self.mute_track = QCheckBox("軌道靜音")
                self.mute_track.toggled.connect(self.edit_track_mute)
                editor.layout().addWidget(self.mute_track)
        layout.addStretch()
        return self.scrollable_inspector(page, "音量控制")

    def volume_target(self, scope):
        if scope == "master":
            return self.document.data.get("master_audio") or {}
        if scope == "clip":
            target = self.selected
            track = self.track_for(target) if target and target.get("source_id") else None
        else:
            track = target = self.timeline.target_track()
        if track and track["kind"] == "audio" and not track.get("locked"):
            return target
        return None

    def refresh_volume_controls(self):
        for scope, editor in self.volume_editors.items():
            target = self.volume_target(scope)
            if scope == "clip":
                name = target["label"] if target else "選取音訊片段"
            elif scope == "track":
                name = target["name"] if target else "選取可編輯的音軌"
                with QSignalBlocker(self.mute_track):
                    self.mute_track.setChecked(bool(target and target.get("muted")))
            else:
                name = "整體混音"
            editor.sync(name, 100 * target.get("gain", 1) if target is not None else 100, target is not None)

    def edit_volume(self, scope, percent):
        target = self.volume_target(scope)
        if target is None or self.pending_import:
            self.refresh_volume_controls()
            return
        gain = percent / 100
        if target.get("gain", 1) == gain:
            return
        self.record(deepcopy(self.document.data))
        if scope == "master":
            self.document.data["master_audio"] = {**target, "gain": gain}
        else:
            target["gain"] = gain
        self.apply_edit(self.selected["id"] if self.selected else None)

    def edit_track_mute(self, muted):
        track = self.volume_target("track")
        if track is None or self.pending_import:
            self.refresh_volume_controls()
            return
        self.record(deepcopy(self.document.data))
        track["muted"] = muted
        self.apply_edit(self.selected["id"] if self.selected else None)

    def make_media_page(self, asset_list):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(2, 4, 2, 3)
        layout.setSpacing(5)
        imports = QHBoxLayout()
        for label, library_only in (("加入素材庫", True), ("匯入至時間軸", False)):
            button = self.command_button(label, lambda only=library_only: self.start_import(library_only=only))
            imports.addWidget(button)
        layout.addLayout(imports)
        self.separate_button = self.command_button("分離人聲／伴奏", self.start_split)
        layout.addWidget(self.separate_button)
        self.split_progress_text = QLabel()
        self.split_progress_text.setProperty("role", "detail")
        self.split_progress_bar = QProgressBar()
        self.split_progress_bar.setObjectName("stemProgress")
        self.split_progress_bar.setAccessibleName("音源分離進度")
        self.split_progress_bar.setTextVisible(False)
        self.split_progress_bar.setFixedHeight(12)
        for widget in (self.split_progress_text, self.split_progress_bar):
            widget.hide()
            layout.addWidget(widget)
        layout.addWidget(asset_list, 3)
        actions = QHBoxLayout()
        actions.setSpacing(4)
        self.asset_rename = self.command_button("重新命名", self.rename_library_asset)
        self.asset_rename.setToolTip("重新命名所選素材（F2）")
        self.asset_delete = self.command_button("刪除素材", self.delete_library_asset, "danger")
        self.asset_delete.setToolTip("從素材庫移除所選素材（Delete）")
        for button in (self.asset_rename, self.asset_delete):
            actions.addWidget(button)
        layout.addLayout(actions)
        layout.addWidget(QLabel("檔案位置"))
        self.asset_path = QLineEdit()
        self.asset_path.setReadOnly(True)
        self.asset_path.setAccessibleName("素材檔案位置")
        layout.addWidget(self.asset_path)
        layout.addWidget(QLabel("使用位置"))
        self.asset_locations = QListWidget()
        self.asset_locations.setMinimumHeight(72)
        self.asset_locations.setMaximumHeight(110)
        self.asset_locations.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Ignored)
        self.asset_locations.setAccessibleName("素材使用位置")
        self.asset_locations.itemClicked.connect(self.jump_to_asset_use)
        self.asset_locations.itemActivated.connect(self.jump_to_asset_use)
        layout.addWidget(self.asset_locations, 1)

        self.asset_menu = QMenu(asset_list)
        for mode, label, shortcut, description in ASSET_ACTIONS:
            action = self.asset_menu.addAction(label)
            action.setStatusTip(description)
            action.triggered.connect(lambda _checked=False, mode=mode: self.place_library_asset(mode))
            if shortcut:
                action.setShortcut(QKeySequence(shortcut))
                self.addAction(action)
        self.asset_menu.addSeparator()
        for label, shortcut, handler in (("重新命名…", "F2", self.rename_library_asset),
                                         ("刪除", "Delete", self.delete_library_asset)):
            action = self.asset_menu.addAction(label, handler)
            action.setShortcut(QKeySequence(shortcut))
            action.setShortcutContext(Qt.WidgetWithChildrenShortcut)
            asset_list.addAction(action)
        asset_list.customContextMenuRequested.connect(self.show_asset_menu)
        asset_list.currentItemChanged.connect(self.refresh_asset_locations)
        return page

    def show_asset_menu(self, point):
        assets = self.lists["素材庫"]
        item = assets.itemAt(point)
        if item is not None:
            assets.setCurrentItem(item)
            self.asset_menu.popup(assets.viewport().mapToGlobal(point))

    def library_asset(self, asset_id=None):
        if asset_id is None:
            item = self.lists["素材庫"].currentItem()
            asset_id = item.data(Qt.UserRole) if item else None
        return next((asset for asset in self.document.data["assets"] if asset["id"] == asset_id), None)

    def refresh_assets(self, selected_id=None):
        assets = self.lists["素材庫"]
        selected = assets.currentItem()
        if selected_id is None and selected is not None:
            selected_id = selected.data(Qt.UserRole)
        assets.blockSignals(True)
        assets.clear()
        for asset in self.document.data["assets"]:
            item = QListWidgetItem(asset["name"])
            item.setData(Qt.UserRole, asset["id"])
            assets.addItem(item)
            if asset["id"] == selected_id:
                assets.setCurrentItem(item)
        if assets.currentItem() is None and assets.count():
            assets.setCurrentRow(0)
        assets.blockSignals(False)
        self.refresh_asset_locations()

    def refresh_asset_locations(self):
        self.asset_locations.clear()
        self.asset_path.clear()
        self.asset_path.setToolTip("")
        asset = self.library_asset()
        self.asset_rename.setEnabled(asset is not None)
        self.asset_delete.setEnabled(asset is not None)
        if asset is None:
            return
        try:
            path = str(self.document.asset_path(asset))
        except (OSError, ValueError):
            path = f"素材失聯 · {asset.get('relative_path', asset['name'])}"
        self.asset_path.setText(path)
        self.asset_path.setCursorPosition(0)
        self.asset_path.setToolTip(path)
        project = self.document.data
        clips, scenes = asset_uses(project, asset["id"])
        track_names = {track["id"]: track["name"] for track in project["tracks"]}
        rows = [(clip, track_names[clip["track_id"]], clip["track_id"], clip["id"]) for clip in clips]
        for scene in scenes:
            shot = next((clip for clip in project["clips"] if clip["id"] == scene.get("clip_id")), None)
            rows.append((scene, f"分鏡參考 · {scene['name']}", shot["track_id"] if shot else None,
                         scene.get("clip_id")))
        for region, name, track_id, clip_id in sorted(rows, key=lambda row: row[0]["start_us"]):
            start, end = region["start_us"], region["end_us"]
            span = f"{stamp(start)}–{stamp(end)}".replace(",", ".")
            label = f"{name} · {span}"
            item = QListWidgetItem(label)
            item.setToolTip(label)
            item.setData(Qt.UserRole, (track_id, clip_id, start, end))
            self.asset_locations.addItem(item)
        if not rows:
            self.asset_locations.addItem("尚未使用")

    def jump_to_asset_use(self, item):
        use = item.data(Qt.UserRole)
        if use is not None:
            track_id, clip_id, start, end = use
            self.select_clip(clip_id)
            at = first_visible_us(start, end, self.document.fps)
            self.seek(at)
            self.timeline.reveal(track_id, at)

    def place_library_asset(self, mode, *, asset_id=None, track_id=None, at=None):
        if self.pending_import or self.pending_split:
            self.statusBar().showMessage("素材作業完成後即可放入時間軸")
            return
        asset = self.library_asset(asset_id)
        if asset is None:
            return
        if track_id is None:
            target = self.timeline.target_track()
            if target is not None and accepts_asset(target, asset):
                track_id = target["id"]
            elif mode == "target":
                self.statusBar().showMessage("請先點選相容軌道的名稱")
                return
        previous = self.document.data
        staged = deepcopy(previous)
        try:
            self.document.asset_path(asset)
            clip = place_asset(staged, asset, self.current_us if at is None else at, track_id=track_id, mode=mode)
            StudioDocument(self.document.path, staged).validate()
        except (OSError, ValueError) as error:
            self.statusBar().showMessage(str(error))
            return
        self.record(previous)
        self.document.data = staged
        self.current_us = first_visible_us(clip["start_us"], clip["end_us"], self.document.fps)
        self.apply_edit(clip["id"])
        self.timeline.reveal(clip["track_id"], self.current_us)
        self.statusBar().showMessage(f"已放入「{self.track_for(clip)['name']}」")

    def rename_library_asset(self):
        asset = self.library_asset()
        if asset is None or self.pending_import or self.pending_split:
            return
        name, accepted = QInputDialog.getText(self, "重新命名素材", "顯示名稱", text=asset["name"])
        name = name.strip()
        if not accepted or not name or name == asset["name"]:
            return
        project = self.document.data
        self.record(deepcopy(project))
        for clip in asset_uses(project, asset["id"])[0]:
            if clip["label"] == asset["name"]:
                clip["label"] = name
        for group in project.get("stem_groups", []):
            if group.get("source_id") == asset["id"] and group["name"] == asset["name"]:
                group["name"] = name
        asset["name"] = name
        self.apply_edit(self.selected["id"] if self.selected else None, audio_changed=False)

    def delete_library_asset(self):
        asset = self.library_asset()
        if asset is None or self.pending_import or self.pending_split:
            return
        previous = self.document.data
        staged = deepcopy(previous)
        try:
            remove_asset(staged, asset["id"])
        except ValueError as error:
            self.statusBar().showMessage(str(error))
            return
        clips, scenes = asset_uses(previous, asset["id"])
        if clips or scenes:
            reply = QMessageBox.question(
                self, "刪除素材", f"要移除這項素材及其 {len(clips) + len(scenes)} 處使用位置嗎？可用復原取回。",
                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel,
            )
            if reply != QMessageBox.Yes:
                return
        self.record(previous)
        self.document.data = staged
        self.apply_edit(self.selected["id"] if self.selected else None, audio_changed=bool(clips))
        self.statusBar().showMessage("已從素材庫移除")

    def make_preset_page(self, name, items):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 4, 4, 4)
        note = QLabel()
        note.setTextFormat(Qt.PlainText)
        note.setWordWrap(True)
        note.setProperty("role", "detail")
        layout.addWidget(note)
        layout.addWidget(items, 1)
        items.setAccessibleName(name)
        if name == "特效":
            self.effect_note = note
            for kind, label in EFFECT_NAMES.items():
                item = QListWidgetItem(label)
                item.setData(Qt.UserRole, kind)
                items.addItem(item)
            items.setCurrentRow(0)
            strength_row = QHBoxLayout()
            label = QLabel("強度")
            strength_row.addWidget(label)
            self.effect_strength = QDoubleSpinBox()
            self.effect_strength.setDecimals(0)
            self.effect_strength.setSuffix(" %")
            self.effect_strength.setRange(0, 200)
            self.effect_strength.setAccessibleName("特效強度")
            label.setBuddy(self.effect_strength)
            strength_row.addWidget(self.effect_strength, 1)
            layout.addLayout(strength_row)
            self.effect_apply = self.command_button("套用至所選片段", self.apply_library_effect, "primary")
            self.effect_remove = self.command_button("移除此特效", self.remove_library_effect)
            layout.addWidget(self.effect_apply)
            layout.addWidget(self.effect_remove)
        elif name == "樣式":
            note.setText("字幕樣式可設為專案預設，或套用到所選字幕。")
            self.style_apply = self.command_button("套用至所選字幕", lambda: self.apply_library_style(to_caption=True),
                                                   "primary")
            self.style_default = self.command_button("設為專案預設", self.apply_library_style)
            layout.addWidget(self.style_apply)
            layout.addWidget(self.style_default)
        else:
            self.template_note = note
            items.addItems([template.name for template in TEMPLATES])
            items.setCurrentRow(0)
            layout.addWidget(self.command_button("以此模板建立新專案", self.apply_library_template, "primary"))
        items.currentRowChanged.connect(lambda _: self.refresh_preset_actions())
        return page

    def library_choice(self, name):
        item = self.lists[name].currentItem()
        return item.data(Qt.UserRole) if item is not None else None

    def refresh_styles(self):
        items = self.lists["樣式"]
        selected = self.library_choice("樣式") or self.document.data.get("style_id")
        self.subtitle_styles = {style["id"]: style for style in self.document.data["styles"]}
        for preset in SUBTITLE_PRESETS:
            self.subtitle_styles.setdefault(preset["id"], preset)
        with QSignalBlocker(items):
            items.clear()
            for row, (style_id, style) in enumerate(self.subtitle_styles.items()):
                item = QListWidgetItem(style["name"])
                item.setData(Qt.UserRole, style_id)
                item.setToolTip(f"{style['size']:g} px · 文字 {style['fill']} · 高亮 {style['accent']}")
                items.addItem(item)
                if style_id == selected:
                    items.setCurrentRow(row)
            if items.currentRow() < 0:
                items.setCurrentRow(0)

    def selected_library_effect(self, kind):
        if self.selected is None or kind is None:
            return None
        return next((effect for effect in self.selected["effects"] if effect["type"] == kind), None)

    def refresh_preset_actions(self):
        clip = self.selected
        track = self.track_for(clip) if clip else None
        busy = self.pending_import or self.pending_split
        editable = bool(track and not track.get("locked") and not busy)
        kind = self.library_choice("特效")
        applied = self.selected_library_effect(kind)
        compatible = bool(clip and (kind not in MEDIA_EFFECTS or clip.get("builtin") == "moon" or
                          clip_source(self.document.data, clip).get("kind") in {"image", "video"}))
        enabled = bool(editable and track["kind"] != "audio" and kind and compatible)
        if not enabled:
            note = "請先在時間軸選取可編輯的畫面片段。"
            if editable and track["kind"] != "audio" and kind and not compatible:
                note = "這項特效需要圖片或影片片段。"
        else:
            label = clip["label"].partition("\n")[0]
            note = f"套用對象為「{label[:48]}{'…' if len(label) > 48 else ''}」。"
            if kind in {"spectrum", "linear", "ring", "bands"}:
                note += "播放時會跟著專案音訊反應。"
        self.effect_note.setText(note)
        self.effect_apply.setEnabled(enabled)
        self.effect_remove.setEnabled(editable and applied is not None and track["kind"] != "audio")
        self.effect_strength.setEnabled(enabled)
        self.effect_strength.setValue(100 * ((applied or {}).get("params") or {}).get("strength", .65))
        style = self.library_choice("樣式") is not None
        self.style_apply.setEnabled(bool(style and editable and clip.get("caption")))
        self.style_default.setEnabled(style and not busy)
        row = self.lists["模板"].currentRow()
        if row >= 0:
            template = TEMPLATES[row]
            width, height = template.size
            subtitle = next(preset["name"] for preset in SUBTITLE_PRESETS if preset["id"] == template.style_id)
            effects = "、".join(EFFECT_NAMES[name] for name, _ in template.effects)
            self.template_note.setText(f"{width} × {height} · {subtitle}" + (f" · {effects}" if effects else ""))

    def apply_library_effect(self):
        if not self.effect_apply.isEnabled() or self.pending_import or self.pending_split:
            return
        kind = self.library_choice("特效")
        before = deepcopy(self.document.data)
        clip = self.selected
        effect = self.selected_library_effect(kind)
        if effect is None:
            effect = {"type": kind}
            clip["effects"].append(effect)
        effect["enabled"] = True
        effect["params"] = {**(effect.get("params") or {}), "strength": self.effect_strength.value() / 100}
        if self.document.data != before:
            self.record(before)
            self.apply_edit(clip["id"], audio_changed=False)
        self.statusBar().showMessage(f"已套用「{EFFECT_NAMES[kind]}」")

    def remove_library_effect(self):
        if not self.effect_remove.isEnabled() or self.pending_import or self.pending_split:
            return
        kind = self.library_choice("特效")
        clip = self.selected
        effect = self.selected_library_effect(kind)
        if effect is not None:
            self.record(deepcopy(self.document.data))
            clip["effects"].remove(effect)
            self.apply_edit(clip["id"], audio_changed=False)
            self.statusBar().showMessage(f"已移除「{EFFECT_NAMES[kind]}」")

    def apply_library_style(self, *, to_caption=False):
        button = self.style_apply if to_caption else self.style_default
        if not button.isEnabled() or self.pending_import or self.pending_split:
            return
        style_id = self.library_choice("樣式")
        style = self.subtitle_styles[style_id]
        project = self.document.data
        before = deepcopy(project)
        if to_caption:
            if not any(entry["id"] == style_id for entry in project["styles"]):
                project["styles"].append(style.copy())
            self.selected["caption"]["style_id"] = style_id
        else:
            set_default_style(project, style)
        if project != before:
            self.record(before)
            self.apply_edit(self.selected["id"] if self.selected else None, audio_changed=False)
        scope = "所選字幕" if to_caption else "專案預設"
        self.statusBar().showMessage(f"已將「{style['name']}」套用至{scope}")

    def apply_library_template(self):
        row = self.lists["模板"].currentRow()
        if row >= 0:
            self.switch_project(None, template=TEMPLATES[row])

    def read_document(self):
        p = self.document.data
        self.timeline.set_project(p, self.selected["id"] if self.selected else None)
        self.refresh_assets()
        for title, names in {
            "歌詞": [c["caption"]["text"] for c in p["clips"] if c.get("caption")],
            "分鏡": [s["name"] for s in p["scenes"]],
        }.items():
            self.lists[title].blockSignals(True)
            self.lists[title].clear()
            self.lists[title].addItems(names)
            if title == "分鏡" and self.selected:
                index = next((i for i, scene in enumerate(p["scenes"])
                              if scene.get("clip_id") == self.selected["id"]), -1)
                self.lists[title].setCurrentRow(index)
            self.lists[title].blockSignals(False)
        self.refresh_styles()
        self.replace_shot.setEnabled(self.lists["分鏡"].currentRow() >= 0)
        self.undo.setEnabled(bool(self.previous_edits))
        self.undo_action.setEnabled(self.undo.isEnabled())
        self.redo.setEnabled(bool(self.next_edits))
        self.redo_action.setEnabled(self.redo.isEnabled())
        self.seekbar.setRange(0, self.document.duration_us // 1000)
        self.rhythm.clear()
        grid = p["rhythm"]["grid"]
        self.rhythm.addItem(f"{grid['bpm']} BPM")
        self.rhythm.addItems([stamp(k["time_us"]) for k in p["rhythm"]["raw_taps"]])
        self.update_listen_modes()
        self.refresh_selection()

    def update_listen_modes(self):
        selection = self.listen.currentData()
        self.listen.blockSignals(True)
        self.listen.clear()
        self.listen.addItem("專案混音", None)
        clip_ids = {c["id"] for c in self.document.data["clips"]}
        for group in self.document.data.get("stem_groups", []):
            if not all(group.get(part) in clip_ids for part in ("original", "vocals", "backing")):
                continue
            for key, label in LISTEN_MODES:
                self.listen.addItem(f"{group['name']} · {label}", (group, key))
        self.listen.setCurrentIndex(self.listen_mode_index(selection))
        self.listen.setVisible(self.listen.count() > 1)
        self.listen_label.setVisible(self.listen.count() > 1)
        self.listen.blockSignals(False)

    def listen_mode_index(self, selection):
        if selection is not None:
            selected_group, selected_mode = selection
            for index in range(1, self.listen.count()):
                group, mode = self.listen.itemData(index)
                if group["id"] == selected_group["id"] and mode == selected_mode:
                    return index
        return 0

    def change_listen(self):
        self.stop_playing()
        self.audio = None
        self.revision += 1
        choice = self.listen.currentData()
        if choice:
            group, _ = choice
            original = next(c for c in self.document.data["clips"] if c["id"] == group["original"])
            if not original["start_us"] <= self.current_us < original["end_us"]:
                self.seek(original["start_us"])

    def start_split(self):
        if self.pending_split:
            self.pending_split.cancelled.set()
            self.separate_button.setText("取消中…")
            self.separate_button.setEnabled(False)
            self.split_progress_text.setText("正在取消音源分離")
            self.statusBar().showMessage("正在取消音源分離")
            return
        try:
            clip, _, asset = source_for_clip(self.document, self.selected["id"] if self.selected else "")
            source = self.document.asset_path(asset)
            destination = self.document.path.parent.resolve(strict=True) / "stems"
            destination.mkdir(exist_ok=True)
            if destination.resolve() != destination:
                raise ValueError("分離輸出資料夾需要在專案內")
            folder = destination / uuid4().hex
        except (KeyError, OSError, ValueError) as error:
            self.statusBar().showMessage(str(error))
            return
        if not self.stem_weights.is_file():
            if os.environ.get(PORTABLE_STEMS) == "1":
                self.statusBar().showMessage("內建模型缺少。請完整解壓 ZIP 或重新安裝工作台。")
                return
            path, _ = QFileDialog.getOpenFileName(
                self, "選擇 Audio Separator ONNX 模型",
                "", "ONNX 模型 (*.onnx)",
            )
            if not path:
                return
            self.stem_weights = Path(path)
        self.stop_playing()
        task = BackgroundSplit(clip["id"], source, folder, self.stem_weights)
        task.signals.ready.connect(self.split_ready)
        task.signals.error.connect(self.split_error)
        task.signals.progress.connect(self.show_split_progress)
        self.pending_split = task
        self.separate_button.setText("取消分離")
        self.show_split_progress("讀取來源音訊", 0, 0)
        QThreadPool.globalInstance().start(task)

    def show_split_progress(self, stage, done, total):
        if self.closed or self.pending_split is None or self.pending_split.cancelled.is_set():
            return
        message = f"{stage} · {100 * done // total}%" if total else f"{stage}中…"
        self.split_progress_text.setText(message)
        self.split_progress_bar.setRange(0, total)
        self.split_progress_bar.setValue(done)
        self.split_progress_text.show()
        self.split_progress_bar.show()
        self.statusBar().showMessage(message)

    def finish_split_progress(self):
        self.split_progress_text.hide()
        self.split_progress_bar.hide()
        self.separate_button.setText("分離人聲／伴奏")

    def split_ready(self, report):
        task = self.pending_split
        self.pending_split = None
        if self.closed or task is None:
            return
        self.finish_split_progress()
        self.refresh_selection()
        try:
            original, _, asset = source_for_clip(self.document, task.clip_id)
            if self.document.asset_path(asset) != task.source:
                raise ValueError("原片段的來源已有變更")
            previous = deepcopy(self.document.data)
            group = add_split(self.document, task.clip_id, task.folder, report)
            self.record(previous)
        except (KeyError, OSError, ValueError) as error:
            self.statusBar().showMessage(f"{error} 已分離的檔案位於 {task.folder}")
            return
        self.apply_edit(original["id"])
        self.listen.setCurrentIndex(self.listen_mode_index((group, "backing")))
        self.statusBar().showMessage("已新增人聲與伴奏，並切換到伴奏試聽。按播放即可聽取。")

    def split_error(self, error):
        self.pending_split = None
        if not self.closed:
            self.finish_split_progress()
            self.refresh_selection()
            self.statusBar().showMessage(error)

    def select_clip(self, clip_id):
        self.selected = next((c for c in self.document.data["clips"] if c["id"] == clip_id), None)
        if self.selected:
            self.timeline.set_target(self.selected["track_id"])
        self.refresh_selection()

    def refresh_selection(self):
        c = self.selected
        locked = c and next((t.get("locked") for t in self.document.data["tracks"] if t["id"] == c["track_id"]), False)
        self.timeline.set_selection(c["id"] if c else None)
        self.refresh_volume_controls()
        self.cut_button.setEnabled(bool(c) and not locked)
        self.delete_button.setEnabled(bool(c) and not locked)
        can_split = bool(c and c.get("source_id") and self.track_for(c)["kind"] == "audio")
        if self.pending_split is not None:
            can_split = not self.pending_split.cancelled.is_set()
        self.separate_button.setEnabled(can_split)
        self.clip_name.setText(c["label"] if c else "請選取片段")
        self.keyframes.clear()
        self.drivers.clear()
        word_choice = self.words.currentRow()
        self.words.clear()
        for button in self.selected_lyric_buttons:
            button.setEnabled(bool(c and c.get("caption") and not locked))
        self.word_stamp_button.setEnabled(False)
        for name, field in self.inputs.items():
            self.input_rows[name].setEnabled(
                bool(c) and not locked and (name != "source_in_us" or bool(c.get("source_id")))
            )
            if c:
                field.setValue(c[name] / SECOND if name.endswith("_us") else c["transform"][name])
        self.add_key.setEnabled(bool(c) and not locked)
        self.refresh_key_value()
        if c:
            for word in (c.get("caption") or {}).get("words", []):
                self.words.addItem(f"{word['text']} · {stamp(max(0, content_start(c) + word['start_us']))}")
            if self.words.count():
                self.words.setCurrentRow(max(0, min(word_choice, self.words.count() - 1)))
                self.word_stamp_button.setEnabled(not locked)
            self.words.setEnabled(not locked)
            keys = [f"{TRANSFORM_FIELDS[k['path']][0]} · {k['value']:g} · {stamp(max(0, content_start(c) + k['offset_us']))}"
                    for k in c["keyframes"]]
            self.keyframes.addItems(keys)
            self.drivers.addItems([f"{EFFECT_NAMES.get(e['type'], e['type'])} · {(e.get('driver') or {}).get('source', 'none')}"
                                   for e in c["effects"]])
        self.refresh_preset_actions()

    def refresh_key_value(self):
        key = self.key_path.currentData()
        self.key_value.setRange(*TRANSFORM_FIELDS[key][1:])
        if self.selected:
            self.key_value.setValue(self.selected["transform"][key])

    def seek_key(self):
        index = self.keyframes.currentRow()
        if self.selected and index >= 0:
            c = self.selected
            at = content_start(c) + c["keyframes"][index]["offset_us"]
            self.seek(max(c["start_us"], min(at, c["end_us"] - 1)))

    def set_clip_key(self):
        clip = self.selected
        if not clip or not self.add_key.isEnabled() or self.pending_import:
            return
        if not clip["start_us"] <= self.current_us < clip["end_us"]:
            self.statusBar().showMessage("請把游標移入這個片段")
            return
        path = self.key_path.currentData()
        offset = self.current_us - content_start(clip)
        value = self.key_value.value()
        ease = self.key_ease.currentData()
        prior = deepcopy(self.document.data)
        keys = [key for key in clip["keyframes"] if (key["path"], key["offset_us"]) != (path, offset)]
        keys.append({"path":path, "offset_us":offset, "value":value, "ease":ease})
        clip["keyframes"] = sorted(keys, key=lambda key: key["offset_us"])
        self.record(prior)
        self.apply_edit(clip["id"], audio_changed=False)
        self.statusBar().showMessage("已記錄關鍵影格")

    def edit(self, key):
        c = self.selected
        if not c or not self.inputs[key].isEnabled():
            return
        value = self.inputs[key].value()
        if self.pending_import:
            return
        if key in ("start_us", "end_us"):
            self.edit_clip_bounds(c["id"], key[:-3], round(value * SECOND))
            self.refresh_selection()
            return
        previous = deepcopy(self.document.data)
        if key == "source_in_us":
            asset = next(a for a in self.document.data["assets"] if a["id"] == c["source_id"])
            c[key] = min(max(0, asset["duration_us"] - 1), round(value * SECOND))
        else:
            _, low, high = TRANSFORM_FIELDS[key]
            c["transform"][key] = max(low, min(value, high))
        if self.document.data != previous:
            self.record(previous)
            self.apply_edit(c["id"], audio_changed=self.track_for(c)["kind"] == "audio")

    def track_for(self, clip):
        return next(t for t in self.document.data["tracks"] if t["id"] == clip["track_id"])

    def edit_clip_bounds(self, clip_id, mode, requested):
        clip = next((c for c in self.document.data["clips"] if c["id"] == clip_id), None)
        if not clip or self.pending_import or self.track_for(clip).get("locked"):
            return
        previous = deepcopy(self.document.data)
        operation = move_clip if mode == "move" else resize_clip
        args = (requested,) if mode == "move" else (mode, requested)
        if operation(self.document.data, clip, *args):
            self.record(previous)
            self.apply_edit(clip_id, audio_changed=self.track_for(clip)["kind"] == "audio")
            self.statusBar().showMessage("已移動片段" if mode == "move" else "已調整片段長度")

    def cut_selected(self):
        clip = self.selected
        if not clip or self.pending_import or self.track_for(clip).get("locked"):
            return
        previous = deepcopy(self.document.data)
        right = split_clip(self.document.data, clip, self.current_us)
        if right is None:
            self.statusBar().showMessage("游標須位於可編輯片段內")
            return
        self.record(previous)
        self.apply_edit(right["id"], audio_changed=self.track_for(clip)["kind"] == "audio")
        self.statusBar().showMessage("已在游標處截成兩段")

    def delete_selected(self):
        clip = self.selected
        if not clip or self.pending_import or self.track_for(clip).get("locked"):
            return
        self.record(deepcopy(self.document.data))
        delete_clip(self.document.data, clip)
        self.apply_edit(audio_changed=self.track_for(clip)["kind"] == "audio")
        self.statusBar().showMessage("已從時間軸刪除片段")

    def record(self, previous):
        self.previous_edits.append((previous, self.selected["id"] if self.selected else None))
        self.previous_edits = self.previous_edits[-45:]
        self.next_edits.clear()
        if not self.untitled and self.autosave.isChecked():
            self.draft_timer.start(500)

    def apply_edit(self, clip_id=None, *, audio_changed=True):
        if audio_changed:
            self.stop_playing()
            self.audio = self.analysis = None
            self.revision += 1
        self.renderer.close()
        self.renderer = StudioRenderer(self.document, self.renderer.size, self.analysis)
        self.selected = next((clip for clip in self.document.data["clips"] if clip["id"] == clip_id), None)
        self.read_document()
        self.paint_scene()

    def restore(self, source, destination):
        if not source or self.pending_import:
            return
        designation = self.selected["id"] if self.selected else None
        destination.append((self.document.data, designation))
        self.document.data, designation = source.pop()
        self.current_us = min(self.current_us, self.document.duration_us)
        self.apply_edit(designation)
        if not self.untitled and self.autosave.isChecked():
            self.draft_timer.start(500)

    def write_draft(self):
        if self.untitled or not self.autosave.isChecked():
            return
        try:
            StudioDocument(self.document.path.with_suffix(".autosave.wdmv"), self.document.data).save()
        except (OSError, ValueError) as error:
            self.statusBar().showMessage(f"無法寫入草稿。{error}")

    def choose_scene(self, row):
        if row < 0:
            return
        scene = self.document.data["scenes"][row]
        self.select_clip(scene.get("clip_id"))
        self.seek(first_visible_us(scene["start_us"], scene["end_us"], self.document.fps))

    def start_import(self, shots=False, selected=False, *, library_only=False):
        if self.pending_import or self.pending_split:
            self.statusBar().showMessage("另一項素材作業正在處理")
            return
        scene = None
        if selected:
            row = self.lists["分鏡"].currentRow()
            if row < 0:
                self.statusBar().showMessage("請先選取要更換的分鏡")
                return
            scene = self.document.data["scenes"][row]["id"]
        filter_type = "MP4 分鏡 (*.mp4 *.m4v)" if shots else "素材 (*.png *.jpg *.jpeg *.webp *.bmp *.gif *.mp4 *.m4v *.mov *.mkv *.webm *.mp3 *.wav *.flac *.m4a *.ogg *.opus)"
        if scene:
            pick, _ = QFileDialog.getOpenFileName(self, "更換本鏡 MP4", "", filter_type)
            paths = [pick] if pick else []
        else:
            paths, _ = QFileDialog.getOpenFileNames(self, "匯入素材", "", filter_type)
        if not paths:
            return
        snapshot = StudioDocument(self.document.path, deepcopy(self.document.data))
        start = self.current_us
        if shots and not scene:
            start = max([start, *(s["end_us"] for s in snapshot.data["scenes"])])
        def ordered(name):
            return tuple((1, int(token)) if token.isdigit() else (0, token.casefold())
                         for token in re.split(r"(\d+)", Path(name).name))

        def execute(task):
            at, first_clip, first_asset, failures, count = start, None, None, [], 0
            for index, path in enumerate(sorted(paths, key=ordered), 1):
                task.checkpoint()
                task.signals.progress.emit(f"匯入素材 {index}/{len(paths)}")
                try:
                    if shots:
                        response = link_shot(snapshot, Path(path), at, scene)
                        clip = next(clip for clip in snapshot.data["clips"] if clip["id"] == response["clip_id"])
                        asset_id = clip["source_id"]
                        at = response["end_us"]
                    else:
                        asset, clip = import_media(snapshot, Path(path), None if library_only else at)
                        asset_id = asset["id"]
                    count += 1
                    first_asset = first_asset or asset_id
                    if clip is not None:
                        first_clip = first_clip or clip["id"]
                except (OSError, RuntimeError, ValueError, KeyError, TypeError) as error:
                    failures.append(f"{Path(path).name} · {error}")
            return snapshot, first_clip, first_asset, count, failures

        worker = StudioTask(execute)
        self.pending_import = worker
        self.stop_playing()
        worker.signals.ready.connect(self.import_ready)
        worker.signals.error.connect(self.import_error)
        worker.signals.progress.connect(self.statusBar().showMessage)
        QThreadPool.globalInstance().start(worker)

    def import_error(self, error):
        self.pending_import = None
        if not self.closed:
            self.statusBar().showMessage(error)

    def import_ready(self, result):
        self.pending_import = None
        if self.closed:
            return
        snapshot, first_clip, first_asset, count, failures = result
        if first_asset:
            self.record(self.document.data)
            self.document.data = snapshot.data
            selection = self.selected["id"] if self.selected else None
            if first_clip:
                clip = next(c for c in self.document.data["clips"] if c["id"] == first_clip)
                self.current_us = first_visible_us(clip["start_us"], clip["end_us"], self.document.fps)
                selection = first_clip
            self.apply_edit(selection, audio_changed=bool(first_clip))
            self.refresh_assets(first_asset)
        self.statusBar().showMessage(f"匯入 {count} 項素材" + (f" · {len(failures)} 項失敗。{failures[0]}" if failures else ""))

    def add_caption(self):
        if self.pending_import:
            return
        value, accepted = QInputDialog.getMultiLineText(self, "在游標加入歌詞", "歌詞")
        if not accepted or not value:
            return
        p = self.document.data
        track = next((t for t in p["tracks"] if t["kind"] == "lyrics" and not t.get("locked")), None)
        if track is None:
            self.statusBar().showMessage("請先解除歌詞軌鎖定")
            return
        previous = deepcopy(p)
        start = min(self.current_us, p["duration_us"] - 1)
        clip_id = uuid4().hex
        p["clips"].append({"id":clip_id, "track_id":track["id"], "label":value, "start_us":start,
                           "end_us":min(p["duration_us"], start+4*SECOND), "source_in_us":0,
                           "transform":{"x":.5,"y":.5,"scale":1,"rotation":0,"opacity":1},
                           "effects":[], "keyframes":[], "caption":{"text":value,"words":[]}})
        self.record(previous)
        self.apply_edit(clip_id, audio_changed=False)

    def caption_clip(self):
        if self.pending_import or not self.selected or not self.selected.get("caption"):
            return None
        return self.selected if not any(t["id"] == self.selected["track_id"] and t.get("locked")
                                       for t in self.document.data["tracks"]) else None

    def edit_caption(self):
        clip = self.caption_clip()
        if not clip:
            return
        text, accepted = QInputDialog.getMultiLineText(self, "編輯所選歌詞", "歌詞", clip["caption"]["text"])
        if accepted:
            self.record(deepcopy(self.document.data))
            clip["label"] = clip["caption"]["text"] = text
            clip["caption"]["words"] = []
            self.apply_edit(clip["id"], audio_changed=False)

    def stamp_caption(self):
        clip = self.caption_clip()
        if not clip:
            return
        self.record(deepcopy(self.document.data))
        clip["start_us"] = min(self.current_us, clip["end_us"] - 1)
        clip["caption"]["singing_start_us"] = clip["start_us"]
        clip["caption"]["words"] = []
        self.apply_edit(clip["id"], audio_changed=False)

    def prepare_words(self):
        from PySide6.QtCore import QTextBoundaryFinder
        clip = self.caption_clip()
        if not clip:
            return
        text = clip["caption"]["text"]
        finder = QTextBoundaryFinder(QTextBoundaryFinder.Grapheme, text)
        encoded = text.encode("utf-16-le")
        boundaries = [0]
        while (offset := finder.toNextBoundary()) != -1:
            boundaries.append(offset * 2)
        words = [encoded[a:b].decode("utf-16-le") for a,b in zip(boundaries,boundaries[1:])]
        delta = clip["end_us"] - clip["start_us"]
        if not words or len(words) > delta:
            return
        self.record(deepcopy(self.document.data))
        offset = clip.get("content_offset_us", 0)
        clip["caption"]["words"] = [{"text":word, "start_us":offset+i*delta//len(words),
                                      "end_us":offset+(i+1)*delta//len(words)} for i,word in enumerate(words)]
        clip["caption"]["karaoke"] = "sweep"
        self.apply_edit(clip["id"], audio_changed=False)

    def stamp_word(self):
        clip = self.caption_clip()
        index = self.words.currentRow()
        if not clip or not 0 <= index < len(clip["caption"]["words"]):
            return
        items = clip["caption"]["words"]
        previous = items[index-1] if index else None
        following = items[index+1] if index+1 < len(items) else None
        delta = content_length(clip)
        start = max(previous["start_us"]+1 if previous else 0, min(
            self.current_us-content_start(clip), (following["start_us"] if following else delta)-1
        ))
        self.record(deepcopy(self.document.data))
        items[index]["start_us"] = start
        items[index]["end_us"] = max(items[index]["end_us"], start)
        if previous:
            previous["end_us"] = start
        self.apply_edit(clip["id"], audio_changed=False)
        self.words.setCurrentRow(min(index+1, len(items)-1))

    def add_tap(self):
        if self.pending_import:
            return
        self.record(deepcopy(self.document.data))
        pos = self.current_us
        self.document.data["rhythm"]["raw_taps"].append({"time_us":pos, "sample":pos*RATE//SECOND})
        self.read_document()

    def enqueue_export(self):
        hint = self.project_location_hint().with_suffix(".mp4")
        hint = self.last_directory("output", hint.parent) / hint.name
        name, selected = QFileDialog.getSaveFileName(self, "加入輸出佇列", str(hint),
            "MP4 (*.mp4);;WebM (*.webm);;PNG 目前畫格 (*.png);;WAV 混音 (*.wav);;便攜專案 (*.zip)")
        if not name:
            return
        path = Path(name)
        self.settings.setValue("directories/output", str(path.parent))
        if not path.suffix:
            match = re.search(r"\*\.(\w+)", selected)
            path = path.with_suffix("."+match.group(1) if match else ".mp4")
        document = StudioDocument(self.document.path, deepcopy(self.document.data))
        if path.suffix in CORE_CODECS:
            document.data["export"]["codec"] = CORE_CODECS[path.suffix]
        self.exports.append((document, path, min(self.current_us, self.document.duration_us-1)))
        self.start_export()

    def start_export(self):
        if self.closed or self.pending_export or not self.exports:
            return
        document, path, cursor = self.exports.pop(0)
        def execute(task):
            if path.suffix == ".zip":
                pack_project(document, path)
            elif path.suffix == ".png":
                export_frame(document, path, cursor, checkpoint=task.checkpoint)
            elif path.suffix == ".wav":
                export_audio(document, path, checkpoint=task.checkpoint)
            else:
                render_studio(document, path, checkpoint=task.checkpoint,
                    progress=lambda phase,n,total:task.signals.progress.emit(
                        f"{phase} {n}/{total}" if total else phase
                    ))
            return path
        worker = StudioTask(execute)
        self.pending_export = worker
        self.cancel_output.setEnabled(True)
        worker.signals.ready.connect(lambda path: self.finish_export(f"已輸出 {path.name}"))
        worker.signals.error.connect(self.finish_export)
        worker.signals.progress.connect(self.statusBar().showMessage)
        QThreadPool.globalInstance().start(worker)

    def finish_export(self, message):
        self.pending_export = None
        self.cancel_output.setEnabled(False)
        if not self.closed:
            self.statusBar().showMessage(message)
            self.start_export()

    def cancel_export(self):
        if self.pending_export:
            self.pending_export.cancelled.set()
            self.statusBar().showMessage("正在取消目前輸出")

    def save_document(self) -> bool:
        if self.untitled:
            if self.pending_import or self.pending_split:
                self.statusBar().showMessage("素材作業完成後即可儲存專案")
                return False
            hint = self.project_location_hint()
            dialog = QFileDialog(self, "儲存專案", str(hint.parent), PROJECT_FILTER)
            dialog.setAcceptMode(QFileDialog.AcceptSave)
            dialog.setDefaultSuffix("wdmv")
            dialog.selectFile(hint.name)
            if not dialog.exec():
                return False
            path = Path(dialog.selectedFiles()[0])
            if path.suffix.lower() != ".wdmv":
                self.statusBar().showMessage("專案檔請使用 .wdmv 副檔名")
                return False
            if path.parent.resolve().is_relative_to(self.workspace):
                self.statusBar().showMessage("請選擇長期存放專案的資料夾")
                return False
            target = self.save_untitled(path)
            if target is None:
                return False
            self.document = target
            for state, _ in (*self.previous_edits, *self.next_edits):
                state["title"] = target.data["title"]
            self.untitled = False
            self.autosave.setEnabled(True)
            self.setWindowTitle(f"WhiteDragon MV Studio · {target.data['title']}")
            self.apply_edit(self.selected["id"] if self.selected else None, audio_changed=False)
        else:
            try:
                self.document.save()
            except (ValueError, OSError) as error:
                self.statusBar().showMessage(str(error))
                return False
        self.saved_data = deepcopy(self.document.data)
        self.settings.setValue("directories/project", str(self.document.path.parent))
        self.draft_timer.stop()
        self.statusBar().showMessage("已儲存 .wdmv")
        return True

    def save_untitled(self, path: Path) -> StudioDocument | None:
        document = self.document
        history = tuple(state for state, _ in (*self.previous_edits, *self.next_edits))
        loop = QEventLoop(self)
        results = []

        def complete(result):
            results.append(result)
            loop.quit()

        worker = StudioTask(lambda _: save_new_project(document, path, history))
        worker.signals.ready.connect(complete, Qt.QueuedConnection)
        worker.signals.error.connect(complete, Qt.QueuedConnection)
        self.saving = True
        self.setEnabled(False)
        self.statusBar().showMessage("儲存專案與素材中…")
        try:
            QThreadPool.globalInstance().start(worker)
            loop.exec()
        finally:
            self.setEnabled(True)
            self.saving = False
            loop.deleteLater()
        result = results[0] if results else "儲存程序已中斷"
        if isinstance(result, str):
            self.statusBar().showMessage(result)
            return None
        return result

    def stop_playing(self):
        if self.audio is not None:
            self.audio.stop()
        self.play.setText("播放")

    def play_audio(self):
        if not self.audio or self.closed:
            return
        rate = (Fraction(1), Fraction(3, 4), Fraction(1, 2))[self.speed.currentIndex()]
        try:
            self.audio.start(self.current_us * RATE // SECOND, rate, None)
        except Exception as error:
            self.statusBar().showMessage(f"無法啟動裝置。{error}")
            self.play.setText("播放")
        else:
            self.play.setText("暫停")

    def mix_ready(self, pcm, analysis, revision):
        self.pending_mix = None
        if self.closed:
            return
        self.play.setEnabled(True)
        if revision == self.revision:
            self.audio = NativeAudio(pcm)
            self.analysis = analysis
            self.renderer.analysis = analysis
            self.renderer.last_signature = None
            self.play_audio()

    def mix_error(self, error):
        self.pending_mix = None
        if not self.closed:
            self.play.setEnabled(True)
            self.statusBar().showMessage(error)

    def toggle_play(self):
        if self.audio and self.audio.stream:
            self.tick()
            self.stop_playing()
        elif self.audio:
            if self.current_us >= self.document.duration_us - 1000:
                self.seek(0)
            self.play_audio()
        elif not self.pending_mix:
            worker = PreviewMix(self.document, self.revision, self.listen.currentData())
            worker.signals.ready.connect(self.mix_ready)
            worker.signals.error.connect(self.mix_error)
            self.play.setEnabled(False)
            self.pending_mix = worker
            QThreadPool.globalInstance().start(worker)

    def change_rate(self):
        if self.audio and self.audio.stream:
            self.play_audio()

    def seek(self, us):
        self.current_us = max(0, min(us, self.document.duration_us))
        if self.audio and self.audio.stream:
            self.play_audio()
        self.paint_scene()

    def tick(self):
        if not self.audio or not self.audio.stream:
            return
        value = self.audio.position()
        if value is not None:
            self.current_us = min(value * SECOND // RATE, self.document.duration_us)
        if not self.audio.stream.active:
            self.stop_playing()
        self.paint_scene()

    def paint_scene(self):
        if self.closed:
            return
        try:
            t = Fraction(min(self.current_us, self.document.duration_us - 1), SECOND)
            image = self.renderer.image_at((t*self.document.fps // 1)/self.document.fps)
        except (OSError, ValueError, RuntimeError) as error:
            self.statusBar().showMessage(str(error))
            return
        canvas = QImage(image.tobytes(), image.width, image.height, image.width * 3, QImage.Format_RGB888)
        self.canvas.setPixmap(QPixmap.fromImage(canvas).scaled(self.canvas.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.time.setText(stamp(self.current_us).replace(",", "."))
        self.timeline.set_position(self.current_us)
        if not self.seekbar.isSliderDown():
            self.seekbar.setValue(self.current_us // 1000)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        QTimer.singleShot(0, self.paint_scene)

    def closeEvent(self, event):
        if self.pending_export or self.exports:
            self.statusBar().showMessage("輸出仍在進行。請等候完成，或先取消輸出。", 6000)
            event.ignore()
            return
        if self.saving or not self.confirm_leave_project():
            event.ignore()
            return
        self.closed = True
        if self.pending_import:
            self.pending_import.cancelled.set()
        self.renderer.close()
        if self.draft_timer.isActive():
            self.write_draft()
        if self.pending_split:
            self.pending_split.cancelled.set()
        self.stop_playing()
        super().closeEvent(event)


def recover_draft(document: StudioDocument, parent=None) -> None:
    draft = document.path.with_suffix(".autosave.wdmv")
    saved = document.path.stat().st_mtime_ns if document.path.exists() else 0
    if draft.is_file() and draft.stat().st_mtime_ns > saved:
        reply = QMessageBox.question(parent, "恢復專案草稿", "找到比原專案新的自動儲存資料，是否恢復？")
        if reply == QMessageBox.Yes:
            try:
                document.data = StudioDocument.load(draft).data
            except (OSError, ValueError, KeyError, TypeError) as error:
                QMessageBox.warning(parent, "草稿無法載入", str(error))


def launch_workbench(document=None, *, on_ready=None, safe_startup=False):
    options = ["WhiteDragonMVStudio", "-style", "Fusion"] if sys.platform == "win32" else []
    app = QApplication(options)
    icon = QIcon(str(Path(__file__).with_name("WhiteDragon.ico")))
    if not icon.isNull():
        app.setWindowIcon(icon)
    if document is not None and not isinstance(document, StudioDocument):
        path = document.expanduser().absolute()
        if not path.suffix:
            path = path.with_suffix(".wdmv")
        if path.exists():
            document = StudioDocument.load(path)
        else:
            document = StudioDocument.blank(path.parent.resolve(strict=True) / path.name)
    if document is not None:
        recover_draft(document)
    with tempfile.TemporaryDirectory(prefix="wdmv-", ignore_cleanup_errors=True) as workspace:
        view = Workbench(document, Path(workspace), safe_startup=safe_startup)
        view.show()
        if on_ready is not None:
            QTimer.singleShot(0, lambda: on_ready(app, view))
        result = app.exec()
        QThreadPool.globalInstance().waitForDone()
        return result
