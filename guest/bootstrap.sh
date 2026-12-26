#!/usr/bin/env bash
# Runs only inside the new Debian 13 staging appliance.
set -euo pipefail

trap 'echo "Engine setup failed at bootstrap.sh line $LINENO" >&2' ERR
export DEBIAN_FRONTEND=noninteractive GIT_TERMINAL_PROMPT=0
qembianRevision=debcf0e8758983bef07d370a21ce4217b33b131b

# Only the staging appliance installs packages. Existing phones stay offline.
cloud-init status --wait
python3 -I -B - "$HOME/debian-lock.txt" <<'DEBIAN_PACKAGES'
import hashlib
import re
import subprocess
import sys
import tempfile
from pathlib import Path


LOCK_HASH = "33881833963beddfdcbf4dbeed1fbfe79a44c8b4fbad34a05c4146dfd602fd93"
SNAPSHOT = "20261222T180000Z"


def loadLock(path):
    content = path.read_bytes()
    if hashlib.sha256(content).hexdigest() != LOCK_HASH:
        raise SystemExit("Incorrect Debian package lock. Extract the full release.")
    packages = {}
    for line in content.decode("ascii").splitlines():
        if not line or line.startswith("#"):
            continue
        match = re.fullmatch(r"([a-z0-9][a-z0-9+.-]+):(amd64|all)=([0-9a-zA-Z.+:~-]+)", line)
        if not match or match[1] in packages:
            raise SystemExit("Invalid Debian package lock.")
        packages[match[1]] = (match[2], match[3])
    return packages


def missingPackages(packages):
    report = subprocess.check_output(
        ["dpkg-query", "-W", r"-f=${Status}\t${Package}:${Architecture}=${Version}\n"],
        text=True,
    )
    pending = packages.copy()
    for line in report.splitlines():
        status, _, entry = line.partition("\t")
        name, _, revision = entry.partition(":")
        architecture, _, version = revision.partition("=")
        if status.endswith(" ok installed") and pending.get(name) == (architecture, version):
            del pending[name]
    return pending


def repositories(snapshot):
    # Historical metadata has expired. Only the fixed snapshot may use old
    # metadata. Both sources require signed indices, verified packages and TLS.
    keyring = "signed-by=/usr/share/keyrings/debian-archive-keyring.gpg"
    if snapshot:
        options = f"[{keyring} check-valid-until=no]"
        base = f"https://snapshot.debian.org/archive/debian/{SNAPSHOT}/"
        security = f"https://snapshot.debian.org/archive/debian-security/{SNAPSHOT}/"
    else:
        options = f"[{keyring}]"
        base = "https://deb.debian.org/debian/"
        security = "https://deb.debian.org/debian-security/"
    return (
        f"deb {options} {base} trixie main\n"
        f"deb {options} {base} trixie-updates main\n"
        f"deb {options} {security} trixie-security main\n"
    )


def matchesLock(plan, pending):
    planned = {}
    for line in plan.splitlines():
        if line.startswith(("Remv ", "Purg ")):
            return False
        if not line.startswith("Inst "):
            continue
        match = re.match(r"Inst (\S+)(?: \[[^]]+\])? \((\S+?)(?: |\))", line)
        if not match:
            return False
        name, _, architecture = match[1].partition(":")
        if name not in pending or name in planned:
            return False
        if architecture and architecture != pending[name][0]:
            return False
        planned[name] = match[2]
    return planned == {name: version for name, (_, version) in pending.items()}


def installPackages(packages):
    pending = missingPackages(packages)
    if not pending:
        return
    # Never ask APT to change the stock image beyond this exact transaction.
    targets = [f"{name}={version}" for name, (_, version) in pending.items()]
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "engine.list"
        apt = [
            "sudo", "env", "LC_ALL=C", "DEBIAN_FRONTEND=noninteractive", "apt-get",
            "-o", "Acquire::Retries=4",
            "-o", "Acquire::Languages=none",
            "-o", f"Dir::Etc::sourcelist={source}",
            "-o", "Dir::Etc::sourceparts=-",
            "-o", "APT::Get::List-Cleanup=false",
        ]
        install = ["--no-install-recommends", "--no-remove", "-y", "install", *targets]
        for snapshot in (False, True):
            if snapshot:
                print("Trying the signed Debian snapshot for the pinned packages.", flush=True)
            source.write_text(repositories(snapshot), encoding="ascii")
            if subprocess.run([*apt, "--error-on=any", "update"]).returncode:
                continue
            preview = subprocess.run(
                [*apt, "--simulate", *install], stdout=subprocess.PIPE, text=True
            )
            if preview.returncode or not matchesLock(preview.stdout, pending):
                continue
            if subprocess.run([*apt, "--download-only", *install]).returncode:
                continue
            subprocess.run([*apt, "--no-download", *install], check=True)
            remaining = missingPackages(packages)
            if remaining:
                raise SystemExit("Wrong Debian package version for " + next(iter(remaining)))
            return
    raise SystemExit("Could not obtain the pinned Debian packages. Check setup output and retry.")


if __name__ == "__main__":
    installPackages(loadLock(Path(sys.argv[1])))
DEBIAN_PACKAGES

mkdir -p "$HOME/.config/containers" "$HOME/work"
cat > "$HOME/.config/containers/containers.conf" <<'CONFIG'
[engine]
cgroup_manager="cgroupfs"
[network]
default_rootless_network_cmd="slirp4netns"
CONFIG
if ! grep -q "^$USER:" /etc/subuid; then
    sudo usermod --add-subuids 100000-165535 "$USER"
fi
if ! grep -q "^$USER:" /etc/subgid; then
    sudo usermod --add-subgids 100000-165535 "$USER"
fi

checkoutRevision() {
    local repositoryDirectory=$1
    local repositoryUrl=$2
    local revision=$3

    if [[ ! -d $repositoryDirectory/.git ]]; then
        git init -q "$repositoryDirectory"
    fi
    if ! git -C "$repositoryDirectory" cat-file -e "$revision^{commit}" 2>/dev/null; then
        git -C "$repositoryDirectory" fetch --no-tags --depth=1 "$repositoryUrl" "$revision"
    fi
    git -C "$repositoryDirectory" checkout -q --detach "$revision"
    test "$(git -C "$repositoryDirectory" rev-parse HEAD)" = "$revision"
}

checkoutRevision "$HOME/engine" https://github.com/emgfc/qembian.git "$qembianRevision"
cd "$HOME/engine"
checkoutRevision "$HOME/work/elf2e32_next" https://github.com/fedor4ever/elf2e32_next.git \
    6a1d311f54098d2e41e43c2117bfbfe08ba00f11
mkdir -p external downloads build/logs

while read -r sourceType sourceName sourceUrl sourcePin; do
    case "$sourceType:$sourceName" in
        git:oss.FCL.sf.mw.uiaccelerator|git:symbian_tools_qemu|file:linux-*|file:Gcce*)
            continue
            ;;
        git:*)
            checkoutRevision "external/$sourceName" "$sourceUrl" "$sourcePin"
            ;;
        file:*)
            destination="downloads/$sourceName"
            mkdir -p "$(dirname "$destination")"
            if [[ -f $HOME/$sourceName ]]; then
                mv "$HOME/$sourceName" "$destination.part"
                if ! echo "$sourcePin  $destination.part" | sha256sum --check; then
                    rm -f "$destination.part"
                    echo "Replace the invalid copy of $sourceName under .local/engine-inputs before retrying." >&2
                    exit 1
                fi
                mv "$destination.part" "$destination"
                continue
            fi
            if echo "$sourcePin  $destination" | sha256sum --check --status 2>/dev/null; then
                continue
            fi
            if ! echo "$sourcePin  $destination.part" | sha256sum --check --status 2>/dev/null; then
                echo "Downloading $sourceName"
                sourceUrl=$(echo "$sourceUrl" | sed 's@^http://web\.@https://web.@')
                downloadCommand=(
                    curl -fSL --proto '=https'
                    --retry 5 --retry-all-errors --connect-timeout 45
                )
                if [[ ! -s $destination.part ]] || ! curl -fSL --proto '=https' --connect-timeout 45 \
                    -C - -o "$destination.part" "$sourceUrl"; then
                    "${downloadCommand[@]}" -o "$destination.part" "$sourceUrl"
                fi
            fi
            if ! echo "$sourcePin  $destination.part" | sha256sum --check; then
                rm -f "$destination.part"
                exit 1
            fi
            mv "$destination.part" "$destination"
            ;;
    esac
done < sources.lock

# Keep the legacy compiler offline. The rootless container uses verified archive packages.
python3 "$HOME/legacy_container.py"
git show HEAD:scripts/in-container.sh | sed '/exec .* run /s/--arch 386/& --network=none --ulimit nofile=4096:4096/' \
    > scripts/in-container.sh

git show HEAD:tools/clang/build-elf2e32.sh | sed '/pids+=(\$!)/a\
    if (( ${#pids[@]} >= 4 )); then\
        for compilerProcess in "${pids[@]}"; do\
            wait "$compilerProcess"\
        done\
        pids=()\
    fi' \
    > tools/clang/build-elf2e32.sh
# Avoid high-memory parallel link stages in the four-core appliance.
sed -e 's/--enable-lto/--disable-lto --disable-debug-info --disable-tools --disable-user --disable-guest-agent --disable-gtk --disable-sdl --disable-vnc --disable-curses --disable-capstone --extra-cflags=-O1/' \
    -e 's/^ninja /ninja -j4 /' scripts/build-qemu-modern.sh > scripts/studio-qemu.sh
sed -e 's/--disable-opengl/--disable-opengl --enable-vnc --disable-gtk --disable-debug-info --extra-cflags=-O1/' \
    -e 's/! ninja /! ninja -j4 /' scripts/build-qemu-ngage.sh > scripts/studio-eka1.sh

echo 'Building QEMU boards...'
bash scripts/studio-qemu.sh
bash scripts/studio-eka1.sh
test -x build/qemu-ngage/build/qemu-system-arm
test -x build/qemu-modern/install/bin/qemu-system-arm

echo 'Building Symbian tools and kernel...'
tools/clang/build-elf2e32.sh
# Upstream checks for the include directory, which exists partway through
# extraction. Mark completion only after both archives and all patches succeeded.
if [[ ! -f build/epocroot/.studio-ready ]]; then
    echo 'Preparing Symbian development files...'
    # --force rebuilds only the generated epocroot in this staging appliance.
    scripts/setup-epocroot.sh --force
    touch build/epocroot/.studio-ready
fi
scripts/build-hosttools.sh

echo 'Compiling the Symbian kernel...'
# Generate the executive call tables before compiling sexecpers.cpp. This
# matches tools/device.py without requiring a device or firmware at setup.
kernelDirectory=build/epocroot/sf/os/kernelhwsrv/kernel/eka/kernel
personalityMaps=()
for mapFile in personalities/*/exec.map; do
    personalityMaps+=("$(basename "$(dirname "$mapFile")")=$mapFile")
done
python3 -I tools/personality/gen_exec_map.py \
    "$kernelDirectory/execs.txt" "$kernelDirectory/execpers_map.h" "${personalityMaps[@]}"
if ! scripts/build-kernel.sh > build/logs/setup-kernel.log 2>&1; then
    tail -30 build/logs/setup-kernel.log
    exit 1
fi
for kernelBinary in _template_ekern.exe efile.exe euser_v5.dll efsrv.dll; do
    test -s "build/epocroot/epoc32/release/armv5/udeb/$kernelBinary"
done
test -x build/tools/elf2e32/elf2e32_next
python3 -c 'from PyQt6 import QtCore, QtGui'

echo 'Installing Symbian graphics and phone tools...'
python3 "$HOME/mesa_runtime.py"
python3 "$HOME/build_icons.py" --prepare
bash "$HOME/build.sh" agent
bash "$HOME/build.sh" opener
cat "$HOME/open_package.cpp" "$HOME/build.sh" | \
    sha256sum | cut -d' ' -f1 | tr -d '\n' > build/n95apps/ifzopen.version
echo 'Qembian is ready for firmware import.'
