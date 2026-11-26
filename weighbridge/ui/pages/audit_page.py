"""Tamper-proof Hash-Chained Audit Log viewer & integrity verifier."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from weighbridge.services.app_controller import AppController


class AuditPage(QWidget):
    """Displays hash-chained audit entries and verifies cryptographic integrity."""

    def __init__(self, controller: AppController, parent=None) -> None:
        super().__init__(parent)
        self.controller = controller

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)

        hdr = QHBoxLayout()
        title = QLabel("Tamper-Proof Audit Log (SHA-256 Hash Chain)")
        title.setObjectName("PageTitle")
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Filter by user, action, ticket, or reason...")
        self.search_edit.textChanged.connect(self.refresh)
        self.verify_btn = QPushButton("Verify Chain Integrity")
        self.verify_btn.setObjectName("PrimaryBtn")
        self.verify_btn.clicked.connect(self.verify_integrity)

        hdr.addWidget(title)
        hdr.addStretch(1)
        hdr.addWidget(self.search_edit, 1)
        hdr.addWidget(self.verify_btn)
        layout.addLayout(hdr)

        self.integrity_banner = QLabel("Click 'Verify Chain Integrity' to validate SHA-256 links.")
        self.integrity_banner.setStyleSheet(
            "background:#E2E8F0;color:#1E293B;padding:10px 14px;border-radius:8px;font-weight:700;"
        )
        layout.addWidget(self.integrity_banner)

        card = QFrame()
        card.setObjectName("Card")
        c_lay = QVBoxLayout(card)
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(
            ["ID", "Timestamp", "User", "Role", "Action", "Entity", "Reason / Details", "Entry Hash"]
        )
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        c_lay.addWidget(self.table)
        layout.addWidget(card, 1)

        self.refresh()

    def refresh(self) -> None:
        entries = self.controller.audit_repo.list_entries(limit=500, search=self.search_edit.text())
        self.table.setRowCount(len(entries))
        for r_idx, e in enumerate(entries):
            vals = [
                str(e["id"]),
                str(e["timestamp"])[:19].replace("T", " "),
                e["username"],
                e["user_role"],
                e["action"],
                f"{e['entity_type']}:{e['entity_id']}",
                e.get("reason") or e.get("new_value_json", "")[:80],
                str(e["entry_hash"])[:16] + "...",
            ]
            for c_idx, val in enumerate(vals):
                self.table.setItem(r_idx, c_idx, QTableWidgetItem(val))

    def verify_integrity(self) -> None:
        res = self.controller.audit_repo.verify_chain()
        if res.valid:
            self.integrity_banner.setText(res.message)
            self.integrity_banner.setStyleSheet(
                "background:#DCFCE7;color:#166534;border:1px solid #16A34A;padding:10px 14px;border-radius:8px;font-weight:700;"
            )
        else:
            self.integrity_banner.setText(f"TAMPER ALERT: {res.message}")
            self.integrity_banner.setStyleSheet(
                "background:#FEE2E2;color:#991B1B;border:2px solid #DC2626;padding:10px 14px;border-radius:8px;font-weight:800;"
            )
