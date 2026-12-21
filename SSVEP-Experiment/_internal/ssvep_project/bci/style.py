"""Operator interface only. Participant stimulus colors are independent."""
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QFont, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QCheckBox, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

INK = "#1a1a1a"
MUTED = "#555555"
BLUE = "#1f4e79"
GREEN = "#2e6b4a"
RED = "#a3261d"
LINE = "#c8c8c8"
GRID = "#e2e2e2"
PAPER = "#f0f0f0"
SELECTED = "#d9e4ef"
WINDOW = "#e9eef4"
ICON_DIR = Path(__file__).with_name("icons").as_posix()
CENTER = Qt.AlignmentFlag.AlignCenter

CSS = """
QWidget {font:13px "Microsoft YaHei UI"; color:#1a1a1a;}
QMainWindow, QWidget#root, QDialog {background:#f0f0f0;}
QWidget#bar {background:#f7f7f7; border-bottom:1px solid #c8c8c8;}
QWidget#status {background:#f7f7f7; border-top:1px solid #c8c8c8;}
QFrame#panel {background:white; border:1px solid #c8c8c8;}
QWidget#head {background:#e4e4e4; border-bottom:1px solid #c8c8c8;}
QWidget#section {background:#f0f0f0; border-top:1px solid #dedede; border-bottom:1px solid #dedede;}
QWidget#sheet, QScrollArea#sheet {background:white;}
QLabel {background:transparent;}
QScrollArea {border:none; background:white;}
QScrollBar:vertical {background:#f5f5f5; width:11px; margin:0;}
QScrollBar::handle:vertical {background:#c1c1c1; min-height:28px; margin:1px 2px;}
QScrollBar::handle:vertical:hover {background:#a0a0a0;}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {height:0;}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {background:transparent;}
QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit {
    background:white; border:1px solid #b4b4b4; min-height:20px; padding:2px 6px;
    selection-background-color:#bcd2e8; selection-color:#1a1a1a;
}
QComboBox {padding-right:0;}
QSpinBox, QDoubleSpinBox {padding-right:22px;}
QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover, QLineEdit:hover {border-color:#808080;}
QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QLineEdit:focus {border-color:#1f4e79;}
QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QLineEdit:disabled {
    color:#555555; background:#f7f7f7; border-color:#dedede;
}
QComboBox::drop-down {border:none; width:20px;}
QComboBox::down-arrow {image:url("@icons/down.svg"); width:12px; height:12px;}
QComboBox::down-arrow:disabled {image:none;}
QComboBox QAbstractItemView {background:white; border:1px solid #808080; outline:0;
    selection-background-color:#d9e4ef; selection-color:#1a1a1a;}
QSpinBox::up-button, QDoubleSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::down-button {
    background:transparent; border:none; width:20px;
}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {image:url("@icons/up.svg"); width:10px; height:10px;}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {image:url("@icons/down.svg"); width:10px; height:10px;}
QSpinBox::up-arrow:disabled, QSpinBox::down-arrow:disabled,
QDoubleSpinBox::up-arrow:disabled, QDoubleSpinBox::down-arrow:disabled {image:none;}
QCheckBox {spacing:8px; background:transparent;}
QCheckBox::indicator {width:13px; height:13px; background:white; border:1px solid #808080;}
QCheckBox::indicator:hover, QCheckBox::indicator:focus {border-color:#1f4e79;}
QCheckBox::indicator:checked {background:#1f4e79; border-color:#1f4e79; image:url("@icons/check.svg");}
QCheckBox::indicator:disabled {background:#f7f7f7; border-color:#c8c8c8;}
QCheckBox::indicator:checked:disabled {background:#8a9aab; border-color:#8a9aab;}
QCheckBox:disabled {color:#555555;}
QPushButton {background:#1f4e79; color:white; padding:3px 14px; border:1px solid #1f4e79; min-height:20px;}
QPushButton:hover {background:#2a6193;}
QPushButton:pressed {background:#173c5e;}
QPushButton:focus {border:1px solid #0f2a43;}
QPushButton:disabled {color:#8a8a8a; background:#f0f0f0; border-color:#d4d4d4;}
QPushButton#secondary {background:#fdfdfd; color:#1a1a1a; border-color:#b4b4b4; padding:3px 12px;}
QPushButton#secondary:hover {background:#eef3f8; border-color:#808080;}
QPushButton#secondary:pressed {background:#d9e4ef;}
QPushButton#secondary:focus {border-color:#1f4e79;}
QPushButton#secondary:disabled {color:#8a8a8a; background:#f0f0f0; border-color:#d4d4d4;}
QPushButton#menu {background:#fdfdfd; color:#1a1a1a; border-color:#b4b4b4; padding:3px 24px 3px 12px;}
QPushButton#menu:hover {background:#eef3f8; border-color:#808080;}
QPushButton#menu:focus {border-color:#1f4e79;}
QPushButton#menu::menu-indicator {image:url("@icons/down.svg"); width:12px; height:12px;
    subcontrol-origin:padding; subcontrol-position:right center; right:7px;}
QPushButton#link {background:transparent; color:#1f4e79; border:1px solid transparent; padding:0 4px; min-height:18px;}
QPushButton#link:hover {text-decoration:underline;}
QPushButton#link:focus {border-color:#8aa4bd;}
QPushButton#link:disabled {color:#8a8a8a;}
QMenu {background:white; border:1px solid #808080; padding:3px 0;}
QMenu::item {padding:5px 28px 5px 16px;}
QMenu::item:selected {background:#d9e4ef; color:#1a1a1a;}
QMenu::item:disabled {color:#8a8a8a;}
QMenu::separator {height:1px; background:#dedede; margin:3px 0;}
QListWidget, QTableWidget, QPlainTextEdit {background:white; border:1px solid #c8c8c8; outline:0;
    selection-background-color:#d9e4ef; selection-color:#1a1a1a; alternate-background-color:#fafafa;}
QTableWidget#plain {border:none;}
QTableWidget {gridline-color:#e6e6e6;}
QTableWidget QDoubleSpinBox, QTableWidget QLineEdit {margin:2px 3px; min-height:18px; padding-top:1px; padding-bottom:1px;}
QListWidget::item {padding:5px 6px;}
QListWidget::item:selected, QTableWidget::item:selected {background:#d9e4ef; color:#1a1a1a;}
QHeaderView {background:#f7f7f7;}
QHeaderView::section {background:#f7f7f7; border:none; border-bottom:1px solid #c8c8c8;
    color:#555555; padding:4px 2px;}
QTableCornerButton::section {border:none; background:#f7f7f7;}
QToolTip {color:#1a1a1a; background:#ffffe8; padding:3px 5px; border:1px solid #808080;}
QProgressBar {background:white; border:1px solid #c8c8c8;}
QProgressBar::chunk {background:#1f4e79;}
""".replace("@icons", ICON_DIR)

# A single 24-point grid keeps toolbar symbols legible at fractional Windows scales.
GLYPHS = {
    "wave": "M2 12h4l3-8 4 16 3-12 2 4h4",
    "plus": "M12 4v16M4 12h16",
    "folder": "M2 7v12q0 1 2 1h16q2 0 2-2V8q0-2-2-2h-9L9 4H4Q2 4 2 6ZM2 9h20",
    "play": "M6 3L21 12L6 21Z",
    "pause": "M5 4h5v16H5zM14 4h5v16h-5Z",
    "stop": "M5 5h14v14H5Z",
    "retry": "M3 10a9 9 0 1 1 2 8M3 4v6h6",
}


def icon(name, color=MUTED):
    fill = name in ("play", "pause", "stop")
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
           f'<path fill="{color if fill else "none"}" stroke="{"none" if fill else color}" '
           f'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" d="{GLYPHS[name]}"/></svg>')
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(svg.encode()).render(painter)
    painter.end()
    return QIcon(pixmap)


def text_font(pixels, bold=False):
    font = QFont("Segoe UI")
    font.setFamilies(["Segoe UI", "Microsoft YaHei UI"])
    font.setPixelSize(pixels)
    font.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
    return font


def label(text, size=13, color=INK, bold=False):
    item = QLabel(text)
    item.setTextFormat(Qt.TextFormat.PlainText)
    item.setStyleSheet(f"font-size:{size}px;color:{color};font-weight:{600 if bold else 400};")
    return item


def button(text, callback, primary=False, symbol=None):
    b = QPushButton((" " if symbol else "") + text)
    if not primary:
        b.setObjectName("secondary")
    if symbol:
        b.setIcon(icon(symbol, "white" if primary else INK))
    b.setAutoDefault(False)
    b.clicked.connect(callback)
    return b


def link(text, callback):
    b = button(text, callback)
    b.setObjectName("link")
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b


def divider(vertical=False):
    line = QFrame()
    line.setStyleSheet("background:" + LINE + ";")
    if vertical:
        line.setFixedWidth(1)
    else:
        line.setFixedHeight(1)
    return line


def scroll(widget, name=""):
    area = QScrollArea()
    area.setObjectName(name)
    area.setWidgetResizable(True)
    area.setWidget(widget)
    area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    return area


def elastic(item):
    """Long names shrink with the window instead of widening it."""
    item.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    return item


def panel(title):
    """A titled box. Returns the box, its title, the header row and an empty body layout."""
    box = QFrame()
    box.setObjectName("panel")
    column = QVBoxLayout(box)
    column.setContentsMargins(0, 0, 0, 0)
    column.setSpacing(0)
    head = QWidget()
    head.setObjectName("head")
    head.setFixedHeight(27)
    row = QHBoxLayout(head)
    row.setContentsMargins(9, 0, 9, 0)
    name = label(title, bold=True)
    row.addWidget(name)
    column.addWidget(head)
    body = QVBoxLayout()
    body.setContentsMargins(0, 0, 0, 0)
    body.setSpacing(0)
    column.addLayout(body, 1)
    return box, name, row, body


class Check(QCheckBox):
    """The whole row toggles, not only the small box."""
    def __init__(self, text):
        super().__init__(text)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(26)
        self.setToolTip(text)

    def hitButton(self, pos):
        return self.rect().contains(pos)


class WheelGuard(QObject):
    """Scrolling over a setting moves the page. It never changes the value under the pointer."""
    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Wheel:
            event.ignore()
            return True
        return False
