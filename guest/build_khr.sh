#!/usr/bin/env bash
# Build the Symbian^3 guest graphics DLLs from the appliance's local PDK.
set -euo pipefail

if [[ $# != 2 || $1 != --device || -z $2 ]]; then
    echo "Usage: bash studio-khr.sh --device model@profile" >&2
    exit 2
fi

headerDirectory=$PWD/build/epocroot/epoc32/include
sdkDirectory=$PWD/build/studio-khr/epoc32
libraryDirectory=$sdkDirectory/release/armv5/lib
libraryArchive=$PWD/cache/pdk4.0a/binaries_armv5_lib.7z.zip
mkdir -p "$libraryDirectory"
exec 9>"$sdkDirectory/build.lock"
flock 9

# Only this SDK view has the case aliases expected by the Nokia SDK build.
if [[ ! -f $sdkDirectory/include/variant/symbian_os.hrh ]]; then
    cp -asf "$headerDirectory" "$sdkDirectory/"
    for headerName in EGL VG KHR GLES GLES2; do
        ln -sfn "$headerName" "$sdkDirectory/include/${headerName,,}"
    done
    ln -sfn Symbian_OS.hrh "$sdkDirectory/include/variant/symbian_os.hrh"
fi

# Clang needs only the import libraries. The installed legacy image has 7z.
archiveEntries=(epoc32/release/armv5/lib/{euser,ws32,fbscli,surfacemanager,libm,scppnwdl,drtaeabi}.dso)
for archiveEntry in "${archiveEntries[@]}"; do
    if [[ ! -s $libraryDirectory/${archiveEntry##*/} ]]; then
        if command -v 7z >/dev/null; then
            7z e -y -bd -o"$libraryDirectory" "$libraryArchive" "${archiveEntries[@]}"
        else
            podman run --rm --pull=never --network=none --userns=keep-id --arch 386 \
                --ulimit nofile=4096:4096 \
                -v "$libraryArchive:/lib.7z:ro" -v "$libraryDirectory:/out" \
                localhost/qembian-legacy:squeeze-i386 \
                7z e -y -bd -o/out /lib.7z "${archiveEntries[@]}"
        fi | sed '/^Skipping /d'
        break
    fi
done

# Keep the vendor toolchain offline even if its converter needs rebuilding.
export GIT_ALLOW_PROTOCOL=file
S3SDK="$sdkDirectory" bash src/khr/build-clang.sh "$@"
