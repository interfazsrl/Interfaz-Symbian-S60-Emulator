# Engine setup on Windows

**Run Setup Engine.cmd before opening the emulator for the first time.**

1. Extract the entire Windows x64 release to a writable folder on a local drive with at least 40 GiB free. Leave additional space for phone data. Python and the desktop libraries are included.
2. Double-click **Setup Engine.cmd**. Setup reuses an existing QEMU installation. If QEMU is missing, it downloads [QEMU for Windows x64](https://qemu.weilnetz.de/w64/), verifies the installer and starts it. Approve the Windows installation prompt for QEMU.
3. Stay online and leave the window open until the build finishes. This can take a while. The build downloads several gigabytes and uses four virtual CPUs and 5 GiB of RAM. Windows Hypervisor Platform is optional and can speed up the build.
4. Open **Interfaz Symbian S60 Emulator**. Select a phone, choose **Import ROM** and supply the matching extracted firmware files used by Nokia Phoenix. The release includes no phone ROMs.

The installer builds [Qembian](https://github.com/emgfc/qembian/tree/debcf0e8758983bef07d370a21ce4217b33b131b) inside a new Debian 13 virtual machine. Only this initial build needs Internet access. The engine disk grows as needed up to 64 GiB. Normal sessions run offline and communicate with the app over the local loopback port 29135.

Keep `.local` private. It contains installation-specific keys, the virtual machine and your phone data. Keep a backup before moving or replacing your installation. Running setup again leaves an installed engine in place.

## Optional S60 SDK

For N95 8GB animated icons and live package installation, use your own S60 3rd Edition FP1 SDK. Close the emulator and run this command in PowerShell from the application folder. Replace the example path with the SDK's `Epoc32` folder.

```powershell
& ".\Setup Engine.cmd" --sdk ".\S60_3rd_FP1\Epoc32"
```

The installer copies the headers and ARM import libraries into the offline engine and checks them by building the device helper. It leaves an existing SDK intact.

## PC camera

1. Start a 3650, 7650, 6600, 6630, N70 or N93. Open **PC camera** from the emulator menu.
2. Select your built-in or USB camera and click **Start preview**. Click **Use camera in Symbian** to share it with the running phone.
3. Keep the preview open and launch **Camera** on the phone. You can move the preview window and continue to click the phone.
4. Click **Stop sharing** to disconnect the phone. **Stop preview** or closing the window also turns off the PC camera.

On the N93, use **Landscape** for the horizontal viewfinder and press the center key for a still photo. The emulator builds a camera adapter locally and uses a separate boot image. Your imported files stay unchanged. Video recording and audio playback are unavailable.

## Troubleshooting

- Run `& ".\Setup Engine.cmd" --check` in PowerShell to check the host requirements without starting the engine.
- If an existing QEMU installation is incomplete, repair it using the [Windows installer](https://www.qemu.org/download/#windows) and rerun setup. Both `qemu-img.exe` and `qemu-system-x86_64.exe` are required.
- If setup stops, check the last error in its window. For startup failures, check `vm.log` and `serial.log` under `.local/engine-setup/` during setup or `.local/vm/` after installation. Close any running emulator before retrying.
- Setup depends on public software archives. If an archive is unavailable, you can supply your own matching copy of `PDK_4_0a.zip` or `arm-2009q3-63-arm-none-symbianelf-i686-pc-linux-gnu.tar.bz2` in `.local/engine-inputs/` and rerun setup. The files must match the checksums in [Qembian's sources.lock](https://github.com/emgfc/qembian/blob/debcf0e8758983bef07d370a21ce4217b33b131b/sources.lock).

## From source

Use 64-bit Python 3.13 in a virtual environment. Install dependencies with `python -m pip install --require-hashes -r requirements-windows.txt`. Run `python -X utf8 setup_engine.py` once, then `python app.py`.
