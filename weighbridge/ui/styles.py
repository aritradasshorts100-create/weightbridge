"""Industrial touchscreen-friendly PySide6 styles and programmatic vector app icon."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap


APP_STYLESHEET = """
QMainWindow, QDialog, QWidget#RootCanvas {
    background-color: #F1F5F9;
    color: #0F172A;
    font-family: "Segoe UI", Arial, sans-serif;
    font-size: 14px;
}

QFrame#Sidebar {
    background-color: #0F172A;
    border-right: 1px solid #1E293B;
}

QPushButton#NavButton {
    background-color: transparent;
    color: #CBD5E1;
    border: none;
    border-radius: 8px;
    padding: 12px 16px;
    text-align: left;
    font-size: 15px;
    font-weight: 600;
    min-height: 46px;
}
QPushButton#NavButton:hover {
    background-color: #1E293B;
    color: #FFFFFF;
}
QPushButton#NavButton:checked {
    background-color: #0D9488;
    color: #FFFFFF;
}

QFrame#HeaderBar {
    background-color: #FFFFFF;
    border-bottom: 1px solid #CBD5E1;
}

QFrame#Card {
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 10px;
}

QFrame#AlertBanner {
    background-color: #FEE2E2;
    border: 2px solid #DC2626;
    border-radius: 8px;
}

QLabel#PageTitle {
    font-size: 20px;
    font-weight: 700;
    color: #0F172A;
}

QLabel#SectionTitle {
    font-size: 15px;
    font-weight: 700;
    color: #1E293B;
}

QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit, QTimeEdit, QTextEdit, QPlainTextEdit {
    background-color: #FFFFFF;
    border: 1px solid #94A3B8;
    border-radius: 6px;
    padding: 6px 10px;
    font-size: 14px;
    min-height: 38px;
    color: #0F172A;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QTextEdit:focus {
    border: 2px solid #0D9488;
}

QPushButton {
    background-color: #E2E8F0;
    color: #0F172A;
    border: 1px solid #CBD5E1;
    border-radius: 8px;
    padding: 8px 16px;
    font-size: 14px;
    font-weight: 600;
    min-height: 42px;
}
QPushButton:hover {
    background-color: #CBD5E1;
}
QPushButton:disabled {
    background-color: #F1F5F9;
    color: #94A3B8;
}

QPushButton#PrimaryBtn {
    background-color: #0D9488;
    color: #FFFFFF;
    border: none;
}
QPushButton#PrimaryBtn:hover {
    background-color: #0F766E;
}

QPushButton#SuccessBtn {
    background-color: #16A34A;
    color: #FFFFFF;
    border: none;
}
QPushButton#SuccessBtn:hover {
    background-color: #15803D;
}

QPushButton#WarningBtn {
    background-color: #D97706;
    color: #FFFFFF;
    border: none;
}
QPushButton#WarningBtn:hover {
    background-color: #B45309;
}

QPushButton#DangerBtn {
    background-color: #DC2626;
    color: #FFFFFF;
    border: none;
}
QPushButton#DangerBtn:hover {
    background-color: #B91C1C;
}

QPushButton#DarkBtn {
    background-color: #1E293B;
    color: #FFFFFF;
    border: none;
}
QPushButton#DarkBtn:hover {
    background-color: #334155;
}

QTableWidget {
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 6px;
    gridline-color: #E2E8F0;
    font-size: 13px;
    selection-background-color: #CCFBF1;
    selection-color: #0F172A;
}
QTableWidget::item {
    padding: 6px 8px;
}
QHeaderView::section {
    background-color: #1E293B;
    color: #FFFFFF;
    font-weight: 700;
    font-size: 13px;
    padding: 8px;
    border: none;
    border-right: 1px solid #334155;
}

QTabWidget::pane {
    border: 1px solid #CBD5E1;
    border-radius: 8px;
    background-color: #FFFFFF;
    padding: 10px;
}
QTabBar::tab {
    background-color: #E2E8F0;
    color: #334155;
    padding: 10px 18px;
    margin-right: 4px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    font-weight: 600;
    font-size: 14px;
    min-height: 26px;
}
QTabBar::tab:selected {
    background-color: #0F172A;
    color: #FFFFFF;
}

QCheckBox {
    font-size: 14px;
    spacing: 8px;
}
QCheckBox::indicator {
    width: 22px;
    height: 22px;
}
"""


def create_app_icon() -> QIcon:
    """Create a crisp industrial weighbridge icon programmatically."""
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    p = QPainter(pixmap)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)

    # Dark rounded badge
    p.setBrush(QColor("#0F172A"))
    p.setPen(QPen(QColor("#0D9488"), 3))
    p.drawRoundedRect(3, 3, 58, 58, 12, 12)

    # Weighbridge deck bar
    p.setBrush(QColor("#14B8A6"))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(10, 40, 44, 9, 3, 3)

    # Truck cab & trailer silhouette
    p.setBrush(QColor("#F8FAFC"))
    p.drawRoundedRect(13, 21, 26, 15, 2, 2)
    p.drawRoundedRect(41, 25, 11, 11, 2, 2)
    p.setBrush(QColor("#38BDF8"))
    p.drawRect(44, 27, 6, 4)

    # Wheels
    p.setBrush(QColor("#0D9488"))
    p.drawEllipse(16, 34, 7, 7)
    p.drawEllipse(29, 34, 7, 7)
    p.drawEllipse(43, 34, 7, 7)

    p.end()
    return QIcon(pixmap)
