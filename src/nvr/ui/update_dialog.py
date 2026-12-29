"""Диалоги проверки и загрузки обновления."""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QMessageBox,
    QProgressDialog,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from nvr import __version__
from nvr.update import (
    ReleaseInfo,
    can_self_update,
    launch_installer,
    download_file,
    fetch_latest_release,
    is_newer,
    update_staging_path,
    verify_download,
)

log = logging.getLogger(__name__)


class CheckWorker(QThread):
    found = Signal(object)
    current = Signal()
    failed = Signal(str)

    def run(self) -> None:  # noqa: N802
        try:
            release = fetch_latest_release()
        except Exception as exc:
            self.failed.emit(str(exc))
            return
        if is_newer(release.version, __version__):
            self.found.emit(release)
        else:
            self.current.emit()


class DownloadWorker(QThread):
    progress = Signal(int, int)
    finished_ok = Signal(str)
    failed = Signal(str)

    def __init__(self, release: ReleaseInfo, dest: Path, parent=None) -> None:
        super().__init__(parent)
        self.release = release
        self.dest = dest

    def run(self) -> None:  # noqa: N802
        try:
            download_file(self.release.exe_url, self.dest, progress=lambda done, total: self.progress.emit(done, total))
            verify_download(self.dest, self.release.sha256_url)
        except Exception as exc:
            self.failed.emit(str(exc))
            return
        self.finished_ok.emit(str(self.dest))


class UpdateDialog(QDialog):
    def __init__(self, release: ReleaseInfo, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.release = release
        self.setWindowTitle("Доступно обновление")
        self.resize(520, 360)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"Установлена версия {__version__}. Доступна версия {release.version}."))
        notes = QTextEdit()
        notes.setReadOnly(True)
        notes.setPlainText(release.notes or "Описание изменений не указано.")
        layout.addWidget(notes)
        buttons = QDialogButtonBox()
        self.btn_install = buttons.addButton("Обновить", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("Позже", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


def offer_update(parent: QWidget, release: ReleaseInfo) -> bool:
    dialog = UpdateDialog(release, parent)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return False
    if not can_self_update():
        QMessageBox.information(
            parent,
            "Обновление",
            "Автоустановка доступна в установленной программе. Сейчас запущена версия из исходников.",
        )
        return False
    dest = update_staging_path(release.asset_name or "OnvifNvr-Setup.exe")
    log.info("Обновление: версия %s, загрузка в %s", release.version, dest)
    progress = QProgressDialog("Загрузка обновления…", "Отмена", 0, 100, parent)
    progress.setWindowTitle("Обновление")
    progress.setMinimumDuration(0)
    progress.setValue(0)
    worker = DownloadWorker(release, dest, parent)

    def on_progress(done: int, total: int) -> None:
        if total > 0:
            progress.setMaximum(100)
            progress.setValue(min(100, int(done * 100 / total)))
        else:
            progress.setMaximum(0)

    def on_ok(path: str) -> None:
        progress.close()
        try:
            launch_installer(Path(path))
        except Exception as exc:
            log.exception("Не удалось установить обновление")
            QMessageBox.warning(parent, "Обновление", f"Не удалось установить обновление: {exc}")
            return
        log.info("Установщик обновления запущен, программа закрывается сразу, без диалога")
        window = parent.window()
        quit_app = getattr(window, "request_quit", None)
        if callable(quit_app):
            quit_app()
        else:
            window.close()
            app = QApplication.instance()
            if app is not None:
                app.quit()

    def on_fail(message: str) -> None:
        progress.close()
        QMessageBox.warning(parent, "Обновление", f"Не удалось скачать обновление: {message}")

    worker.progress.connect(on_progress)
    worker.finished_ok.connect(on_ok)
    worker.failed.connect(on_fail)
    progress.canceled.connect(worker.terminate)
    worker.start()
    progress.exec()
    return True
