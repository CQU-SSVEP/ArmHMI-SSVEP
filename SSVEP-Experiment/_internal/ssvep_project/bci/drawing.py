"""Pictures for the participant. The run screen and the editor preview share this code.

A paradigm can replace the picture with draw(painter, rect, scene) and reuse the helpers below.
"""
from dataclasses import dataclass
from functools import lru_cache
from math import ceil, cos, radians, sin, tau
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor, QFont, QFontMetricsF, QImageReader, QPainter, QPainterPath, QPen, QPixmap, QPolygonF,
)

from .stimuli import ICON, Stimulus

CENTER = Qt.AlignmentFlag.AlignCenter
BACKGROUND = "#101927"
TEXT = "#eaf1fa"
BLUE = "#6ab7ff"
GREEN = "#65e4be"
MOVE_SECONDS = 1.6  # one imagined movement, out and back
MAX_FRAMES = 200
FRAME_SIDE = 512


@dataclass(frozen=True)
class Scene:
    """Everything a picture may depend on. No signal, score or prediction besides the confirmed choice."""
    phase: str  # "cue", "stimulus" or "feedback"
    elapsed: float  # seconds since this phase began
    stimuli: tuple[Stimulus, ...]
    target: int | None = None  # index of the stimulus this trial asks for
    selected: int | None = None  # index of the confirmed stimulus, in "feedback"
    flicker: bool = False  # the operator allowed flicker for this run
    moving: bool = False  # False in still previews


def luminance(frequency, contrast, elapsed, phase_deg=0):
    """Same sinusoid as core.ssvep_block, evaluated at draw time."""
    return round(127.5 * (1 + contrast * sin(tau * frequency * elapsed + radians(phase_deg))))


def write(painter, rect, message, size, color=TEXT, fit=False):
    """Centred text. fit shrinks a long single line to the width of rect."""
    font = QFont("Microsoft YaHei UI")
    font.setPixelSize(max(11, round(size)))
    font.setWeight(QFont.Weight.DemiBold)
    if fit:
        width = QFontMetricsF(font).horizontalAdvance(message)
        if width > rect.width():
            font.setPixelSize(max(6, int(font.pixelSize() * rect.width() / width)))
    if font.pixelSize() * abs(painter.worldTransform().determinant()) ** .5 < 6:  # also right for rotated text
        return  # unreadable in a small picture of the screen
    painter.setFont(font)
    painter.setPen(QColor(color))
    painter.drawText(rect, CENTER if fit else CENTER | Qt.TextFlag.TextWrapAnywhere, message)


def fixation(p, rect, color=TEXT):
    unit = min(rect.width() / 1.5, rect.height())
    r, c = unit * .035, rect.center()
    p.setPen(QPen(QColor(color), max(2, unit*.006)))
    p.drawLine(QPointF(c.x() - r, c.y()), QPointF(c.x() + r, c.y()))
    p.drawLine(QPointF(c.x(), c.y() - r), QPointF(c.x(), c.y() + r))


# Built-in icons. Each draws in a box from -1 to 1 with y down. act runs 0 to 1 and back during a movement.

def bar(x, top, bottom, width):
    path = QPainterPath()
    path.addRoundedRect(QRectF(x - width/2, top, width, bottom - top), width/2, width/2)
    return path


def arrow(p, act, angle):
    p.rotate(angle)
    p.translate(0, -.22 * act)
    p.drawPolygon(QPolygonF([QPointF(*xy) for xy in (
        (0, -.82), (.66, -.12), (.26, -.12), (.26, .72), (-.26, .72), (-.26, -.12), (-.66, -.12))]))


def hand(p, act, mirror):
    """The back of an open hand that closes into a fist. The thumb is on the right for the left hand."""
    p.scale(mirror, 1)
    palm = QPainterPath()
    palm.addRoundedRect(QRectF(-.5, -.08, .94, .86), .26, .26)
    p.drawPath(palm)
    for x, top in ((-.4, -.56), (-.16, -.8), (.09, -.86), (.33, -.72)):
        knuckle = -.26
        p.drawPath(bar(x, top + (knuckle - top) * act, .2, .19))
    p.save()
    p.translate(.36, .46)
    p.rotate(42 - 74 * act)
    p.drawPath(bar(0, -.66 + .16 * act, .16, .2))
    p.restore()


def ring(outer, inner):
    """Two nested ellipses. The odd-even fill leaves the middle open."""
    path = QPainterPath()
    path.addEllipse(outer)
    path.addEllipse(inner)
    return path


def feet(p, act):
    """Two footprints. The front lifts while the heels stay down."""
    for side in (-1, 1):
        p.save()
        p.translate(side * .42, .8)
        p.scale(side, 1 - .3 * act)
        p.rotate(6)
        sole = QPainterPath()
        sole.moveTo(-.2, -.2)
        sole.cubicTo(-.2, .06, .18, .06, .18, -.2)
        sole.cubicTo(.18, -.5, .32, -.66, .3, -.9)
        sole.cubicTo(.26, -1.2, -.24, -1.24, -.28, -.92)
        sole.cubicTo(-.3, -.66, -.12, -.5, -.2, -.2)
        p.drawPath(sole)
        for x, y, r in ((-.2, -1.3, .13), (.0, -1.36, .095), (.15, -1.32, .085), (.27, -1.23, .075), (.36, -1.11, .065)):
            p.drawEllipse(QPointF(x, y), r, r)
        p.restore()


def tongue(p, act):
    p.drawPath(ring(QRectF(-.8, -.56, 1.6, .84), QRectF(-.6, -.4, 1.2, .52)))
    p.drawPath(bar(0, -.18, .3 + .5 * act, .52))


def rest(p, act):
    p.drawPath(ring(QRectF(-.6, -.6, 1.2, 1.2), QRectF(-.46, -.46, .92, .92)))


def home(p, act):
    p.drawPolygon(QPolygonF([QPointF(*xy) for xy in (
        (0, -.78), (.84, -.02), (.56, -.02), (.56, .72), (.17, .72), (.17, .26), (-.17, .26), (-.17, .72),
        (-.56, .72), (-.56, -.02), (-.84, -.02))]))


def grip(p, act):
    """A two-finger gripper that closes."""
    p.drawPath(bar(0, -.84, -.3, .26))
    base = QPainterPath()
    base.addRoundedRect(QRectF(-.66, -.42, 1.32, .26), .08, .08)
    p.drawPath(base)
    for side in (-1, 1):
        finger = QPainterPath()
        x = side * (.5 - .3 * act)
        finger.addRoundedRect(QRectF(x - .11, -.3, .22, 1.04), .06, .06)
        p.drawPath(finger)


SHAPES = {
    "arrow_up": lambda p, act: arrow(p, act, 0), "arrow_right": lambda p, act: arrow(p, act, 90),
    "arrow_down": lambda p, act: arrow(p, act, 180), "arrow_left": lambda p, act: arrow(p, act, 270),
    "left_hand": lambda p, act: hand(p, act, 1), "right_hand": lambda p, act: hand(p, act, -1),
    "feet": feet, "tongue": tongue, "rest": rest, "home": home, "grip": grip,
}


def movement(elapsed):
    return .5 - .5 * cos(tau * elapsed / MOVE_SECONDS)


@lru_cache(maxsize=128)
def _frames(path, stamp, side):
    reader = QImageReader(path)
    reader.setAutoTransform(True)
    size = reader.size()
    if size.isValid():
        limit = min(side, FRAME_SIDE) if reader.supportsAnimation() else side
        reader.setScaledSize(size.scaled(QSize(limit, limit), Qt.AspectRatioMode.KeepAspectRatio))
    frames, end = [], 0
    while len(frames) < MAX_FRAMES:
        image = reader.read()
        if image.isNull():
            break
        end += max(20, reader.nextImageDelay() or 100) / 1000
        frames.append((end, QPixmap.fromImage(image)))
        if not reader.supportsAnimation():
            break
    if not frames:
        raise ValueError(f"无法读取图片 {Path(path).name}：{reader.errorString()}")
    return tuple(frames)


def picture(path, side=FRAME_SIDE):
    """Decoded frames of an image file as (end time in seconds, pixmap). Raises ValueError if unreadable."""
    try:
        stamp = Path(path).stat().st_mtime_ns
    except OSError as exc:
        raise ValueError(f"找不到图片 {path}") from exc
    # A few sizes are enough. The painter scales the rest.
    return _frames(str(path), stamp, 128 * ceil(max(1, side) / 128))


def is_animated(stimulus):
    return stimulus.motion and stimulus.image != ""


def symbol(p, rect, image, color=TEXT, elapsed=0, moving=False):
    """Draw a built-in icon or an image file inside rect. moving plays its action, a GIF or a gentle pulse."""
    side = min(rect.width(), rect.height())
    p.save()
    p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
    p.translate(rect.center())
    if image.startswith(ICON):
        p.scale(side/2, side/2)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(color))
        SHAPES[image[len(ICON):]](p, movement(elapsed) if moving else 0)
    else:
        frames = picture(image, side)
        frame = frames[0][1]
        if moving and len(frames) > 1:
            t = elapsed % frames[-1][0]
            frame = next(pixmap for end, pixmap in frames if t < end)
        elif moving:
            grow = 1 - .08 * movement(elapsed)
            p.scale(grow, grow)
        size = frame.size().scaled(int(side), int(side), Qt.AspectRatioMode.KeepAspectRatio)
        p.drawPixmap(QRectF(-size.width()/2, -size.height()/2, size.width(), size.height()), frame,
                     QRectF(frame.rect()))
    p.restore()


def single(p, rect, stimulus, scene, show_name=True):
    """One large symbol in the middle with its name below, or the name alone."""
    unit = min(rect.width() / 1.3, rect.height())
    c = rect.center()
    if not stimulus.image:
        write(p, rect.adjusted(rect.width()*.06, 0, -rect.width()*.06, 0), stimulus.name, unit*.13, fit=True)
        return
    side = unit * .46
    y = c.y() - (unit * .06 if show_name else 0)
    symbol(p, QRectF(c.x() - side/2, y - side/2, side, side), stimulus.image,
           elapsed=scene.elapsed, moving=scene.moving and stimulus.motion and scene.phase == "stimulus")
    if show_name:
        write(p, QRectF(rect.left(), y + side*.6, rect.width(), unit*.12), stimulus.name, unit*.062, fit=True)


def grid(p, rect, scene, columns=4, contrast=.6, phase_step=0):
    """Numbered or labelled blocks. They flicker only in the stimulus phase of a run that allows it."""
    stimuli = scene.stimuli
    w, h = rect.width(), rect.height()
    cols = min(columns, len(stimuli))
    rows = ceil(len(stimuli) / cols)
    dx, dy = w*.92/cols, h*.84/rows
    size = min(dx, dy)*.76
    running = scene.phase == "stimulus"
    animated = running and scene.flicker and scene.moving
    chosen = {"cue": scene.target, "feedback": scene.selected}.get(scene.phase)
    if not running:
        title, color = ("请注视蓝框目标", BLUE) if scene.phase == "cue" else ("已选中", GREEN)
        write(p, QRectF(rect.left(), rect.top() + h*.018, w, h*.08), title, min(h, w/1.5)*.038, color)
    for i, stimulus in enumerate(stimuli):
        x = rect.left() + w*.04 + (i % cols + .5)*dx
        y = rect.top() + h*.11 + (i // cols + .5)*dy
        block = QRectF(x-size/2, y-size/2, size, size)
        selected = i == chosen
        if animated:
            phase = i * phase_step if stimulus.phase_deg is None else stimulus.phase_deg
            level = luminance(stimulus.hz, contrast, scene.elapsed, phase)
            fill = QColor(level, level, level)
        elif selected:
            fill = QColor(BLUE if scene.phase == "cue" else GREEN)
        else:
            fill = QColor("#99a9bd" if running else "#384b64")
        if selected:
            gap = size*.055
            p.setPen(QPen(fill, max(2, size*.026)))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(block.adjusted(-gap, -gap, gap, gap))
        p.fillRect(block, fill)
        ink = BACKGROUND if selected or running else "#d0dbea"
        if stimulus.image:
            symbol(p, block.adjusted(size*.24, size*.24, -size*.24, -size*.24), stimulus.image, ink)
        else:
            write(p, block.adjusted(size*.08, 0, -size*.08, 0), stimulus.name, size*.29, ink, fit=True)


def paint(p, rect, scene, paradigm):
    """The paradigm's own picture if it has one, otherwise the shared grid or a fixation cross."""
    draw = getattr(paradigm, "draw", None)
    if draw is not None:
        p.save()
        try:
            drawn = draw(p, rect, scene)
        finally:
            p.restore()
        if drawn is not False:
            return
    if scene.stimuli and all(s.hz is not None for s in scene.stimuli):
        grid(p, rect, scene, getattr(paradigm, "columns", 4), getattr(paradigm, "contrast", .6),
             getattr(paradigm, "phase_step_deg", 0))
    elif scene.target is not None and scene.phase != "feedback":
        single(p, rect, scene.stimuli[scene.target], scene)
    elif scene.selected is not None:
        single(p, rect, scene.stimuli[scene.selected], scene)
    else:
        fixation(p, rect)
