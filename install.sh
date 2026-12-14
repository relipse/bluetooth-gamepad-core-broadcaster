#!/bin/sh
# Install and start Kinsman Controller Hub on Ubuntu, Lubuntu, Debian or Mint,
# including a live USB.
#
# Set HUB_URL to fetch the package from somewhere other than GitHub.
set -eu
version=1.7.0
repo=relipse/bluetooth-gamepad-core-broadcaster
tag=controller-hub-v$version
deb=kinsman-controller-hub_${version}_all.deb

say() { printf '\n== %s\n' "$*"; }

command -v apt-get >/dev/null || { echo "This needs Ubuntu, Debian or a relative." >&2; exit 1; }
[ "$(id -u)" != 0 ] || { echo "Run this as yourself, not with sudo." >&2; exit 1; }

dir=$(mktemp -d)
trap 'rm -rf "$dir"' EXIT
chmod 755 "$dir"

say "Downloading Kinsman Controller Hub $version"
url=${HUB_URL:-https://github.com/$repo/releases/download/$tag}/$deb
if command -v gh >/dev/null && [ -z "${HUB_URL:-}" ] && gh auth status >/dev/null 2>&1; then
    gh release download "$tag" --repo "$repo" --pattern "$deb" --dir "$dir"
elif command -v curl >/dev/null; then
    curl -fL --progress-bar -o "$dir/$deb" "$url"
else
    wget -q --show-progress -O "$dir/$deb" "$url"
fi
chmod 644 "$dir/$deb"

say "Installing it"
sudo apt-get update -qq || true
# A live USB may have only Ubuntu's main section switched on.
if ! apt-cache show python3-evdev python3-pyqt6 >/dev/null 2>&1 \
        && command -v add-apt-repository >/dev/null; then
    sudo add-apt-repository -y universe
fi
sudo apt-get install -y "$dir/$deb"

if [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
    say "Starting. Now put your controller in pairing mode."
    nohup kinsman-controller-hub >/dev/null 2>&1 &
else
    say "Done. Start it from the menu, or run: kinsman-controller-hub"
fi
