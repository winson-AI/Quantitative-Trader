#!/bin/bash
# Native arm64 build. No changes to the development venv or local data store.
set -euo pipefail
src="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$src/../.." && pwd)"
dest="${1:-/tmp/qf-release}"
mkdir -p "$dest"
dest="$(cd "$dest" && pwd)"
cd "$root"
[[ $(uname -m) == arm64 ]] || { echo "An Apple Silicon build host is required" >&2; exit 1; }
[[ -s web/dist/index.html ]] || { echo "Build the web client in web/ first" >&2; exit 1; }
out="$dest/QuantFlow-0.1.0-macOS-arm64.dmg"
[[ ! -e "$out" ]] || { echo "Output already exists: $out" >&2; exit 1; }
export QF_BUILD_STAGE
QF_BUILD_STAGE="$(mktemp -d "${TMPDIR:-/tmp}/quantflow-build.XXXXXXXX")"
work="$QF_BUILD_STAGE"
trap 'rm -rf "$work"' EXIT
export PYTHONDONTWRITEBYTECODE=1
export PYINSTALLER_CONFIG_DIR="$work/cache"
uv venv --python 3.12 "$work/env"
uv export --frozen --no-dev --no-emit-project --no-hashes --no-header -o "$work/packages.txt" >/dev/null
py="$work/env/bin/python"
uv pip install --python "$py" -r "$work/packages.txt" pyinstaller==6.22.3 pyinstaller-hooks-contrib==2026.11
"$py" "$src/licenses.py" "$work/Licenses"
cc=(xcrun clang -arch arm64 -mmacosx-version-min=14.0 -fobjc-arc -fblocks -Os -framework AppKit)
"${cc[@]}" -dynamiclib -framework WebKit -install_name @rpath/QuantFlowUI.dylib "$src/Desktop.m" -o "$work/QuantFlowUI.dylib"
"${cc[@]}" "$src/Icon.m" -o "$work/Icon"
icons="$work/QuantFlow.iconset"
mkdir -p "$icons"
"$work/Icon" "$work/icon.png"
for size in 16 32 128 256 512; do
    sips -z "$size" "$size" "$work/icon.png" --out "$icons/icon_${size}x${size}.png" >/dev/null
    sips -z "$((2*size))" "$((2*size))" "$work/icon.png" --out "$icons/icon_${size}x${size}@2x.png" >/dev/null
done
iconutil -c icns "$icons" -o "$work/QuantFlow.icns"
"$py" -B -m PyInstaller --clean --noconfirm --log-level WARN --distpath "$work/dist" --workpath "$work/build" "$src/QuantFlow.spec"
mkdir "$work/volume"
mv "$work/dist/QuantFlow.app" "$work/volume/"
app="$work/volume/QuantFlow.app"
codesign --force --sign - --timestamp=none "$app"
codesign --verify --deep --strict "$app"
"$py" "$src/audit_bundle.py" "$app"
ln -s /Applications "$work/volume/Applications"
cp "$src/Install.txt" "$work/volume/安装说明.txt"
hdiutil create -quiet -srcfolder "$work/volume" -volname "QuantFlow" -fs HFS+ -format UDZO "$work/QuantFlow.dmg"
codesign --force --sign - --timestamp=none --identifier io.github.winson-ai.QuantFlow.dmg "$work/QuantFlow.dmg"
codesign --verify --strict "$work/QuantFlow.dmg"
hdiutil verify -quiet "$work/QuantFlow.dmg"
mv "$work/QuantFlow.dmg" "$out"
shasum -a 256 "$out"
