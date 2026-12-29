"""Неоновая тема пульта охраны. Цвета читаемые, свечение задаётся рамкой, без эффектов на каждый кадр."""

APP_QSS = """
* {
    font-family: "Segoe UI", "Noto Sans", "DejaVu Sans", sans-serif;
}
QMainWindow, QDialog, QWidget {
    background-color: #0b0e13;
    color: #e7eef7;
    font-size: 13px;
}
QWidget#TopBar {
    background-color: #10141b;
    border-bottom: 1px solid #1c2836;
}
QLabel#Brand {
    color: #f4fbff;
    font-size: 15px;
    font-weight: 700;
    padding: 0 12px 0 4px;
}
QPushButton#TabButton {
    background: transparent;
    border: none;
    border-bottom: 2px solid transparent;
    color: #c5d2e2;
    padding: 8px 14px 6px 12px;
    border-radius: 0;
    font-size: 14px;
}
QPushButton#TabButton:hover { color: #ffffff; background: #141b26; }
QPushButton#TabButton:checked {
    color: #ffffff;
    font-weight: 600;
    border-bottom: 2px solid #22d3ee;
    background: #12202a;
}
QLabel#ChipOnline {
    color: #3ddc84;
    background: transparent;
    border: none;
    padding: 3px 8px;
    font-weight: 600;
}
QLabel#ChipRec {
    color: #ff4d5e;
    background: transparent;
    border: none;
    padding: 3px 8px;
    font-weight: 600;
}
QLabel#ClockLabel {
    color: #22d3ee;
    font-family: "Consolas", "DejaVu Sans Mono", monospace;
    font-size: 15px;
    font-weight: 700;
    padding: 3px 8px;
    border: 1px solid #155e75;
    border-radius: 6px;
    background: #07141c;
}
QWidget#SidePanel, QWidget#PtzPanel, QWidget#BottomBar, QWidget#ArchiveSide, QWidget#StatusFooter {
    background-color: #0b0e13;
}
QWidget#SidePanel { border-right: 1px solid #1c2836; }
QWidget#PtzPanel { border-left: 1px solid #1c2836; }
QWidget#BottomBar, QWidget#StatusFooter { border-top: 1px solid #1c2836; }
QLabel#PanelTitle {
    color: #9eb4c9;
    font-size: 12px;
    padding: 8px 10px 4px 10px;
}
QTreeWidget {
    background: #10141b;
    border: none;
    outline: none;
    color: #e7eef7;
}
QTreeWidget#ArchiveTree {
    background: transparent;
}
QTreeWidget::item { padding: 3px 4px; }
QTreeWidget::item:selected { background: #163044; }
QTreeWidget::item:hover { background: #15202c; }
QTreeWidget::indicator {
    width: 14px;
    height: 14px;
}
QTreeWidget::indicator:unchecked {
    border: 1px solid #60a5fa;
    background: #0b1220;
    border-radius: 4px;
}
QTreeWidget::indicator:checked {
    border: 1px solid #93c5fd;
    background: #2563eb;
    border-radius: 4px;
}
QPushButton {
    background: #151c27;
    border: 1px solid #243244;
    padding: 7px 12px;
    border-radius: 6px;
    color: #f0f6fc;
}
QPushButton:hover { background: #1b2634; border-color: #22d3ee; }
QPushButton:pressed { background: #12303a; }
QPushButton:checked { background: #12343c; border-color: #22d3ee; color: white; }
QPushButton#GhostButton {
    background: #151c27;
    border: 1px solid #243244;
    text-align: left;
    padding: 8px 10px;
}
QPushButton#LayoutButton {
    min-width: 36px;
    min-height: 28px;
    padding: 4px 10px;
    background: #151c27;
}
QPushButton#LayoutButton:checked {
    background: #12343c;
    border-color: #22d3ee;
    color: #22d3ee;
}
QPushButton#ActionButton {
    min-width: 110px;
    background: #151c27;
}
QPushButton#PrimaryButton {
    background: #2563eb;
    border: 1px solid #60a5fa;
    color: white;
    font-weight: 600;
    min-height: 34px;
    border-radius: 8px;
}
QPushButton#PrimaryButton:hover { background: #3b82f6; }
QWidget#TransportBar, QWidget#TimelinePanel, QWidget#ArchivePanel {
    background: #121821;
    border: 1px solid #24364a;
    border-radius: 12px;
}
QPushButton#PlayButton {
    background: #08343c;
    border: 2px solid #38bdf8;
    border-radius: 24px;
    min-width: 48px;
    max-width: 48px;
    min-height: 48px;
    max-height: 48px;
    padding: 0;
}
QPushButton#TransportButton {
    background: #151c27;
    border: 1px solid #2a4258;
    border-radius: 16px;
    min-width: 32px;
    min-height: 32px;
    padding: 2px;
}
QPushButton#PtzRound {
    background: #121a24;
    border: 1px solid #22d3ee;
    border-radius: 18px;
    color: #d7faff;
    min-width: 36px;
    max-width: 36px;
    min-height: 36px;
    max-height: 36px;
    padding: 0;
    font-size: 14px;
}
QPushButton#PtzRound:hover { background: #12343c; border-color: #22d3ee; }
QPushButton#PtzZoom {
    background: #121a24;
    border: 1px solid #22d3ee;
    color: #d7faff;
    border-radius: 16px;
    min-width: 32px;
    max-width: 32px;
    min-height: 32px;
    max-height: 32px;
    padding: 0;
    font-size: 16px;
}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QListWidget, QTableWidget, QDateEdit, QTimeEdit, QDateTimeEdit, QTextEdit {
    background: #0b0e13;
    border: 1px solid #243244;
    padding: 5px;
    color: #e8eef6;
    selection-background-color: #155e75;
    border-radius: 4px;
}
QComboBox#PresetCombo { min-height: 28px; }
QSpinBox, QDoubleSpinBox, QComboBox, QDateEdit, QTimeEdit, QDateTimeEdit {
    padding-right: 22px;
}
QSpinBox::up-button, QDoubleSpinBox::up-button {
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 20px;
    background: #151c27;
    border-left: 1px solid #3d5a73;
    border-top-right-radius: 4px;
}
QSpinBox::down-button, QDoubleSpinBox::down-button {
    subcontrol-origin: border;
    subcontrol-position: bottom right;
    width: 20px;
    background: #151c27;
    border-left: 1px solid #3d5a73;
    border-bottom-right-radius: 4px;
}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover,
QComboBox::drop-down:hover, QDateEdit::drop-down:hover,
QTimeEdit::drop-down:hover, QDateTimeEdit::drop-down:hover {
    background: #12343c;
    border-left: 1px solid #22d3ee;
}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {
    image: url("__ARROW_UP__");
    width: 10px;
    height: 10px;
}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {
    image: url("__ARROW_DOWN__");
    width: 10px;
    height: 10px;
}
QComboBox::drop-down, QDateEdit::drop-down, QTimeEdit::drop-down, QDateTimeEdit::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 22px;
    background: #151c27;
    border-left: 1px solid #3d5a73;
    border-top-right-radius: 4px;
    border-bottom-right-radius: 4px;
}
QComboBox::down-arrow, QDateEdit::down-arrow, QTimeEdit::down-arrow, QDateTimeEdit::down-arrow {
    image: url("__ARROW_DOWN__");
    width: 12px;
    height: 12px;
}
QComboBox QAbstractItemView {
    background: #10141b;
    color: #e7eef7;
    selection-background-color: #163044;
    border: 1px solid #22d3ee;
}
QHeaderView::section {
    background: #151c27;
    color: #e8eef6;
    padding: 4px;
    border: 1px solid #1c2836;
}
QGroupBox {
    border: 1px solid #243244;
    margin-top: 10px;
    padding-top: 8px;
    border-radius: 6px;
    background: #10141b;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 8px;
    padding: 0 4px;
    color: #9eeaf6;
}
QSlider::groove:horizontal { height: 6px; background: #1a2330; border-radius: 3px; }
QSlider::handle:horizontal {
    background: #22d3ee;
    width: 14px;
    margin: -5px 0;
    border-radius: 7px;
}
QProgressBar {
    background: #1a2330;
    border: none;
    border-radius: 4px;
    max-height: 8px;
    text-align: center;
    color: transparent;
}
QProgressBar::chunk { background: #22d3ee; border-radius: 4px; }
QStatusBar { background: #10141b; color: #c5d2e2; }
QMenu {
    background: #10141b;
    color: #e7eef7;
    border: 1px solid #22d3ee;
    padding: 4px;
}
QMenu::item { padding: 6px 18px; }
QMenu::item:selected { background: #163044; color: #ffffff; }
QToolTip { background: #10141b; color: #e7eef7; border: 1px solid #22d3ee; }
QScrollBar:vertical { background: #10141b; width: 10px; }
QScrollBar::handle:vertical { background: #2a3c50; min-height: 20px; }
QLabel#StatLabel { color: #c5d2e2; padding: 0 8px; }
QSplitter::handle { background: #1c2836; }
QCalendarWidget { background: #10141b; }
QCalendarWidget QWidget { background: #10141b; color: #e7eef7; }
QCalendarWidget QToolButton {
    color: #e7eef7;
    background: #151c27;
    border: 1px solid #3d5a73;
    border-radius: 4px;
    padding: 2px;
}
QCalendarWidget QToolButton:hover {
    background: #12343c;
    border-color: #22d3ee;
}
QCalendarWidget QToolButton#qt_calendar_prevmonth {
    qproperty-icon: url("__ARROW_LEFT__");
    qproperty-iconSize: 14px 14px;
}
QCalendarWidget QToolButton#qt_calendar_nextmonth {
    qproperty-icon: url("__ARROW_RIGHT__");
    qproperty-iconSize: 14px 14px;
}
QCalendarWidget QAbstractItemView {
    background: #10141b;
    color: #e7eef7;
    selection-background-color: #1d4ed8;
    selection-color: white;
}
QMessageBox { background: #10141b; }
QCheckBox { spacing: 6px; color: #e7eef7; }
QCheckBox::indicator {
    width: 14px;
    height: 14px;
    border: 1px solid #3d8bfd;
    border-radius: 3px;
    background: #0b0e13;
}
QCheckBox::indicator:checked { background: #2563eb; }
"""
