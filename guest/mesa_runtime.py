"""Private Mesa runtime for the 808's shared OpenGL ES 3 and 1.1 contexts."""

import hashlib
import os
import subprocess
import tempfile
from pathlib import Path

# SHA-256 values from the signed Debian 12 amd64 package index. Trixie's
# Mesa lacks ES 1.1 even when the GLVND libgles1 client library is present.
PACKAGES = {
    "m/mesa/libegl-mesa0_22.3.6-1+deb12u2_amd64.deb": "731a406af777d0606dc932da21c2214f189069caa437b8bb4063c328bab840ca",
    "m/mesa/libgbm1_22.3.6-1+deb12u2_amd64.deb": "4323840f2b7b3e108990848529125d99c0956ae5a854c1e0568ed08c8faeaa2e",
    "m/mesa/libglapi-mesa_22.3.6-1+deb12u2_amd64.deb": "2db5b13a6b7f4042f9a417ad7fa4338b6c47528dc64d7f89cfd5e53d07d76bc4",
    "m/mesa/libgl1-mesa-dri_22.3.6-1+deb12u2_amd64.deb": "350e4263aaacd521f6f757951262b57c003930edaf0419508f2c5675317577fe",
    "l/llvm-toolchain-15/libllvm15_15.0.6-4+b1_amd64.deb": "9f0751109ba89e65b1313a4f3e34a29977a0db6fa30ed475e2c6bd555fa9e866",
    "libx/libxcb/libxcb-dri2-0_1.15-1_amd64.deb": "ef4959aa9e09a0d38d1de432e747585129d5d2dc1d84c8b6b3d2ffc3708b5805",
}
VERSION = hashlib.sha256("".join(PACKAGES.values()).encode()).hexdigest()[:16]
DEST = Path("build/studio-mesa") / VERSION
LIB = Path("usr/lib/x86_64-linux-gnu")


def verify(path, expected):
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
            raise RuntimeError(f"Graphics package checksum mismatch: {path.name}")


def libraries(folder):
    lib = (folder / LIB).resolve()
    return dict(LD_LIBRARY_PATH=str(lib), LIBGL_DRIVERS_PATH=str(lib / "dri"))


def install():
    """Unpack into an isolated directory and test it before first use."""
    import fcntl

    DEST.parent.mkdir(parents=True, exist_ok=True)
    with (DEST.parent / "install.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if (DEST / ".ready").is_file():
            return
        with tempfile.TemporaryDirectory(dir=DEST.parent) as temp:
            stage = Path(temp)
            for entry, digest in PACKAGES.items():
                package = Path.home() / Path(entry).name
                verify(package, digest)
                subprocess.run(
                    ["dpkg-deb", "-x", package, stage], check=True, stdout=subprocess.DEVNULL
                )
            test = stage / "mesa-check"
            subprocess.run(
                [
                    "cc",
                    Path(__file__).with_name("mesa_check.c"),
                    "-o",
                    test,
                    "-lEGL",
                    "-lGLESv1_CM",
                ],
                check=True,
                stdout=subprocess.DEVNULL,
            )
            # The live bridge reserves stdout for its binary frame stream.
            subprocess.run(
                [test],
                env=dict(os.environ, **libraries(stage)),
                check=True,
                stdout=subprocess.DEVNULL,
                timeout=30,
            )
            (stage / ".ready").touch()
            stage.rename(DEST)


def startCommand(command):
    install()
    return ["env", *(f"{key}={value}" for key, value in libraries(DEST).items()), *command]


if __name__ == "__main__":
    install()
