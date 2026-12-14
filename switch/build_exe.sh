#!/bin/sh
# Build dist/Controller-Hub-linux-x86_64, one file with everything in it.
# Run on Linux:  switch/build_exe.sh [path to pyinstaller]
set -eu
here=$(cd "$(dirname "$0")" && pwd)
cd "$here/.."
set -- "${1:-pyinstaller}"
for file in sdp.xml icon.svg dongle.png switch-menu.jpg switch-grip.jpg LICENSE-NXBT ../LICENSE; do
    set -- "$@" --add-data "$here/$file:."
done
"$@" --onefile --noconfirm --clean --name Controller-Hub-linux-x86_64 \
    --paths "$here" --hidden-import PyQt6.QtSvg \
    --specpath build --workpath build --distpath dist "$here/main.py"
