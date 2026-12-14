#!/usr/bin/env python3
"""Kinsman Controller Hub: play a Switch with the gamepads connected to this computer.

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
import time
from pathlib import Path

from PyQt6.QtCore import QProcess, Qt, QTimer
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
    QInputDialog, QLabel, QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea,
    QSlider, QVBoxLayout, QWidget,
)

from inputs import (KEYBOARD, KEYBOARD_LAYOUTS, KEYBOARD_MAPPING, STICK_TARGETS, clean_mapping,
                    mouse_stick, source_label)
from padview import PadView, family
from procon import BUTTONS

NAME = "Kinsman Controller Hub"
HERE = Path(__file__).resolve().parent
CONFIG = (Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
          / "kinsman-controller-hub.json")
OLD_CONFIG = CONFIG.with_name("controller-hub.json")     # its name before 1.1
LOG = (Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
       / "kinsman-controller-hub.log")

# More kinds of host and controller belong here once engine.py can act as them.
HOSTS = {
    "switch": ("Nintendo Switch / Switch 2",
               "On the Switch, open Controllers → Change Grip/Order and wait."),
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

STYLE = """
QFrame#card { border: 1px solid palette(mid); border-radius: 8px; background: palette(base); }
QLabel#title { font-size: 17pt; font-weight: 600; }
QLabel#word { font-size: 11pt; }
QLabel#error { color: #c0392b; }
QLabel#number { font-size: 12pt; font-weight: 700; }
QLabel#step { border-radius: 12px; padding: 4px 12px; }
QLabel#step[look="todo"] { background: #e6e8ec; color: #555b66; }
QLabel#step[look="now"] { background: #ffe9bd; color: #6b4700; font-weight: 600; }
QLabel#step[look="done"] { background: #cdeed6; color: #14532d; font-weight: 600; }
QComboBox, QPushButton { min-height: 28px; padding: 2px 10px; }
QPushButton#go { font-weight: 600; min-width: 110px; }
QPushButton#go[on="false"] { background: #d7263d; color: white; border-radius: 6px; }
QPushButton#go[on="false"]:disabled { background: #a0a0a0; }
"""


def load_config() -> dict:
    try:
        config = json.loads((CONFIG if CONFIG.exists() else OLD_CONFIG).read_text())
        return config if isinstance(config, dict) else {}
    except (OSError, ValueError):
        return {}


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
    view.set_kind(family(device["profile"], device["name"]))
    sources = device.get("sources")
    view.available = set(sources) if sources else None
    view.show_input(device.get("held", ()), *device.get("sticks", ()))


def restyle(widget: QWidget, name: str, value: str) -> None:
    if widget.property(name) != value:
        widget.setProperty(name, value)
        widget.style().polish(widget)


class Steps(QWidget):
    """Connect controller > Broadcast > Join on the Switch, as it happens."""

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
    }
    STATUS = {"pairing": "Pairing…", "connected": "Connected", "asleep":
              "Paired. Press its PS / Xbox / Home button to wake it.",
              "failed": "Could not pair. Put it in pairing mode and press Search again."}

    def __init__(self, hub: "Hub"):
        super().__init__(objectName="card")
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
        pick.addWidget(QLabel("My controller is"))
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
        layout.insertLayout(0, top)
        self.show_model(self.model.currentText())

    def show_model(self, model: str) -> None:
        kind, self.hold, how = self.MODELS[model]
        self.picture.set_kind(kind)
        self.picture.show_input(())
        self.how.setText(how + "<br><br>Paired it here before? Just press its PS, Xbox or Home "
                         "button. A USB cable works too.")

    def blink(self) -> None:
        self.picture.show_input(() if self.picture.lit else self.hold)

    def show_state(self, state: dict) -> None:
        self.setVisible(state["receive"] is not None)
        pads = [d for d in state["devices"] if d["kind"] == "pad"]
        waiting = not pads
        pairing = [d["name"] for d in state["nearby"] if d["status"] == "pairing"]
        if pairing:
            text = f"Found {pairing[0]}. Pairing it now; keep it close."
        elif state["searching"]:
            text = "Looking for your controller…" if waiting else "Looking for another controller…"
        elif not state["hub"]:
            text = "Starting Bluetooth…" if state["auto"] else "Not searching"
        else:
            text = "Wireless controllers" if pads else "Waiting for the radio…"
        self.heading.setText(text)
        self.busy.setVisible(bool(pairing or state["searching"]))
        self.nearby.setText("<br>".join(
            f"<b>{html.escape(d['name'])}</b> &nbsp; {self.STATUS.get(d['status'], d['status'])}"
            for d in state["nearby"]))
        self.nearby.setVisible(bool(state["nearby"]))
        self.search.setText("Find another" if pads else "Search again")
        self.search.setEnabled(not state["busy"] and not pairing)
        self.help.setVisible((waiting or state["searching"]) and not pairing)
        self.picture.setFixedSize(*((230, 150) if len(state["outputs"]) < 2 else (160, 104)))
        if self.help.isVisible() != self.flash.isActive():
            self.flash.start() if self.help.isVisible() else self.flash.stop()


class RouteCard(QFrame):
    """One line: Broadcast [gamepad] to [Switch] as [Pro Controller]."""

    def __init__(self, hub: "Hub", slot: int):
        super().__init__(objectName="card")
        self.hub, self.slot, self.on = hub, slot, False
        self.keys = False               # played with a keyboard or mouse
        self.source, self.host, self.identity = QComboBox(), QComboBox(), QComboBox()
        self.source.setMinimumWidth(190)
        self.mouse = QComboBox()
        self.mouse_word = QLabel("with", objectName="word")
        for key, (name, _) in HOSTS.items():
            self.host.addItem(name, key)
        self.identity.addItems(IDENTITIES)
        saved = hub.config.get("hosts", {}).get(str(slot))
        if saved in HOSTS:
            self.host.setCurrentIndex(list(HOSTS).index(saved))
        self.go = QPushButton("Broadcast", objectName="go")
        self.remap = QPushButton("Remap…")
        self.layouts = QComboBox()
        self.layouts.setToolTip("What each button does. F11 switches it while playing with the "
                                "keyboard.")
        self.play = QPushButton("Play with keyboard and mouse")
        self.play.clicked.connect(self.play_clicked)
        self.status = QLabel(wordWrap=True)
        self.source_view = PadView("", clickable=True)
        self.source_view.setToolTip("Click to remap")
        self.output_view = PadView("pro", clickable=True)
        self.output_view.setToolTip("Click a button to choose what triggers it")
        pictures = QHBoxLayout()
        pictures.addWidget(self.source_view, 1)
        pictures.addWidget(QLabel("➜", objectName="title"))
        pictures.addWidget(self.output_view, 1)

        line = QHBoxLayout()
        for item in ("Broadcast", self.source, self.mouse_word, self.mouse, "to", self.host, "as", self.identity):
            line.addWidget(QLabel(item, objectName="word") if isinstance(item, str) else item,
                           1 if item in (self.source, self.host) else 0)
        below = QHBoxLayout()
        below.addWidget(QLabel("Layout"))
        below.addWidget(self.layouts)
        below.addWidget(self.remap)
        below.addStretch()
        below.addWidget(self.play)
        below.addWidget(self.go)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(12)
        self.steps = Steps()
        layout.addLayout(line)
        heading = QHBoxLayout()
        heading.addWidget(QLabel(f"Controller {slot + 1}", objectName="number"))
        heading.addWidget(self.steps, 1)
        layout.insertLayout(0, heading)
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
        self.hub.config.setdefault("hosts", {})[str(self.slot)] = self.host.currentData()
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
        is_pad = chosen is not None and not self.keys
        host_name = "Switch" if self.host.currentData() == "switch" else "computer"
        self.steps.show_steps(
            [chosen["name"] if is_pad else chosen["name"] if chosen and self.on
             else "Connect a controller",
             "Broadcasting" if self.on else "Broadcast",
             f"{host_name} connected".capitalize() if output["state"] == "ready"
             else f"Join from the {host_name}"],
            [bool(is_pad or (chosen and self.on)), self.on, output["state"] == "ready"])
        self.go.setText("Stop" if self.on else "Broadcast")
        restyle(self.go, "on", str(self.on).lower())
        self.go.setEnabled(not state["busy"])
        self.host.setEnabled(not self.on)

        radio, host = output["radio"], output["host"]
        hint = HOSTS[self.host.currentData()][1]
        text = {
            "off": f"Off. Uses the {radio}.",
            "waiting": f"Waiting. {hint}",
            "setup": f"Connecting to {host}…",
            "ready": f"Connected to {host}.",
        }.get(output["state"], output["state"])
        if output["state"] == "ready" and current is None:
            text += " Choose a controller to play with."
        elif self.on and self.keys and not state["captured"]:
            text += " Press F12 to play with the keyboard and mouse, F12 again to get them back."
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
        self.play.setText("F12 gives them back" if playing_keys
                          else "Play with keyboard and mouse")
        self.output_view.show_input(output["pressed"], output["left"], output["right"])
        self.output_view.setEnabled(device is not None)


def is_keys(profile: str) -> bool:
    """Each controller has its own key mapping: "keyboard", "keyboard:2"."""
    return profile.startswith(KEYBOARD)


def built_in_layouts(device: dict) -> dict[str, dict]:
    """Ready-made layouts for a device. The first is the automatic one."""
    if is_keys(device["profile"]):
        return KEYBOARD_LAYOUTS
    standard = {k: list(v) for k, v in device["default"].items()}
    layouts = {"Automatic": standard}
    kind = family(device["profile"], device["name"])
    if kind != "nintendo":
        swapped = dict(standard, A=standard["B"], B=standard["A"],
                       X=standard["Y"], Y=standard["X"])
        layouts["Match the letters (A is A)" if kind == "xbox"
                else "Swap A/B and X/Y"] = swapped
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
        self.resize(920, 760)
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

        self.what = what = "key" if self.keys else "button"
        self.intro = (f"Click a button on the Pro Controller, then press the {what} that should "
                      "trigger it, or click it on the left. Guided setup asks for each in "
                      "turn.")
        if self.keys:
            self.intro += (" Click mouse buttons in the picture. This applies to controller "
                           f"{slot + 1} only.")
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
            layout.addLayout(self.mouse_row())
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
            self.mouse.setEnabled(not self.guide)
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
        for widget in (self.start, self.layouts, self.save, self.delete, self.list):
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
                          + (" For a mouse button, click it in the picture."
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

    def exists(self, source: str) -> bool:
        available = self.device.get("sources")
        return available is None or source in available

    def listen(self, target: str) -> None:
        self.waiting = target
        self.hint.setText(f"Press what should be “{TARGET_NAMES[target]}”. "
                          "Waits 8 seconds, then leaves it as it was.")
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
        self.mapping[target] = [source]
        self.hub.save_mapping(self.profile, self.mapping)
        self.show_mapping()
        label = source_label(source, self.profile)
        text = f"{label} is now “{TARGET_NAMES[target]}”."
        if moved:
            text += f" It no longer does “{TARGET_NAMES[moved[0]]}”."
        self.hint.setText(text)

    def done(self, result: int) -> None:
        self.guide_cancel() if self.guide else self.cancel()
        super().done(result)


class Hub(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(NAME)
        space = QApplication.primaryScreen().availableGeometry()
        self.resize(min(940, space.width()), min(980, space.height() - 40))
        self.config = load_config()
        self.state: dict | None = None
        self.cards: list[RouteCard] = []
        self.dialog: RemapDialog | None = None
        self.buffer = b""
        self.closing = False

        self.message = QLabel("Starting…", wordWrap=True)
        self.card_area = QVBoxLayout()
        self.card_area.setSpacing(12)
        self.receive = QComboBox()
        self.receive.activated.connect(
            lambda: self.send("receive", radio=self.receive.currentData()))
        self.finder = FinderCard(self)
        self.finder.setVisible(False)
        self.auto = QCheckBox("Find controllers and broadcast them automatically", checked=True)
        self.auto.clicked.connect(lambda on: self.send("auto", on=on))
        self.more = QLabel(wordWrap=True, visible=False)
        self.share = QCheckBox("Broadcast a controller from that radio as well", checked=True)
        self.share.setToolTip("Turn this off if wireless controllers lag or drop out.")
        self.share.clicked.connect(lambda on: self.send("share", on=on))
        self.hub_off = QPushButton("Restore normal Bluetooth")
        self.hub_off.clicked.connect(lambda: self.send("hub_off"))
        self.details = QPushButton("Advanced", checkable=True)
        self.log = QPlainTextEdit(readOnly=True, maximumBlockCount=500)
        self.log.setMinimumHeight(140)
        load, save = QPushButton("Load mappings…"), QPushButton("Save mappings…")
        load.clicked.connect(self.load_mappings)
        save.clicked.connect(self.save_mappings)

        radio_row = QHBoxLayout()
        radio_row.addWidget(QLabel("Wireless controllers connect through"))
        radio_row.addWidget(self.receive, 1)
        files = QHBoxLayout()
        for widget in (load, save):
            files.addWidget(widget)
        files.addStretch()
        self.advanced = QWidget(visible=False)
        panel = QVBoxLayout(self.advanced)
        panel.setContentsMargins(0, 0, 0, 0)
        panel.addWidget(self.auto)
        panel.addLayout(radio_row)
        panel.addWidget(self.share)
        panel.addLayout(files)
        panel.addWidget(QLabel("What has happened so far:"))
        panel.addWidget(self.log, 1)
        self.details.toggled.connect(self.advanced.setVisible)
        bottom = QHBoxLayout()
        bottom.addWidget(self.details)
        bottom.addStretch()
        bottom.addWidget(self.hub_off)

        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(14)
        layout.addWidget(QLabel(NAME, objectName="title"))
        layout.addWidget(self.message)
        layout.addWidget(self.finder)
        layout.addLayout(self.card_area)
        layout.addWidget(self.more)
        layout.addWidget(self.advanced)
        layout.addStretch()
        layout.addLayout(bottom)
        scroll = QScrollArea(widgetResizable=True, frameShape=QFrame.Shape.NoFrame)
        scroll.setWidget(body)
        self.setCentralWidget(scroll)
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
        command = [sys.executable or "/usr/bin/python3", "-B", str(HERE / "helper.py")]
        # Use sudo where it needs no password, else ask with the desktop's own dialog.
        quiet = subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode == 0
        program = ["sudo", "-n"] if quiet else ["pkexec"]
        self.helper.start(program[0], [*program[1:], *command])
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
        self.set_controls(False)
        self.message.setObjectName("error")
        self.message.setText(
            "Permission to use Bluetooth was not given. Close this window and open it again."
            if code in (126, 127) else
            "The Bluetooth helper stopped unexpectedly. “Advanced” says why. "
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
        while len(self.cards) < len(state["outputs"]):
            card = RouteCard(self, len(self.cards))
            self.cards.append(card)
            self.card_area.addWidget(card)
        while len(self.cards) > len(state["outputs"]):
            card = self.cards.pop()
            self.card_area.removeWidget(card)
            card.deleteLater()
        self.set_controls(True)
        if self.dialog:
            self.dialog.show_state(state)
        for card, output in zip(self.cards, state["outputs"]):
            card.show_state(output, state)

        radios = state["radios"]
        count = len(state["outputs"])
        self.more.setText(
            f"{'One controller' if count == 1 else f'{count} controllers'} can be broadcast at "
            "once, one for each Bluetooth radio. Plug in a USB Bluetooth dongle to add another.")
        self.more.setVisible(count > 0)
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
                    "below, or plug in a USB Bluetooth dongle.")
        elif state["captured"]:
            text = ("Playing with the keyboard and mouse. F11 switches layout, F12 gives them "
                    "back.")
        elif state["hub"]:
            text = ("The hub is on, so headphones and other Bluetooth audio are paused. "
                    "“Restore normal Bluetooth” turns it off.")
        else:
            text = ("Plug in a controller and it is broadcast by itself. Each Bluetooth dongle "
                    "you add gives you one more controller to broadcast.")
        self.message.setObjectName("error" if state["error"] else "")
        self.message.style().polish(self.message)
        self.message.setText(text)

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
            return mouse_stick(m), {target: set(sources) for target, sources in m.items()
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

    def closeEvent(self, event) -> None:
        self.closing = True
        self.setEnabled(False)
        self.message.setText("Restoring normal Bluetooth…")
        QApplication.processEvents()
        self.helper.closeWriteChannel()         # the helper's signal to clean up
        self.helper.waitForFinished(45000)
        event.accept()


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName(NAME)
    app.setDesktopFileName("kinsman-controller-hub")
    app.setWindowIcon(QIcon(str(HERE / "icon.svg")))
    app.setStyleSheet(STYLE)
    hub = Hub()
    signal.signal(signal.SIGINT, lambda *_: hub.close())
    signal.signal(signal.SIGTERM, lambda *_: hub.close())
    tick = QTimer(interval=300)                 # lets Python notice those signals
    tick.timeout.connect(lambda: None)
    tick.start()
    hub.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
