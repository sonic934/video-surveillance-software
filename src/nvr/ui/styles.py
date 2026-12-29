"""Тёмная графитовая тема с синими акцентами — как в утверждённом макете."""

APP_QSS = """
* {
    font-family: "Segoe UI", "Noto Sans", "DejaVu Sans", sans-serif;
}
QMainWindow, QDialog, QWidget {
    background-color: #1b1f27;
    color: #e6e8ec;
    font-size: 13px;
}
QWidget#TopBar {
    background-color: #15181e;
    border-bottom: 1px solid #2a303a;
}
QPushButton#TabButton {
    background: transparent;
    border: none;
    color: #c5c9d1;
    padding: 10px 18px;
    border-radius: 6px;
    font-size: 14px;
}
QPushButton#TabButton:hover { background: #252a33; color: #ffffff; }
QPushButton#TabButton:checked {
    background: #2f6fed;
    color: #ffffff;
    font-weight: 600;
}
QWidget#SidePanel, QWidget#PtzPanel, QWidget#BottomBar {
    background-color: #171b22;
}
QWidget#SidePanel { border-right: 1px solid #2a303a; }
QWidget#PtzPanel { border-left: 1px solid #2a303a; }
QWidget#BottomBar { border-top: 1px solid #2a303a; }
QLabel#PanelTitle {
    color: #9aa3b2;
    font-size: 12px;
    padding: 8px 10px 4px 10px;
}
QTreeWidget {
    background: #171b22;
    border: none;
    outline: none;
    color: #e6e8ec;
}
QTreeWidget::item { padding: 5px 4px; }
QTreeWidget::item:selected { background: #243044; }
QTreeWidget::item:hover { background: #222833; }
QPushButton {
    background: #2a313c;
    border: 1px solid #3a4350;
    padding: 7px 12px;
    border-radius: 5px;
    color: #f0f2f5;
}
QPushButton:hover { background: #343c49; }
QPushButton:pressed { background: #2f6fed; }
QPushButton:checked { background: #2f6fed; border-color: #2f6fed; color: white; }
QPushButton#GhostButton {
    background: #222833;
    border: 1px solid #343c49;
    text-align: left;
    padding: 8px 10px;
}
QPushButton#LayoutButton {
    min-width: 36px;
    min-height: 28px;
    padding: 4px 10px;
    background: #222833;
}
QPushButton#LayoutButton:checked {
    background: #2f6fed;
    border-color: #2f6fed;
}
QPushButton#ActionButton {
    min-width: 110px;
    background: #222833;
}
QPushButton#PtzRound {
    background: #2a313c;
    border: 1px solid #3d4654;
    border-radius: 18px;
    min-width: 36px;
    max-width: 36px;
    min-height: 36px;
    max-height: 36px;
    padding: 0;
    font-size: 14px;
}
QPushButton#PtzRound:hover { background: #2f6fed; }
QPushButton#PtzZoom {
    background: #2a313c;
    border: 1px solid #3d4654;
    border-radius: 16px;
    min-width: 32px;
    max-width: 32px;
    min-height: 32px;
    max-height: 32px;
    padding: 0;
    font-size: 16px;
}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QListWidget, QTableWidget, QDateEdit, QTimeEdit {
    background: #12151b;
    border: 1px solid #3a4350;
    padding: 5px;
    color: #e8eaed;
    selection-background-color: #2f6fed;
    border-radius: 4px;
}
QComboBox#PresetCombo {
    min-height: 28px;
}
QHeaderView::section {
    background: #222833;
    color: #e8eaed;
    padding: 4px;
    border: 1px solid #2a303a;
}
QGroupBox {
    border: 1px solid #3a4350;
    margin-top: 10px;
    padding-top: 8px;
    border-radius: 4px;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 8px;
    padding: 0 4px;
}
QSlider::groove:horizontal { height: 6px; background: #12151b; }
QSlider::handle:horizontal {
    background: #2f6fed;
    width: 14px;
    margin: -5px 0;
    border-radius: 7px;
}
QStatusBar { background: #12151b; color: #c5c9d1; }
QMenu { background: #1b1f27; }
QToolTip { background: #12151b; color: #e8eaed; border: 1px solid #3a4350; }
QScrollBar:vertical { background: #171b22; width: 10px; }
QScrollBar::handle:vertical { background: #3a4350; min-height: 20px; }
QLabel#StatLabel { color: #c5c9d1; padding: 0 8px; }
QSplitter::handle { background: #2a303a; }
"""
