"""Media bin entries and the drag payload shared with the timeline."""

from PySide6.QtCore import QMimeData, Qt
from PySide6.QtGui import QDrag
from PySide6.QtWidgets import QListWidget


ASSET_MIME = "application/x-wdmv-asset"


class StudioLibrary(QListWidget):
    def __init__(self):
        super().__init__()
        self.setDragEnabled(True)
        self.setAccessibleName("素材庫")
        self.setContextMenuPolicy(Qt.CustomContextMenu)

    def mimeData(self, items):
        payload = QMimeData()
        if items:
            payload.setData(ASSET_MIME, items[0].data(Qt.UserRole).encode("utf-8"))
        return payload

    def startDrag(self, supported_actions):
        items = self.selectedItems()
        if items:
            drag = QDrag(self)
            drag.setMimeData(self.mimeData(items))
            drag.exec(Qt.CopyAction)
