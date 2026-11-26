"""Interactive Weighbridge Simulator control panel for testing and live demos."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
)

from weighbridge.hardware.simulator import SimulatorTransport


class SimulatorPanel(QFrame):
    """Touch-friendly simulator controls for driving synthetic weighbridge loads & anomalies."""

    demo_cycle_requested = Signal()

    def __init__(self, simulator: SimulatorTransport, parent=None) -> None:
        super().__init__(parent)
        self.simulator = simulator
        self.setObjectName("Card")
        self.setStyleSheet(
            """
            QFrame#Card {
                background-color: #FFFBEB;
                border: 2px solid #F59E0B;
                border-radius: 10px;
            }
            """
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(10)

        hdr = QHBoxLayout()
        title = QLabel("SIMULATOR MODE CONTROLS (NO HARDWARE NEEDED)")
        title.setStyleSheet("color: #92400E; font-weight: 800; font-size: 13px;")
        self.demo_status = QLabel("Ready")
        self.demo_status.setStyleSheet("color: #B45309; font-weight: 600; font-size: 12px;")
        hdr.addWidget(title)
        hdr.addStretch(1)
        hdr.addWidget(self.demo_status)
        layout.addLayout(hdr)

        # Target slider + spinbox
        slider_row = QHBoxLayout()
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 60000)
        self.slider.setSingleStep(100)
        self.spin = QDoubleSpinBox()
        self.spin.setRange(0.0, 80000.0)
        self.spin.setSingleStep(100.0)
        self.spin.setSuffix(" kg")
        self.spin.setDecimals(0)
        apply_btn = QPushButton("Set Load")
        apply_btn.setObjectName("WarningBtn")
        apply_btn.clicked.connect(lambda: self._apply_weight(self.spin.value()))

        self.slider.valueChanged.connect(lambda v: self.spin.setValue(float(v)))
        self.spin.valueChanged.connect(lambda v: self.slider.setValue(min(60000, int(v))))

        slider_row.addWidget(QLabel("Target:"))
        slider_row.addWidget(self.slider, 1)
        slider_row.addWidget(self.spin)
        slider_row.addWidget(apply_btn)
        layout.addLayout(slider_row)

        # Quick scenario buttons
        grid = QGridLayout()
        grid.setSpacing(8)
        buttons = [
            ("Auto-Demo Full Cycle", "PrimaryBtn", self._run_auto_demo),
            ("Loaded Truck (28,450 kg)", "SuccessBtn", lambda: self._apply_weight(28450.0)),
            ("Empty Truck (10,200 kg)", "DarkBtn", lambda: self._apply_weight(10200.0)),
            ("Zero Scale (0 kg)", "", lambda: self._apply_weight(0.0)),
            ("Overweight (48,500 kg)", "DangerBtn", lambda: self._apply_weight(48500.0)),
            ("Platform Jump Fraud (+190 kg)", "DangerBtn", self._trigger_jump),
            ("Post-Lock Drift (+95 kg)", "WarningBtn", self._trigger_drift),
        ]
        for idx, (text, obj_name, handler) in enumerate(buttons):
            btn = QPushButton(text)
            btn.setMinimumHeight(40)
            if obj_name:
                btn.setObjectName(obj_name)
            btn.clicked.connect(handler)
            if idx == 0:
                grid.addWidget(btn, 0, 0, 1, 2)
            else:
                pos = idx + 1
                grid.addWidget(btn, pos // 2, pos % 2)
        layout.addLayout(grid)

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(400)
        self._poll_timer.timeout.connect(self._refresh_status)
        self._poll_timer.start()

    def _apply_weight(self, weight_kg: float) -> None:
        self.spin.setValue(weight_kg)
        self.simulator.set_target_weight(weight_kg)

    def _trigger_jump(self) -> None:
        self.simulator.trigger_jump_anomaly(190.0, ticks=4)

    def _trigger_drift(self) -> None:
        self.simulator.trigger_post_stable_drift(95.0)

    def _run_auto_demo(self) -> None:
        self.demo_cycle_requested.emit()
        self.simulator.start_auto_demo_cycle(gross_kg=28450.0, tare_kg=10200.0)

    def _refresh_status(self) -> None:
        snap = self.simulator.get_state_snapshot()
        lbl = str(snap.get("demo_label") or "")
        if lbl:
            self.demo_status.setText(f"Auto-Demo: {lbl}")
        else:
            self.demo_status.setText(f"Sim Target: {snap['target_kg']:,.0f} kg")
