# Third-party software

The Windows app uses [Qembian](https://github.com/emgfc/qembian/tree/debcf0e8758983bef07d370a21ce4217b33b131b).
The bundled profile definitions and firmware parser come from that revision.
See [Qembian licensing](vendor/qembian/LICENSE) for copyright and component terms.

The Windows build includes the CPython 3.13.11 embedded distribution and
libraries from [requirements-windows.txt](requirements-windows.txt).
The runtime directory contains the Python license and package notices.
Qt 6.10.2, PySide6 and Shiboken are loaded as separate, replaceable libraries.
See [LGPL 3.0](docs/licenses/LGPL-3.0.txt) and [GPL 3.0](docs/licenses/GPL-3.0.txt).
Corresponding source is available from the
[Qt source archive](https://download.qt.io/archive/qt/6.10/6.10.2/submodules/)
and [Qt for Python](https://code.qt.io/cgit/pyside/pyside-setup.git/tree/?h=v6.10.2).
To use a compatible modified library, close the app and replace the corresponding
library in the extracted runtime directory.

For the 808, `guest/mesa` in the x64 release contains unmodified Debian 12
amd64 packages for [Mesa](https://deb.debian.org/debian/pool/main/m/mesa/),
[LLVM 15](https://deb.debian.org/debian/pool/main/l/llvm-toolchain-15/) and
[XCB](https://deb.debian.org/debian/pool/main/libx/libxcb/). The linked archives
provide the corresponding sources. Each package includes its copyright and
license notices under `usr/share/doc`. Setup extracts these files into a
private directory in the engine.

The setup tool obtains additional build dependencies separately. Their upstream
licenses apply. Nokia firmware is supplied by the user. Product names and
trademarks belong to their respective owners.

The optional offline ROM patch feature uses the Open4All SnR expression
published with RomPatcher+ 2.6 by Marco Bellino (Il.Socio) and contributors
under GPL 3.0. The rule text is embedded in studio_rom_patches.py; no
RomPatcher executable or driver is bundled. Model-specific InstallServer
replacement binaries are supplied privately by the project owner in
.local/rompatcher for source builds. The Windows release packaging copies
them to assets/rompatcher, and the engine bundle checks them against pinned
SHA-256 digests before use. They are not part of the Git source tree. See
[GPL 3.0](docs/licenses/GPL-3.0.txt) and the RomPatcher+ source distribution
for the corresponding source.
