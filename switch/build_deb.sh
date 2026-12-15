#!/bin/sh
# Build dist/kinsman-controller-hub_VERSION_all.deb:  switch/build_deb.sh 1.0.0
set -eu
version=${1:?usage: build_deb.sh VERSION}
here=$(cd "$(dirname "$0")" && pwd)
grep -qx "VERSION = \"$version\"" "$here/version.py" || { echo "version.py is not $version" >&2; exit 1; }
out=$here/../dist
root=$(mktemp -d)
trap 'rm -rf "$root"' EXIT
chmod 755 "$root"

app=$root/usr/share/kinsman-controller-hub
install -d "$app" "$root/DEBIAN" "$root/usr/bin" "$root/usr/share/applications" \
    "$root/usr/share/icons/hicolor/scalable/apps" "$root/usr/share/doc/kinsman-controller-hub" "$out"
for file in about app bluez dongle engine helper hidp inputs lights padview playtest procon report switch_controller update version wired; do
    install -m 644 "$here/$file.py" "$app/"
done
install -m 644 "$here/sdp.xml" "$here/icon.svg" "$here/dongle.png" \
    "$here/switch-menu.jpg" "$here/switch-grip.jpg" "$app/"
install -m 644 "$here/LICENSE-NXBT" "$here/../LICENSE" "$here/../SWITCH.md" "$root/usr/share/doc/kinsman-controller-hub/"
install -m 644 "$here/icon.svg" "$root/usr/share/icons/hicolor/scalable/apps/kinsman-controller-hub.svg"
install -m 644 "$here/kinsman-controller-hub.desktop" "$root/usr/share/applications/"
printf '#!/bin/sh\nexec /usr/bin/python3 -B /usr/share/kinsman-controller-hub/app.py "$@"\n' \
    > "$root/usr/bin/kinsman-controller-hub"
chmod 755 "$root/usr/bin/kinsman-controller-hub"

cat > "$root/DEBIAN/control" <<EOF
Package: kinsman-controller-hub
Version: $version
Architecture: all
Maintainer: James Kinsman <noreply@github.com>
Depends: python3 (>= 3.10), python3-pyqt6, python3-evdev, python3-dbus, python3-gi, bluez (>= 5.60), rfkill, pkexec | policykit-1
Replaces: controller-hub
Conflicts: controller-hub
Section: games
Priority: optional
Description: Rebroadcast gamepads as Switch Pro Controllers over Bluetooth
 Connect a PS4, PS5, Xbox, Nintendo or generic USB gamepad, or use the
 keyboard, and play a Nintendo Switch or Switch 2 with it. Each Bluetooth radio
 in the computer can be one controller. Buttons can be remapped.
EOF
dpkg-deb --root-owner-group --build "$root" "$out/kinsman-controller-hub_${version}_all.deb"
