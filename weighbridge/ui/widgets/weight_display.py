"""Giant high-contrast live weighbridge digital readout widget."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QVBoxLayout,
)

from weighbridge.parsers.base import ParsedReading, from_kg
from weighbridge.workflow import ScaleState, ScaleStateTransition


class WeightDisplayWidget(QFrame):
    """Displays large live weight, stability indicator, scale state, and jump/drift alerts."""

    def __init__(self, unit: str = "kg", target_duration_sec: float = 3.0, parent=None) -> None:
        super().__init__(parent)
        self.unit = unit
        self.target_duration_sec = max(0.5, float(target_duration_sec))
        self.setObjectName("Card")
        self.setStyleSheet(
            """
            QFrame#Card {
                background-color: #0F172A;
                border: 2px solid #1E293B;
                border-radius: 12px;
            }
            """
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)

        top_row = QHBoxLayout()
        title = QLabel("LIVE SCALE READOUT")
        title.setStyleSheet("color: #94A3B8; font-size: 13px; font-weight: 700; letter-spacing: 1px;")
        self.stability_pill = QLabel("IDLE")
        self.stability_pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.stability_pill.setMinimumWidth(160)
        self.stability_pill.setStyleSheet(
            "background-color: #334155; color: #E2E8F0; border-radius: 14px; "
            "padding: 6px 14px; font-weight: 800; font-size: 14px;"
        )
        top_row.addWidget(title)
        top_row.addStretch(1)
        top_row.addWidget(self.stability_pill)
        layout.addLayout(top_row)

        mid_row = QHBoxLayout()
        self.weight_label = QLabel("0 kg")
        self.weight_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.weight_label.setStyleSheet(
            "color: #38BDF8; font-family: 'Consolas', 'Courier New', monospace; "
            "font-size: 58px; font-weight: 800;"
        )
        mid_row.addWidget(self.weight_label, 1)
        layout.addLayout(mid_row)

        sub_row = QHBoxLayout()
        self.tonnes_label = QLabel("0.000 t")
        self.tonnes_label.setStyleSheet("color: #94A3B8; font-size: 15px; font-weight: 600;")
        self.stage_label = QLabel("Stage: Waiting for truck on platform")
        self.stage_label.setStyleSheet("color: #CBD5E1; font-size: 14px; font-weight: 600;")
        sub_row.addWidget(self.stage_label)
        sub_row.addStretch(1)
        sub_row.addWidget(self.tonnes_label)
        layout.addLayout(sub_row)

        self.stability_bar = QProgressBar()
        self.stability_bar.setRange(0, 100)
        self.stability_bar.setValue(0)
        self.stability_bar.setTextVisible(True)
        self.stability_bar.setFormat("Stability Lock: %p%")
        self.stability_bar.setMinimumHeight(22)
        self.stability_bar.setStyleSheet(
            """
            QProgressBar {
                background-color: #1E293B;
                color: #E2E8F0;
                border: 1px solid #334155;
                border-radius: 6px;
                text-align: center;
                font-size: 12px;
                font-weight: 700;
            }
            QProgressBar::chunk {
                background-color: #0D9488;
                border-radius: 5px;
            }
            """
        )
        layout.addWidget(self.stability_bar)

        self.warning_label = QLabel("")
        self.warning_label.setVisible(False)
        self.warning_label.setWordWrap(True)
        self.warning_label.setStyleSheet(
            "background-color: #7F1D1D; color: #FECACA; padding: 8px 12px; "
            "border-radius: 6px; font-size: 13px; font-weight: 700;"
        )
        layout.addWidget(self.warning_label)

        self.raw_label = QLabel("Raw frame: -")
        self.raw_label.setStyleSheet("color: #64748B; font-family: Consolas, monospace; font-size: 12px;")
        layout.addWidget(self.raw_label)

    def set_config_params(self, unit: str, target_duration_sec: float) -> None:
        self.unit = unit
        self.target_duration_sec = max(0.5, float(target_duration_sec))

    def update_reading(self, reading: ParsedReading, transition: ScaleStateTransition) -> None:
        w_kg = transition.stability.weight_kg
        disp = from_kg(w_kg, self.unit)
        if self.unit == "kg":
            self.weight_label.setText(f"{disp:,.0f} kg")
        else:
            self.weight_label.setText(f"{disp:,.2f} {self.unit}")
        self.tonnes_label.setText(f"{w_kg / 1000.0:,.3f} t")

        raw_clean = reading.raw_line.replace("\x02", "<STX>").replace("\x03", "<ETX>")
        self.raw_label.setText(f"Raw [{reading.parser_name}]: {raw_clean}")

        pct = min(100, int((transition.stability.stable_duration_sec / self.target_duration_sec) * 100))
        if transition.state == ScaleState.IDLE:
            self.stability_bar.setValue(0)
            self.stability_pill.setText("IDLE / ZERO")
            self.stability_pill.setStyleSheet(
                "background-color: #334155; color: #CBD5E1; border-radius: 14px; padding: 6px 14px; font-weight: 800;"
            )
            self.weight_label.setStyleSheet(
                "color: #94A3B8; font-family: 'Consolas', monospace; font-size: 58px; font-weight: 800;"
            )
            self.stage_label.setText("Stage: Platform empty — waiting for next truck")
        elif transition.state == ScaleState.WEIGHING:
            if transition.stability.is_stable:
                self.stability_bar.setValue(100)
                self.stability_pill.setText("STABLE")
                self.stability_pill.setStyleSheet(
                    "background-color: #16A34A; color: #FFFFFF; border-radius: 14px; padding: 6px 14px; font-weight: 800;"
                )
                self.weight_label.setStyleSheet(
                    "color: #4ADE80; font-family: 'Consolas', monospace; font-size: 58px; font-weight: 800;"
                )
            else:
                self.stability_bar.setValue(pct)
                self.stability_pill.setText("UNSTABLE")
                self.stability_pill.setStyleSheet(
                    "background-color: #D97706; color: #FFFFFF; border-radius: 14px; padding: 6px 14px; font-weight: 800;"
                )
                self.weight_label.setStyleSheet(
                    "color: #FBBF24; font-family: 'Consolas', monospace; font-size: 58px; font-weight: 800;"
                )
            self.stage_label.setText("Stage: Truck on scale — stabilizing reading...")
        else:
            self.stability_bar.setValue(100)
            self.stability_pill.setText("LOCKED / WAIT EXIT")
            self.stability_pill.setStyleSheet(
                "background-color: #0D9488; color: #FFFFFF; border-radius: 14px; padding: 6px 14px; font-weight: 800;"
            )
            self.weight_label.setStyleSheet(
                "color: #2DD4BF; font-family: 'Consolas', monospace; font-size: 58px; font-weight: 800;"
            )
            self.stage_label.setText("Stage: Weight captured once — waiting for truck to exit scale")

        warnings: list[str] = []
        if transition.stability.jump_detected:
            warnings.append(f"JUMP ALERT: {transition.stability.jump_detail}")
        if transition.stability.drift_from_locked_kg > 0:
            warnings.append(f"DRIFT SINCE LOCK: {transition.stability.drift_from_locked_kg:,.1f} kg")
        if warnings:
            self.warning_label.setText(" | ".join(warnings))
            self.warning_label.setVisible(True)
        else:
            self.warning_label.setVisible(False)
