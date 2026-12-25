#!/usr/bin/env bash
# Build the native setup tool with the engine's bundled Symbian headers.
set -euo pipefail

scriptDirectory="$(cd "$(dirname "$0")" && pwd)"
sdkDirectory="$PWD/build/epocroot/epoc32"
outputDirectory="$1"
mkdir -p "$outputDirectory"
objectDirectory="$(mktemp -d "$(cd "$outputDirectory" && pwd)/obj.XXXXXXXX")"
trap 'rm -rf -- "$objectDirectory"' EXIT

export GIT_ALLOW_PROTOCOL=file
. "$PWD/tools/clang/symbian-clang.sh"

agentSourceDirectory="$PWD/src/n95apps/devagent"
sed -n '/^GLREF_C TInt Main();/,/^extern "C" void DaHandleException/p' \
    "$agentSourceDirectory/dbset.cpp" > "$objectDirectory/entry.inc"

libraryArchive="$PWD/cache/pdk4.0a/binaries_armv5_lib.7z.zip"
libraryDirectory="$objectDirectory/libs"
mkdir "$libraryDirectory"
archiveEntries=()
linkLibraries=()
libraryNames=(euser scppnwdl drtaeabi dfpaeabi commdb esock insock cmmanager)
for libraryName in "${libraryNames[@]}"; do
    archiveEntries+=("epoc32/release/armv5/lib/$libraryName.dso")
    linkLibraries+=("$libraryDirectory/$libraryName.dso")
done

if command -v 7z >/dev/null; then
    7z e -y -bd -o"$libraryDirectory" "$libraryArchive" "${archiveEntries[@]}" >/dev/null
else
    podman run --rm --pull=never --network=none --userns=keep-id --arch 386 \
        --ulimit nofile=4096:4096 \
        -v "$libraryArchive:/lib.7z:ro" -v "$libraryDirectory:/out" \
        localhost/qembian-legacy:squeeze-i386 \
        7z e -y -bd -o/out /lib.7z "${archiveEntries[@]}" >/dev/null
fi

SC_EXCEPTIONS=1 sc_cxxflags "$sdkDirectory" Symbian_OS.hrh -D__EXE__ \
    -I"$objectDirectory" -I"$sdkDirectory/include/platform" -I"$sdkDirectory/include/mw" \
    -I"$sdkDirectory/include/platform/mw" \
    -I"$sdkDirectory/include/app" -fms-extensions -Wno-microsoft-extra-qualification -Wno-comment

# Destination support requires CMManager, which early S60 firmwares omit.
for executableName in ifzap ifzsnap; do
    compilerFlags=()
    if [ "$executableName" = ifzsnap ]; then
        compilerFlags+=(--cflag -DIFZ_SNAP)
    fi
    sc_exe "$executableName" "$scriptDirectory/access_point.cpp" "$agentSourceDirectory/startup.s" \
        "$objectDirectory" "$objectDirectory" 0xe0a70222 \
        --caps ReadDeviceData+WriteDeviceData+NetworkControl+NetworkServices --stack 0x8000 \
        "${compilerFlags[@]}" -- "${linkLibraries[@]}"
    mv -f "$objectDirectory/$executableName.exe" "$outputDirectory/$executableName.exe"
done
