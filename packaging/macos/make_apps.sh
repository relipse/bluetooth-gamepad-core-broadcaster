#!/bin/bash
# Build double-clickable receiver apps, one per transport.
#
#   ./packaging/macos/make_apps.sh
#
# Two bundles rather than one because a double-click cannot pass arguments, and
# the transport has to be chosen somehow. Each wraps the same PyInstaller binary
# with a tiny launcher script.
#
# The bundle is not cosmetic: macOS attributes Bluetooth access to the app that
# owns the process, and kills anything touching CoreBluetooth without an
# NSBluetoothAlwaysUsageDescription in its own Info.plist. A bare binary run
# from a terminal is attributed to the terminal and dies.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
BIN="$ROOT/dist/btgc-receiver"
OUT="${1:-$HOME/Applications}"
IDENTITY="${CODESIGN_IDENTITY:-Developer ID Application: James Kinsman (B96M9LRYU6)}"
ICON_PNG="$ROOT/ios/Icon/icon-1024.png"

[ -f "$BIN" ] || { echo "build the receiver first: pyinstaller packaging/receiver.spec" >&2; exit 1; }

# --- icon ------------------------------------------------------------------
ICONSET="$(mktemp -d)/BTGC.iconset"
mkdir -p "$ICONSET"
for size in 16 32 64 128 256 512; do
    sips -z $size $size "$ICON_PNG" --out "$ICONSET/icon_${size}x${size}.png" >/dev/null
    sips -z $((size * 2)) $((size * 2)) "$ICON_PNG" \
        --out "$ICONSET/icon_${size}x${size}@2x.png" >/dev/null
done
ICNS="$(dirname "$ICONSET")/BTGC.icns"
iconutil -c icns "$ICONSET" -o "$ICNS"

# --- one bundle per transport ----------------------------------------------
make_app() {
    local name="$1" flag="$2" ident="$3"
    local app="$OUT/$name.app"

    rm -rf "$app"
    mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
    cp "$BIN" "$app/Contents/MacOS/btgc-core"
    cp "$ICNS" "$app/Contents/Resources/BTGC.icns"

    # A double-click passes no arguments, so the launcher supplies them. Logs go
    # somewhere findable because a bundle has no terminal to print to.
    cat > "$app/Contents/MacOS/launch" <<LAUNCHER
#!/bin/sh
LOG="\$HOME/Library/Logs/BTGC-Receiver.log"
mkdir -p "\$HOME/Library/Logs"
exec "\$(dirname "\$0")/btgc-core" $flag -v --log "\$LOG"
LAUNCHER
    chmod +x "$app/Contents/MacOS/launch"

    cat > "$app/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleExecutable</key><string>launch</string>
    <key>CFBundleIdentifier</key><string>$ident</string>
    <key>CFBundleName</key><string>$name</string>
    <key>CFBundleIconFile</key><string>BTGC</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleShortVersionString</key><string>1.0.0</string>
    <key>CFBundleVersion</key><string>1.0.0</string>
    <key>LSMinimumSystemVersion</key><string>12.0</string>
    <key>LSBackgroundOnly</key><true/>
    <key>NSBluetoothAlwaysUsageDescription</key>
    <string>Receives controller input from your phone over Bluetooth.</string>
    <key>NSLocalNetworkUsageDescription</key>
    <string>Finds your phone on the local network to receive controller input.</string>
    <key>NSBonjourServices</key>
    <array><string>_btgamepadcore._udp</string></array>
</dict>
</plist>
PLIST

    # Inner binary first, then the bundle: signing outside-in leaves the nested
    # executable unsigned and the bundle fails strict verification.
    codesign -f -s "$IDENTITY" --options runtime --timestamp \
        --entitlements "$ROOT/packaging/macos/receiver.entitlements" \
        "$app/Contents/MacOS/btgc-core"
    codesign -f -s "$IDENTITY" --options runtime --timestamp \
        --entitlements "$ROOT/packaging/macos/receiver.entitlements" "$app"
    codesign --verify --strict --deep "$app"
    echo "built $app"
}

mkdir -p "$OUT"
make_app "BTGC Receiver (Bluetooth)" "--bluetooth" "com.jameskinsman.btgamepadcore.receiver.ble"
make_app "BTGC Receiver (Wi-Fi)"     ""            "com.jameskinsman.btgamepadcore.receiver.wifi"

# --- a way to stop them ----------------------------------------------------
STOP="$OUT/BTGC Stop Receivers.app"
rm -rf "$STOP"
mkdir -p "$STOP/Contents/MacOS" "$STOP/Contents/Resources"
cp "$ICNS" "$STOP/Contents/Resources/BTGC.icns"
cat > "$STOP/Contents/MacOS/launch" <<'STOPPER'
#!/bin/sh
pkill -f btgc-core
exit 0
STOPPER
chmod +x "$STOP/Contents/MacOS/launch"
cat > "$STOP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleExecutable</key><string>launch</string>
    <key>CFBundleIdentifier</key><string>com.jameskinsman.btgamepadcore.receiver.stop</string>
    <key>CFBundleName</key><string>BTGC Stop Receivers</string>
    <key>CFBundleIconFile</key><string>BTGC</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>LSBackgroundOnly</key><true/>
</dict>
</plist>
PLIST
codesign -f -s "$IDENTITY" --timestamp "$STOP"
echo "built $STOP"

echo
echo "Done. Open $OUT in Finder and double-click one."
