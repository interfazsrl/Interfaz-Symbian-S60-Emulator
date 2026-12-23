#!/usr/bin/env bash
# Build the native setup tool with the engine's bundled Symbian headers.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
SDK="$PWD/build/epocroot/epoc32"
OUT="$1"
mkdir -p "$OUT"
OBJ="$(mktemp -d "$(cd "$OUT" && pwd)/obj.XXXXXXXX")"
trap 'rm -rf -- "$OBJ"' EXIT
export GIT_ALLOW_PROTOCOL=file
. "$PWD/tools/clang/symbian-clang.sh"

src="$PWD/src/n95apps/devagent"
sed -n '/^GLREF_C TInt Main();/,/^extern "C" void DaHandleException/p' "$src/dbset.cpp" > "$OBJ/entry.inc"
archive="$PWD/cache/pdk4.0a/binaries_armv5_lib.7z.zip"
lib="$OBJ/libs"
mkdir "$lib"
imports=()
libs=()
names=(euser scppnwdl drtaeabi dfpaeabi commdb esock insock cmmanager)
for name in "${names[@]}"; do
    imports+=("epoc32/release/armv5/lib/$name.dso")
    libs+=("$lib/$name.dso")
done
if command -v 7z >/dev/null; then
    7z e -y -bd -o"$lib" "$archive" "${imports[@]}" >/dev/null
else
    podman run --rm --pull=never --network=none --userns=keep-id --arch 386 \
        --ulimit nofile=4096:4096 -v "$archive:/lib.7z:ro" -v "$lib:/out" \
        localhost/qembian-legacy:squeeze-i386 7z e -y -bd -o/out /lib.7z "${imports[@]}" >/dev/null
fi
SC_EXCEPTIONS=1 sc_cxxflags "$SDK" Symbian_OS.hrh -D__EXE__ \
    -I"$OBJ" -I"$SDK/include/platform" -I"$SDK/include/mw" -I"$SDK/include/platform/mw" \
    -I"$SDK/include/app" -fms-extensions -Wno-microsoft-extra-qualification -Wno-comment
# Destination support requires CMManager, which early S60 firmwares omit.
for mode in ifzap ifzsnap; do
    flags=()
    if [ "$mode" = ifzsnap ]; then flags+=(--cflag -DIFZ_SNAP); fi
    sc_exe "$mode" "$HERE/access_point.cpp" "$src/startup.s" "$OBJ" "$OBJ" 0xe0a70222 \
        --caps ReadDeviceData+WriteDeviceData+NetworkControl+NetworkServices --stack 0x8000 \
        "${flags[@]}" -- "${libs[@]}"
    mv -f "$OBJ/$mode.exe" "$OUT/$mode.exe"
done
