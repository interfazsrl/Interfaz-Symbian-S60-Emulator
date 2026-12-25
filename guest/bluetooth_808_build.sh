#!/usr/bin/env bash
# Build Qembian's original hbbt transport against the emulator's offline PDK.
# No SDK installation or writes to the selected phone's source firmware.
set -euo pipefail

outputDirectory="$(realpath "$1")"
bluetoothSourceDirectory="$PWD/src/adaptation/hbbt"
sdkDirectory="$PWD/build/epocroot/epoc32"
libraryArchive="$PWD/cache/pdk4.0a/binaries_armv5_lib.7z.zip"
. "$PWD/tools/clang/symbian-clang.sh"

mkdir -p "$outputDirectory/lib"
linkLibraries=(euser ecom scppnwdl drtaeabi dfpaeabi)
archiveEntries=()
for libraryName in "${linkLibraries[@]}"; do
    archiveEntries+=("epoc32/release/armv5/lib/$libraryName.dso")
done

if command -v 7z >/dev/null; then
    7z e -y -bd -o"$outputDirectory/lib" "$libraryArchive" "${archiveEntries[@]}" >/dev/null
else
    podman run --rm --pull=never --network=none --userns=keep-id --arch 386 \
        --ulimit nofile=4096:4096 \
        -v "$libraryArchive:/lib.7z:ro" -v "$outputDirectory/lib:/out" \
        localhost/qembian-legacy:squeeze-i386 \
        7z e -y -bd -o/out /lib.7z "${archiveEntries[@]}" >/dev/null
fi

for libraryIndex in "${!linkLibraries[@]}"; do
    linkLibraries[libraryIndex]="$outputDirectory/lib/${linkLibraries[libraryIndex]}.dso"
    if [[ ! -s ${linkLibraries[libraryIndex]} ]]; then
        sc_die "Missing PDK library: ${linkLibraries[libraryIndex]}"
    fi
done

sc_def_dso "$bluetoothSourceDirectory/imports/hctl_base.def" \
    'hctl_base{000a0000}[102056ba].dll' "$outputDirectory/lib/hctl_base.dso"
linkLibraries+=("$outputDirectory/lib/hctl_base.dso")

SC_EXCEPTIONS=1 sc_cxxflags "$sdkDirectory" Symbian_OS.hrh -D__DLL__ \
    -I"$bluetoothSourceDirectory/inc" -I"$PWD/src/standins/hostbridge" -I"$PWD/src/recovered/_shared/inc" \
    -I"$sdkDirectory/include/platform" -Wno-single-bit-bitfield-constant-conversion -Wno-comment

architectureFlags=(--target=arm-none-eabi -march=armv5t -marm -mfloat-abi=soft)
sc_cc "$outputDirectory/startup.o" src/khr/startup.s "${architectureFlags[@]}" -Wno-deprecated
sc_cc "$outputDirectory/support.o" src/khr/support.c "${architectureFlags[@]}" \
    -O2 -ffreestanding -fno-builtin -fno-pic
sc_cc "$outputDirectory/hbhctl.o" "$bluetoothSourceDirectory/src/hbhctl.cpp" \
    "${SC_CXXFLAGS[@]}" -O2 -Wno-missing-exception-spec

echo 'HBBT { global: _Z24ImplementationGroupProxyRi; local: *; };' > "$outputDirectory/plugin.vers"
linkName='h4plushciv2_hctl{000a0000}[2001cb65].dll'
sc_link dll "$outputDirectory/hbbt.elf" "$linkName" _E32Dll --exports "$outputDirectory/plugin.vers" \
    "$outputDirectory/startup.o" "$outputDirectory/support.o" "$outputDirectory/hbhctl.o" \
    -- "${linkLibraries[@]}"

sc_e32 "$outputDirectory/hbbt.elf" "$outputDirectory/h4plushciv2_hctl.dll" --targettype=PLUGIN --linkas="$linkName" \
    --uid1=0x10000079 --uid2=0x10009D8D --uid3=0x2001cb65 --sid=0x2001cb65 --vid=0x0 \
    --capability=All-TCB-MultimediaDD-DRM-DiskAdmin-AllFiles-SwEvent-Location-SurroundingsDD-UserEnvironment \
    --fpu=softvfp --definput="$bluetoothSourceDirectory/hbbt.def" --dso="$outputDirectory/hbbt.dso"
