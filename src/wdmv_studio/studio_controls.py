"""Shared desktop control styles and the project gain editor."""

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractSpinBox, QDoubleSpinBox, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QSlider, QVBoxLayout, QWidget,
)


WORKBENCH_STYLE = """
QWidget {
    background: #191723;
    color: #eee9f5;
}
QPushButton, QComboBox, QDoubleSpinBox, QLineEdit {
    background: #30283e;
    border: 1px solid #544663;
    border-radius: 5px;
    padding: 4px 8px;
    min-height: 20px;
}
QPushButton:hover, QComboBox:hover, QDoubleSpinBox:hover, QLineEdit:hover {
    background: #403450;
    border-color: #aa91c2;
}
QPushButton:pressed, QComboBox:on {
    background: #503e65;
}
QPushButton:focus, QComboBox:focus, QDoubleSpinBox:focus, QLineEdit:focus, QCheckBox:focus {
    border: 1px solid #c9a8f5;
}
QPushButton:disabled, QComboBox:disabled, QDoubleSpinBox:disabled, QLineEdit:disabled {
    color: #95899f;
    background: #231f2e;
    border-color: #383043;
}
QPushButton[role="primary"] {
    background: #d5b9f5;
    color: #221632;
    border-color: #e0c9fd;
    font-weight: 600;
}
QPushButton[role="primary"]:hover { background: #e5cef9; }
QPushButton[role="primary"]:pressed { background: #b99cde; }
QPushButton[role="primary"]:disabled {
    background: #2e263b;
    color: #afa0bf;
    border-color: #514260;
}
QPushButton[role="danger"] {
    color: #ffc7d6;
    border-color: #795264;
}
QPushButton[role="danger"]:disabled { color: #95899f; border-color: #383043; }
QPushButton[role="step"] {
    background: #3b304b;
    color: #f4e8ff;
    font-size: 16px;
    font-weight: 600;
    padding: 3px 4px;
    min-height: 22px;
}
QPushButton[role="step"]:hover { background: #4b3c5e; }
QPushButton[role="step"]:pressed { background: #54416a; }
QPushButton[role="step"]:disabled { background: #231f2e; color: #95899f; }
QPushButton[role="navigation"], QPushButton[role="section"] {
    min-height: 24px;
    padding: 3px 6px;
}
QPushButton[role="navigation"]:checked, QPushButton[role="section"]:checked {
    color: #fbf3ff;
    background: #513c6c;
    border: 1px solid #bc98e8;
    border-bottom: 2px solid #e0c1ff;
    font-weight: 600;
}
QFrame#projectCommands { background: #221d2e; border-bottom: 1px solid #423650; }
QFrame#sectionPicker { background: #211c2c; border-bottom: 1px solid #423650; }
QWidget#volumePage {
    background: #1c1828;
}
QWidget[volumeGroup="true"] {
    background: #272133;
    border: 1px solid #423651;
    border-radius: 6px;
}
QWidget[volumeGroup="true"] QLabel {
    background: transparent;
    border: 0;
}
QLabel[role="volumeTitle"] { color: #f6eaff; font-weight: 600; }
QLabel[role="detail"] { color: #c7b9d4; }
QLabel[role="detail"]:disabled { color: #b3a7be; }
QProgressBar#stemProgress {
    background: #30283e;
    border: 1px solid #544663;
    border-radius: 5px;
}
QProgressBar#stemProgress::chunk { background: #be9ce4; border-radius: 4px; }
QMenuBar {
    background: transparent;
    spacing: 2px;
}
QMenuBar::item { padding: 5px 8px; }
QMenuBar::item:selected, QMenuBar::item:pressed, QMenu::item:selected {
    background: #4d3b64;
}
QMenu { border: 1px solid #625071; background: #272031; padding: 4px; }
QMenu::item { padding: 6px 24px 6px 10px; }
QMenu::item:disabled { color: #a394b0; }
QDockWidget::title { background: #272133; padding: 3px 6px; }
QListWidget {
    background: #221e2e;
    alternate-background-color: #282036;
    border: 1px solid #453851;
    border-radius: 4px;
}
QListWidget::item { min-height: 23px; padding: 1px 4px; }
QListWidget::item:selected, QComboBox QAbstractItemView::item:selected {
    color: #fff4ff;
    background: #513c6c;
}
QCheckBox { spacing: 7px; min-height: 23px; padding: 1px 4px; border: 1px solid transparent; }
QCheckBox:disabled { color: #9a8ba6; }
QCheckBox::indicator { width: 15px; height: 15px; }
QSlider#previewSeek { background: #191723; border: 0; }
QSlider[volumeSlider="true"] { background: #272133; border: 0; }
QSlider::groove:horizontal { height: 5px; background: #514363; border-radius: 2px; }
QSlider::sub-page:horizontal { background: #9670bf; border-radius: 2px; }
QSlider::handle:horizontal {
    width: 16px;
    margin: -6px 0;
    background: #d5b9f5;
    border: 1px solid #f0dafd;
    border-radius: 8px;
}
QSlider::handle:horizontal:hover, QSlider::handle:horizontal:focus { background: #f1d9ff; }
QSlider::handle:horizontal:disabled { background: #665873; border-color: #83758e; }
QSlider::sub-page:horizontal:disabled { background: #62526f; }
"""


def step_buttons(field, label, layout):
    """Put full-height step buttons beside an editable numeric value."""
    field.setButtonSymbols(QAbstractSpinBox.NoButtons)
    field.setAccessibleName(label)
    field.setAlignment(Qt.AlignCenter)
    buttons = []
    for text, operation, step in (("−", "降低", field.stepDown), ("+", "提高", field.stepUp)):
        button = QPushButton(text)
        button.setProperty("role", "step")
        button.setMinimumWidth(32)
        button.setAccessibleName(f"{operation}{label}")
        button.setToolTip(f"{operation}{label}")
        button.clicked.connect(step)
        buttons.append(button)
    layout.addWidget(buttons[0])
    layout.addWidget(field, 1)
    layout.addWidget(buttons[1])
    return buttons


class VolumeEditor(QWidget):
    """Commit a single project edit after each volume gesture."""

    changed = Signal(float)

    def __init__(self, label):
        super().__init__()
        self.setProperty("volumeGroup", True)
        self.setAttribute(Qt.WA_StyledBackground, True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(3)
        title = QLabel(label)
        title.setProperty("role", "volumeTitle")
        layout.addWidget(title)
        self.description = QLabel()
        self.description.setProperty("role", "detail")
        self.description.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        layout.addWidget(self.description)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setProperty("volumeSlider", True)
        self.slider.setAccessibleName(f"{label}滑桿")
        self.slider.setRange(0, 3000)
        self.slider.setSingleStep(10)
        self.slider.setPageStep(100)
        self.slider.setMinimumHeight(23)
        self.slider.setToolTip(f"拖曳調整{label}，放開後套用")
        self.slider.valueChanged.connect(self.slide)
        self.slider.sliderReleased.connect(lambda: self.changed.emit(self.value.value()))
        layout.addWidget(self.slider)

        buttons = QHBoxLayout()
        buttons.setSpacing(4)
        self.value = QDoubleSpinBox()
        self.value.setRange(0, 300)
        self.value.setDecimals(1)
        self.value.setSuffix(" %")
        self.value.setSingleStep(5)
        self.value.setKeyboardTracking(False)
        self.value.valueChanged.connect(self.changed)
        self.down, self.up = step_buttons(self.value, label, buttons)
        self.down.setToolTip(f"降低{label} 5 個百分點")
        self.up.setToolTip(f"提高{label} 5 個百分點")
        self.reset = QPushButton("重設")
        self.reset.setAccessibleName(f"重設{label}")
        self.reset.setToolTip(f"將{label}設回 100%")
        self.reset.clicked.connect(lambda: self.value.setValue(100))
        buttons.addWidget(self.reset)
        layout.addLayout(buttons)
        self.setFocusProxy(self.slider)

    def slide(self, value):
        if self.slider.isSliderDown():
            with QSignalBlocker(self.value):
                self.value.setValue(value / 10)
        else:
            self.value.setValue(value / 10)

    def sync(self, name, percent, editable):
        self.description.setToolTip(name)
        self.show_description()
        self.setEnabled(editable)
        with QSignalBlocker(self.slider), QSignalBlocker(self.value):
            self.slider.setValue(round(percent * 10))
            self.value.setValue(percent)
        self.down.setEnabled(percent > 0)
        self.up.setEnabled(percent < 300)
        self.reset.setEnabled(percent != 100)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.show_description()

    def show_description(self):
        self.description.setText(self.description.fontMetrics().elidedText(
            self.description.toolTip(), Qt.ElideRight, max(16, self.contentsRect().width() - 16)
        ))
