"""Вход и разблокировка программы."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
)

from nvr.users import User, authenticate


class LoginDialog(QDialog):
    def __init__(self, parent=None, unlock: bool = False) -> None:
        super().__init__(parent)
        self.user: User | None = None
        self.setWindowTitle("Разблокировка" if unlock else "Вход")
        self.setModal(True)
        layout = QVBoxLayout(self)
        hint = QLabel(
            "Введите имя и пароль, чтобы открыть программу."
            if unlock
            else "Программа защищена паролем. Введите имя пользователя и пароль."
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)
        form = QFormLayout()
        self.username = QLineEdit()
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("Пользователь", self.username)
        form.addRow("Пароль", self.password)
        layout.addLayout(form)
        self.error = QLabel("")
        self.error.setStyleSheet("color: #ff5a67;")
        self.error.setWordWrap(True)
        layout.addWidget(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Войти")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Отмена")
        buttons.accepted.connect(self._try_login)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.password.returnPressed.connect(self._try_login)

    def _try_login(self) -> None:
        user = authenticate(self.username.text(), self.password.text())
        if user is None:
            self.error.setText("Неверное имя или пароль.")
            self.password.clear()
            self.password.setFocus()
            return
        self.user = user
        self.accept()
