#!/usr/bin/env bash
# Build the native emulator camera DLL using the engine's local PDK or an FP1 SDK.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
SDK="${2:-${S60SDK:-$PWD/build/epocroot/epoc32}}"
OUT="${1:-$PWD/build/studio-camera93}"
mkdir -p "$OUT"
OUT="$(cd "$OUT" && pwd)"
OBJ="$(mktemp -d "$OUT/obj.XXXXXXXX")"
trap 'rm -rf -- "$OBJ"' EXIT
DEF="$HERE/camera93.def"
LINK='ecam{000a0000}[101fb4c3].dll'
export GIT_ALLOW_PROTOCOL=file
. "$PWD/tools/clang/symbian-clang.sh"

libs=(euser fbscli ws32 gdi bitgdi efsrv scppnwdl drtaeabi dfpaeabi)
extra=()
if [[ ${3:-} == gce ]]; then
    libs+=(surfacemanager surfaceupdateclient)
    extra+=(-DIFZ_CAMERA_GCE)
elif [[ ${3:-} == rm55 ]]; then
    extra+=(-DIFZ_CAMERA_RM55)
    cat "$DEF" "$HERE/video93.def" > "$OBJ/camera93.def"
    DEF="$OBJ/camera93.def"
fi
if [[ -f $SDK/include/variant/symbian_os_v9.2.hrh ]]; then
    SC_EXCEPTIONS=1 sc_cxxflags "$SDK" symbian_os_v9.2.hrh -D__DLL__
else
    # Qembian installs the PDK headers but leaves the graphics import libraries
    # in the cached PDK archive. Only extract link metadata, never phone DLLs.
    archive="$PWD/cache/pdk4.0a/binaries_armv5_lib.7z.zip"
    imports=()
    lib="$OBJ/lib"
    mkdir "$lib"
    for name in "${libs[@]}"; do imports+=("epoc32/release/armv5/lib/$name.dso"); done
    if command -v 7z >/dev/null; then
        7z e -y -bd -o"$lib" "$archive" "${imports[@]}" >/dev/null
    else
        podman run --rm --pull=never --network=none --userns=keep-id --arch 386 \
            --ulimit nofile=4096:4096 -v "$archive:/lib.7z:ro" -v "$lib:/out" \
            localhost/qembian-legacy:squeeze-i386 7z e -y -bd -o/out /lib.7z "${imports[@]}" >/dev/null
    fi
    for i in "${!libs[@]}"; do
        libs[i]="$lib/${libs[i]}.dso"
        [[ -s ${libs[i]} ]] || sc_die "Missing PDK library: ${libs[i]}"
    done
    SC_EXCEPTIONS=1 sc_cxxflags "$SDK" Symbian_OS.hrh -D__DLL__ -DIFZ_CAMERA_PDK \
        -I"$SDK/include/platform" -Wno-single-bit-bitfield-constant-conversion -Wno-comment
fi

# Reuse Qembian's EKA2 DLL entry point, constructor support and EABI memory helpers.
ARCH=(--target=arm-none-eabi -march=armv5t -marm -mfloat-abi=soft)
sc_cc "$OBJ/startup.o" src/khr/startup.s "${ARCH[@]}" -Wno-deprecated
sc_cc "$OBJ/support.o" src/khr/support.c "${ARCH[@]}" -O2 -ffreestanding -fno-builtin -fno-pic
sc_cc "$OBJ/camera93.o" "$HERE/camera93.cpp" "${SC_CXXFLAGS[@]}" "${extra[@]}" -O2 -Wno-missing-exception-spec

# The native camera engine imports ECAM by ordinal. Keep both constructor variants.
awk 'BEGIN {print "ECAM { global:"} $2 == "@" { print $1 ";" } END {print "local: *; };"}' \
    "$DEF" > "$OBJ/ecam.vers"
sc_link dll "$OBJ/ecam.elf" "$LINK" _E32Dll --exports "$OBJ/ecam.vers" \
    "$OBJ/startup.o" "$OBJ/support.o" "$OBJ/camera93.o" -- "${libs[@]}"
sc_e32 "$OBJ/ecam.elf" "$OBJ/ecam.dll" --targettype=DLL --linkas="$LINK" \
    --uid1=0x10000079 --uid2=0x1000008d --uid3=0x101fb4c3 --sid=0x101fb4c3 \
    --vid=0x101fb657 --capability=All-TCB --fpu=softvfp \
    --definput="$DEF" --dso="$OBJ/ecam.dso"

# The newer PDK exports extra methods. Freeze the original N93 ABI in the DEF.
python3 -B tools/dso_ordinals.py "$DEF" > "$OBJ/n93.ord"
python3 -B tools/dso_ordinals.py "$OBJ/ecam.dso" > "$OBJ/built.ord"
diff -u "$OBJ/n93.ord" "$OBJ/built.ord"
mv -f "$OBJ/ecam.dll" "$OUT/ecam.dll"
echo "Built $OUT/ecam.dll"
