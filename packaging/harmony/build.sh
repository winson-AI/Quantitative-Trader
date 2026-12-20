#!/bin/sh
set -eu
here="$(CDPATH= cd "$(dirname "$0")" && pwd)"
page="${1:-$here/../mobile/index.html}"
test -s "$page" || { echo "Missing mobile HTML: $page" >&2; exit 1; }
mkdir -p "$here/entry/src/main/resources/rawfile"
cp "$page" "$here/entry/src/main/resources/rawfile/index.html"
cd "$here"
: "${DEVECO_HOME:=/Applications/DevEco-Studio.app/Contents}"
export DEVECO_SDK_HOME="$DEVECO_HOME/sdk"
export JAVA_HOME="${JAVA_HOME_OVERRIDE:-$DEVECO_HOME/jbr/Contents/Home}"
export PATH="$DEVECO_HOME/tools/node/bin:$DEVECO_HOME/tools/ohpm/bin:$DEVECO_HOME/tools/hvigor/bin:$JAVA_HOME/bin:$PATH"
ohpm install
hvigorw --mode module -p module=entry@default -p product=default -p buildMode=debug assembleHap --no-daemon
hap=entry/build/default/outputs/default/entry-default-unsigned.hap
unzip -p "$hap" resources/rawfile/index.html | cmp - entry/src/main/resources/rawfile/index.html
printf '%s\n' "HarmonyOS emulator HAP: $here/$hap"
