#!/usr/bin/env bash
# Build the native emulator camera DLL using the engine's local PDK or an FP1 SDK.
set -euo pipefail

scriptDirectory="$(cd "$(dirname "$0")" && pwd)"
sdkDirectory="${2:-${S60SDK:-$PWD/build/epocroot/epoc32}}"
outputDirectory="${1:-$PWD/build/studio-camera93}"
mkdir -p "$outputDirectory"
outputDirectory="$(cd "$outputDirectory" && pwd)"
objectDirectory="$(mktemp -d "$outputDirectory/obj.XXXXXXXX")"
trap 'rm -rf -- "$objectDirectory"' EXIT

definitionFile="$scriptDirectory/camera93.def"
linkName='ecam{000a0000}[101fb4c3].dll'

export GIT_ALLOW_PROTOCOL=file
. "$PWD/tools/clang/symbian-clang.sh"

linkLibraries=(euser fbscli ws32 gdi bitgdi efsrv scppnwdl drtaeabi dfpaeabi)
cameraFlags=()
cameraVariant="${3:-}"
if [[ $cameraVariant == gce ]]; then
    linkLibraries+=(surfacemanager surfaceupdateclient)
    cameraFlags+=(-DIFZ_CAMERA_GCE)
elif [[ $cameraVariant == rm55 ]]; then
    cameraFlags+=(-DIFZ_CAMERA_RM55)
    cat "$definitionFile" "$scriptDirectory/video93.def" > "$objectDirectory/camera93.def"
    definitionFile="$objectDirectory/camera93.def"
fi

if [[ -f $sdkDirectory/include/variant/symbian_os_v9.2.hrh ]]; then
    SC_EXCEPTIONS=1 sc_cxxflags "$sdkDirectory" symbian_os_v9.2.hrh -D__DLL__
else
    # Qembian installs the PDK headers but leaves the graphics import libraries
    # in the cached PDK archive. Only extract link metadata, never phone DLLs.
    libraryArchive="$PWD/cache/pdk4.0a/binaries_armv5_lib.7z.zip"
    archiveEntries=()
    libraryDirectory="$objectDirectory/lib"
    mkdir "$libraryDirectory"
    for libraryName in "${linkLibraries[@]}"; do
        archiveEntries+=("epoc32/release/armv5/lib/$libraryName.dso")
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

    for libraryIndex in "${!linkLibraries[@]}"; do
        linkLibraries[libraryIndex]="$libraryDirectory/${linkLibraries[libraryIndex]}.dso"
        if [[ ! -s ${linkLibraries[libraryIndex]} ]]; then
            sc_die "Missing PDK library: ${linkLibraries[libraryIndex]}"
        fi
    done

    SC_EXCEPTIONS=1 sc_cxxflags "$sdkDirectory" Symbian_OS.hrh -D__DLL__ -DIFZ_CAMERA_PDK \
        -I"$sdkDirectory/include/platform" -Wno-single-bit-bitfield-constant-conversion -Wno-comment
fi

# Reuse Qembian's EKA2 DLL entry point, constructor support and EABI memory helpers.
architectureFlags=(--target=arm-none-eabi -march=armv5t -marm -mfloat-abi=soft)
sc_cc "$objectDirectory/startup.o" src/khr/startup.s "${architectureFlags[@]}" -Wno-deprecated
sc_cc "$objectDirectory/support.o" src/khr/support.c "${architectureFlags[@]}" \
    -O2 -ffreestanding -fno-builtin -fno-pic
sc_cc "$objectDirectory/camera93.o" "$scriptDirectory/camera93.cpp" \
    "${SC_CXXFLAGS[@]}" "${cameraFlags[@]}" -O2 -Wno-missing-exception-spec

# The native camera engine imports ECAM by ordinal. Keep both constructor variants.
awk '
    BEGIN {
        print "ECAM { global:"
    }
    $2 == "@" {
        print $1 ";"
    }
    END {
        print "local: *; };"
    }
' "$definitionFile" > "$objectDirectory/ecam.vers"

sc_link dll "$objectDirectory/ecam.elf" "$linkName" _E32Dll --exports "$objectDirectory/ecam.vers" \
    "$objectDirectory/startup.o" "$objectDirectory/support.o" "$objectDirectory/camera93.o" \
    -- "${linkLibraries[@]}"

sc_e32 "$objectDirectory/ecam.elf" "$objectDirectory/ecam.dll" --targettype=DLL --linkas="$linkName" \
    --uid1=0x10000079 --uid2=0x1000008d --uid3=0x101fb4c3 --sid=0x101fb4c3 \
    --vid=0x101fb657 --capability=All-TCB --fpu=softvfp \
    --definput="$definitionFile" --dso="$objectDirectory/ecam.dso"

# The newer PDK exports extra methods. Freeze the original N93 ABI in the DEF.
python3 -B tools/dso_ordinals.py "$definitionFile" > "$objectDirectory/n93.ord"
python3 -B tools/dso_ordinals.py "$objectDirectory/ecam.dso" > "$objectDirectory/built.ord"
diff -u "$objectDirectory/n93.ord" "$objectDirectory/built.ord"
mv -f "$objectDirectory/ecam.dll" "$outputDirectory/ecam.dll"
echo "Built $outputDirectory/ecam.dll"
