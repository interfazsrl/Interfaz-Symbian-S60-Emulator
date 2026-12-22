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

The setup tool obtains additional build dependencies separately. Their upstream
licenses apply. Nokia firmware is supplied by the user. Product names and
trademarks belong to their respective owners.
