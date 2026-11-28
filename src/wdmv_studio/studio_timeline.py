"""Interactive track lanes for the desktop workbench."""

from dataclasses import dataclass
from fractions import Fraction

from PySide6.QtCore import QRect, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QAbstractScrollArea

from .studio import stamp
from .studio_edit import accepts_asset, asset_span, clip_bounds
from .studio_library import ASSET_MIME
from .timebase import SECOND, ceil_fraction

LABEL = 112
RULER = 25
ROW = 33


@dataclass
class Drag:
    clip: dict
    mode: str
    x: int
    requested: int
    preview: tuple[int, int] | None = None


class StudioTimeline(QAbstractScrollArea):
    selected = Signal(str)
    located = Signal(object)
    edited = Signal(str, str, object)
    split_requested = Signal()
    delete_requested = Signal()
    asset_dropped = Signal(str, str, object)
    target_changed = Signal()

    def __init__(self):
        super().__init__()
        self.project = None
        self.clip_id = None
        self.clips = {}
        self.cursor_us = 0
        self.zoom = 1
        self.drag = None
        self.target_id = None
        self.drop_preview = None
        self.setMinimumHeight(RULER + 4 * ROW + 3)
        self.setFocusPolicy(Qt.StrongFocus)
        self.viewport().setMouseTracking(True)
        self.viewport().setAcceptDrops(True)
        self.setAccessibleName("多軌時間軸")
        self.setToolTip("點選軌道名稱設定目標軌道。拖曳片段左右邊緣可調整長度。")

    def set_project(self, project, selection):
        self.project = project
        self.clip_id = selection
        self.clips = {row["id"]: [] for row in project["tracks"]}
        for clip in project["clips"]:
            self.clips[clip["track_id"]].append(clip)
        self.drag = None
        self.drop_preview = None
        if self.target_id not in self.clips:
            self.target_id = next((track["id"] for track in project["tracks"] if track["kind"] == "audio"), None)
        self.update_scroll()
        self.viewport().update()

    def set_selection(self, selection):
        self.clip_id = selection
        self.viewport().update()

    def set_position(self, time):
        self.cursor_us = time
        self.viewport().update()

    def target_track(self):
        return next((track for track in self.project["tracks"] if track["id"] == self.target_id), None)

    def set_target(self, track_id):
        if track_id != self.target_id:
            self.target_id = track_id
            self.viewport().update()
            self.target_changed.emit()

    def reveal(self, track_id, time):
        for row, track in enumerate(self.project["tracks"]):
            if track["id"] == track_id:
                self.set_target(track_id)
                vertical = self.verticalScrollBar()
                top = row * ROW
                vertical.setValue(max(top + ROW - vertical.pageStep(), min(top, vertical.value())))
                break
        x = self.x_at(time)
        if x < LABEL or x >= self.viewport().width():
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() + x - LABEL)
        self.viewport().update()

    def set_zoom(self, zoom):
        self.zoom = zoom
        self.update_scroll()
        self.viewport().update()

    def update_scroll(self):
        if self.project is None:
            return
        viewport = self.viewport()
        width = max(1, viewport.width() - LABEL)
        height = max(1, viewport.height() - RULER)
        self.horizontalScrollBar().setPageStep(width)
        self.horizontalScrollBar().setRange(0, width * (self.zoom - 1))
        self.verticalScrollBar().setPageStep(height)
        self.verticalScrollBar().setRange(0, max(0, len(self.project["tracks"]) * ROW - height))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.update_scroll()

    def scrollContentsBy(self, dx, dy):
        self.viewport().update()

    def pixels(self):
        return max(1, self.viewport().width() - LABEL) * self.zoom

    def x_at(self, us):
        return LABEL - self.horizontalScrollBar().value() + round(us * self.pixels() / self.project["duration_us"])

    def time_at(self, x):
        return round((x - LABEL + self.horizontalScrollBar().value()) * self.project["duration_us"] / self.pixels())

    def snap_time(self, requested):
        fps = self.project["fps"]
        rate = Fraction(fps["num"], fps["den"])
        frame = round(Fraction(requested, SECOND) * rate)
        return ceil_fraction(frame * SECOND / rate)

    def clip_box(self, row, start, end):
        left, right = self.x_at(start), self.x_at(end)
        top = RULER + row * ROW - self.verticalScrollBar().value()
        return QRect(left, top + 4, max(2, right - left), ROW - 8)

    def paintEvent(self, event):
        if self.project is None:
            return
        painter = QPainter(self.viewport())
        view = self.viewport().rect()
        width = view.width()
        painter.fillRect(view, QColor("#1d1928"))
        painter.save()
        painter.setClipRect(QRect(LABEL, RULER, width - LABEL, view.height() - RULER))
        for i, track in enumerate(self.project["tracks"]):
            top = RULER + i * ROW - self.verticalScrollBar().value()
            if top+ROW <= RULER or top >= view.height():
                continue
            painter.fillRect(LABEL, top, width - LABEL, ROW-1, QColor("#221e2e" if i%2 else "#272235"))
            for clip in self.clips[track["id"]]:
                start, end = clip["start_us"], clip["end_us"]
                if self.drag and self.drag.clip is clip and self.drag.preview is not None:
                    start, end = self.drag.preview
                box = self.clip_box(i, start, end)
                if box.right() < LABEL or box.left() > width:
                    continue
                active = clip["id"] == self.clip_id
                fill = "#6d558b" if active else ("#284743" if track["kind"]=="audio" else "#413555")
                painter.fillRect(box, QColor(fill))
                painter.setPen(QColor("#d6baf4" if active else "#79658f"))
                painter.drawRect(box.adjusted(0, 0, -1, -1))
                if not track.get("locked") and box.width() > 10:
                    painter.drawLine(box.left()+3, box.top()+7, box.left()+3, box.bottom()-7)
                    painter.drawLine(box.right()-3, box.top()+7, box.right()-3, box.bottom()-7)
                label_box = box.adjusted(9, 0, -8, 0)
                painter.setPen(QColor("#f1e5fa"))
                title = painter.fontMetrics().elidedText(clip["label"], Qt.ElideRight, max(0, label_box.width()))
                painter.drawText(label_box, Qt.AlignLeft | Qt.AlignVCenter, title)
        if self.drop_preview is not None:
            row, start, end = self.drop_preview
            box = self.clip_box(row, start, end)
            painter.fillRect(box, QColor(178, 139, 244, 95))
            painter.setPen(QColor("#e8cafa"))
            painter.drawRect(box.adjusted(0, 0, -1, -1))
        painter.restore()
        painter.fillRect(0, 0, width, RULER, QColor("#292337"))
        painter.setPen(QColor("#cbbdd9"))
        for tick in range(9):
            time = self.project["duration_us"] * tick // 8
            x = self.x_at(time)
            if LABEL <= x < width:
                painter.drawText(x+3, 17, stamp(time)[3:8])
        cursor = self.x_at(self.cursor_us)
        if LABEL <= cursor < width:
            painter.setPen(QColor("#e8cafa"))
            painter.drawLine(cursor, 0, cursor, view.height())
        painter.fillRect(0, 0, LABEL, view.height(), QColor("#252132"))
        painter.setPen(QColor("#cbbdd9"))
        painter.drawText(10, 17, "軌道")
        painter.setClipRect(0, RULER, LABEL, max(0, view.height() - RULER))
        for i, track in enumerate(self.project["tracks"]):
            top = RULER + i * ROW - self.verticalScrollBar().value()
            if top + ROW <= RULER or top >= view.height():
                continue
            active = track["id"] == self.target_id
            if active:
                painter.fillRect(0, top, LABEL, ROW-1, QColor("#413453"))
                painter.fillRect(0, top, 3, ROW-1, QColor("#dcafff"))
            painter.setPen(QColor("#f3e7fa" if active else "#cbbdd9"))
            name = painter.fontMetrics().elidedText(track["name"], Qt.ElideRight, LABEL-18)
            painter.drawText(QRect(9, top, LABEL-14, ROW), Qt.AlignVCenter, name)
        painter.end()

    def row_at(self, y):
        if y >= RULER:
            row = (y - RULER + self.verticalScrollBar().value()) // ROW
            if row < len(self.project["tracks"]):
                return row
        return None

    def hit(self, point):
        row = self.row_at(point.y()) if self.project is not None else None
        if row is None or point.x() < LABEL:
            return None, None
        track = self.project["tracks"][row]
        for clip in reversed(self.clips[track["id"]]):
            box = self.clip_box(row, clip["start_us"], clip["end_us"])
            if not box.contains(point):
                continue
            if track.get("locked"):
                return clip, None
            handle = min(9, max(1, box.width()//3))
            if point.x()-box.left() < handle:
                return clip, "start"
            if box.right()-point.x() < handle:
                return clip, "end"
            return clip, "move"
        return None, None

    def mousePressEvent(self, event):
        if self.project is None or event.button() != Qt.LeftButton:
            return
        point = mouse_point(event)
        self.setFocus()
        row = self.row_at(point.y())
        if row is not None:
            self.set_target(self.project["tracks"][row]["id"])
        clip, mode = self.hit(point)
        if clip is not None:
            self.selected.emit(clip["id"])
            if mode:
                edge = clip["end_us"] if mode == "end" else clip["start_us"]
                self.drag = Drag(clip, mode, point.x(), edge)
        elif point.x() >= LABEL:
            self.located.emit(self.time_at(point.x()))

    def mouseMoveEvent(self, event):
        point = mouse_point(event)
        if self.drag is None:
            _, mode = self.hit(point)
            cursor = Qt.OpenHandCursor if mode=="move" else Qt.SizeHorCursor if mode else Qt.ArrowCursor
            self.viewport().setCursor(cursor)
            return
        self.drag_preview(point.x())
        self.viewport().update()

    def drag_preview(self, x):
        drag = self.drag
        if abs(x - drag.x) < 3 and drag.preview is None:
            return
        clip = drag.clip
        edge = clip["end_us"] if drag.mode == "end" else clip["start_us"]
        requested = edge + round((x - drag.x) * self.project["duration_us"] / self.pixels())
        drag.requested = self.snap_time(requested)
        if drag.mode == "move":
            span = clip["end_us"] - clip["start_us"]
            start = max(0, min(drag.requested, self.project["duration_us"]-span))
            drag.preview = start, start+span
        else:
            drag.preview = clip_bounds(self.project, clip, drag.mode, drag.requested)

    def mouseReleaseEvent(self, event):
        if self.drag is None or event.button() != Qt.LeftButton:
            return
        self.drag_preview(mouse_point(event).x())
        drag, self.drag = self.drag, None
        if drag.preview is not None:
            self.edited.emit(drag.clip["id"], drag.mode, drag.requested)
        self.viewport().update()

    def mouseDoubleClickEvent(self, event):
        clip, _ = self.hit(mouse_point(event))
        if clip:
            self.located.emit(clip["start_us"])

    def dragged_asset(self, mime):
        if self.project is None or not mime.hasFormat(ASSET_MIME):
            return None
        asset_id = bytes(mime.data(ASSET_MIME)).decode("utf-8", errors="replace")
        return next((asset for asset in self.project["assets"] if asset["id"] == asset_id), None)

    def dragEnterEvent(self, event):
        if self.dragged_asset(event.mimeData()):
            event.setDropAction(Qt.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        self.update_drop(event)

    def update_drop(self, event):
        asset = self.dragged_asset(event.mimeData())
        point = mouse_point(event)
        row = self.row_at(point.y()) if asset and point.x() >= LABEL else None
        self.drop_preview = None
        if row is not None and accepts_asset(self.project["tracks"][row], asset):
            start, end = asset_span(asset, self.snap_time(self.time_at(point.x())))
            self.drop_preview = row, start, end
            event.setDropAction(Qt.CopyAction)
            event.accept()
        else:
            event.ignore()
        self.viewport().update()
        return asset

    def dragLeaveEvent(self, event):
        self.drop_preview = None
        self.viewport().update()
        event.accept()

    def dropEvent(self, event):
        asset = self.update_drop(event)
        if self.drop_preview is not None:
            row, start, _ = self.drop_preview
            self.drop_preview = None
            self.asset_dropped.emit(asset["id"], self.project["tracks"][row]["id"], start)
            self.setFocus()

    def keyPressEvent(self, event):
        if not event.modifiers() and (event.key()==Qt.Key_QuoteLeft or event.text()=="`"):
            if not event.isAutoRepeat():
                self.split_requested.emit()
        elif not event.modifiers() and event.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            if not event.isAutoRepeat():
                self.delete_requested.emit()
        else:
            super().keyPressEvent(event)


def mouse_point(event):
    return event.position().toPoint() if hasattr(event, "position") else event.pos()
