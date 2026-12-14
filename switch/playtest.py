"""How many can play at once, and how well it goes. No window code here."""

from __future__ import annotations

CONSOLE_LIMIT = 8                       # controllers a Switch accepts


class PlayTest:
    """Fed the helper's state as it changes, it remembers what went wrong."""

    def __init__(self):
        self.players: dict[str, dict] = {}
        self.ready: dict[int, bool] = {}
        self.stalls: dict[int, int] = {}    # slot -> count when the test began
        self.together_since: float | None = None
        self.limit = self.most = 0

    def feed(self, state: dict, now: float) -> None:
        outputs = state["outputs"]
        self.limit = min(CONSOLE_LIMIT, len(outputs))
        pads = {d["id"]: d for d in state["devices"] if d["kind"] == "pad"}
        for device_id, player in self.players.items():
            if player["present"] and device_id not in pads:
                player["present"] = False
                player["drops"] += 1
        for device_id, device in pads.items():
            player = self.players.setdefault(device_id, {"pressed": False, "drops": 0})
            player |= {"present": True, "name": device["name"], "wireless": device.get("wireless"),
                       "slot": min(device["slots"], default=None)}
            player["pressed"] |= bool(device.get("held"))
        for slot, output in enumerate(outputs):
            ready = output["state"] == "ready"
            if self.ready.get(slot) and not ready:
                for player in self.players.values():
                    # One whose controller went away as well has been counted.
                    if player["slot"] == slot and player["present"]:
                        player["drops"] += 1
            self.ready[slot] = ready
            total = output.get("stalls", 0)
            # A radio that connects again starts counting from nothing.
            self.stalls[slot] = min(self.stalls.get(slot, total), total)
            for player in self.players.values():
                if player["slot"] == slot:
                    player["stalls"] = total - self.stalls[slot]
        count = sum(map(self.plays, self.players.values()))
        self.most = max(self.most, count)
        if count < 2 or count < len(self.players):
            self.together_since = None
        elif self.together_since is None:
            self.together_since = now

    def plays(self, player: dict) -> bool:
        return player["present"] and self.ready.get(player["slot"], False)

    def status(self, player: dict) -> str:
        if not player["present"]:
            return "Disconnected"
        if player["slot"] is None:
            return "Needs a dongle"
        return "Playing" if self.plays(player) else "Not on the Switch yet"

    def verdict(self, now: float) -> str:
        players = list(self.players.values())
        if not players:
            return "Connect your controllers, by cable or Bluetooth."
        playing = sum(map(self.plays, players))
        if any(p["present"] and p["slot"] is None for p in players):
            return (f"{len(players)} controllers, but radios for only {self.limit}. Plug in a USB "
                    "Bluetooth dongle for each one that needs it.")
        gone = next((p for p in players if not p["present"]), None)
        if gone:
            return f"{gone['name']} disconnected. Press its Home or PS button to bring it back."
        if playing < len(players):
            return (f"{playing} of {len(players)} are playing. On the Switch, open Controllers → "
                    "Change Grip/Order, then press L and R on the others.")
        if not all(p["pressed"] for p in players):
            return "All connected. Now press a button on each controller."
        trouble = [p for p in players if p["drops"] or p.get("stalls", 0) > 2]
        if trouble:
            advice = (" Connect it by cable, then start again."
                      if any(p["wireless"] for p in trouble) else
                      " Move the dongles apart or closer to the Switch, then start again.")
            return f"All {playing} play, but {trouble[0]['name']} had trouble." + advice
        if playing == 1:
            return "One controller works. Connect another to test them together."
        seconds = int(now - self.together_since) if self.together_since is not None else 0
        if seconds < 600:
            return (f"All {playing} work together so far ({seconds // 60}:{seconds % 60:02}). Play a "
                    "game for 10 minutes to be sure.")
        return f"{playing} controllers work together: 10 minutes without a problem."
