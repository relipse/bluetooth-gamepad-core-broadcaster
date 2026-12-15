"""The light bar of a PlayStation controller says how far it has got.

Yellowish green: the hub has the controller. Green: the Pro Controller it plays
is connected to the Switch. Linux offers the light under /sys, as a single colour
light (hid-playstation) or as a red, a green and a blue one (hid-sony).
"""

from __future__ import annotations

import os
from pathlib import Path

HAS_IT = (180, 255, 0)                  # yellowish green
ON_SWITCH = (0, 255, 0)
LET_GO = (0, 0, 64)                     # dim blue, as Linux sets at the start


def _read(path: Path) -> str:
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def _write(path: Path, text: str) -> bool:
    try:
        path.write_text(text)
        return True
    except OSError:
        return False


def leds_of(node: str, sys: Path = Path("/sys")) -> list[Path]:
    """The lights of the controller behind an input device such as /dev/input/event5."""
    hid = sys / "class/input" / os.path.basename(node) / "device/device/leds"
    try:
        return sorted(hid.iterdir())
    except OSError:
        return []


def set_colour(leds: list[Path], rgb: tuple[int, int, int]) -> bool:
    done = False
    by_name = dict(zip(("red", "green", "blue"), rgb))
    for led in leds:
        top = int(_read(led / "max_brightness") or 255)
        order = _read(led / "multi_index").split()
        if order and (led / "multi_intensity").exists():
            values = [by_name.get(name, 0) for name in order]
            done |= _write(led / "multi_intensity", " ".join(map(str, values)))
            done |= _write(led / "brightness", str(top))
        else:
            colour = led.name.rpartition(":")[2]
            if colour in by_name:
                done |= _write(led / "brightness", str(round(by_name[colour] * top / 255)))
    return done


class Lights:
    def __init__(self, sys: Path = Path("/sys")):
        self.sys = sys
        self.shown: dict[str, tuple[int, int, int]] = {}    # device node -> colour

    def update(self, pads: dict[str, bool]) -> None:
        """`pads`: PlayStation controllers by device node, and whether on a Switch."""
        for node in self.shown.keys() - pads.keys():
            del self.shown[node]        # gone; Linux sets it afresh when it returns
        for node, on_switch in pads.items():
            colour = ON_SWITCH if on_switch else HAS_IT
            if self.shown.get(node) != colour:
                leds = leds_of(node, self.sys)
                if not leds or set_colour(leds, colour):
                    self.shown[node] = colour

    def let_go(self) -> None:
        for node in self.shown:
            set_colour(leds_of(node, self.sys), LET_GO)
        self.shown.clear()
