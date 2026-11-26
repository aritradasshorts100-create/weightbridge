"""Master Data management page (Vehicles, Parties/Suppliers, Materials)."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from weighbridge.auth.security import Permission
from weighbridge.services.app_controller import AppController


class MasterDataPage(QWidget):
    """CRUD management for Vehicles (with stored tare & capacity), Parties, and Materials."""

    master_data_changed = Signal()

    def __init__(self, controller: AppController, parent=None) -> None:
        super().__init__(parent)
        self.controller = controller

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)

        title = QLabel("Master Data — Vehicles, Parties & Materials")
        title.setObjectName("PageTitle")
        layout.addWidget(title)

        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)

        self._build_vehicles_tab()
        self._build_parties_tab()
        self._build_materials_tab()
        self.refresh()

    def _build_vehicles_tab(self) -> None:
        tab = QWidget()
        lay = QHBoxLayout(tab)
        lay.setSpacing(14)

        self.veh_table = QTableWidget(0, 7)
        self.veh_table.setHorizontalHeaderLabels(
            ["Vehicle No", "Owner", "Stored Tare (kg)", "Use Stored", "Max Cap (kg)", "Default Party", "Default Material"]
        )
        self.veh_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.veh_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.veh_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.veh_table.currentCellChanged.connect(self._load_selected_vehicle)
        lay.addWidget(self.veh_table, 2)

        form_card = QFrame()
        form_card.setObjectName("Card")
        f_lay = QVBoxLayout(form_card)
        f_lay.addWidget(QLabel("Add / Update Vehicle"))

        form = QFormLayout()
        self.v_no = QLineEdit()
        self.v_no.setPlaceholderText("e.g. MH12AB1234")
        self.v_owner = QLineEdit()
        self.v_type = QLineEdit("Truck")
        self.v_tare = QDoubleSpinBox()
        self.v_tare.setRange(0.0, 100000.0)
        self.v_tare.setSuffix(" kg")
        self.v_use_tare = QCheckBox("Use Stored Tare (Single Weighment)")
        self.v_cap = QDoubleSpinBox()
        self.v_cap.setRange(1000.0, 200000.0)
        self.v_cap.setValue(45000.0)
        self.v_cap.setSuffix(" kg")
        self.v_party = QLineEdit()
        self.v_mat = QLineEdit()

        form.addRow("Vehicle No *:", self.v_no)
        form.addRow("Owner / Fleet:", self.v_owner)
        form.addRow("Vehicle Type:", self.v_type)
        form.addRow("Stored Tare:", self.v_tare)
        form.addRow("", self.v_use_tare)
        form.addRow("Max Capacity:", self.v_cap)
        form.addRow("Default Party:", self.v_party)
        form.addRow("Default Material:", self.v_mat)
        f_lay.addLayout(form)

        self.save_veh_btn = QPushButton("Save Vehicle")
        self.save_veh_btn.setObjectName("PrimaryBtn")
        self.save_veh_btn.clicked.connect(self._save_vehicle)
        f_lay.addWidget(self.save_veh_btn)
        f_lay.addStretch(1)
        lay.addWidget(form_card, 1)

        self.tabs.addTab(tab, "Vehicles")

    def _build_parties_tab(self) -> None:
        tab = QWidget()
        lay = QHBoxLayout(tab)
        lay.setSpacing(14)

        self.party_table = QTableWidget(0, 4)
        self.party_table.setHorizontalHeaderLabels(["Party / Supplier Name", "Type", "Phone", "Address"])
        self.party_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.party_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        lay.addWidget(self.party_table, 2)

        card = QFrame()
        card.setObjectName("Card")
        c_lay = QVBoxLayout(card)
        form = QFormLayout()
        self.p_name = QLineEdit()
        self.p_type = QComboBox()
        self.p_type.addItems(["BOTH", "SUPPLIER", "CUSTOMER"])
        self.p_phone = QLineEdit()
        self.p_addr = QLineEdit()
        form.addRow("Party Name *:", self.p_name)
        form.addRow("Type:", self.p_type)
        form.addRow("Phone:", self.p_phone)
        form.addRow("Address:", self.p_addr)
        c_lay.addLayout(form)
        self.save_party_btn = QPushButton("Save Party")
        self.save_party_btn.setObjectName("PrimaryBtn")
        self.save_party_btn.clicked.connect(self._save_party)
        c_lay.addWidget(self.save_party_btn)
        c_lay.addStretch(1)
        lay.addWidget(card, 1)

        self.tabs.addTab(tab, "Parties / Suppliers")

    def _build_materials_tab(self) -> None:
        tab = QWidget()
        lay = QHBoxLayout(tab)
        lay.setSpacing(14)

        self.mat_table = QTableWidget(0, 3)
        self.mat_table.setHorizontalHeaderLabels(["Material Name", "Code", "Default Unit"])
        self.mat_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.mat_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        lay.addWidget(self.mat_table, 2)

        card = QFrame()
        card.setObjectName("Card")
        c_lay = QVBoxLayout(card)
        form = QFormLayout()
        self.m_name = QLineEdit()
        self.m_code = QLineEdit()
        self.m_unit = QComboBox()
        self.m_unit.addItems(["kg", "t"])
        form.addRow("Material Name *:", self.m_name)
        form.addRow("Material Code:", self.m_code)
        form.addRow("Unit:", self.m_unit)
        c_lay.addLayout(form)
        self.save_mat_btn = QPushButton("Save Material")
        self.save_mat_btn.setObjectName("PrimaryBtn")
        self.save_mat_btn.clicked.connect(self._save_material)
        c_lay.addWidget(self.save_mat_btn)
        c_lay.addStretch(1)
        lay.addWidget(card, 1)

        self.tabs.addTab(tab, "Materials")

    def update_permissions(self) -> None:
        user = self.controller.current_user
        can_manage = bool(user and user.has_permission(Permission.MANAGE_MASTER_DATA))
        self.save_veh_btn.setEnabled(can_manage)
        self.save_party_btn.setEnabled(can_manage)
        self.save_mat_btn.setEnabled(can_manage)

    def refresh(self) -> None:
        vehs = self.controller.master_repo.list_vehicles()
        self.veh_table.setRowCount(len(vehs))
        for i, v in enumerate(vehs):
            vals = [
                v["vehicle_no"],
                v.get("owner_name", ""),
                f"{v.get('stored_tare_kg', 0):,.0f}",
                "Yes" if v.get("use_stored_tare") else "No",
                f"{v.get('max_capacity_kg', 0):,.0f}",
                v.get("default_party", ""),
                v.get("default_material", ""),
            ]
            for c, val in enumerate(vals):
                item = QTableWidgetItem(val)
                item.setData(Qt.ItemDataRole.UserRole, v)
                self.veh_table.setItem(i, c, item)

        parties = self.controller.master_repo.list_parties()
        self.party_table.setRowCount(len(parties))
        for i, p in enumerate(parties):
            for c, k in enumerate(("name", "party_type", "phone", "address")):
                self.party_table.setItem(i, c, QTableWidgetItem(str(p.get(k, ""))))

        mats = self.controller.master_repo.list_materials()
        self.mat_table.setRowCount(len(mats))
        for i, m in enumerate(mats):
            for c, k in enumerate(("name", "code", "default_unit")):
                self.mat_table.setItem(i, c, QTableWidgetItem(str(m.get(k, ""))))

    def _load_selected_vehicle(self, row_idx: int, *_args) -> None:
        if row_idx < 0:
            return
        item = self.veh_table.item(row_idx, 0)
        if not item:
            return
        v = item.data(Qt.ItemDataRole.UserRole)
        self.v_no.setText(v["vehicle_no"])
        self.v_owner.setText(v.get("owner_name", ""))
        self.v_type.setText(v.get("vehicle_type", "Truck"))
        self.v_tare.setValue(float(v.get("stored_tare_kg") or 0.0))
        self.v_use_tare.setChecked(bool(v.get("use_stored_tare")))
        self.v_cap.setValue(float(v.get("max_capacity_kg") or 45000.0))
        self.v_party.setText(v.get("default_party", ""))
        self.v_mat.setText(v.get("default_material", ""))

    def _save_vehicle(self) -> None:
        try:
            self.controller.master_repo.upsert_vehicle(
                {
                    "vehicle_no": self.v_no.text(),
                    "owner_name": self.v_owner.text(),
                    "vehicle_type": self.v_type.text(),
                    "stored_tare_kg": self.v_tare.value(),
                    "use_stored_tare": self.v_use_tare.isChecked(),
                    "max_capacity_kg": self.v_cap.value(),
                    "default_party": self.v_party.text(),
                    "default_material": self.v_mat.text(),
                },
                actor=self.controller.current_user,
            )
            self.refresh()
            self.master_data_changed.emit()
        except Exception as exc:
            QMessageBox.warning(self, "Error", str(exc))

    def _save_party(self) -> None:
        try:
            self.controller.master_repo.upsert_party(
                self.p_name.text(), self.p_type.currentText(), self.p_phone.text(), self.p_addr.text()
            )
            self.p_name.clear()
            self.p_phone.clear()
            self.p_addr.clear()
            self.refresh()
            self.master_data_changed.emit()
        except Exception as exc:
            QMessageBox.warning(self, "Error", str(exc))

    def _save_material(self) -> None:
        try:
            self.controller.master_repo.upsert_material(
                self.m_name.text(), self.m_code.text(), self.m_unit.currentText()
            )
            self.m_name.clear()
            self.m_code.clear()
            self.refresh()
            self.master_data_changed.emit()
        except Exception as exc:
            QMessageBox.warning(self, "Error", str(exc))
