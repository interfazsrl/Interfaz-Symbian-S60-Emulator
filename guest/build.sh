#!/usr/bin/env bash
# Build the helpers used at phone startup inside the offline engine.
set -euo pipefail

export GIT_ALLOW_PROTOCOL=file

engineDirectory="$PWD"
scriptDirectory="$(cd "$(dirname "$0")" && pwd)"
sdkDirectory="${S60SDK:-$HOME/work/S60_3rd_FP1/Epoc32}"
. "$engineDirectory/tools/clang/symbian-clang.sh"

outputDirectory="$engineDirectory/build/n95apps"
mkdir -p "$outputDirectory"
objectDirectory="$(mktemp -d "$outputDirectory/obj-ifz.XXXXXXXX")"
trap 'rm -rf -- "$objectDirectory"' EXIT

agentSourceDirectory="$engineDirectory/src/n95apps/devagent"

helperType=${1:-opener}
linkLibraries=(euser efsrv apgrfx apparc scppnwdl drtaeabi dfpaeabi)
case "$helperType" in
    agent)
        linkLibraries+=(ws32 avkon viewcli)
        ;;
    gravity)
        linkLibraries+=(centralrepository)
        SC_EXCEPTIONS=1
        ;;
    opener|probe|fileops)
        ;;
    *)
        sc_die "Unknown phone helper: $helperType"
        ;;
esac

# Use the engine's own toolchain on every installation. Keep compatibility
# with earlier appliances that only have the older headers.
libraryArchive="$engineDirectory/cache/pdk4.0a/binaries_armv5_lib.7z.zip"
pdkDirectory="$engineDirectory/build/epocroot/epoc32"
if [[ ! -s $libraryArchive || ! -s $pdkDirectory/include/e32base.h ]] &&
    [[ -f $sdkDirectory/include/variant/symbian_os_v9.2.hrh && -f $sdkDirectory/include/e32base.h ]]; then
    sc_cxxflags "$sdkDirectory" symbian_os_v9.2.hrh -D__EXE__ -I"$objectDirectory"
else
    sdkDirectory="$pdkDirectory"
    if [[ ! -s $libraryArchive || ! -s $sdkDirectory/include/e32base.h ]]; then
        sc_die "Missing Symbian PDK headers or import archive in the engine."
    fi

    archiveEntries=()
    for libraryName in "${linkLibraries[@]}"; do
        archiveEntries+=("epoc32/release/armv5/lib/$libraryName.dso")
    done

    mkdir "$objectDirectory/lib"
    if command -v 7z >/dev/null; then
        7z e -y -bd -o"$objectDirectory/lib" "$libraryArchive" "${archiveEntries[@]}" >/dev/null
    else
        podman run --rm --pull=never --network=none --userns=keep-id --arch 386 \
            --ulimit nofile=4096:4096 \
            -v "$libraryArchive:/lib.7z:ro" -v "$objectDirectory/lib:/out" \
            localhost/qembian-legacy:squeeze-i386 \
            7z e -y -bd -o/out /lib.7z "${archiveEntries[@]}" >/dev/null
    fi

    for libraryIndex in "${!linkLibraries[@]}"; do
        linkLibraries[libraryIndex]="$objectDirectory/lib/${linkLibraries[libraryIndex]}.dso"
        if [[ ! -s ${linkLibraries[libraryIndex]} ]]; then
            sc_die "Missing PDK library: ${linkLibraries[libraryIndex]}"
        fi
    done

    sc_cxxflags "$sdkDirectory" Symbian_OS.hrh -D__EXE__ -I"$objectDirectory" \
        -I"$sdkDirectory/include/platform" -I"$sdkDirectory/include/mw" \
        -I"$sdkDirectory/include/platform/mw" \
        -I"$sdkDirectory/include/app" -I"$sdkDirectory/include/platform/app" -fms-extensions \
        -Wno-microsoft-extra-qualification -Wno-comment -Wno-missing-exception-spec
fi

buildPhoneHelper() {
    local executableName=$1
    local sourceFile=$2
    local executableUid=$3
    shift 3

    sc_exe "$executableName" "$sourceFile" "$agentSourceDirectory/startup.s" \
        "$objectDirectory" "$objectDirectory" "$executableUid" \
        --heap 0x1000,0x400000 --stack 0x8000 "$@" -- "${linkLibraries[@]}"
}

if [[ $helperType == agent ]]; then
    # Match Qembian's agent identities. sydb --install needs these three tools.
    viewHeaderFlags=()
    if [[ -f $sdkDirectory/include/platform/mw/viewclipartner.h ]]; then
        viewHeaderFlags=(--cflag -include --cflag viewclipartner.h)
    fi
    buildPhoneHelper devagent "$agentSourceDirectory/devagent.cpp" 0xe0001db7 \
        --caps All-TCB "${viewHeaderFlags[@]}"

    # S60 3rd Edition uses the inherited session close. The PDK's newer
    # RFs::Close imports EFSrv ordinal 390, absent on Symbian 9.1.
    sed 's/fs\.Close();/fs.RSessionBase::Close();/' "$agentSourceDirectory/dafs.cpp" > "$objectDirectory/dafs.cpp"
    buildPhoneHelper dafs "$objectDirectory/dafs.cpp" 0xe0001db8 --caps All
    buildPhoneHelper boothook "$agentSourceDirectory/boothook.cpp" 0xe0001db9 \
        --sid 0x10272c04 --caps All-TCB
else
    sed -n '/^GLREF_C TInt Main();/,/^extern "C" void DaHandleException/p' \
        "$agentSourceDirectory/dbset.cpp" > "$objectDirectory/entry.inc"

    if [[ $helperType == probe ]]; then
        buildPhoneHelper ifzstats "$scriptDirectory/resource_probe.cpp" 0xe0a70223
    elif [[ $helperType == gravity ]]; then
        buildPhoneHelper ifzgravity "$scriptDirectory/gravity.cpp" 0xe0a70224 --caps ReadDeviceData
    elif [[ $helperType == fileops ]]; then
        buildPhoneHelper ifzfiles "$scriptDirectory/file_ops.cpp" 0xe0a70226 \
            --caps ReadUserData+WriteUserData
    else
        buildPhoneHelper ifzopen "$scriptDirectory/open_package.cpp" 0xe0a70221
    fi
fi

# Only publish finished binaries. Multiple phones may start at the same time.
mv -f "$objectDirectory"/*.exe "$outputDirectory/"
