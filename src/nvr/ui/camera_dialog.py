"""Диалог добавления и правки камеры, включая разделение двухлинзового кадра."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from nvr.models import (
    SPLIT_CUSTOM,
    SPLIT_LEFT_RIGHT,
    SPLIT_NONE,
    SPLIT_TOP_BOTTOM,
    Camera,
    CropRect,
)
from nvr.ui import strings as S


class CameraDialog(QDialog):
    def __init__(self, camera: Camera | None = None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Камера")
        self.resize(560, 640)
        self.camera = camera or Camera()
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit(self.camera.name)
        self.host = QLineEdit(self.camera.host)
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(self.camera.port or 80)
        self.username = QLineEdit(self.camera.username)
        self.password = QLineEdit(self.camera.password)
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.path = QLineEdit(self.camera.onvif_path or "/onvif/device_service")
        self.main_rtsp = QLineEdit(self.camera.main_rtsp)
        self.sub_rtsp = QLineEdit(self.camera.sub_rtsp)
        self.recording = QComboBox()
        self.recording.addItem("Как в общих настройках", "inherit")
        self.recording.addItem(S.RECORD_OFF, "off")
        self.recording.addItem(S.RECORD_CONTINUOUS, "continuous")
        self.recording.addItem(S.RECORD_MOTION, "motion")
        self.recording.addItem(S.RECORD_BOTH, "both")
        idx = max(0, self.recording.findData(self.camera.recording_mode))
        self.recording.setCurrentIndex(idx)
        form.addRow("Имя", self.name)
        form.addRow("IP / хост", self.host)
        form.addRow("Порт ONVIF", self.port)
        form.addRow("Логин", self.username)
        form.addRow("Пароль", self.password)
        form.addRow("Путь ONVIF", self.path)
        form.addRow("RTSP основной (необяз.)", self.main_rtsp)
        form.addRow("RTSP доп. (необяз.)", self.sub_rtsp)
        form.addRow("Запись", self.recording)
        layout.addLayout(form)

        layout.addWidget(QLabel("Двухлинзовая камера: один поток, кадр с двух объективов."))
        split_form = QFormLayout()
        self.split = QComboBox()
        self.split.addItem(S.SPLIT_NONE, SPLIT_NONE)
        self.split.addItem(S.SPLIT_TOP_BOTTOM, SPLIT_TOP_BOTTOM)
        self.split.addItem(S.SPLIT_LEFT_RIGHT, SPLIT_LEFT_RIGHT)
        self.split.addItem(S.SPLIT_CUSTOM, SPLIT_CUSTOM)
        self.split.setCurrentIndex(max(0, self.split.findData(self.camera.split_mode)))
        split_form.addRow("Разделение кадра", self.split)
        layout.addLayout(split_form)

        self.crops = QTableWidget(0, 5)
        self.crops.setHorizontalHeaderLabels(["Имя", "X", "Y", "Ширина", "Высота"])
        self.crops.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.crops)
        crop_btns = QHBoxLayout()
        add_btn = QPushButton("Добавить область")
        del_btn = QPushButton("Удалить область")
        add_btn.clicked.connect(self._add_crop)
        del_btn.clicked.connect(self._del_crop)
        crop_btns.addWidget(add_btn)
        crop_btns.addWidget(del_btn)
        crop_btns.addStretch(1)
        layout.addLayout(crop_btns)
        hint = QLabel("Координаты областей задаются долями кадра от 0 до 1. Поток открывается один раз.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self._load_crops()
        self.split.currentIndexChanged.connect(self._toggle_crops)
        self._toggle_crops()

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText(S.SAVE)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(S.CANCEL)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _toggle_crops(self) -> None:
        custom = self.split.currentData() == SPLIT_CUSTOM
        self.crops.setEnabled(custom)

    def _load_crops(self) -> None:
        crops = self.camera.custom_crops or []
        self.crops.setRowCount(0)
        for crop in crops:
            self._append_crop_row(crop)

    def _append_crop_row(self, crop: CropRect | None = None) -> None:
        crop = crop or CropRect(0, 0, 1, 0.5, f"Канал {self.crops.rowCount() + 1}")
        row = self.crops.rowCount()
        self.crops.insertRow(row)
        values = [crop.name, f"{crop.x:.3f}", f"{crop.y:.3f}", f"{crop.w:.3f}", f"{crop.h:.3f}"]
        for col, value in enumerate(values):
            self.crops.setItem(row, col, QTableWidgetItem(value))

    def _add_crop(self) -> None:
        self._append_crop_row()

    def _del_crop(self) -> None:
        row = self.crops.currentRow()
        if row >= 0:
            self.crops.removeRow(row)

    def result_camera(self) -> Camera:
        camera = self.camera
        camera.name = self.name.text().strip() or camera.host or "Камера"
        camera.host = self.host.text().strip()
        camera.port = int(self.port.value())
        camera.username = self.username.text().strip()
        camera.password = self.password.text()
        camera.onvif_path = self.path.text().strip() or "/onvif/device_service"
        camera.main_rtsp = self.main_rtsp.text().strip()
        camera.sub_rtsp = self.sub_rtsp.text().strip()
        camera.recording_mode = str(self.recording.currentData())
        camera.split_mode = str(self.split.currentData())
        crops: list[CropRect] = []
        names: list[str] = []
        for row in range(self.crops.rowCount()):
            def cell(col: int) -> str:
                item = self.crops.item(row, col)
                return item.text().strip() if item else ""

            try:
                crop = CropRect(
                    x=float(cell(1) or 0),
                    y=float(cell(2) or 0),
                    w=float(cell(3) or 1),
                    h=float(cell(4) or 1),
                    name=cell(0),
                ).clamp()
            except ValueError:
                continue
            crops.append(crop)
            names.append(crop.name)
        camera.custom_crops = crops
        if camera.split_mode == SPLIT_CUSTOM:
            camera.channel_names = names
        return camera
