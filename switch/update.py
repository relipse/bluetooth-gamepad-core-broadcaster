"""Find, fetch and install a newer release from GitHub. No window code here."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
import urllib.request
from pathlib import Path

REPO = "relipse/bluetooth-gamepad-core-broadcaster"
TAG = re.compile(r"controller-hub-v(\d+(?:\.\d+)+)$")
INSTALLED = Path("/usr/share/kinsman-controller-hub")
SINGLE_FILE = "Controller-Hub-linux-x86_64"


def number(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def how_installed(here: Path) -> str:
    """"file" for the single-file program, "package", or "source"."""
    if getattr(sys, "frozen", False):
        return "file"
    return "package" if here == INSTALLED else "source"


def newest(releases: list[dict], kind: str) -> dict | None:
    """The latest release that already has the file this kind of install needs.

    The single file is built some minutes after the package. The repository also
    holds releases of other programs.
    """
    found = []
    for release in releases:
        tag = TAG.match(release.get("tag_name", ""))
        if not tag or release.get("draft") or release.get("prerelease"):
            continue
        wanted = (SINGLE_FILE if kind == "file"
                  else f"kinsman-controller-hub_{tag.group(1)}_all.deb")
        for asset in release.get("assets", ()):
            if asset["name"] == wanted and str(asset.get("digest")).startswith("sha256:"):
                found.append({"version": tag.group(1), "name": wanted,
                              "url": asset["browser_download_url"],
                              "sha256": asset["digest"].removeprefix("sha256:")})
    return max(found, key=lambda r: number(r["version"]), default=None)


def _open(url: str):
    return urllib.request.urlopen(
        urllib.request.Request(url, headers={"User-Agent": "controller-hub"}), timeout=20)


def check(kind: str) -> dict | None:
    with _open(f"https://api.github.com/repos/{REPO}/releases?per_page=30") as reply:
        return newest(json.load(reply), kind)


def download(release: dict, folder: Path, progress=lambda percent: None) -> Path:
    """Fetch a release into a new file in `folder`, and make sure it arrived whole."""
    digest, done = hashlib.sha256(), 0
    handle, name = tempfile.mkstemp(
        prefix=".controller-hub-", suffix=Path(release["name"]).suffix, dir=folder)
    path = Path(name)
    try:
        with os.fdopen(handle, "wb") as file, _open(release["url"]) as reply:
            size = int(reply.headers.get("Content-Length") or 0)
            while block := reply.read(1 << 16):
                file.write(block)
                digest.update(block)
                done += len(block)
                if size:
                    progress(100 * done // size)
        if digest.hexdigest() != release["sha256"]:
            raise ValueError("The download was damaged. Try again.")
        path.chmod(0o755 if release["name"] == SINGLE_FILE else 0o644)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path


def install_command(package: Path) -> list[str]:
    """To be run as root."""
    return ["env", "DEBIAN_FRONTEND=noninteractive", "apt-get", "install", "-y",
            "-o", "DPkg::Lock::Timeout=60", str(package)]
