#!/usr/bin/env bash
# Build the helpers used at phone startup inside the offline engine.
set -euo pipefail
export GIT_ALLOW_PROTOCOL=file
ROOT="$PWD"
HERE="$(cd "$(dirname "$0")" && pwd)"
SDK="${S60SDK:-$HOME/work/S60_3rd_FP1/Epoc32}"
. "$ROOT/tools/clang/symbian-clang.sh"
OUT="$ROOT/build/n95apps"
mkdir -p "$OUT"
OBJ="$(mktemp -d "$OUT/obj-ifz.XXXXXXXX")"
trap 'rm -rf -- "$OBJ"' EXIT
src="$ROOT/src/n95apps/devagent"
mode=${1:-opener}
libs=(euser efsrv apgrfx apparc scppnwdl drtaeabi dfpaeabi)
case "$mode" in
    agent) libs+=(ws32 avkon viewcli) ;;
    gravity) libs+=(centralrepository); SC_EXCEPTIONS=1 ;;
    opener|probe|fileops) ;;
    *) sc_die "Unknown phone helper: $mode" ;;
esac

# Use the engine's own toolchain on every installation. Keep compatibility
# with earlier appliances that only have the older headers.
if [[ ! -s $ROOT/cache/pdk4.0a/binaries_armv5_lib.7z.zip || ! -s $ROOT/build/epocroot/epoc32/include/e32base.h ]] &&
   [[ -f $SDK/include/variant/symbian_os_v9.2.hrh && -f $SDK/include/e32base.h ]]; then
    sc_cxxflags "$SDK" symbian_os_v9.2.hrh -D__EXE__ -I"$OBJ"
else
    SDK="$ROOT/build/epocroot/epoc32"
    archive="$ROOT/cache/pdk4.0a/binaries_armv5_lib.7z.zip"
    [[ -s $archive && -s $SDK/include/e32base.h ]] || sc_die "Missing Symbian PDK headers or import archive in the engine."
    imports=()
    for name in "${libs[@]}"; do imports+=("epoc32/release/armv5/lib/$name.dso"); done
    mkdir "$OBJ/lib"
    if command -v 7z >/dev/null; then
        7z e -y -bd -o"$OBJ/lib" "$archive" "${imports[@]}" >/dev/null
    else
        podman run --rm --pull=never --network=none --userns=keep-id --arch 386 \
            --ulimit nofile=4096:4096 -v "$archive:/lib.7z:ro" -v "$OBJ/lib:/out" \
            localhost/qembian-legacy:squeeze-i386 7z e -y -bd -o/out /lib.7z "${imports[@]}" >/dev/null
    fi
    for i in "${!libs[@]}"; do
        libs[i]="$OBJ/lib/${libs[i]}.dso"
        [[ -s ${libs[i]} ]] || sc_die "Missing PDK library: ${libs[i]}"
    done
    sc_cxxflags "$SDK" Symbian_OS.hrh -D__EXE__ -I"$OBJ" \
        -I"$SDK/include/platform" -I"$SDK/include/mw" -I"$SDK/include/platform/mw" \
        -I"$SDK/include/app" -I"$SDK/include/platform/app" -fms-extensions \
        -Wno-microsoft-extra-qualification -Wno-comment -Wno-missing-exception-spec
fi

build_helper() {
    local name=$1 source=$2 uid=$3
    shift 3
    sc_exe "$name" "$source" "$src/startup.s" "$OBJ" "$OBJ" "$uid" \
        --heap 0x1000,0x400000 --stack 0x8000 "$@" -- "${libs[@]}"
}
if [[ $mode == agent ]]; then
    # Match Qembian's agent identities. sydb --install needs these three tools.
    view_flags=()
    if [[ -f $SDK/include/platform/mw/viewclipartner.h ]]; then
        view_flags=(--cflag -include --cflag viewclipartner.h)
    fi
    build_helper devagent "$src/devagent.cpp" 0xe0001db7 --caps All-TCB "${view_flags[@]}"
    # S60 3rd Edition uses the inherited session close. The PDK's newer
    # RFs::Close imports EFSrv ordinal 390, absent on Symbian 9.1.
    sed 's/fs\.Close();/fs.RSessionBase::Close();/' "$src/dafs.cpp" > "$OBJ/dafs.cpp"
    build_helper dafs "$OBJ/dafs.cpp" 0xe0001db8 --caps All
    build_helper boothook "$src/boothook.cpp" 0xe0001db9 --sid 0x10272c04 --caps All-TCB
else
    sed -n '/^GLREF_C TInt Main();/,/^extern "C" void DaHandleException/p' "$src/dbset.cpp" > "$OBJ/entry.inc"
    if [[ $mode == probe ]]; then
        build_helper ifzstats "$HERE/resource_probe.cpp" 0xe0a70223
    elif [[ $mode == gravity ]]; then
        build_helper ifzgravity "$HERE/gravity.cpp" 0xe0a70224 --caps ReadDeviceData
    elif [[ $mode == fileops ]]; then
        build_helper ifzfiles "$HERE/file_ops.cpp" 0xe0a70226 --caps ReadUserData+WriteUserData
    else
        build_helper ifzopen "$HERE/open_package.cpp" 0xe0a70221
    fi
fi
# Only publish finished binaries. Multiple phones may start at the same time.
mv -f "$OBJ"/*.exe "$OUT/"
