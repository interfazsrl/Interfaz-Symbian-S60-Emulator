#!/usr/bin/env bash
# Build the H4+ transport as a position-independent, stateless EKA2 adapter.
set -euo pipefail

scriptDirectory="$(cd "$(dirname "$0")" && pwd)"
sdkDirectory="$PWD/build/epocroot/epoc32"
outputDirectory="$(cd "$1" && pwd)"
definitionFile="$scriptDirectory/bluetooth_eka2.def"
linkName='ifzbt{000a0000}[e01fca10].dll'

export GIT_ALLOW_PROTOCOL=file
. "$PWD/tools/clang/symbian-clang.sh"

SC_EXCEPTIONS=1 sc_cxxflags "$sdkDirectory" Symbian_OS.hrh -D__DLL__ -I"$sdkDirectory/include/platform" \
    -Wno-single-bit-bitfield-constant-conversion -Wno-comment

architectureFlags=(--target=arm-none-eabi -march=armv5t -marm -mfloat-abi=soft)
sc_cc "$outputDirectory/startup.o" src/khr/startup.s "${architectureFlags[@]}" -Wno-deprecated
sc_cc "$outputDirectory/support.o" src/khr/support.c "${architectureFlags[@]}" \
    -O2 -ffreestanding -fno-builtin -fno-pic
sc_cc "$outputDirectory/uart.o" "$scriptDirectory/bluetooth_eka2.cpp" \
    "${SC_CXXFLAGS[@]}" -O2 -Wno-missing-exception-spec

awk '
    BEGIN {
        print "IFZBT { global:"
    }
    $2 == "@" {
        print $1 ";"
    }
    END {
        print "local: *; };"
    }
' "$definitionFile" > "$outputDirectory/bt.vers"

sc_link dll "$outputDirectory/bt.elf" "$linkName" _E32Dll --exports "$outputDirectory/bt.vers" \
    "$outputDirectory/startup.o" "$outputDirectory/support.o" "$outputDirectory/uart.o" \
    -- euser scppnwdl drtaeabi dfpaeabi

sc_e32 "$outputDirectory/bt.elf" "$outputDirectory/bt.dll" --targettype=DLL --linkas="$linkName" \
    --uid1=0x10000079 --uid2=0x1000008d --uid3=0xe01fca10 --sid=0xe01fca10 \
    --vid=0x101fb657 --capability=All-TCB --fpu=softvfp \
    --definput="$definitionFile" --dso="$outputDirectory/bt.dso"
