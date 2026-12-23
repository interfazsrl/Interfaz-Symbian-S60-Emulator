#!/usr/bin/env bash
# Build the H4+ transport as a position-independent, stateless EKA2 adapter.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
SDK="$PWD/build/epocroot/epoc32"
OUT="$(cd "$1" && pwd)"
DEF="$HERE/bluetooth_eka2.def"
LINK='ifzbt{000a0000}[e01fca10].dll'
export GIT_ALLOW_PROTOCOL=file
. "$PWD/tools/clang/symbian-clang.sh"
SC_EXCEPTIONS=1 sc_cxxflags "$SDK" Symbian_OS.hrh -D__DLL__ -I"$SDK/include/platform" \
    -Wno-single-bit-bitfield-constant-conversion -Wno-comment
ARCH=(--target=arm-none-eabi -march=armv5t -marm -mfloat-abi=soft)
sc_cc "$OUT/startup.o" src/khr/startup.s "${ARCH[@]}" -Wno-deprecated
sc_cc "$OUT/support.o" src/khr/support.c "${ARCH[@]}" -O2 -ffreestanding -fno-builtin -fno-pic
sc_cc "$OUT/uart.o" "$HERE/bluetooth_eka2.cpp" "${SC_CXXFLAGS[@]}" -O2 -Wno-missing-exception-spec
awk 'BEGIN {print "IFZBT { global:"} $2 == "@" { print $1 ";" } END {print "local: *; };"}' \
    "$DEF" > "$OUT/bt.vers"
sc_link dll "$OUT/bt.elf" "$LINK" _E32Dll --exports "$OUT/bt.vers" \
    "$OUT/startup.o" "$OUT/support.o" "$OUT/uart.o" -- euser scppnwdl drtaeabi dfpaeabi
sc_e32 "$OUT/bt.elf" "$OUT/bt.dll" --targettype=DLL --linkas="$LINK" \
    --uid1=0x10000079 --uid2=0x1000008d --uid3=0xe01fca10 --sid=0xe01fca10 \
    --vid=0x101fb657 --capability=All-TCB --fpu=softvfp \
    --definput="$DEF" --dso="$OUT/bt.dso"
