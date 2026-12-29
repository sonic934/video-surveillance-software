"""Панель PTZ как в макете: крестовина, зум и список пресетов."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from nvr.models import PtzPreset
from nvr.ui import strings as S


class PtzPanel(QWidget):
    moveRequested = Signal(float, float, float)
    stopRequested = Signal()
    gotoPreset = Signal(str)
    setPreset = Signal(str)
    refreshPresets = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("PtzPanel")
        self.setFixedWidth(188)
        self._presets: list[PtzPreset] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        title = QLabel("PTZ")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet("font-size: 14px; font-weight: 600;")
        layout.addWidget(title)

        pad = QGridLayout()
        pad.setSpacing(6)
        self.btn_up = self._round("▲")
        self.btn_down = self._round("▼")
        self.btn_left = self._round("◀")
        self.btn_right = self._round("▶")
        pad.addWidget(self.btn_up, 0, 1, Qt.AlignmentFlag.AlignCenter)
        pad.addWidget(self.btn_left, 1, 0, Qt.AlignmentFlag.AlignCenter)
        pad.addWidget(self.btn_right, 1, 2, Qt.AlignmentFlag.AlignCenter)
        pad.addWidget(self.btn_down, 2, 1, Qt.AlignmentFlag.AlignCenter)
        layout.addLayout(pad)

        zoom = QHBoxLayout()
        self.btn_zin = self._zoom("+")
        self.btn_zout = self._zoom("−")
        zoom.addStretch(1)
        zoom.addWidget(self.btn_zin)
        zoom.addSpacing(16)
        zoom.addWidget(self.btn_zout)
        zoom.addStretch(1)
        layout.addLayout(zoom)

        self.preset_combo = QComboBox()
        self.preset_combo.setObjectName("PresetCombo")
        self.preset_combo.addItem("Пресеты")
        layout.addWidget(self.preset_combo)

        row = QHBoxLayout()
        self.btn_goto = QPushButton("Перейти")
        self.btn_set = QPushButton("Задать")
        self.btn_goto.setMinimumWidth(78)
        self.btn_set.setMinimumWidth(72)
        row.addWidget(self.btn_goto)
        row.addWidget(self.btn_set)
        layout.addLayout(row)
        self.hint = QLabel("")
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("color: #9aa3b2; font-size: 11px;")
        layout.addWidget(self.hint)
        layout.addStretch(1)

        self._bind_hold(self.btn_left, -0.5, 0.0, 0.0)
        self._bind_hold(self.btn_right, 0.5, 0.0, 0.0)
        self._bind_hold(self.btn_up, 0.0, 0.5, 0.0)
        self._bind_hold(self.btn_down, 0.0, -0.5, 0.0)
        self._bind_hold(self.btn_zin, 0.0, 0.0, 0.5)
        self._bind_hold(self.btn_zout, 0.0, 0.0, -0.5)
        self.btn_goto.clicked.connect(self._goto)
        self.btn_set.clicked.connect(self._set)
        self.preset_combo.activated.connect(self._goto_index)
        self.set_enabled_ptz(False)

    def _round(self, text: str) -> QPushButton:
        btn = QPushButton(text)
        btn.setObjectName("PtzRound")
        return btn

    def _zoom(self, text: str) -> QPushButton:
        btn = QPushButton(text)
        btn.setObjectName("PtzZoom")
        return btn

    def _bind_hold(self, button: QPushButton, pan: float, tilt: float, zoom: float) -> None:
        button.pressed.connect(lambda: self.moveRequested.emit(pan, tilt, zoom))
        button.released.connect(self.stopRequested.emit)

    def set_enabled_ptz(self, enabled: bool) -> None:
        for widget in (
            self.btn_up,
            self.btn_down,
            self.btn_left,
            self.btn_right,
            self.btn_zin,
            self.btn_zout,
            self.btn_goto,
            self.btn_set,
            self.preset_combo,
        ):
            widget.setEnabled(enabled)
        self.hint.setText("" if enabled else S.PTZ_UNSUPPORTED)

    def set_presets(self, presets: list[PtzPreset]) -> None:
        self._presets = presets
        self.preset_combo.blockSignals(True)
        self.preset_combo.clear()
        self.preset_combo.addItem("Пресеты")
        for preset in presets:
            self.preset_combo.addItem(preset.name or preset.token, preset.token)
        self.preset_combo.blockSignals(False)

    def _goto_index(self, index: int) -> None:
        if index <= 0:
            return
        token = self.preset_combo.itemData(index)
        if token:
            self.gotoPreset.emit(str(token))

    def _goto(self) -> None:
        self._goto_index(self.preset_combo.currentIndex())

    def _set(self) -> None:
        name = f"Пресет {max(1, self.preset_combo.count())}"
        self.setPreset.emit(name)
