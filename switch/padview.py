"""Pictures of controllers whose buttons light up, and can be clicked.

Everything is drawn here on a 440x280 canvas and scaled, so there are no image
files. Each picture is a list of parts; a part is lit when one of its names is
held. On the Pro Controller picture names are targets ("A"); on a picture of
your own controller they are sources ("key:304"), see inputs.py.
"""

from __future__ import annotations

from dataclasses import dataclass

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QSizePolicy, QWidget

WIDTH, HEIGHT = 440, 280
BODY, BODY_EDGE = QColor("#2d3138"), QColor("#565d69")
PART, PART_EDGE = QColor("#454b56"), QColor("#767e8c")
LIT, LIT_INK = QColor("#ffb020"), QColor("#1c1c1c")
MARK = QColor("#3da5ff")


@dataclass
class Part:
    names: tuple[str, ...]              # any of these lights it; the first is reported
    rect: QRectF
    label: str = ""
    shape: str = "round"                # round, box, stick, mouse
    colour: str = "#f1f3f6"
    stick: int | None = None            # 0 left, 1 right: the cap follows the stick


def circle(x, y, r) -> QRectF:
    return QRectF(x - r, y - r, 2 * r, 2 * r)


def dpad(x, y, names) -> list[Part]:
    """names: up, down, left, right, each a tuple."""
    size, gap = 19, 19
    offsets = ((0, -gap, "▲"), (0, gap, "▼"), (-gap, 0, "◀"), (gap, 0, "▶"))
    return [Part(name, QRectF(x + dx - size / 2, y + dy - size / 2, size, size), mark, "box")
            for name, (dx, dy, mark) in zip(names, offsets)]


def face(x, y, parts) -> list[Part]:
    """parts: top, bottom, left, right, each (names, label, colour)."""
    offsets = ((0, -25), (0, 25), (-25, 0), (25, 0))
    return [Part(names, circle(x + dx, y + dy, 14), label, "round", colour)
            for (names, label, colour), (dx, dy) in zip(parts, offsets)]


def shoulders(l2, l1, r1, r2, labels) -> list[Part]:
    return [Part(names, QRectF(x, y, 78, height), label, "box")
            for names, label, (x, y, height) in zip(
                (l2, l1, r1, r2), labels,
                ((82, 6, 22), (76, 31, 17), (286, 31, 17), (280, 6, 22)))]


def pro_parts() -> list[Part]:
    white = "#f1f3f6"
    return [
        *shoulders(("ZL",), ("L",), ("R",), ("ZR",), ("ZL", "L", "R", "ZR")),
        Part(("LS",), circle(112, 102, 27), "", "stick", stick=0),
        Part(("RS",), circle(275, 160, 27), "", "stick", stick=1),
        *dpad(165, 160, (("UP",), ("DOWN",), ("LEFT",), ("RIGHT",))),
        *face(328, 102, ((("X",), "X", white), (("B",), "B", white),
                         (("Y",), "Y", white), (("A",), "A", white))),
        Part(("MINUS",), circle(180, 76, 10), "−"),
        Part(("PLUS",), circle(260, 76, 10), "+"),
        Part(("CAPTURE",), QRectF(184, 99, 18, 18), "●", "box"),
        Part(("HOME",), circle(247, 108, 11), "⌂"),
    ]


# Your controller, by position. The second and later names are for controllers
# that report the same control differently; 288 and up are unnamed buttons.
SOUTH, EAST = ("key:304", "key:289"), ("key:305", "key:290")
NORTH, WEST = ("key:307", "key:291"), ("key:308", "key:288")
L1, R1 = ("key:310", "key:292"), ("key:311", "key:293")
L2, R2 = ("abs:2+", "abs:10+", "key:312", "key:294"), ("abs:5+", "abs:9+", "key:313", "key:295")
SELECT, START, GUIDE = ("key:314", "key:296"), ("key:315", "key:297"), ("key:316", "key:300")
L3, R3 = ("key:317", "key:298"), ("key:318", "key:299")
DPAD = (("abs:17-", "key:544"), ("abs:17+", "key:545"),
        ("abs:16-", "key:546"), ("abs:16+", "key:547"))


def playstation_parts() -> list[Part]:
    return [
        *shoulders(L2, L1, R1, R2, ("L2", "L1", "R1", "R2")),
        *dpad(108, 102, DPAD),
        *face(332, 102, ((NORTH, "△", "#59d4a8"), (SOUTH, "✕", "#8fb4ff"),
                         (WEST, "□", "#f0a0d0"), (EAST, "○", "#ff8080"))),
        Part(("touch:left",), QRectF(168, 58, 52, 52), "", "box"),
        Part(("touch:right",), QRectF(220, 58, 52, 52), "", "box"),
        Part(SELECT, QRectF(148, 62, 12, 22), "", "box"),
        Part(START, QRectF(280, 62, 12, 22), "", "box"),
        Part(L3, circle(165, 160, 27), "", "stick", stick=0),
        Part(R3, circle(275, 160, 27), "", "stick", stick=1),
        Part(GUIDE, circle(220, 152, 10), "PS"),
    ]


def xbox_parts(labels=True) -> list[Part]:
    def text(value: str) -> str:
        return value if labels else ""
    names = ("LT", "LB", "RB", "RT") if labels else ("L2", "L1", "R1", "R2")
    # The Xbox drivers report X and Y on each other's positions.
    top, left = (WEST, NORTH) if labels else (NORTH, WEST)
    return [
        *shoulders(L2, L1, R1, R2, names),
        Part(L3, circle(112, 102, 27), "", "stick", stick=0),
        Part(R3, circle(275, 160, 27), "", "stick", stick=1),
        *dpad(165, 160, DPAD),
        *face(328, 102, ((top, text("Y"), "#ffd84a"), (SOUTH, text("A"), "#6fd66f"),
                         (left, text("X"), "#6fb1ff"), (EAST, text("B"), "#ff7b7b"))),
        Part(SELECT, circle(190, 104, 9), "⧉"),
        Part(START, circle(250, 104, 9), "≡"),
        Part(GUIDE, circle(220, 78, 14), "◉" if labels else "●"),
    ]


def nintendo_parts() -> list[Part]:
    """A real Pro Controller used as the input."""
    sources = {"A": EAST, "B": SOUTH, "X": NORTH, "Y": WEST, "L": L1, "R": R1, "ZL": L2,
               "ZR": R2, "MINUS": SELECT, "PLUS": START, "HOME": GUIDE, "LS": L3, "RS": R3,
               "CAPTURE": ("key:309",), **dict(zip(("UP", "DOWN", "LEFT", "RIGHT"), DPAD))}
    parts = pro_parts()
    for part in parts:
        part.names = sources[part.names[0]]
    return parts


def keyboard_parts() -> list[Part]:
    rows = (
        (8, 40, ((1, "Esc", 1.2), *((2 + i, c, 1) for i, c in enumerate("1234567890-=")),
                 (14, "⌫", 1.6))),
        (8, 74, ((15, "Tab", 1.6), *((16 + i, c, 1) for i, c in enumerate("QWERTYUIOP[]")),
                 (43, "\\", 1.2))),
        (8, 108, ((58, "Caps", 1.9), *((30 + i, c, 1) for i, c in enumerate("ASDFGHJKL;'")),
                  (28, "Enter", 2))),
        (8, 142, ((42, "Shift", 2.4), *((44 + i, c, 1) for i, c in enumerate("ZXCVBNM,./")),
                  (54, "Shift", 2.5))),
        (8, 176, ((29, "Ctrl", 1.6), (56, "Alt", 1.4), (57, "Space", 6.4))),
    )
    parts, unit = [], 28.6
    for x, y, keys in rows:
        for code, label, width in keys:
            parts.append(Part((f"key:{code}",), QRectF(x, y, unit * width - 3, 30), label, "box"))
            x += unit * width
    for code, label, x, y in ((103, "▲", 360, 176), (105, "◀", 329, 210),
                              (108, "▼", 360, 210), (106, "▶", 391, 210), (102, "Home", 391, 176)):
        parts.append(Part((f"key:{code}",), QRectF(x, y, 28, 30), label, "box"))
    x = 8
    for name, label, width in (("key:272", "Click", 48), ("key:274", "Middle", 52),
                               ("key:273", "Right", 48), ("rel:8+", "Whl ▲", 46),
                               ("rel:8-", "Whl ▼", 46), ("key:275", "Bk", 34),
                               ("key:276", "Fw", 34)):
        parts.append(Part((name,), QRectF(x, 211, width - 3, 28), label, "mouse"))
        x += width
    return parts


def family(profile: str, name: str = "") -> str:
    vendor = profile.split(":")[0]
    if profile.startswith("keyboard"):
        return "keyboard"
    if profile.endswith(":plain"):     # buttons in another order; see inputs.PLAIN
        return "generic"
    if vendor == "045e" or "box" in name.lower():
        return "xbox"
    return {"054c": "playstation", "057e": "nintendo"}.get(vendor, "generic")


PICTURES = {"pro": pro_parts, "playstation": playstation_parts, "xbox": xbox_parts,
            "generic": lambda: xbox_parts(labels=False), "nintendo": nintendo_parts,
            "keyboard": keyboard_parts}


def body_path(symmetric: bool) -> QPainterPath:
    path = QPainterPath(QPointF(120, 46))
    path.lineTo(320, 46)
    path.cubicTo(385, 46, 398, 92, 408, 140)
    path.cubicTo(418, 190, 436, 258, 396, 266)
    path.cubicTo(362, 272, 346, 214, 318, 200)
    waist = 208 if symmetric else 204
    path.cubicTo(296, waist, 144, waist, 122, 200)
    path.cubicTo(94, 214, 78, 272, 44, 266)
    path.cubicTo(4, 258, 22, 190, 32, 140)
    path.cubicTo(42, 92, 55, 46, 120, 46)
    path.closeSubpath()
    return path


class PadView(QWidget):
    clicked = pyqtSignal(str)

    def __init__(self, kind: str = "pro", clickable: bool = False, parent=None):
        super().__init__(parent)
        self.clickable = clickable
        self.lit: set[str] = set()
        self.marked: set[str] = set()
        self.available: set[str] | None = None
        self.sticks = ((0.0, 0.0), (0.0, 0.0))
        self.hovered: Part | None = None
        self.kind = ""
        self.parts: list[Part] = []
        self.set_kind(kind)
        self.setMouseTracking(clickable)
        self.setMinimumSize(170, 108)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def sizeHint(self) -> QSize:
        return QSize(330, 210)

    def set_kind(self, kind: str) -> None:
        if kind != self.kind:
            self.kind = kind
            self.parts = PICTURES[kind]() if kind else []
            self.update()

    def show_input(self, lit, left=(0, 0), right=(0, 0)) -> None:
        lit, sticks = set(lit), (tuple(left), tuple(right))
        if (lit, sticks) != (self.lit, self.sticks):
            self.lit, self.sticks = lit, sticks
            self.update()

    def mark(self, names) -> None:
        self.marked = set(names)
        self.update()

    def name_of(self, part: Part) -> str | None:
        """The name this controller uses for a part, or None if it lacks it."""
        if self.available is None:
            return part.names[0] if part.names else None
        return next((name for name in part.names if name in self.available), None)

    # -- painting ------------------------------------------------------------

    def _transform(self) -> tuple[float, float, float]:
        scale = min(self.width() / WIDTH, self.height() / HEIGHT)
        return scale, (self.width() - WIDTH * scale) / 2, (self.height() - HEIGHT * scale) / 2

    def paintEvent(self, _event) -> None:
        if not self.kind:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        scale, x, y = self._transform()
        p.translate(x, y)
        p.scale(scale, scale)
        if not self.isEnabled():
            p.setOpacity(0.45)
        edge = QPen(BODY_EDGE, 2)
        if self.kind == "keyboard":
            p.setPen(edge)
            p.setBrush(BODY)
            p.drawRoundedRect(QRectF(1, 30, 438, 218), 10, 10)
        else:
            # Shoulder buttons sit behind the body.
            for part in self.parts[:4]:
                self._draw(p, part)
            p.setPen(edge)
            p.setBrush(BODY)
            p.drawPath(body_path(self.kind == "playstation"))
        for part in self.parts if self.kind == "keyboard" else self.parts[4:]:
            self._draw(p, part)

    def _draw(self, p: QPainter, part: Part) -> None:
        lit = not self.lit.isdisjoint(part.names)
        marked = not self.marked.isdisjoint(part.names)
        rect = QRectF(part.rect)
        pen = QPen(MARK if marked else PART_EDGE, 4 if marked else 1.5)
        if part is self.hovered:
            pen = QPen(MARK, 3)
        p.setPen(pen)
        p.setBrush(PART)
        if part.shape == "stick":
            p.setBrush(BODY.darker(135))
            p.drawEllipse(rect)
            dx, dy = self.sticks[part.stick]
            moved = bool(dx or dy)
            cap = circle(rect.center().x() + dx * 9, rect.center().y() - dy * 9, 18)
            p.setPen(QPen(LIT if moved else PART_EDGE, 3 if moved else 1.5))
            p.setBrush(LIT if lit else PART)
            p.drawEllipse(cap)
            return
        if part.shape == "mouse":
            p.setBrush(PART.lighter(130))
        if lit:
            p.setBrush(LIT)
        if part.shape == "round":
            p.drawEllipse(rect)
        else:
            p.drawRoundedRect(rect, 5, 5)
        if part.label:
            font = QFont(self.font())
            small = len(part.label) > 1 and rect.height() < 24 or self.kind == "keyboard"
            font.setPixelSize(10 if small and len(part.label) > 1 else 13)
            font.setBold(True)
            p.setFont(font)
            p.setPen(LIT_INK if lit else QColor(part.colour))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, part.label)

    # -- clicking ------------------------------------------------------------

    def _part_at(self, position: QPointF) -> Part | None:
        scale, x, y = self._transform()
        point = QPointF((position.x() - x) / scale, (position.y() - y) / scale)
        return next((part for part in reversed(self.parts)
                     if part.rect.contains(point) and self.name_of(part)), None)

    def mouseMoveEvent(self, event) -> None:
        part = self._part_at(event.position())
        if part is not self.hovered:
            self.hovered = part
            self.setCursor(Qt.CursorShape.PointingHandCursor if part
                           else Qt.CursorShape.ArrowCursor)
            self.update()

    def leaveEvent(self, _event) -> None:
        self.hovered = None
        self.update()

    def mousePressEvent(self, event) -> None:
        part = self._part_at(event.position()) if self.clickable else None
        if part:
            self.clicked.emit(self.name_of(part))
