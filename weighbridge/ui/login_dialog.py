"""Touch-friendly role-based Login Dialog."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from weighbridge.auth.security import UserSession
from weighbridge.db.repositories import UserRepository


class LoginDialog(QDialog):
    """Authenticates Admin, Operator, or Viewer users."""

    def __init__(self, user_repo: UserRepository, parent=None) -> None:
        super().__init__(parent)
        self.user_repo = user_repo
        self.session: UserSession | None = None

        self.setWindowTitle("WeighBridge Auto Logger — Sign In")
        self.setModal(True)
        self.setMinimumWidth(440)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(14)

        title = QLabel("WeighBridge Auto Logger")
        title.setStyleSheet("font-size: 22px; font-weight: 800; color: #0F172A;")
        subtitle = QLabel("Sign in with your assigned role (Admin, Operator, or Viewer)")
        subtitle.setStyleSheet("font-size: 13px; color: #475569;")
        root.addWidget(title)
        root.addWidget(subtitle)

        card = QFrame()
        card.setObjectName("Card")
        form = QFormLayout(card)
        form.setContentsMargins(18, 18, 18, 18)
        form.setSpacing(12)

        self.username_edit = QLineEdit()
        self.username_edit.setPlaceholderText("Enter username (e.g. admin or operator)")
        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_edit.setPlaceholderText("Enter password")
        self.password_edit.returnPressed.connect(self._attempt_login)

        form.addRow("Username:", self.username_edit)
        form.addRow("Password:", self.password_edit)
        root.addWidget(card)

        # Quick-select role username buttons (passwords stay in .env or user input)
        hint_lbl = QLabel("Quick-select account (credentials configured in .env):")
        hint_lbl.setStyleSheet("font-size: 12px; color: #64748B;")
        root.addWidget(hint_lbl)

        quick_row = QHBoxLayout()
        for uname, label in (
            ("admin", "Admin"),
            ("operator", "Operator"),
            ("viewer", "Viewer"),
        ):
            btn = QPushButton(label)
            btn.setMinimumHeight(34)
            btn.setStyleSheet("font-size: 12px; padding: 4px 8px;")
            btn.clicked.connect(lambda _=False, u=uname: self._fill(u))
            quick_row.addWidget(btn)
        root.addLayout(quick_row)

        btn_row = QHBoxLayout()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        login_btn = QPushButton("Sign In")
        login_btn.setObjectName("PrimaryBtn")
        login_btn.setDefault(True)
        login_btn.clicked.connect(self._attempt_login)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(login_btn, 1)
        root.addLayout(btn_row)

        self.username_edit.setFocus(Qt.FocusReason.ActiveWindowFocusReason)

    def _fill(self, username: str) -> None:
        self.username_edit.setText(username)
        self.password_edit.clear()
        self.password_edit.setFocus()

    def _attempt_login(self) -> None:
        uname = self.username_edit.text().strip()
        pwd = self.password_edit.text()
        if not uname or not pwd:
            QMessageBox.warning(self, "Missing Credentials", "Please enter both username and password.")
            return
        session = self.user_repo.authenticate(uname, pwd)
        if session is None:
            QMessageBox.critical(self, "Login Failed", "Invalid username, password, or inactive account.")
            self.password_edit.clear()
            self.password_edit.setFocus()
            return
        self.session = session
        self.accept()
