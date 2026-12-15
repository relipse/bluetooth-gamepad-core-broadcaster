#!/usr/bin/env python3
"""Kinsman Controller Hub: play anything with the gamepads connected to this computer.

    python3 switch/app.py

Runs as you. helper.py does the parts that need root.
"""

from __future__ import annotations

import html
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from PyQt6.QtCore import QEvent, QProcess, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
    QInputDialog, QLabel, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea,
    QSlider, QStackedWidget, QTabWidget, QVBoxLayout, QWidget,
)

import dongle
import report
import update
from about import GAMES, TESTIMONY
from inputs import (KEYBOARD, KEYBOARD_LAYOUTS, KEYBOARD_MAPPING, STICK_TARGETS, TOUCH, clean_mapping,
                    mouse_stick, source_label, swap_letters)
from padview import LIT, LIT_INK, PadView, family
from playtest import PlayTest
from procon import BUTTONS
from version import VERSION

NAME = "Kinsman Controller Hub"
HERE = Path(__file__).resolve().parent
PROGRAM = Path(sys.executable).resolve()
CONFIG = (Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
          / "kinsman-controller-hub.json")
OLD_CONFIG = CONFIG.with_name("controller-hub.json")     # its name before 1.1
LOG = (Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
       / "kinsman-controller-hub.log")

# More kinds of host and controller belong here once engine.py can act as them.
# Whatever asks to connect is accepted; this only picks the instructions shown.
HOSTS = {
    "any": ("Any device",
            "Switch: open Controllers → Change Grip/Order. Mac, PC or other: connect to "
            "“Pro Controller” in its Bluetooth settings."),
    "switch": ("Nintendo Switch / Switch 2",
               "On the Switch, open System Settings → Controllers & Accessories → "
               "Change Grip/Order, and stay on that screen."),
    "computer": ("Computer (Mac or PC)",
                 "In the computer's Bluetooth settings, connect to “Pro Controller”."),
}
IDENTITIES = ["Pro Controller"]

TARGET_NAMES = {
    "A": "A", "B": "B", "X": "X", "Y": "Y", "L": "L", "R": "R", "ZL": "ZL", "ZR": "ZR",
    "PLUS": "+", "MINUS": "−", "HOME": "Home", "CAPTURE": "Capture",
    "UP": "D-pad up", "DOWN": "D-pad down", "LEFT": "D-pad left", "RIGHT": "D-pad right",
    "LS": "Press left stick", "RS": "Press right stick",
    "LSTICK_UP": "Left stick up", "LSTICK_DOWN": "Left stick down",
    "LSTICK_LEFT": "Left stick left", "LSTICK_RIGHT": "Left stick right",
    "RSTICK_UP": "Right stick up", "RSTICK_DOWN": "Right stick down",
    "RSTICK_LEFT": "Right stick left", "RSTICK_RIGHT": "Right stick right",
}

# The mouse buttons as Qt and as evdev know them.
MOUSE_SOURCES = {
    Qt.MouseButton.LeftButton: "key:272", Qt.MouseButton.RightButton: "key:273",
    Qt.MouseButton.MiddleButton: "key:274", Qt.MouseButton.ExtraButton1: "key:275",
    Qt.MouseButton.ExtraButton2: "key:276", Qt.MouseButton.ExtraButton3: "key:277",
    Qt.MouseButton.ExtraButton4: "key:278", Qt.MouseButton.ExtraButton5: "key:279",
}

STYLE = """
QLabel#catch { border: 2px dashed #b07a00; border-radius: 8px; background: #ffe9bd;
               color: #4a3200; font-weight: 600; padding: 6px; }
QLabel#title { font-size: 15pt; font-weight: 600; }
QLabel#word { font-size: 11pt; }
QLabel#error { color: #c0392b; }
QTabBar::tab { padding: 7px 14px; }
QLabel#step { border-radius: 9px; padding: 3px 10px; }
QLabel#step[look="todo"] { background: #e6e8ec; color: #555b66; }
QLabel#step[look="now"] { background: #ffe9bd; color: #6b4700; font-weight: 600; }
QLabel#step[look="done"] { background: #cdeed6; color: #14532d; font-weight: 600; }
QComboBox, QPushButton { min-height: 24px; padding: 2px 8px; }
QPushButton#go { font-weight: 600; min-width: 110px; }
QPushButton#go[on="false"] { background: #d7263d; color: white; border-radius: 6px; }
QPushButton#go[on="false"]:disabled { background: #a0a0a0; }
"""


def load_config() -> dict:
    try:
        config = json.loads((CONFIG if CONFIG.exists() else OLD_CONFIG).read_text())
    except (OSError, ValueError):
        return {}
    return add_touch(config) if isinstance(config, dict) else {}


def add_touch(config: dict) -> dict:
    """Once, give layouts saved before 1.8 the touchpad, which did nothing then."""
    if not config.get("touch"):
        config["touch"] = True
        kept = [(config.get("mappings") or {}).items()]
        kept += [((profile, layout) for layout in layouts.values())
                 for profile, layouts in (config.get("layouts") or {}).items()]
        for profile, mapping in (pair for pairs in kept for pair in pairs):
            if profile.startswith("054c:") and isinstance(mapping, dict):
                mapping["CAPTURE"] = [*mapping.get("CAPTURE", ()), *TOUCH]
    return config


def save_config(config: dict) -> None:
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(json.dumps(config, indent=2) + "\n")


def fill(box: QComboBox, items: list[tuple[str, object]], current) -> None:
    """Update a drop-down without disturbing it when nothing changed."""
    wanted = [(text, data) for text, data in items]
    if wanted != [(box.itemText(i), box.itemData(i)) for i in range(box.count())]:
        box.blockSignals(True)
        box.clear()
        for text, data in wanted:
            box.addItem(text, data)
        box.blockSignals(False)
    index = next((i for i, (_, data) in enumerate(wanted) if data == current), 0)
    if index != box.currentIndex() and not box.view().isVisible():
        box.blockSignals(True)
        box.setCurrentIndex(index)
        box.blockSignals(False)


def show_device(view: PadView, device: dict | None) -> None:
    """Draw one of your controllers with what is held on it."""
    if device is None:
        view.set_kind("")
        return
    view.set_kind(family(device["profile"], device["model"]))
    sources = device.get("sources")
    view.available = set(sources) if sources else None
    view.show_input(device.get("held", ()), *device.get("sticks", ()))


def restyle(widget: QWidget, name: str, value: str) -> None:
    if widget.property(name) != value:
        widget.setProperty(name, value)
        widget.style().polish(widget)


TAB_ICON = QSize(50, 18)
TAB_NAMES = {"UP": "▲", "DOWN": "▼", "LEFT": "◀", "RIGHT": "▶", "PLUS": "+", "MINUS": "−",
             "HOME": "⌂", "CAPTURE": "●"}


def tab_label(pressed, left=(0, 0), right=(0, 0)) -> str:
    """What a controller is pressing, short enough for its tab."""
    names = [TAB_NAMES.get(name, name) for name in BUTTONS if name in pressed]
    if names:
        return names[0] + ("+" if len(names) > 1 else "")
    for side, (x, y) in (("L", left), ("R", right)):
        if max(abs(x), abs(y)) > 0.3:
            return side + ("→" if x > 0 else "←") if abs(x) > abs(y) else (
                side + ("↑" if y > 0 else "↓"))
    return ""


def dot(colour: str, pressed: str = "") -> QIcon:
    """A status light for a tab, and beside it the button being pressed.

    Always as wide, so that the tabs stay where they are.
    """
    picture = QPixmap(TAB_ICON * 2)
    picture.setDevicePixelRatio(2)      # sharp on fine screens
    picture.fill(Qt.GlobalColor.transparent)
    painter = QPainter(picture)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(colour))
    painter.drawEllipse(2, 3, 12, 12)
    if pressed:
        badge = QRectF(19, 1, 30, 16)
        painter.setBrush(LIT)
        painter.drawRoundedRect(badge, 5, 5)
        font = QFont(QApplication.font())
        font.setPixelSize(11)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(LIT_INK)
        painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, pressed)
    painter.end()
    icon = QIcon()
    for mode in (QIcon.Mode.Normal, QIcon.Mode.Disabled):
        icon.addPixmap(picture, mode)
    return icon


class Steps(QWidget):
    """Connect controller > Broadcast > Connect from the other device, as it happens."""

    def __init__(self):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.labels = [QLabel(objectName="step") for _ in range(3)]
        for i, label in enumerate(self.labels):
            if i:
                row.addWidget(QLabel("›"))
            row.addWidget(label)
        row.addStretch()

    def show_steps(self, texts: list[str], done: list[bool]) -> None:
        current = done.index(False) if False in done else len(done)
        for i, (label, text) in enumerate(zip(self.labels, texts)):
            label.setText(f"✓ {text}" if done[i] else f"{i + 1}  {text}")
            restyle(label, "look", "done" if done[i] else "now" if i == current else "todo")


class FinderCard(QFrame):
    """Shows the search for wireless controllers and how to be found."""

    MODELS = {
        "PS4": ("playstation", ("key:314", "key:316"),
                "Hold <b>SHARE</b> and the <b>PS button</b> together for about 5 seconds, until "
                "the light bar flashes quickly in pairs. Then let go."),
        "PS5": ("playstation", ("key:314", "key:316"),
                "Hold <b>CREATE</b> and the <b>PS button</b> together for about 5 seconds, until "
                "the light flashes quickly. Then let go."),
        "Xbox": ("xbox", ("key:316",),
                 "Press the <b>Xbox button</b> to turn it on, then hold the small <b>pairing "
                 "button</b> on the top edge until the Xbox button flashes quickly."),
        "Switch": ("nintendo", (),
                   "Hold the small round <b>sync button</b> on the top edge (the side rail on a "
                   "Joy-Con) until the lights run back and forth."),
        "Mouse": ("", (),
                  "Turn it on and hold its <b>Bluetooth</b> or <b>Connect button</b>, usually "
                  "underneath, until the light flashes quickly.<br><br>Once it is connected, "
                  "open a controller's tab and choose it next to <b>Broadcast</b>. It then "
                  "plays alone, and your other mouse and keyboard stay with this computer."),
    }
    STATUS = {"pairing": "Pairing…", "connected": "Connected", "asleep":
              "Paired. Press its PS / Xbox / Home button to wake it.",
              "failed": "Could not pair. Put it in pairing mode and press Search again."}

    def __init__(self, hub: "Hub"):
        super().__init__()
        self.hub = hub
        self.heading = QLabel(objectName="word")
        self.busy = QProgressBar(textVisible=False, maximum=0)
        self.busy.setFixedHeight(6)
        self.model = QComboBox()
        self.model.addItems(self.MODELS)
        self.model.currentTextChanged.connect(self.show_model)
        self.picture = PadView("playstation")
        self.picture.setFixedSize(230, 150)
        self.how = QLabel(wordWrap=True)
        self.nearby = QLabel(wordWrap=True)
        self.search = QPushButton("Search again")
        self.search.clicked.connect(lambda: hub.send("search"))
        self.flash = QTimer(self, interval=450)
        self.flash.timeout.connect(self.blink)

        top = QHBoxLayout()
        top.addWidget(self.heading, 1)
        top.addWidget(self.search)
        self.help = QWidget()
        pick = QHBoxLayout()
        pick.addWidget(QLabel("I am connecting"))
        pick.addWidget(self.model)
        pick.addStretch()
        words = QVBoxLayout()
        words.addLayout(pick)
        words.addWidget(self.how)
        words.addStretch()
        row = QHBoxLayout(self.help)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.picture)
        row.addLayout(words, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        for widget in (self.busy, self.nearby, self.help):
            layout.addWidget(widget)
        layout.addStretch()
        layout.insertLayout(0, top)
        self.show_model(self.model.currentText())

    def show_model(self, model: str) -> None:
        kind, self.hold, how = self.MODELS[model]
        self.picture.set_kind(kind)
        self.picture.setVisible(bool(kind))
        self.picture.show_input(())
        self.how.setText(how + ("" if model == "Mouse" else
                                "<br><br>Paired it here before? Just press its PS, Xbox or Home "
                                "button. A USB cable works too."))

    def status_of(self, nearby: dict) -> str:
        if nearby["kind"] == "mouse" and nearby["status"] == "asleep":
            return "Paired. Click or move it to wake it."
        return self.STATUS.get(nearby["status"], nearby["status"])

    def blink(self) -> None:
        self.picture.show_input(() if self.picture.lit else self.hold)

    def show_state(self, state: dict) -> None:
        pads = [d for d in state["devices"] if d["kind"] == "pad"]
        waiting = not pads
        pairing = [self.hub.name_of(d) for d in state["nearby"] if d["status"] == "pairing"]
        if pairing:
            text = f"Found {pairing[0]}. Pairing it now; keep it close."
        elif state["searching"]:
            text = "Looking for controllers and mice…" if waiting else "Looking for another…"
        elif not state["hub"]:
            text = "Starting Bluetooth…" if state["auto"] else "Not searching"
        else:
            text = "Wireless controllers" if pads else "Waiting for the radio…"
        self.heading.setText(text)
        self.busy.setVisible(bool(pairing or state["searching"]))
        self.nearby.setText("<br>".join(
            f"<b>{html.escape(self.hub.name_of(d))}</b> &nbsp; {self.status_of(d)}"
            for d in state["nearby"]))
        self.nearby.setVisible(bool(state["nearby"]))
        self.search.setText("Find another" if pads else "Search again")
        self.search.setEnabled(not state["busy"] and not pairing)
        self.help.setVisible((waiting or state["searching"]) and not pairing)
        if self.help.isVisible() != self.flash.isActive():
            self.flash.start() if self.help.isVisible() else self.flash.stop()


class DongleBar(QWidget):
    """Says whether the USB dongle is there, working and sending."""

    COLOURS = {"good": "#2f9e44", "wait": "#ffb020", "bad": "#c0392b", "missing": "#c0392b"}

    def __init__(self):
        super().__init__()
        self.photo = QPixmap(str(HERE / "dongle.png"))
        self.picture, self.text = QLabel(), QLabel(wordWrap=True)
        self.size_shown = 0
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        row.addWidget(self.picture)
        row.addWidget(self.text, 1)

    def show_state(self, state: dict) -> None:
        lines = dongle.describe(state["dongles"], state["outputs"])
        missing = lines[0][0] == "missing"
        text = "<br>".join(f"<span style='color:{self.COLOURS[level]}'>●</span> "
                           f"{html.escape(line)}" for level, line in lines)
        if missing:
            text = f"<b>{text}</b>"
            if state["outputs"]:
                text += "<br>Until then, the built-in Bluetooth is used."
        self.text.setText(text)
        height = 110 if missing else 36
        if height != self.size_shown:
            self.size_shown = height
            self.picture.setPixmap(self.photo.scaledToHeight(
                height, Qt.TransformationMode.SmoothTransformation))


class Photo(QWidget):
    """A picture that shrinks with the window and keeps its shape."""

    def __init__(self, name: str):
        super().__init__()
        self.picture = QPixmap(str(HERE / name))
        self.setMinimumSize(150, 90)

    def paintEvent(self, event) -> None:
        ratio = self.devicePixelRatioF()
        fitted = self.picture.scaled(self.size() * ratio, Qt.AspectRatioMode.KeepAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation)
        fitted.setDevicePixelRatio(ratio)
        width = fitted.width() / ratio
        QPainter(self).drawPixmap(int((self.width() - width) / 2), 0, fitted)


class SwitchHelp(QDialog):
    """How to connect to a Switch, each step with what the Switch shows then."""

    STEPS = (
        ("<b>1. Open Change Grip/Order.</b><br>On the Switch, go to System Settings, then "
         "Controllers &amp; Accessories, then Change Grip/Order.", "switch-menu.jpg"),
        ("<b>2. Wait on this screen.</b><br>Your controller appears in a box. If it does not, "
         "press L and R together (L1 and R1 on PlayStation, LB and RB on Xbox).",
         "switch-grip.jpg"),
    )

    def __init__(self, hub: "Hub"):
        super().__init__(hub)
        self.setWindowTitle("Connect to Switch")
        self.resize(760, 470)
        grid = QGridLayout(self)
        grid.setContentsMargins(14, 12, 14, 12)
        grid.setHorizontalSpacing(16)
        for column, (text, picture) in enumerate(self.STEPS):
            label = QLabel(text, wordWrap=True)
            label.setAlignment(Qt.AlignmentFlag.AlignTop)
            grid.addWidget(label, 0, column)
            grid.addWidget(Photo(picture), 1, column)
            grid.setColumnStretch(column, 1)
        last = QLabel("<b>3. Press A to finish.</b> In Nintendo Switch Mode that is ✕ on "
                      "PlayStation and A on Xbox.<br><br>On the first Switch the menu looks a "
                      "little different: choose Controllers on the Home screen, then Change "
                      "Grip/Order.", wordWrap=True)
        grid.addWidget(last, 2, 0, 1, 2)
        grid.setRowStretch(1, 1)


class TestWindow(QDialog):
    """How many can play at once: what each player is doing, and what went wrong."""

    HEADS = ("Player", "Controller", "Through", "Switch", "Button", "Dropped out", "Lagged")

    def __init__(self, hub: "Hub"):
        super().__init__(hub)
        self.hub, self.test = hub, PlayTest()
        self.setWindowTitle("Test players")
        self.resize(760, 360)
        self.limit = QLabel(objectName="title", wordWrap=True)
        self.why = QLabel("One for each Bluetooth radio, built in or a dongle. A controller on a "
                          "cable needs one too. A Switch takes 8 at most.", wordWrap=True)
        self.verdict = QLabel(wordWrap=True, objectName="word")
        self.verdict.setMinimumHeight(44)
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(18)
        self.grid.setColumnStretch(1, 1)
        self.rows: list[list[QLabel]] = []
        for column, text in enumerate(self.HEADS):
            self.grid.addWidget(QLabel(f"<b>{text}</b>"), 0, column)
        again, close = QPushButton("Start again"), QPushButton("Done")
        again.clicked.connect(self.start)
        close.clicked.connect(self.accept)
        buttons = QHBoxLayout()
        buttons.addWidget(again)
        buttons.addStretch()
        buttons.addWidget(close)
        layout = QVBoxLayout(self)
        for item in (self.limit, self.why, self.verdict):
            layout.addWidget(item)
        layout.addLayout(self.grid)
        layout.addStretch()
        layout.addLayout(buttons)
        self.clock = QTimer(self, interval=1000)    # the time goes on when nothing else does
        self.clock.timeout.connect(self.show_state)

    def start(self) -> None:
        self.test = PlayTest()
        self.show_state()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.start()
        self.clock.start()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self.clock.stop()

    def show_state(self) -> None:
        state, now = self.hub.state, time.monotonic()
        if state is None:
            self.verdict.setText("The hub is not running.")
            return
        self.test.feed(state, now)
        limit = self.test.limit
        self.limit.setText(f"Up to {limit} player{'' if limit == 1 else 's'} right now")
        self.verdict.setText(self.test.verdict(now))
        players = sorted(self.test.players.values(),
                         key=lambda p: (p["slot"] is None, p["slot"] or 0))
        while len(self.rows) < len(players):
            row = [QLabel() for _ in self.HEADS]
            for column, label in enumerate(row):
                label.setTextFormat(Qt.TextFormat.PlainText)
                self.grid.addWidget(label, len(self.rows) + 1, column)
            self.rows.append(row)
        for i, row in enumerate(self.rows):
            for label in row:
                label.setVisible(i < len(players))
            if i >= len(players):
                continue
            player = players[i]
            texts = ("–" if player["slot"] is None else str(player["slot"] + 1), player["name"],
                     "Bluetooth" if player["wireless"] else "Cable", self.test.status(player),
                     "✓ works" if player["pressed"] else "press one",
                     self.times(player["drops"]), self.times(player.get("stalls", 0)))
            for label, text in zip(row, texts):
                label.setText(text)

    @staticmethod
    def times(count: int) -> str:
        return {0: "no", 1: "once"}.get(count, f"{count} times")


class RouteCard(QFrame):
    """One controller: Broadcast [gamepad] to [any device] as [Pro Controller]."""

    def __init__(self, hub: "Hub", slot: int):
        super().__init__()
        self.hub, self.slot, self.on = hub, slot, False
        self.keys = False               # played with a keyboard or mouse
        self.source, self.host, self.identity = QComboBox(), QComboBox(), QComboBox()
        self.mouse = QComboBox()
        self.layouts = QComboBox()
        for box in (self.source, self.mouse, self.host, self.layouts):
            # Long names are cut short rather than widening the window.
            box.setSizeAdjustPolicy(
                QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            box.setMinimumContentsLength(10)
        self.mouse_word = QLabel("with", objectName="word")
        self.identity.addItems(IDENTITIES)
        saved = hub.config.get("hosts", {}).get(str(slot))
        self.target = saved if saved in HOSTS else "switch"
        self.go = QPushButton("Broadcast", objectName="go")
        self.remap = QPushButton("Remap…")
        self.name = QPushButton("Name…")
        self.name.setToolTip("Give this one a name. It keeps it whenever it reconnects.")
        self.name.clicked.connect(lambda: hub.name_device(self.source.currentData()))
        self.layouts.setToolTip("What each button does. F11 switches it while playing with the "
                                "keyboard.")
        self.play = QPushButton("Play with keyboard and mouse")
        self.play.clicked.connect(self.play_clicked)
        self.status = QLabel(wordWrap=True)
        self.status.linkActivated.connect(lambda _: hub.show_window(hub.switch_help))
        self.source_view = PadView("", clickable=True)
        self.source_view.setToolTip("Click to remap")
        self.output_view = PadView("pro", clickable=True)
        self.output_view.setToolTip("Click a button to choose what triggers it")
        pictures = QHBoxLayout()
        pictures.addWidget(self.source_view, 1)
        pictures.addWidget(QLabel("➜", objectName="title"))
        pictures.addWidget(self.output_view, 1)

        line = QHBoxLayout()
        for item in ("Broadcast", self.source, self.mouse_word, self.mouse, "to", self.host,
                     "as", self.identity):
            line.addWidget(QLabel(item, objectName="word") if isinstance(item, str) else item,
                           1 if item in (self.source, self.host) else 0)
        below = QHBoxLayout()
        below.addWidget(QLabel("Layout"))
        below.addWidget(self.layouts, 1)
        below.addWidget(self.remap)
        below.addWidget(self.name)
        below.addStretch()
        below.addWidget(self.play)
        below.addWidget(self.go)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)
        self.steps = Steps()
        layout.addLayout(line)
        layout.addWidget(self.steps)
        layout.addLayout(pictures, 1)
        layout.addWidget(self.status)
        layout.addLayout(below)

        self.source.activated.connect(
            lambda: hub.send("route", slot=slot, device=self.source.currentData()))
        self.mouse.activated.connect(
            lambda: hub.send("route", slot=slot, device=self.source.currentData(),
                             mouse=self.mouse.currentData()))
        self.host.activated.connect(self.host_chosen)
        self.layouts.activated.connect(self.layout_chosen)
        self.go.clicked.connect(lambda: hub.send("broadcast", slot=slot, on=not self.on))
        self.remap.clicked.connect(lambda: hub.open_remap(slot, self.source.currentData()))
        self.source_view.clicked.connect(
            lambda _: hub.open_remap(slot, self.source.currentData()))
        self.output_view.clicked.connect(
            lambda target: hub.open_remap(slot, self.source.currentData(), target))

    def layout_chosen(self) -> None:
        device = self.hub.device(self.source.currentData(), self.slot)
        if device and self.layouts.currentData():
            self.hub.use_layout(device, self.layouts.currentData())

    def play_clicked(self) -> None:
        if not self.keys:
            self.hub.send("route", slot=self.slot, device=KEYBOARD)
        if not self.on:
            self.hub.send("broadcast", slot=self.slot, on=True)
        self.hub.send("capture", on=True)

    def host_chosen(self) -> None:
        self.target = self.host.currentData()
        self.hub.config.setdefault("hosts", {})[str(self.slot)] = self.target
        save_config(self.hub.config)
        self.hub.refresh()

    def show_state(self, output: dict, state: dict) -> None:
        self.on = output["on"]
        playing = [d for d in state["devices"] if self.slot in d["slots"]]
        # Keys may stand by for a gamepad, and a mouse goes with a keyboard.
        order = ("pad", "keyboard", "mouse", "keys")
        chosen = min(playing, key=lambda d: order.index(d["kind"]), default=None)
        current = chosen and chosen["id"]
        self.keys = chosen is not None and chosen["kind"] != "pad"
        names = [d["name"] for d in state["devices"]]
        items, seen = [("Choose a controller", None)], {}
        for device in state["devices"]:
            name = device["name"]
            seen[name] = seen.get(name, 0) + 1
            label = f"{name} ({seen[name]})" if names.count(name) > 1 else name
            if name != device["model"]:
                label = f"{label} ({device['model']})"
            if device["kind"] in ("keyboard", "mouse"):
                label += " only"
            items.append((label, device["id"]))
        fill(self.source, items, current)
        pair = chosen is not None and chosen["kind"] == "keyboard"
        self.mouse.setVisible(pair)
        self.mouse_word.setVisible(pair)
        if pair:
            mice = [d for d in state["devices"] if d["kind"] == "mouse"]
            fill(self.mouse, [("no mouse", None)] + [(d["name"], d["id"]) for d in mice],
                 next((d["id"] for d in mice if self.slot in d["slots"]), None))
        self.remap.setEnabled(current is not None)
        self.name.setEnabled(chosen is not None and chosen["kind"] != "keys")
        is_pad = chosen is not None and not self.keys
        radio, host = output["radio"], output["host"]
        # Once something has connected, say what it is, not what was expected.
        if host:
            fill(self.host, [(host, None)], None)
        else:
            fill(self.host, [(name, key) for key, (name, _) in HOSTS.items()], self.target)
        self.steps.show_steps(
            [chosen["name"] if is_pad else chosen["name"] if chosen and self.on
             else "Connect a controller",
             "Broadcasting" if self.on else "Broadcast",
             "Connected" if output["state"] == "ready"
             else "Connect from the other device"],
            [bool(is_pad or (chosen and self.on)), self.on, output["state"] == "ready"])
        self.go.setText("Stop" if self.on else "Broadcast")
        restyle(self.go, "on", str(self.on).lower())
        self.go.setEnabled(not state["busy"])
        self.host.setEnabled(not self.on)

        hint = HOSTS[self.target][1]
        text = {
            "off": f"Off. Uses the {radio}.",
            "waiting": hint,
            "setup": f"Connecting to {host}…",
            "ready": f"Connected to {host}.",
        }.get(output["state"], output["state"])
        if output["state"] == "waiting" and self.target != "computer":
            text = f"{html.escape(text)} <a href='help'>Show me how</a>"
        if output["state"] == "ready" and current is None:
            text += " Choose a controller to play with."
        elif self.on and self.keys and not state["captured"]:
            what = {"mouse": "this mouse", "keyboard": "this keyboard"}.get(
                chosen["kind"], "the keyboard and mouse")
            text += f" Press F12 to play with {what}, and F12 or Esc Esc Esc to stop."
        self.status.setText(text)
        device = self.hub.device(current, self.slot)
        show_device(self.source_view, device)
        self.layouts.setEnabled(device is not None)
        if device:
            fill_layouts(self.layouts, self.hub, device, device["mapping"])
        playing_keys = state["captured"] and self.keys and self.on
        self.play.setVisible((chosen is None or self.keys)
                             and any(d["kind"] == "keys" for d in state["devices"]))
        self.play.setEnabled(not state["busy"] and not playing_keys)
        self.play.setText("F12 or Esc Esc Esc gives them back" if playing_keys
                          else "Play with this mouse" if chosen and chosen["kind"] == "mouse"
                          else "Play with this keyboard" if pair
                          else "Play with keyboard and mouse")
        self.output_view.show_input(output["pressed"], output["left"], output["right"])
        self.output_view.setEnabled(device is not None)

        # What the tab says, for when another one is open.
        self.title = f"{self.slot + 1}: {chosen['name']}" if is_pad or chosen and self.on \
            else f"Controller {self.slot + 1}"
        self.light = {"ready": "#2f9e44", "off": "#a8adb6"}.get(output["state"], "#ffb020")


class SpareCard(QFrame):
    """A connected controller that cannot play: no radio is left, or it gives no input."""

    def __init__(self, hub: "Hub"):
        super().__init__()
        self.view = PadView("")
        self.text = QLabel(wordWrap=True)
        self.use = QPushButton("Use the new dongle now", objectName="go")
        self.use.setProperty("on", "false")
        self.command: tuple[str, dict] = ("use_radios", {})
        self.use.clicked.connect(lambda: hub.send(self.command[0], **self.command[1]))
        row = QHBoxLayout()
        row.addWidget(self.text, 1)
        row.addWidget(self.use)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.addWidget(self.view, 1)
        layout.addLayout(row)

    def show_state(self, device: dict, state: dict) -> None:
        show_device(self.view, device)
        problem = device.get("problem")
        self.use.setVisible(bool(problem or state.get("unused")))
        self.use.setEnabled(not state["busy"])
        twin = bool(device.get("twin"))
        self.use.setText("Start it" if twin else "Reconnect it" if problem else
                         "Use the new dongle now")
        self.command = (("plain" if twin else "replug", {"usb": problem}) if problem
                        else ("use_radios", {}))
        name = html.escape(device["name"])
        if twin:
            self.text.setText(
                f"<b>{name} is plugged in, but Linux is not reading it.</b> If it is a "
                "controller that already plays over Bluetooth, it is only charging: ignore "
                "this tab. If it is another controller, click Start it.")
            return
        if problem:
            self.text.setText(
                f"<b>{name} is plugged in, but sends no buttons.</b> Press its Home or PS button. "
                "If it has a mode switch, set it to wired, X-input or Switch, not Bluetooth. Then "
                "click Reconnect it. To play without the cable, unplug it and pair it under Find "
                "controllers.")
            return
        if state.get("unused"):
            self.text.setText(
                f"<b>New dongle found for {name}.</b> Using it restarts the hub: everyone's "
                "controller drops out for about half a minute, then press any button to return.")
            return
        count = len(state["outputs"])
        have = "one Bluetooth radio" if count == 1 else f"{count} Bluetooth radios"
        self.text.setText(
            f"<b>{name} is connected, but needs a Bluetooth radio of its own.</b> Each radio can "
            f"be only one Pro Controller, and this computer has {have} to play with. Plug in one "
            "more USB Bluetooth dongle for each extra controller. "
            "To swap instead, choose this one next to Broadcast in another tab.")


class UpdateRow(QWidget):
    """Version, and a button that looks for a newer one and then installs it."""

    told = pyqtSignal(str, object)      # from the thread that does the waiting

    def __init__(self, hub: "Hub"):
        super().__init__()
        self.hub, self.release = hub, None
        self.kind = update.how_installed(HERE)
        self.text = QLabel(f"Version {VERSION}", wordWrap=True)
        self.button = QPushButton("Check for updates")
        self.button.clicked.connect(self.clicked)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.text, 1)
        row.addWidget(self.button)
        self.told.connect(self.hear)
        self.installer = QProcess(self)
        self.installer.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.installer.finished.connect(self.installed)

    def say(self, text: str, button: str = "", enabled: bool = True) -> None:
        self.text.setText(f"Version {VERSION}. {text}")
        self.button.setText(button or self.button.text())
        self.button.setEnabled(enabled)

    def clicked(self) -> None:
        if self.release:
            self.say("Downloading…", enabled=False)
            self.start(self.fetch)
        else:
            self.say("Checking…", enabled=False)
            self.start(lambda: self.told.emit("checked", update.check(self.kind)))

    def start(self, work) -> None:
        def run():
            try:
                work()
            except Exception as exc:    # no network, full disk: shown, and can be retried
                self.told.emit("failed", str(exc) or type(exc).__name__)
        threading.Thread(target=run, daemon=True).start()

    def fetch(self) -> None:
        # The single file is swapped for the new one, so that must be beside it.
        folder = PROGRAM.parent if self.kind == "file" else tempfile.gettempdir()
        self.told.emit("fetched", update.download(
            self.release, folder, lambda percent: self.told.emit("progress", percent)))

    def hear(self, what: str, value) -> None:
        if what == "failed":
            self.say(f"That did not work: {value}", "Try again")
        elif what == "progress":
            self.say(f"Downloading… {value}%", enabled=False)
        elif what == "checked":
            if not value:
                self.say("No release was found.", "Check again")
            elif update.number(value["version"]) <= update.number(VERSION):
                self.say("This is the newest.", "Check again")
            elif self.kind == "source":
                self.say(f"{value['version']} is out. This copy runs from source: use git pull.",
                         "Check again")
            else:
                self.release = value
                self.say(f"{value['version']} is out. Updating restarts the hub, so finish your "
                         "game first.", f"Update to {value['version']}")
        elif what == "fetched" and self.kind == "file":
            try:
                os.replace(value, PROGRAM)
            except OSError as exc:
                self.hear("failed", exc)
                return
            self.hub.restart()
        elif what == "fetched":
            self.package = value
            self.say("Installing…", enabled=False)
            program, *rest = [*as_root(), *update.install_command(value)]
            self.installer.start(program, rest)

    def installed(self, code: int, *_) -> None:
        output = bytes(self.installer.readAll()).decode(errors="replace").strip()
        self.hub.write_log(output)
        self.package.unlink(missing_ok=True)
        if code == 0:
            self.hub.restart()
        elif code in (126, 127):
            self.say("Permission to install was not given.", "Try again")
        else:
            self.say("Installing failed. The reason is in the list below.", "Try again")


def about_page() -> QScrollArea:
    story = "".join(
        f"<blockquote><i>{html.escape(text)}</i></blockquote>" if quote
        else f"<p>{html.escape(text)}</p>" for text, quote in TESTIMONY)
    games = "".join(
        f"<p><b>{html.escape(name)}</b><br>{html.escape(blurb)}<br><a href='{url}'>{site}</a></p>"
        for name, blurb, url, site in GAMES)
    label = QLabel(
        f"<p><b>{NAME} {VERSION}</b>, by James Kinsman<br>"
        "<a href='https://kinsman.cc/any-controller-for-switch/'>"
        "kinsman.cc/any-controller-for-switch</a><br>Free and open source under GPL-3.0.</p>"
        f"<h2>How I came to Christ</h2>{story}<h2>Strategy card games</h2>{games}",
        wordWrap=True, openExternalLinks=True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
    label.setAlignment(Qt.AlignmentFlag.AlignTop)
    label.setContentsMargins(14, 4, 14, 12)
    label.setMaximumWidth(680)
    page = QScrollArea(widgetResizable=True)
    page.setFrameShape(QFrame.Shape.NoFrame)
    page.setWidget(label)
    return page


def as_root() -> list[str]:
    """Use sudo where it needs no password, else ask with the desktop's own dialog."""
    quiet = subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode == 0
    return ["sudo", "-n"] if quiet else ["pkexec"]


def is_keys(profile: str) -> bool:
    """Each controller has its own key mapping: "keyboard", "keyboard:2"."""
    return profile.startswith(KEYBOARD)


def built_in_layouts(device: dict) -> dict[str, dict]:
    """Ready-made layouts for a device. The first is what it starts with."""
    if is_keys(device["profile"]):
        return KEYBOARD_LAYOUTS
    standard = {k: list(v) for k, v in device["default"].items()}
    layouts = {"Nintendo Switch Mode": standard}
    if family(device["profile"], device["model"]) != "nintendo":
        layouts["Match positions (bottom button is B)"] = swap_letters(standard)
    return layouts


def fill_layouts(box: QComboBox, hub: "Hub", device: dict, mapping: dict) -> str | None:
    current = hub.layout_name(device, mapping)
    items = [(name, name) for name in hub.layouts(device)]
    fill(box, items if current else [("Custom (not saved)", None), *items], current)
    return current


class RemapDialog(QDialog):
    GUIDE = ["A", "B", "X", "Y", "UP", "DOWN", "LEFT", "RIGHT", "L", "R", "ZL", "ZR",
             "MINUS", "PLUS", "LS", "RS", "HOME", "CAPTURE", *STICK_TARGETS]

    def __init__(self, hub: "Hub", device: dict, slot: int):
        super().__init__(hub)
        self.hub, self.device, self.slot = hub, device, slot
        self.profile = device["profile"]
        self.keys = is_keys(self.profile)
        self.mapping = {k: list(v) for k, v in device["mapping"].items()}
        self.waiting: str | None = None
        self.setWindowTitle(f"Remap {device['name']}")
        space = self.screen().availableGeometry()
        self.resize(min(820, space.width()), min(620, space.height() - 40))
        self.source_view = PadView("", clickable=True)
        self.output_view = PadView("pro", clickable=True)
        show_device(self.source_view, device)
        self.source_view.clicked.connect(self.source_clicked)
        self.output_view.clicked.connect(self.listen)
        pictures = QHBoxLayout()
        for title, view in ((f"Your {device['name']}", self.source_view),
                            ("Pro Controller", self.output_view)):
            column = QVBoxLayout()
            column.addWidget(QLabel(title, objectName="word"))
            column.addWidget(view, 1)
            pictures.addLayout(column, 1)

        self.buttons: dict[str, QPushButton] = {}
        targets = [*BUTTONS, *(STICK_TARGETS if self.keys else ())]
        targets.sort(key=list(TARGET_NAMES).index)
        grid_widget = QWidget()
        grid = QGridLayout(grid_widget)
        columns = 3
        rows = -(-len(targets) // columns)
        for i, target in enumerate(targets):
            button = QPushButton()
            button.setAutoDefault(False)
            button.clicked.connect(lambda _, t=target: self.listen(t))
            self.buttons[target] = button
            column = 2 * (i // rows)
            grid.addWidget(QLabel(TARGET_NAMES[target]), i % rows, column)
            grid.addWidget(button, i % rows, column + 1)
        for column in range(columns):
            grid.setColumnStretch(2 * column + 1, 1)
        scroll = QScrollArea(widgetResizable=True)
        scroll.setWidget(grid_widget)

        self.what = what = "key or mouse button" if self.keys else "button"
        self.intro = (f"Click a button on the Pro Controller, then press the {what} that should "
                      "trigger it, or click it on the left. Guided setup asks for each in "
                      "turn.")
        if self.keys:
            self.intro += f" This applies to controller {slot + 1} only."
        else:
            self.intro += " This applies to every controller of this model."
        self.hint = QLabel(self.intro, wordWrap=True)
        self.hint.setMinimumHeight(44)
        self.layouts = QComboBox()
        self.layouts.activated.connect(self.layout_chosen)
        self.guide: list[str] = []      # targets still to ask for, in guided setup
        self.before_guide: dict | None = None
        self.start = QPushButton("Guided setup", objectName="go")
        self.start.setProperty("on", "false")
        self.start.clicked.connect(self.start_guide)
        self.save = QPushButton("Save layout as…")
        self.save.clicked.connect(self.save_layout)
        self.delete = QPushButton("Delete layout")
        self.delete.clicked.connect(self.delete_layout)
        self.back, self.skip = QPushButton("Back"), QPushButton("Skip this one")
        self.stop = QPushButton("Cancel guided setup")
        self.back.clicked.connect(self.guide_back)
        self.skip.clicked.connect(self.guide_skip)
        self.stop.clicked.connect(self.guide_cancel)
        self.progress = QProgressBar(format="%v of %m")
        close = QPushButton("Done")
        close.clicked.connect(self.accept)

        top = QHBoxLayout()
        top.addWidget(QLabel("Layout"))
        top.addWidget(self.layouts, 1)
        for button in (self.save, self.delete, self.start):
            top.addWidget(button)
        row = QHBoxLayout()
        for widget in (self.back, self.skip, self.stop):
            row.addWidget(widget)
        row.addWidget(self.progress, 1)
        row.addStretch()
        row.addWidget(close)
        for button in self.findChildren(QPushButton) + [
                close, self.start, self.save, self.delete, self.back, self.skip, self.stop]:
            button.setAutoDefault(False)
        self.list = scroll
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.hint)
        layout.addLayout(pictures, 3)
        if self.keys:
            # In the same place, so that nothing moves under the mouse.
            self.catch = QLabel("Press a key, or click here with any mouse button, "
                                "or scroll here", objectName="catch")
            self.catch.setAlignment(Qt.AlignmentFlag.AlignCenter)
            settings = QWidget()
            settings.setLayout(self.mouse_row())
            settings.layout().setContentsMargins(0, 0, 0, 0)
            self.mouse_area = QStackedWidget()
            self.mouse_area.addWidget(settings)
            self.mouse_area.addWidget(self.catch)
            self.mouse_area.setFixedHeight(48)
            layout.addWidget(self.mouse_area)
            QApplication.instance().installEventFilter(self)
        elif device.get("touch"):
            self.mouse = QComboBox()
            for name, key in (("Nothing", "none"), ("Right stick (camera, aiming)", "right"),
                              ("Left stick (movement)", "left")):
                self.mouse.addItem(name, key)
            self.mouse.activated.connect(lambda: self.use(
                {**self.mapping, "MOUSE_STICK": [self.mouse.currentData()]}))
            slide = QHBoxLayout()
            slide.addWidget(QLabel("Sliding on the touchpad moves"))
            slide.addWidget(self.mouse)
            slide.addStretch()
            layout.addLayout(slide)
        self.adding = QCheckBox("Add to what is already set, so several buttons do the same")
        layout.addWidget(self.adding)
        layout.addWidget(scroll, 2)
        layout.addLayout(row)

        self.timeout = QTimer(self, singleShot=True, interval=8000)
        self.timeout.timeout.connect(self.cancel)
        self.show_mapping()

    def mouse_row(self) -> QHBoxLayout:
        self.mouse = QComboBox()
        for name, key in (("Right stick (camera, aiming)", "right"),
                          ("Left stick (movement)", "left"), ("Nothing", "none")):
            self.mouse.addItem(name, key)
        self.mouse.activated.connect(lambda: self.use(
            {**self.mapping, "MOUSE_STICK": [self.mouse.currentData()]}))
        speed = QSlider(Qt.Orientation.Horizontal, minimum=20, maximum=400)
        speed.setValue(round(100 * self.hub.mouse_speed()))
        label = QLabel(f"{speed.value()}%")
        label.setMinimumWidth(48)
        speed.valueChanged.connect(lambda value: label.setText(f"{value}%"))
        speed.valueChanged.connect(lambda value: self.hub.set_mouse_speed(value / 100))
        row = QHBoxLayout()
        row.addWidget(QLabel("Moving the mouse moves"))
        row.addWidget(self.mouse)
        row.addSpacing(16)
        row.addWidget(QLabel("Mouse speed"))
        row.addWidget(speed, 1)
        row.addWidget(label)
        return row

    def show_mapping(self) -> None:
        if self.keys:
            self.mouse.setCurrentIndex(self.mouse.findData(mouse_stick(self.mapping)))
            self.mouse_area.setCurrentIndex(1 if self.waiting else 0)
        elif self.device.get("touch"):
            self.mouse.setCurrentIndex(max(0, self.mouse.findData(
                (self.mapping.get("MOUSE_STICK") or ["none"])[0])))
        for target, button in self.buttons.items():
            # A trigger is listed under several names; show each label once.
            labels = dict.fromkeys(source_label(s, self.profile)
                                   for s in self.mapping.get(target, [])
                                   if self.keys or self.exists(s))
            button.setText("press now…" if target == self.waiting
                           else " / ".join(labels) or "not set")

        self.output_view.mark({self.waiting} if self.waiting else ())
        self.source_view.mark(() if self.guide else self.mapping.get(self.waiting, ()))
        guiding = bool(self.guide)
        for widget in (self.back, self.skip, self.stop, self.progress):
            widget.setVisible(guiding)
        for widget in (self.start, self.layouts, self.save, self.delete, self.list, self.adding):
            widget.setEnabled(not guiding)
        self.show_layouts()

    # -- layouts -------------------------------------------------------------

    def show_layouts(self) -> None:
        current = fill_layouts(self.layouts, self.hub, self.device, self.mapping)
        self.delete.setVisible(
            current in self.hub.saved_layouts(self.profile))

    def layout_chosen(self) -> None:
        mapping = self.hub.layouts(self.device).get(self.layouts.currentData())
        if mapping:
            self.cancel()
            self.hub.keep_custom(self.device, self.mapping)
            self.use({k: list(v) for k, v in mapping.items()})
            self.hint.setText(f"Now using “{self.layouts.currentText()}”. Press buttons to try it.")

    def use(self, mapping: dict) -> None:
        self.mapping = mapping
        self.hub.save_mapping(self.profile, mapping)
        self.show_mapping()

    def save_layout(self) -> None:
        self.cancel()
        name, ok = QInputDialog.getText(self, "Save layout", "Name, for example the game:")
        name = name.strip()
        if not ok or not name:
            return
        if name in built_in_layouts(self.device):
            QMessageBox.information(self, "Save layout", f"“{name}” is built in. Pick another name.")
            return
        self.hub.saved_layouts(self.profile)[name] = {
            k: list(v) for k, v in self.mapping.items()}
        save_config(self.hub.config)
        self.show_mapping()
        self.hint.setText(f"Saved as “{name}”.")

    def delete_layout(self) -> None:
        self.hub.saved_layouts(self.profile).pop(
            self.hub.layout_name(self.device, self.mapping), None)
        save_config(self.hub.config)
        self.show_mapping()

    # -- guided setup --------------------------------------------------------

    def start_guide(self) -> None:
        self.cancel()
        self.before_guide = self.mapping
        self.mapping = {k: v for k, v in self.mapping.items() if k == "MOUSE_STICK"}
        self.steps = [t for t in self.GUIDE if t in self.buttons]
        self.guide = list(self.steps)
        self.progress.setMaximum(len(self.steps))
        self.guide_next()

    def guide_next(self, note: str = "") -> None:
        if not self.guide:
            self.waiting = None
            self.hub.send("learn", device=None)
            self.use(self.mapping)
            self.hint.setText("All set, and already in use. Press buttons to try it. “Save "
                              "layout as…” keeps it under a name.")
            return
        self.waiting = self.guide[0]
        self.progress.setValue(len(self.steps) - len(self.guide) + 1)
        self.hint.setText(f"{note}<span style='font-size:15pt'>Press the {self.what} for "
                          f"<b>{TARGET_NAMES[self.waiting]}</b></span>, lit up on the right."
                          + (" For a mouse button, click in the yellow box."
                             if self.keys else ""))
        self.hub.send("learn", device=self.device["id"])
        self.show_mapping()

    def guide_skip(self) -> None:
        self.guide.pop(0)
        self.guide_next()

    def guide_back(self) -> None:
        done = len(self.steps) - len(self.guide)
        if done:
            self.guide.insert(0, self.steps[done - 1])
            self.mapping.pop(self.guide[0], None)
            self.guide_next()

    def guide_cancel(self) -> None:
        self.guide = []
        self.mapping = self.before_guide
        self.cancel()

    # -- live view and single changes ----------------------------------------

    def show_state(self, state: dict) -> None:
        device = self.hub.device(self.device["id"], self.slot)
        if device is None:
            self.hint.setText("This controller was disconnected.")
            return
        show_device(self.source_view, device)
        self.output_view.show_input(
            {target for target, sources in self.mapping.items()
             if not set(sources).isdisjoint(device.get("held", ()))},
            *device.get("sticks", ()))
        # Pulse what is being asked for.
        if self.guide and int(time.monotonic() * 2.5) % 2:
            self.output_view.show_input({self.waiting}, *self.output_view.sticks)

    def source_clicked(self, source: str) -> None:
        if self.waiting:
            self.hub.send("learn", device=None)
            self.learned(self.device["id"], source)
            return
        does = [TARGET_NAMES[t] for t, sources in self.mapping.items() if source in sources]
        self.source_view.mark({source})
        self.output_view.mark({t for t, sources in self.mapping.items() if source in sources})
        self.hint.setText(f"{source_label(source, self.profile)} does "
                          f"{' and '.join(f'“{d}”' for d in does) or 'nothing'}. To change it, "
                          "click a button on the Pro Controller first.")

    def eventFilter(self, widget, event) -> bool:
        """Take a mouse button or the wheel as the answer while waiting for one.

        A left click counts only in the box, since it also presses "Skip" and the
        like; so does the wheel, which scrolls the list. Other buttons do anywhere.
        """
        if (not self.waiting or not isinstance(widget, QWidget) or widget.window() is not self):
            return False
        source = None
        if event.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            if widget is self.catch or event.button() != Qt.MouseButton.LeftButton:
                source = MOUSE_SOURCES.get(event.button())
        elif event.type() == QEvent.Type.Wheel and widget is self.catch:
            turned = event.angleDelta().y() * (-1 if event.inverted() else 1)
            source = turned and f"rel:8{'+' if turned > 0 else '-'}"
        if not source:
            return False
        self.hub.send("learn", device=None)
        self.learned(self.device["id"], source)
        return True

    def exists(self, source: str) -> bool:
        available = self.device.get("sources")
        return available is None or source in available

    def listen(self, target: str) -> None:
        self.waiting = target
        self.hint.setText(f"Press what should be “{TARGET_NAMES[target]}”. "
                          + ("For a mouse button, click in the yellow box. " if self.keys else "")
                          + "Waits 8 seconds, then leaves it as it was.")
        self.hub.send("learn", device=self.device["id"])
        self.timeout.start()
        self.show_mapping()

    def cancel(self) -> None:
        self.timeout.stop()
        if self.waiting:
            self.waiting = None
            self.hub.send("learn", device=None)
        self.hint.setText(self.intro)
        self.show_mapping()

    def learned(self, device: str, source: str) -> None:
        if device != self.device["id"] or not self.waiting:
            return
        if self.guide:
            used = next((t for t, sources in self.mapping.items() if source in sources), None)
            if used:
                self.guide_next(f"{source_label(source, self.profile)} is already "
                                f"“{TARGET_NAMES[used]}”. Use another, or skip.<br>")
                return
            self.mapping[self.guide.pop(0)] = [source]
            self.guide_next()
            return
        target, self.waiting = self.waiting, None
        self.timeout.stop()
        moved = [t for t, sources in self.mapping.items() if source in sources and t != target]
        for sources in self.mapping.values():
            if source in sources:
                sources.remove(source)
        kept = self.mapping.get(target, []) if self.adding.isChecked() else []
        self.mapping[target] = [*kept, source]
        self.hub.save_mapping(self.profile, self.mapping)
        self.show_mapping()
        label = source_label(source, self.profile)
        text = f"{label} is now {'also ' if kept else ''}“{TARGET_NAMES[target]}”."
        if moved:
            text += f" It no longer does “{TARGET_NAMES[moved[0]]}”."
        self.hint.setText(text)

    def done(self, result: int) -> None:
        self.guide_cancel() if self.guide else self.cancel()
        QApplication.instance().removeEventFilter(self)
        super().done(result)


class Hub(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(NAME)
        space = QApplication.primaryScreen().availableGeometry()
        self.resize(min(1080, space.width()), min(560, space.height() - 40))
        self.config = load_config()
        self.state: dict | None = None
        self.cards: list[RouteCard] = []
        self.spares: list[SpareCard] = []
        self.restarting = False
        self.dialog: RemapDialog | None = None
        self.seen_pads: set[str] = set()
        self.buffer = b""
        self.closing = False

        self.message = QLabel("Starting…", wordWrap=True)
        self.tabs = QTabWidget(documentMode=True)
        self.tabs.setIconSize(TAB_ICON)
        self.receive = QComboBox()
        self.receive.activated.connect(
            lambda: self.send("receive", radio=self.receive.currentData()))
        self.finder = FinderCard(self)
        self.auto = QCheckBox("Find controllers and broadcast them automatically", checked=True)
        self.auto.clicked.connect(lambda on: self.send("auto", on=on))
        self.more = QLabel(wordWrap=True)
        self.share = QCheckBox("Broadcast a controller from that radio as well", checked=True)
        self.share.setToolTip("Turn this off if wireless controllers lag or drop out.")
        self.share.clicked.connect(lambda on: self.send("share", on=on))
        self.hub_off = QPushButton("Restore normal Bluetooth")
        self.hub_off.clicked.connect(lambda: self.send("hub_off"))
        self.log = QPlainTextEdit(readOnly=True, maximumBlockCount=500)
        self.log.setMinimumHeight(60)
        load, save = QPushButton("Load mappings…"), QPushButton("Save mappings…")
        load.clicked.connect(self.load_mappings)
        save.clicked.connect(self.save_mappings)

        radio_row = QHBoxLayout()
        radio_row.addWidget(QLabel("Pair new wireless controllers with"))
        radio_row.addWidget(self.receive, 1)
        why = QLabel("This radio is how they reach the computer. A controller comes back only to "
                     "the radio it was paired with, so leave this alone once they are paired.",
                     wordWrap=True)
        files = QHBoxLayout()
        for widget in (load, save):
            files.addWidget(widget)
        files.addStretch()
        files.addWidget(self.hub_off)
        self.settings = QWidget()
        panel = QVBoxLayout(self.settings)
        panel.setContentsMargins(14, 12, 14, 12)
        self.update_row = UpdateRow(self)
        panel.addWidget(self.update_row)
        panel.addWidget(self.auto)
        panel.addLayout(radio_row)
        panel.addWidget(why)
        panel.addWidget(self.share)
        panel.addLayout(files)
        panel.addWidget(self.more)
        panel.addWidget(QLabel("What has happened so far:"))
        panel.addWidget(self.log, 1)
        self.tabs.addTab(self.finder, "Find controllers")
        self.switch_help, self.test_window = SwitchHelp(self), TestWindow(self)
        self.tabs.addTab(self.settings, "Settings")
        self.tabs.addTab(about_page(), "About")

        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)
        self.dongle = DongleBar()
        self.dongle.hide()              # until it is known
        menu = QMenu(self)
        for text, window in (("Connect to Switch", self.switch_help),
                             ("Test players", self.test_window)):
            menu.addAction(text).triggered.connect(
                lambda _=False, window=window: self.show_window(window))
        menu.addAction("Copy a report for help").triggered.connect(self.copy_report)
        self.help = QPushButton("Help")
        self.help.setMenu(menu)
        top = QHBoxLayout()
        top.addWidget(self.message, 1)
        top.addWidget(self.help, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(top)
        layout.addWidget(self.dongle)
        layout.addWidget(self.tabs, 1)
        self.setCentralWidget(body)
        self.set_controls(False)

        LOG.parent.mkdir(parents=True, exist_ok=True)
        LOG.unlink(missing_ok=True)
        self.helper = QProcess(self)
        self.helper.readyReadStandardOutput.connect(self.read_helper)
        self.helper.readyReadStandardError.connect(self.read_errors)
        self.helper.finished.connect(self.helper_finished)
        self.start_helper()

    # -- helper --------------------------------------------------------------

    def start_helper(self) -> None:
        if getattr(sys, "frozen", False):       # the single-file program, see main.py
            command = [os.path.abspath(sys.executable), "--helper"]
        else:
            command = [sys.executable or "/usr/bin/python3", "-B", str(HERE / "helper.py")]
        program, *rest = [*as_root(), *command]
        self.helper.start(program, rest)
        self.send("mappings", mappings=self.config.get("mappings", {}))
        self.send("mouse", speed=self.mouse_speed())

    def send(self, cmd: str, **data) -> None:
        if self.helper.state() != QProcess.ProcessState.NotRunning:
            self.helper.write((json.dumps({"cmd": cmd, **data}) + "\n").encode())

    def read_helper(self) -> None:
        self.buffer += bytes(self.helper.readAllStandardOutput())
        *lines, self.buffer = self.buffer.split(b"\n")
        for line in lines:
            try:
                message = json.loads(line)
            except ValueError:
                continue
            kind = message.pop("event", None)
            if kind == "state":
                self.state = message
                self.refresh()
            elif kind == "log":
                self.write_log(message["text"])
            elif kind == "next_layout":
                self.next_layout(message["slot"])
            elif kind == "learned" and self.dialog:
                self.dialog.learned(message["device"], message["source"])

    def read_errors(self) -> None:
        self.write_log(
            bytes(self.helper.readAllStandardError()).decode(errors="replace").rstrip())

    def write_log(self, text: str) -> None:
        self.log.appendPlainText(text)
        try:
            with LOG.open("a") as file:
                file.write(text + "\n")
        except OSError:
            pass                        # it is still in the window

    def helper_finished(self, code: int) -> None:
        if self.closing:
            return
        self.state = None
        self.dongle.hide()
        self.set_controls(False)
        self.message.setObjectName("error")
        self.message.setText(
            "Permission to use Bluetooth was not given. Close this window and open it again."
            if code in (126, 127) else
            "The Bluetooth helper stopped unexpectedly. “Settings” says why. "
            "Close this window and open it again.")
        self.message.style().polish(self.message)

    # -- display -------------------------------------------------------------

    def set_controls(self, enabled: bool) -> None:
        for widget in (self.receive, self.auto, self.share, self.finder, self.hub_off, *self.cards):
            widget.setEnabled(enabled)

    def refresh(self) -> None:
        state = self.state
        if state is None:
            return
        for device in state["devices"]:
            model = device.setdefault("model", device["name"])
            device["name"] = self.config.get("names", {}).get(device["id"], model)
        while len(self.cards) < len(state["outputs"]):
            card = RouteCard(self, len(self.cards))
            self.cards.append(card)
            # Controllers first, then finding and settings.
            self.tabs.insertTab(len(self.cards) - 1, card, "")
        while len(self.cards) > len(state["outputs"]):
            card = self.cards.pop()
            self.tabs.removeTab(self.tabs.indexOf(card))
            card.deleteLater()
        self.show_spares(state)
        self.set_controls(True)
        if self.dialog:
            self.dialog.show_state(state)
        for card, output in zip(self.cards, state["outputs"]):
            card.show_state(output, state)
        self.show_tabs(state)
        if self.test_window.isVisible():
            self.test_window.show_state()
        self.dongle.show_state(state)
        self.dongle.show()

        radios = state["radios"]
        count = len(state["outputs"])
        self.more.setText(
            f"{'One controller' if count == 1 else f'{count} controllers'} can be broadcast at "
            "once, one for each Bluetooth radio. Plug in a USB Bluetooth dongle to add another.")
        self.share.setChecked(state["share"])
        self.share.setEnabled(not state["busy"] and state["receive"] is not None)
        fill(self.receive, [("Nothing (USB controllers only)", None)]
             + [(r["label"], r["address"]) for r in radios], state["receive"])
        self.receive.setEnabled(not state["busy"])
        self.auto.setChecked(state["auto"])
        self.finder.show_state(state)
        self.hub_off.setEnabled(state["hub"])

        if state["error"]:
            text = state["error"]
        elif state["busy"]:
            text = f"{state['busy']}…"
        elif not radios:
            text = "No Bluetooth radio found. Plug in a USB Bluetooth dongle."
        elif not state["outputs"]:
            text = ("The only radio is set to receive wireless controllers. Choose “Nothing” "
                    "in Settings, or plug in a USB Bluetooth dongle.")
        elif state["captured"]:
            text = ("Playing with the keyboard and mouse. F12 or Esc Esc Esc gives them "
                    "back. F11 switches layout.")
        elif state["hub"]:
            text = "The hub is on. Bluetooth audio on this computer is paused until you close it."
        else:
            text = ("Plug in a controller and it is broadcast by itself. Each Bluetooth dongle "
                    "you add gives you one more controller to broadcast.")
        self.message.setObjectName("error" if state["error"] else "")
        self.message.style().polish(self.message)
        self.message.setText(text)

    def show_spares(self, state: dict) -> None:
        """A tab for each connected controller that no radio is left for."""
        waiting = [d for d in state["devices"] if d["kind"] == "pad" and not d["slots"]]
        if not state["outputs"]:
            waiting = []                # the message above says what is wrong
        waiting += state.get("dead", [])
        while len(self.spares) < len(waiting):
            card = SpareCard(self)
            self.tabs.insertTab(len(self.cards) + len(self.spares), card, "")
            self.spares.append(card)
        while len(self.spares) > len(waiting):
            card = self.spares.pop()
            self.tabs.removeTab(self.tabs.indexOf(card))
            card.deleteLater()
        for i, (card, device) in enumerate(zip(self.spares, waiting), len(self.cards) + 1):
            card.show_state(device, state)
            held = set(device.get("held", ()))
            self.light_tab(card, "#d7263d", tab_label(
                {target for target, sources in device.get("mapping", {}).items()
                 if not held.isdisjoint(sources)}, *device.get("sticks", ())))
            self.tabs.setTabText(self.tabs.indexOf(card),
                                 f"{i}: {device['name']}".replace("&", "&&"))

    def light_tab(self, card: QWidget, colour: str, pressed: str) -> None:
        if card.property("light") != [colour, pressed]:
            self.tabs.setTabIcon(self.tabs.indexOf(card), dot(colour, pressed))
            card.setProperty("light", [colour, pressed])

    def show_tabs(self, state: dict) -> None:
        for i, (card, output) in enumerate(zip(self.cards, state["outputs"])):
            # "&" would underline the next letter.
            title = card.title.replace("&", "&&")
            if title != self.tabs.tabText(i):
                self.tabs.setTabText(i, title)
            self.light_tab(card, card.light, tab_label(
                output["pressed"], output["left"], output["right"]))
        self.tabs.setTabVisible(self.tabs.indexOf(self.finder), state["receive"] is not None)
        # Having found a controller, show it.
        pads = {d["id"]: d["slots"] for d in state["devices"] if d["kind"] == "pad"}
        for pad, slots in pads.items():
            if slots and pad not in self.seen_pads and (
                    self.tabs.currentWidget() is self.finder):
                self.tabs.setCurrentIndex(min(slots))
        self.seen_pads = {pad for pad, slots in pads.items() if slots}

    # -- mappings ------------------------------------------------------------

    def open_remap(self, slot: int, device_id: str, target: str | None = None) -> None:
        device = self.device(device_id, slot)
        if device:
            self.dialog = RemapDialog(self, device, slot)
            if target:
                self.dialog.listen(target)
            self.dialog.exec()
            self.dialog = None

    def device(self, device_id: str | None, slot: int) -> dict | None:
        """A device as it plays one controller. Keys can play each differently."""
        devices = self.state["devices"] if self.state else []
        device = next((d for d in devices if d["id"] == device_id), None)
        if device and device["kind"] != "pad" and slot < len(self.state["outputs"]):
            return {**device, **self.state["outputs"][slot]["keys"], "default": KEYBOARD_MAPPING}
        return device

    def name_device(self, device_id: str) -> None:
        """Ask for a name, kept by the device's own id."""
        device = self.device(device_id, 0)
        if not device:
            return
        current = device["name"] if device["name"] != device["model"] else ""
        name, ok = QInputDialog.getText(
            self, f"Name this {device['model']}",
            "Name, for example whose it is (leave empty for none):", text=current)
        if ok:
            names = self.config.setdefault("names", {})
            names.pop(device_id, None)
            if name.strip():
                names[device_id] = name.strip()[:40]
            save_config(self.config)
            self.refresh()

    def name_of(self, nearby: dict) -> str:
        """The name of a controller the radio sees; its id ends in its address."""
        address = nearby["address"].lower()
        return next((name for device_id, name in self.config.get("names", {}).items()
                     if device_id.endswith("/" + address)), nearby["name"])

    def saved_layouts(self, profile: str) -> dict[str, dict]:
        """The user's own, which all keyboards share."""
        return self.config.setdefault("layouts", {}).setdefault(
            KEYBOARD if is_keys(profile) else profile, {})

    def layouts(self, device: dict) -> dict[str, dict]:
        """Every layout for a device by name, ready-made ones first."""
        saved = self.saved_layouts(device["profile"])
        return {**built_in_layouts(device),
                **{name: clean_mapping(mapping) for name, mapping in saved.items()}}

    def layout_name(self, device: dict, mapping: dict) -> str | None:
        def plain(m):
            stick = mouse_stick(m) if is_keys(device["profile"]) else (
                m.get("MOUSE_STICK") or ["none"])[0]
            return stick, {target: set(sources) for target, sources in m.items()
                                    if sources and target != "MOUSE_STICK"}
        return next((name for name, layout in self.layouts(device).items()
                     if plain(layout) == plain(mapping)), None)

    def use_layout(self, device: dict, name: str) -> None:
        layouts = self.layouts(device)
        self.keep_custom(device, device["mapping"])
        self.save_mapping(device["profile"], {k: list(v) for k, v in layouts[name].items()})

    def keep_custom(self, device: dict, mapping: dict) -> None:
        """Save a layout that has no name yet, before another replaces it."""
        if self.layout_name(device, mapping):
            return
        taken, name, number = self.layouts(device), "My layout", 2
        while name in taken:
            name, number = f"My layout {number}", number + 1
        self.saved_layouts(device["profile"])[name] = mapping
        self.write_log(f"kept your own layout as “{name}”")

    def next_layout(self, slot: int) -> None:
        """F11 while playing with the keyboard."""
        device = self.device(KEYBOARD, slot)
        if device and not self.dialog:
            names = list(self.layouts(device))
            current = self.layout_name(device, device["mapping"])
            name = names[(names.index(current) + 1) % len(names)] if current else names[0]
            self.use_layout(device, name)
            self.write_log(f"controller {slot + 1} key layout: {name}")

    def mouse_speed(self) -> float:
        speed = self.config.get("mouse_speed", 1.0)
        return speed if isinstance(speed, (int, float)) else 1.0

    def set_mouse_speed(self, speed: float) -> None:
        self.config["mouse_speed"] = speed
        save_config(self.config)
        self.send("mouse", speed=speed)

    def save_mapping(self, profile: str, mapping: dict) -> None:
        self.config.setdefault("mappings", {})[profile] = mapping
        self.mappings_changed()

    def mappings_changed(self) -> None:
        save_config(self.config)
        self.send("mappings", mappings=self.config.get("mappings", {}))

    def save_mappings(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Save mappings", str(Path.home() / "controller-mappings.json"), "JSON (*.json)")
        if path:
            try:
                Path(path).write_text(json.dumps(self.config.get("mappings", {}), indent=2) + "\n")
            except OSError as exc:
                QMessageBox.warning(self, "Could not save", str(exc))

    def load_mappings(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Load mappings", str(Path.home()), "JSON (*.json)")
        if not path:
            return
        try:
            loaded = json.loads(Path(path).read_text())
            mappings = {str(k): clean_mapping(v) for k, v in loaded.items()}
        except (OSError, ValueError, AttributeError) as exc:
            QMessageBox.warning(self, "Could not load", f"Not a mappings file: {exc}")
            return
        self.config["mappings"] = {k: v for k, v in mappings.items() if v}
        self.mappings_changed()

    def copy_report(self) -> None:
        """What Linux sees of the controllers, to paste into a message."""
        text = report.build(self.log.toPlainText())
        QApplication.clipboard().setText(text)
        saved = Path.home() / "controller-hub-report.txt"
        try:
            saved.write_text(text + "\n")
            where = f" It is also saved as {saved}."
        except OSError:
            where = ""
        QMessageBox.information(
            self, "Report copied",
            "A report of the controllers and dongles Linux sees, and of what has happened, is "
            f"copied. Paste it into your message.{where} Serial numbers and Bluetooth "
            "addresses are left out.")

    def show_window(self, window: QDialog) -> None:
        window.show()
        window.raise_()
        window.activateWindow()

    def restart(self) -> None:
        """Close as usual, then start the version now on disk; see main()."""
        self.restarting = True
        self.close()

    def closeEvent(self, event) -> None:
        self.closing = True
        self.setEnabled(False)
        self.message.setText("Restoring normal Bluetooth…")
        QApplication.processEvents()
        self.helper.closeWriteChannel()         # the helper's signal to clean up
        self.helper.waitForFinished(45000)
        event.accept()


def main(problem: str = "") -> int:
    app = QApplication(sys.argv)
    app.setApplicationName(NAME)
    app.setDesktopFileName("kinsman-controller-hub")
    app.setWindowIcon(QIcon(str(HERE / "icon.svg")))
    app.setStyleSheet(STYLE)
    if problem:
        QMessageBox.critical(None, NAME, problem)
        return 1
    hub = Hub()
    signal.signal(signal.SIGINT, lambda *_: hub.close())
    signal.signal(signal.SIGTERM, lambda *_: hub.close())
    tick = QTimer(interval=300)                 # lets Python notice those signals
    tick.timeout.connect(lambda: None)
    tick.start()
    hub.show()
    code = app.exec()
    if hub.restarting:
        # Without this the new single file would look for the old one's unpacked parts.
        os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        program = [str(PROGRAM)] if getattr(sys, "frozen", False) else [
            sys.executable, "-B", str(HERE / "app.py")]
        os.execv(program[0], program)
    return code


if __name__ == "__main__":
    sys.exit(main())
