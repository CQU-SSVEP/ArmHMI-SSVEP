"""Operator interface only. Participant stimulus colors are independent."""
from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QCheckBox, QFrame, QLabel, QPushButton, QScrollArea, QSizePolicy,
)

INK = "#1d1d20"
MUTED = "#696b73"
BLUE = "#006bdf"
GREEN = "#137854"
LINE = "#e5e5ea"
PAPER = "#f6f6f8"
ICON_DIR = Path(__file__).with_name("icons").as_posix()
CENTER = Qt.AlignmentFlag.AlignCenter

CSS = """
QWidget {font:14px "Microsoft YaHei UI"; color:#1d1d20;}
QMainWindow, QWidget#root, QWidget#canvas, QDialog {background:white;}
QWidget#rail, QScrollArea#rail, QWidget#settings {background:#f5f5f7;}
QFrame#panel {background:#f5f5f7; border-radius:12px;}
QLabel {background:transparent;}
QScrollArea {border:none; background:white;}
QScrollBar:vertical {background:transparent;width:8px;margin:0;}
QScrollBar::handle:vertical {background:#c9c9ce; border-radius:4px; min-height:30px;}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {height:0;}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {background:transparent;}
QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit {
    background:white; border:1px solid #dcdde1; border-radius:8px;
    min-height:24px; padding:5px 10px; selection-background-color:#bedbff;
    selection-color:#161619;
}
QComboBox, QSpinBox, QDoubleSpinBox {padding-right:25px;}
QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover, QLineEdit:hover {border-color:#b8bac1;}
QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QLineEdit:focus {border-color:#1884ed;}
QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QLineEdit:disabled {
    color:#72757d; background:#f9f9fa; border-color:#e5e5e9;
}
QComboBox::drop-down {border:none; width:27px;}
QComboBox::down-arrow {image:url("@icons/down.svg"); width:14px;height:14px;}
QComboBox QAbstractItemView {background:white; border:1px solid #dedee2;
    selection-background-color:#e7f1ff; selection-color:#0055bd; padding:4px;}
QSpinBox::up-button, QDoubleSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::down-button {
    background:transparent; border:none; width:24px;
}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {image:url("@icons/up.svg"); width:12px; height:12px;}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {image:url("@icons/down.svg"); width:12px; height:12px;}
QCheckBox {spacing:8px;}
QPushButton {background:#0072ed; color:#fff; font-weight:600; padding:7px 16px;
    border:1px solid transparent; border-radius:9px; min-height:20px;}
QPushButton:hover {background:#0066d6;}
QPushButton:pressed {background:#005cbf;}
QPushButton#secondary {background:#efeff2;color:#252529;padding:6px 13px;font-weight:400;}
QPushButton#panelAction {background:white;border:1px solid #dedee3;color:#222326;padding:6px 12px;font-weight:400;}
QPushButton#link, QPushButton#tool, QPushButton#display {
    border:none; background:transparent; color:#006bdf; padding:5px 7px; font-weight:400;
}
QPushButton#display {color:#28292e;text-align:left;padding:8px 6px;}
QTableWidget QDoubleSpinBox, QTableWidget QLineEdit {margin:3px 4px;padding-top:2px; padding-bottom:2px;}
QPushButton#tool {padding:0; border-radius:6px;}
QPushButton#tool:hover, QPushButton#link:hover, QPushButton#display:hover,
QPushButton#secondary:hover, QPushButton#panelAction:hover {background:#e5e5e9;}
QPushButton#secondary:pressed, QPushButton#tool:pressed, QPushButton#link:pressed {background:#dcdce0;}
QPushButton#stop {color:#c32428;background:#ffedeb;}
QPushButton#stop:hover {background:#ffdfdc;}
QPushButton:focus {border:1px solid #64afff;}
QPushButton#link:disabled, QPushButton#secondary:disabled, QPushButton#display:disabled,
QPushButton:disabled {color:#98999f; background:transparent;}
QPushButton::menu-indicator {image:none;width:0;}
QMenu {background:white; border:1px solid #dedee4; padding:5px;}
QMenu::item {padding:7px 20px;border-radius:5px;}
QMenu::item:selected {background:#0072ed; color:white;}
QMenu::item:disabled {color:#99999f;}
QListWidget, QTableWidget {background:white; border:1px solid #e2e2e6; border-radius:9px;
    outline:0; selection-background-color:#e6f1ff; selection-color:#005ccb;
    alternate-background-color:#f8f8fa; padding:4px;}
QListWidget::item {padding:9px; border-radius:6px;}
QListWidget::item:selected {background:#e6f1ff; color:#005ac5;}
QHeaderView::section {background:white; border:none; border-bottom:1px solid #e6e6ea;
    font-size:13px; color:#70717a; padding:8px 4px;}
QTableCornerButton::section {border:none;background:white;}
QToolTip {color:#fff; background:#303033; padding:5px; border:none;}
""".replace("@icons", ICON_DIR)

# A single 24-point grid keeps toolbar symbols legible at fractional Windows scales.
GLYPHS = {
    "wave": "M2 12h4l3-8 4 16 3-12 2 4h4",
    "plus": "M12 4v16M4 12h16",
    "edit": "M14 5H5a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-8M10 14l1-4 8-8 3 3-8 8-4 1Z",
    "folder": "M2 7v12q0 1 2 1h16q2 0 2-2V8q0-2-2-2h-9L9 4H4Q2 4 2 6ZM2 9h20",
    "export": "M12 15V3M7 8l5-5 5 5M4 13v6q0 2 2 2h12q2 0 2-2v-6",
    "save": "M4 14v5q0 2 2 2h12q2 0 2-2v-5M12 3v12M7 10l5 5 5-5",
    "screen": "M4 4h16q2 0 2 2v10q0 2-2 2H4q-2 0-2-2V6q0-2 2-2ZM12 18v3M8 21h8",
    "history": "M3 11a9 9 0 1 1 2.3 7M3 5v6h6M12 7v5l3 2",
    "play": "M6 4Q6 2 8 3L21 11Q22 12 21 13L8 21Q6 22 6 20Z",
    "pause": "M5 4h5v16H5zM14 4h5v16h-5Z",
    "stop": "M5 4h14q1 0 1 1v14q0 1-1 1H5q-1 0-1-1V5q0-1 1-1Z",
    "retry": "M3 10a9 9 0 1 1 2 8M3 4v6h6",
    "more": "M3 12a2 2 0 1 0 4 0 2 2 0 1 0-4 0M10 12a2 2 0 1 0 4 0 2 2 0 1 0-4 0M17 12a2 2 0 1 0 4 0 2 2 0 1 0-4 0",
    "next": "M9 6l6 6-6 6",
    "check": "M5 12l5 5 9-10",
}


def icon(name, color=MUTED):
    fill = name in ("play", "pause", "stop", "more")
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
           f'<path fill="{color if fill else "none"}" stroke="{"none" if fill else color}" '
           f'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" d="{GLYPHS[name]}"/></svg>')
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(svg.encode()).render(painter)
    painter.end()
    return QIcon(pixmap)


def label(text, size=14, color=INK, bold=False):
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


def tool(name, text, callback):
    b = button("", callback)
    b.setObjectName("tool")
    b.setIcon(icon(name))
    b.setIconSize(QSize(17, 17))
    b.setFixedSize(28, 28)
    b.setToolTip(text)
    b.setAccessibleName(text)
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


class Switch(QCheckBox):
    """Keep native keyboard toggling and accessible checked state."""
    def __init__(self, text):
        super().__init__(text)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(32)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(text)

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = self.rect().adjusted(1, 0, -52, 0)
        p.setPen(QColor(INK if self.isEnabled() else MUTED))
        p.drawText(area, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   p.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, area.width()))
        r = QRectF(self.width()-39, 5, 38, 22)
        if self.hasFocus():
            p.setPen(QPen(QColor("#80bdff"), 1))
            p.drawRoundedRect(r.adjusted(-2, -2, 1, 2), 13, 13)
        if not self.isEnabled():
            p.setOpacity(.65)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#087af2" if self.isChecked() else "#ccced3"))
        p.drawRoundedRect(r, 11, 11)
        p.setBrush(QColor("white"))
        p.drawEllipse(r.left() + (18 if self.isChecked() else 2), 7, 18, 18)
        p.end()
