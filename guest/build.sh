#!/usr/bin/env bash
# Run from the engine directory inside the local Qembian appliance.
set -euo pipefail
ROOT="$PWD"
HERE="$(cd "$(dirname "$0")" && pwd)"
SDK="${S60SDK:-$HOME/work/S60_3rd_FP1/Epoc32}"
. "$ROOT/tools/clang/symbian-clang.sh"
OUT="$ROOT/build/n95apps"
OBJ="$OUT/obj-ifzopen"
mkdir -p "$OBJ"
# Use the same freestanding C++ startup as Qembian's other small guest tools.
src="$ROOT/src/n95apps/devagent"
sed -n '/^GLREF_C TInt Main();/,/^extern "C" void DaHandleException/p' "$src/dbset.cpp" > "$OBJ/entry.inc"
sc_cxxflags "$SDK" symbian_os_v9.2.hrh -D__EXE__
sc_cc "$OBJ/startup.o" "$src/startup.s" --target=arm-none-eabi -march=armv5t -marm -Wno-deprecated
sc_cc "$OBJ/open.o" "$HERE/open_package.cpp" "${SC_CXXFLAGS[@]}" -I"$OBJ" -O2
link="ifzopen{000a0000}[e0a70221].exe"
sc_link exe "$OBJ/open.elf" "$link" _E32Startup "$OBJ/startup.o" "$OBJ/open.o" -- euser efsrv apgrfx apparc scppnwdl drtaeabi dfpaeabi
sc_e32 "$OBJ/open.elf" "$OUT/ifzopen.exe" --targettype=EXE --linkas="$link" \
  --uid1=0x1000007a --uid2=0x00000000 --uid3=0xE0A70221 --sid=0xE0A70221 --vid=0x0 \
  --capability=None --fpu=softvfp --heap=0x1000,0x400000 --stack=0x8000
