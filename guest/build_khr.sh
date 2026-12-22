#!/usr/bin/env bash
# Build the Symbian^3 guest graphics DLLs from the appliance's local PDK.
set -euo pipefail
if [[ $# != 2 || $1 != --device || -z $2 ]]; then
    echo "Usage: bash studio-khr.sh --device model@profile" >&2
    exit 2
fi

headers=$PWD/build/epocroot/epoc32/include
sdk=$PWD/build/studio-khr/epoc32
lib=$sdk/release/armv5/lib
archive=$PWD/cache/pdk4.0a/binaries_armv5_lib.7z.zip
mkdir -p "$lib"
exec 9>"$sdk/build.lock"
flock 9

# Only this SDK view has the case aliases expected by the Nokia SDK build.
if [[ ! -f $sdk/include/variant/symbian_os.hrh ]]; then
    cp -asf "$headers" "$sdk/"
    for name in EGL VG KHR GLES GLES2; do
        ln -sfn "$name" "$sdk/include/${name,,}"
    done
    ln -sfn Symbian_OS.hrh "$sdk/include/variant/symbian_os.hrh"
fi

# Clang needs only the import libraries. The installed legacy image has 7z.
imports=(epoc32/release/armv5/lib/{euser,ws32,fbscli,surfacemanager,libm,scppnwdl,drtaeabi}.dso)
for path in "${imports[@]}"; do
    if [[ ! -s $lib/${path##*/} ]]; then
        if command -v 7z >/dev/null; then
            7z e -y -bd -o"$lib" "$archive" "${imports[@]}"
        else
            podman run --rm --pull=never --network=none --userns=keep-id --arch 386 \
                --ulimit nofile=4096:4096 -v "$archive:/lib.7z:ro" -v "$lib:/out" \
                localhost/qembian-legacy:squeeze-i386 7z e -y -bd -o/out /lib.7z "${imports[@]}"
        fi | sed '/^Skipping /d'
        break
    fi
done

# Keep the vendor toolchain offline even if its converter needs rebuilding.
export GIT_ALLOW_PROTOCOL=file
S3SDK="$sdk" bash src/khr/build-clang.sh "$@"
