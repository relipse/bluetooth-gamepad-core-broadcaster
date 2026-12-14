#!/usr/bin/env python3
"""Controller Hub: play a Switch with the gamepads connected to this computer.

    python3 switch/app.py [--broadcast]      # --broadcast starts every controller

Runs as you. helper.py does the parts that need root.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from pathlib import Path

from PyQt6.QtCore import QProcess, QTimer
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import (
    QApplication, QComboBox, QDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QMainWindow, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from inputs import KEYBOARD, STICK_TARGETS, clean_mapping, source_label
from padview import PadView, family
from procon import BUTTONS

HERE = Path(__file__).resolve().parent
CONFIG = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "controller-hub.json"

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
QComboBox, QPushButton { min-height: 28px; padding: 2px 10px; }
QPushButton#go { font-weight: 600; min-width: 110px; }
QPushButton#go[on="false"] { background: #d7263d; color: white; border-radius: 6px; }
QPushButton#go[on="false"]:disabled { background: #a0a0a0; }
"""


def load_config() -> dict:
    try:
        config = json.loads(CONFIG.read_text())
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


class RouteCard(QFrame):
    """One line: Broadcast [gamepad] to [Switch] as [Pro Controller]."""

    def __init__(self, hub: "Hub", slot: int):
        super().__init__(objectName="card")
        self.hub, self.slot, self.on = hub, slot, False
        self.source, self.host, self.identity = QComboBox(), QComboBox(), QComboBox()
        self.source.setMinimumWidth(190)
        for key, (name, _) in HOSTS.items():
            self.host.addItem(name, key)
        self.identity.addItems(IDENTITIES)
        saved = hub.config.get("hosts", {}).get(str(slot))
        if saved in HOSTS:
            self.host.setCurrentIndex(list(HOSTS).index(saved))
        self.go = QPushButton("Broadcast", objectName="go")
        self.remap = QPushButton("Remap…")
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
        for item in ("Broadcast", self.source, "to", self.host, "as", self.identity):
            line.addWidget(QLabel(item, objectName="word") if isinstance(item, str) else item,
                           1 if item in (self.source, self.host) else 0)
        below = QHBoxLayout()
        below.addWidget(self.status, 1)
        below.addWidget(self.remap)
        below.addWidget(self.go)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(12)
        layout.addLayout(line)
        layout.addLayout(pictures, 1)
        layout.addLayout(below)

        self.source.activated.connect(
            lambda: hub.send("route", slot=slot, device=self.source.currentData()))
        self.host.activated.connect(self.host_chosen)
        self.go.clicked.connect(lambda: hub.send("broadcast", slot=slot, on=not self.on))
        self.remap.clicked.connect(lambda: hub.open_remap(self.source.currentData()))
        self.source_view.clicked.connect(lambda _: hub.open_remap(self.source.currentData()))
        self.output_view.clicked.connect(
            lambda target: hub.open_remap(self.source.currentData(), target))

    def host_chosen(self) -> None:
        self.hub.config.setdefault("hosts", {})[str(self.slot)] = self.host.currentData()
        save_config(self.hub.config)
        self.hub.refresh()

    def show_state(self, output: dict, state: dict) -> None:
        self.on = output["on"]
        playing = [d["id"] for d in state["devices"] if self.slot in d["slots"]]
        # The keyboard may share a controller; name the gamepad when there is one.
        current = next((d for d in playing if d != KEYBOARD), playing[0] if playing else None)
        names = [d["name"] for d in state["devices"]]
        items, seen = [("Choose a controller", None)], {}
        for device in state["devices"]:
            name = device["name"]
            seen[name] = seen.get(name, 0) + 1
            items.append((f"{name} ({seen[name]})" if names.count(name) > 1 else name,
                          device["id"]))
        fill(self.source, items, current)
        self.remap.setEnabled(current is not None)

        self.go.setText("Stop" if self.on else "Broadcast")
        if self.go.property("on") != str(self.on).lower():
            self.go.setProperty("on", str(self.on).lower())
            self.go.style().polish(self.go)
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
        elif self.on and current == KEYBOARD and not state["captured"]:
            text += " Press F12 to send your keyboard, F12 again to get it back."
        self.status.setText(text)
        device = next((d for d in state["devices"] if d["id"] == current), None)
        show_device(self.source_view, device)
        self.output_view.show_input(output["pressed"], output["left"], output["right"])
        self.output_view.setEnabled(device is not None)


class RemapDialog(QDialog):
    def __init__(self, hub: "Hub", device: dict):
        super().__init__(hub)
        self.hub, self.device = hub, device
        self.profile = device["profile"]
        self.mapping = {k: list(v) for k, v in device["mapping"].items()}
        self.waiting: str | None = None
        self.setWindowTitle(f"Remap {device['name']}")
        self.resize(860, 720)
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
        targets = [*BUTTONS, *(STICK_TARGETS if self.profile == KEYBOARD else ())]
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

        what = "key" if self.profile == KEYBOARD else "button"
        self.intro = (f"Click a button on the Pro Controller, then press the {what} that should "
                      "trigger it, or click it on the left.")
        if self.profile != KEYBOARD:
            self.intro += " This applies to every controller of this model."
        self.hint = QLabel(self.intro, wordWrap=True)
        reset, close = QPushButton("Reset to default"), QPushButton("Done")
        for button in (reset, close):
            button.setAutoDefault(False)
        reset.clicked.connect(self.reset)
        close.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addWidget(reset)
        row.addStretch()
        row.addWidget(close)
        layout = QVBoxLayout(self)
        layout.addWidget(self.hint)
        layout.addLayout(pictures, 3)
        layout.addWidget(scroll, 2)
        layout.addLayout(row)

        self.timeout = QTimer(self, singleShot=True, interval=8000)
        self.timeout.timeout.connect(self.cancel)
        self.show_mapping()

    def show_mapping(self) -> None:
        for target, button in self.buttons.items():
            # A trigger is listed under several names; show each label once.
            labels = dict.fromkeys(source_label(s, self.profile)
                                   for s in self.mapping.get(target, [])
                                   if self.profile == KEYBOARD or self.exists(s))
            button.setText("press now…" if target == self.waiting
                           else " / ".join(labels) or "not set")

        self.output_view.mark({self.waiting} if self.waiting else ())
        self.source_view.mark(self.mapping.get(self.waiting, ()))

    def show_state(self, state: dict) -> None:
        device = next((d for d in state["devices"] if d["id"] == self.device["id"]), None)
        if device is None:
            self.hint.setText("This controller was disconnected.")
            return
        show_device(self.source_view, device)
        self.output_view.show_input(
            {target for target, sources in self.mapping.items()
             if not set(sources).isdisjoint(device.get("held", ()))},
            *device.get("sticks", ()))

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

    def reset(self) -> None:
        self.cancel()
        self.mapping = {k: list(v) for k, v in self.device["default"].items()}
        self.hub.save_mapping(self.profile, None)
        self.show_mapping()

    def done(self, result: int) -> None:
        self.cancel()
        super().done(result)


class Hub(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Controller Hub")
        self.resize(900, 640)
        self.config = load_config()
        self.state: dict | None = None
        self.cards: list[RouteCard] = []
        self.dialog: RemapDialog | None = None
        self.buffer = b""
        self.closing = False
        self.start_all = "--broadcast" in sys.argv[1:]

        self.message = QLabel("Starting…", wordWrap=True)
        self.card_area = QVBoxLayout()
        self.card_area.setSpacing(12)
        self.receive = QComboBox()
        self.receive.activated.connect(
            lambda: self.send("receive", radio=self.receive.currentData()))
        self.pair = QPushButton("Pair a wireless controller")
        self.pair.clicked.connect(self.pair_clicked)
        self.hub_off = QPushButton("Restore normal Bluetooth")
        self.hub_off.clicked.connect(lambda: self.send("hub_off"))
        self.details = QPushButton("Show details", checkable=True)
        self.log = QPlainTextEdit(readOnly=True, maximumBlockCount=500)
        self.log.setVisible(False)
        self.details.toggled.connect(self.log.setVisible)
        load, save = QPushButton("Load mappings…"), QPushButton("Save mappings…")
        load.clicked.connect(self.load_mappings)
        save.clicked.connect(self.save_mappings)

        radio_row = QHBoxLayout()
        radio_row.addWidget(QLabel("Wireless controllers connect through"))
        radio_row.addWidget(self.receive, 1)
        radio_row.addWidget(self.pair)
        bottom = QHBoxLayout()
        for widget in (self.details, load, save):
            bottom.addWidget(widget)
        bottom.addStretch()
        bottom.addWidget(self.hub_off)

        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(14)
        layout.addWidget(QLabel("Controller Hub", objectName="title"))
        layout.addWidget(self.message)
        layout.addLayout(self.card_area)
        layout.addLayout(radio_row)
        layout.addStretch()
        layout.addWidget(self.log, 1)
        layout.addLayout(bottom)
        scroll = QScrollArea(widgetResizable=True, frameShape=QFrame.Shape.NoFrame)
        scroll.setWidget(body)
        self.setCentralWidget(scroll)
        self.set_controls(False)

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
                self.log.appendPlainText(message["text"])
            elif kind == "learned" and self.dialog:
                self.dialog.learned(message["device"], message["source"])

    def read_errors(self) -> None:
        self.log.appendPlainText(
            bytes(self.helper.readAllStandardError()).decode(errors="replace").rstrip())

    def helper_finished(self, code: int) -> None:
        if self.closing:
            return
        self.state = None
        self.set_controls(False)
        self.message.setObjectName("error")
        self.message.setText(
            "Permission to use Bluetooth was not given. Close this window and open it again."
            if code in (126, 127) else
            "The Bluetooth helper stopped unexpectedly. “Show details” says why. "
            "Close this window and open it again.")
        self.message.style().polish(self.message)

    # -- display -------------------------------------------------------------

    def set_controls(self, enabled: bool) -> None:
        for widget in (self.receive, self.pair, self.hub_off, *self.cards):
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
        if self.start_all and state["outputs"]:
            self.start_all = False
            for slot in range(len(state["outputs"])):
                self.send("broadcast", slot=slot, on=True)
        if self.dialog:
            self.dialog.show_state(state)
        for card, output in zip(self.cards, state["outputs"]):
            card.show_state(output, state)

        radios = state["radios"]
        fill(self.receive, [("Nothing (USB controllers only)", None)]
             + [(r["label"], r["address"]) for r in radios], state["receive"])
        self.receive.setEnabled(not state["busy"])
        self.pair.setEnabled(not state["busy"] and not state["pairing"]
                             and state["receive"] is not None)
        self.hub_off.setEnabled(state["hub"])

        if state["error"]:
            text = state["error"]
        elif state["pairing"]:
            text = ("Looking for controllers. Put yours in pairing mode now. PS4: hold Share "
                    "and PS until the light flashes fast. Xbox and Switch: hold the small "
                    "pairing button.")
        elif state["busy"]:
            text = f"{state['busy']}…"
        elif not radios:
            text = "No Bluetooth radio found. Plug in a USB Bluetooth dongle."
        elif not state["outputs"]:
            text = ("The only radio is set to receive wireless controllers. Choose “Nothing” "
                    "below, or plug in a USB Bluetooth dongle.")
        elif state["captured"]:
            text = "Your keyboard is going to the controller. Press F12 to get it back."
        elif state["hub"]:
            text = ("The hub is on, so headphones and other Bluetooth audio are paused. "
                    "“Restore normal Bluetooth” turns it off.")
        else:
            text = ("Plug in a controller or pair one, then press Broadcast. Each Bluetooth "
                    "dongle you add gives you one more controller to broadcast.")
        self.message.setObjectName("error" if state["error"] else "")
        self.message.style().polish(self.message)
        self.message.setText(text)

    def pair_clicked(self) -> None:
        self.send("pair")

    # -- mappings ------------------------------------------------------------

    def open_remap(self, device_id: str, target: str | None = None) -> None:
        device = next((d for d in self.state["devices"] if d["id"] == device_id), None)
        if device:
            self.dialog = RemapDialog(self, device)
            if target:
                self.dialog.listen(target)
            self.dialog.exec()
            self.dialog = None

    def save_mapping(self, profile: str, mapping: dict | None) -> None:
        mappings = self.config.setdefault("mappings", {})
        if mapping is None:
            mappings.pop(profile, None)
        else:
            mappings[profile] = mapping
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
    app.setApplicationName("Controller Hub")
    app.setDesktopFileName("controller-hub")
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
