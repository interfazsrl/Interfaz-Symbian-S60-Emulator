#!/usr/bin/env bash
# Build Qembian's original hbbt transport against the emulator's offline PDK.
# No SDK installation or writes to the selected phone's source firmware.
set -euo pipefail
out="$(realpath "$1")"
src="$PWD/src/adaptation/hbbt"
sdk="$PWD/build/epocroot/epoc32"
archive="$PWD/cache/pdk4.0a/binaries_armv5_lib.7z.zip"
. "$PWD/tools/clang/symbian-clang.sh"
mkdir -p "$out/lib"
libs=(euser ecom scppnwdl drtaeabi dfpaeabi)
imports=()
for name in "${libs[@]}"; do imports+=("epoc32/release/armv5/lib/$name.dso"); done
if command -v 7z >/dev/null; then
    7z e -y -bd -o"$out/lib" "$archive" "${imports[@]}" >/dev/null
else
    podman run --rm --pull=never --network=none --userns=keep-id --arch 386 \
        --ulimit nofile=4096:4096 -v "$archive:/lib.7z:ro" -v "$out/lib:/out" \
        localhost/qembian-legacy:squeeze-i386 7z e -y -bd -o/out /lib.7z "${imports[@]}" >/dev/null
fi
for i in "${!libs[@]}"; do
    libs[i]="$out/lib/${libs[i]}.dso"
    test -s "${libs[i]}" || sc_die "Missing PDK library: ${libs[i]}"
done
sc_def_dso "$src/imports/hctl_base.def" 'hctl_base{000a0000}[102056ba].dll' "$out/lib/hctl_base.dso"
libs+=("$out/lib/hctl_base.dso")
SC_EXCEPTIONS=1 sc_cxxflags "$sdk" Symbian_OS.hrh -D__DLL__ \
    -I"$src/inc" -I"$PWD/src/standins/hostbridge" -I"$PWD/src/recovered/_shared/inc" \
    -I"$sdk/include/platform" -Wno-single-bit-bitfield-constant-conversion -Wno-comment
arch=(--target=arm-none-eabi -march=armv5t -marm -mfloat-abi=soft)
sc_cc "$out/startup.o" src/khr/startup.s "${arch[@]}" -Wno-deprecated
sc_cc "$out/support.o" src/khr/support.c "${arch[@]}" -O2 -ffreestanding -fno-builtin -fno-pic
sc_cc "$out/hbhctl.o" "$src/src/hbhctl.cpp" "${SC_CXXFLAGS[@]}" -O2 -Wno-missing-exception-spec
echo 'HBBT { global: _Z24ImplementationGroupProxyRi; local: *; };' > "$out/plugin.vers"
link='h4plushciv2_hctl{000a0000}[2001cb65].dll'
sc_link dll "$out/hbbt.elf" "$link" _E32Dll --exports "$out/plugin.vers" \
    "$out/startup.o" "$out/support.o" "$out/hbhctl.o" -- "${libs[@]}"
sc_e32 "$out/hbbt.elf" "$out/h4plushciv2_hctl.dll" --targettype=PLUGIN --linkas="$link" \
    --uid1=0x10000079 --uid2=0x10009D8D --uid3=0x2001cb65 --sid=0x2001cb65 --vid=0x0 \
    --capability=All-TCB-MultimediaDD-DRM-DiskAdmin-AllFiles-SwEvent-Location-SurroundingsDD-UserEnvironment \
    --fpu=softvfp --definput="$src/hbbt.def" --dso="$out/hbbt.dso"
