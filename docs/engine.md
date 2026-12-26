# Engine setup

**Run Setup Engine.cmd before the first launch.** If you already have an installation, follow [Updates](#updates).

1. Extract the entire x64 release to a writable folder on a local drive with at least 40 GiB free. Leave additional space for phone data. Python and the desktop libraries are included.
2. Double-click **Setup Engine.cmd**. Setup verifies the official QEMU installer and extracts QEMU 11.2.0 and its matching `qemu-img` into `.local/qemu/11.2.0`. It needs no administrator privileges and leaves system copies of QEMU alone.
3. Stay online and leave the window open until the build finishes. This can take a while. The build downloads several gigabytes and uses four virtual CPUs and 5 GiB of RAM. Optional WHPX acceleration can speed up the build.
4. Open **Interfaz Symbian S60 Emulator**. Select a phone, choose **Import ROM** and supply the matching extracted firmware files used by Nokia Phoenix. The release includes no phone ROMs.

On a new installation, setup builds [Qembian](https://github.com/emgfc/qembian/tree/debcf0e8758983bef07d370a21ce4217b33b131b) inside a Debian 13 virtual machine. It uses the package versions in `guest/debian-lock.txt` and tries a signed Debian snapshot if the live archive cannot supply them. The engine communicates with the app over local loopback port 29135. Phones start offline by default.

All phones share a sparse engine disk. The initial 128 GiB limit consumes host space as data is written. Smaller disks expand automatically on the next cold start. When less than 8 GiB remains after planned transfers, the next cold start adds 32 GiB.

If a previous version reported `size mismatch in put!`, close all emulator windows, back up your installation and update the app while keeping its `.local` folder. Reopen the emulator and allow extra time for the first start. You can keep your imported firmware and phone data. If the host drive itself is full, free space on that drive first.

Keep `.local` private. It contains installation-specific keys, the virtual machine and your phone data. Keep a backup before moving or replacing your installation. Running setup again leaves an installed engine in place.

## If a QEMU download fails

Check the host date and time, then run **Setup Engine.cmd** again. Setup requires exactly QEMU 11.2.0. It stops if it cannot verify that version.

You can supply the files in `.local/engine-inputs/` before running setup. Keep the original filenames.

- [qemu-w64-setup-20261218.exe](https://qemu.weilnetz.de/w64/2026/qemu-w64-setup-20261218.exe) contains the host emulator and disk tool.
- `7zr.exe` and `7z2606-x64.exe` provide the extraction tools.

Setup checks each file against its expected SHA-256 digest before use. A first installation still needs internet access to build the engine.

## Graphics and phone tools

Setup installs the Symbian development files and builds the phone tools automatically. On the N95 8GB, the first start builds the OpenGL ES renderer for your firmware. The same renderer handles games and animated icons with the virtual SIM on or off.

The 808 uses a private copy of Mesa that supports OpenGL ES 1.1 and newer contexts together. The x64 ZIP includes these libraries. Source installations download the same packages and verify their checksums.

Setup checks both phone engines in place. No separate Nokia SDK is needed.

Before importing, the emulator checks the release files, QEMU, disk space and the tools required by the selected phone. It recovers missing Qembian import tools from verified local copies. It preserves modified tools and reports the mismatch.

## Engine check

Open **Help > Engine check** to compare this PC with the tested configuration. **Check now** starts the installed engine without starting a phone. The checks run locally. A warning in the menu bar opens the same comparison.

- **Different** marks a version, executable or setting that differs from the reference. Some differences, such as the host OS build, are informational. Hover over a shortened SHA-256 value to see it in full.
- **Pending** means the check has not run. **Unknown** means the value could not be confirmed.
- **Failed** identifies a prerequisite that needs attention. A failed build check does not prevent an unrelated phone from running.

The host runs the Debian engine with QEMU 11.2.0. The ARM emulators inside Debian have separate version numbers. The app checks acceleration and APIC mode after the engine connects. Software emulation (TCG) can be slower than WHPX.

## Firmware imports

For Nokia E51 custom profiles, choose the product code that matches your files. RM-244 and RM-426 use different firmware. Import ROM reads a compact version such as `2003436` as `200.34.36`. If you enter the version manually, use the full number from the firmware.

For RM-244 using the N95 8GB template, the emulator retries the build with the kernel after the firmware if the two overlap. A custom profile still uses the board of its template. Compatibility depends on the model and firmware.

If an import fails, check `.local/last-error.txt` for the selected profile, firmware checksums and any error reported by the ROM composer.

## Internet in Symbian

1. Stop the phone. Open the phone menu and enable **Hardware > Internet (virtual SIM)**. This preference applies to all supported profiles.
2. Start the phone. If it shows **Offline**, briefly press **F4**, choose **General** and confirm the network prompt.
3. On S60 3rd Edition and later, wait for setup to finish. Select **Interfaz Internet** when an app asks for an access point. If an app was already showing an empty list, reopen it.
4. On older phones, open **Settings > Connection > Access points**. Create a GPRS or packet data connection named **Interfaz Internet**. Enter `internet` as the access point name, choose **Normal** authentication and leave the username and password blank. On the N70 and 6630, you can also hold **0** on the home screen for three seconds and accept the setup prompt.
   - On the 3650, 7650, N-Gage and N-Gage QD, set **Gateway IP address** to `10.0.2.2` and **Homepage** to `http://example.com/` before saving. Open **Services** and choose the connection.
   - The built-in WAP gateway on these four phones supports simple HTTP requests. It displays up to 1 KiB of page text or a small binary WML page. It does not handle HTTPS, forms, scripts or images. Other apps can use their own TCP/IP connections.
5. Try `http://example.com/` in a browser on the phone. Site compatibility depends on the app, its certificates and its TLS support. To disconnect, stop the phone and turn off **Internet (virtual SIM)**.

With the phone stopped, choose **Operator** to change the virtual SIM name across profiles. The default is **Interfaz NET**.

The virtual SIM routes mobile data through the PC. It does not require a physical SIM or Wi-Fi credentials. The connection is limited to public IPv4 destinations and virtual DNS. Phone apps may use it in the background. The access point stays in the phone settings when you turn the SIM off.

## Bluetooth

1. With the phone stopped, enable **Hardware > Bluetooth**. This option is separate for each profile and starts off.
2. Start the phone and switch on Bluetooth in Symbian. Give the phone a name. For incoming connections from another phone, set visibility to **Shown to all**.
3. Use **Send > Via Bluetooth** in Symbian and choose **Interfaz PC**. In **Bluetooth files**, select a received file and choose **Save as**. Unsaved files are kept in the current window until you discard them or exit.
4. To send a PC file to the phone, use **Bluetooth files > Send to phone**. Accept the request on the phone and check **Messaging > Inbox** or **E:\Received files** on the 808. The limit is 16 MB per file. If Object Push is unavailable, wait for the phone to finish starting its Bluetooth services and try again. The virtual PC can send to a hidden phone.
5. To connect two virtual phones, open **Bluetooth files > Open another virtual phone**. Choose a different imported profile and enable its Bluetooth controller. Once both phones have Bluetooth switched on, select the receiving phone in the sender's device search.

### Find nearby devices

Turn on Bluetooth on the host and make the other device discoverable. Start a new device search in Symbian. Each search asks the host for nearby Bluetooth Classic devices. The list includes devices seen during the search, connected Classic devices, **Interfaz PC** and visible virtual phones. Devices that use only Bluetooth Low Energy do not appear. If the search finds only virtual devices, check **Bluetooth files > Host Bluetooth settings**, put the physical device in pairing mode and search again.

The local controller supports unpaired data connections between virtual phones. File transfers use Object Push. Support varies by model and firmware. The phone cannot pair directly with a physical device or stream audio to a headset.

Bluetooth is available for testing on all 16 built-in profiles. Local file transfers have been verified on the 6600, 6630, N95 8GB and 808 PureView. Multiplayer compatibility depends on the game and has not been verified.

On the 808 PureView, a key icon means the screen is locked. Press **Ctrl+L** or **F13** to unlock it.

Pair physical devices on the host. Select a received file and choose **Forward to device** to send it through the host to a paired device supporting Object Push. Use **Receive on host** to open the host transfer wizard, save the incoming file, then choose **Send to phone**. The host retains control of the physical radio. The emulated phone does not appear as a USB or Bluetooth device in Nokia PC Suite.

## Activity log

Open **Developer Options > Activity log**. Each window keeps up to 1,500 events in memory. Use **Ctrl+F** to search and **Copy all** or **Copy selection** to copy entries.

## Offline ROM patches

On supported S60 3rd Edition and S60 5th Edition profiles, stop the phone and open **Developer Options > Offline ROM patches**. **Apply offline patches** installs the verified model-specific InstallServer replacement on the internal C: drive and composes a separate ROM variant with Open4All already applied. If the InstallServer payload is not included in that copy, Open4All can still be applied alone and InstallServer can be added later without rebuilding the ROM. **Restore original ROM** removes that replacement or restores the previous C: file and switches back to the untouched original ROM. Imported Phoenix files and the normal ROM are not modified. No antivirus, quarantine or RomPatcher driver is needed inside Symbian. The first application requires a phone that has already been started once so the original ROM and internal drive exist. The official Windows release includes the InstallServer payloads in `assets/rompatcher`; they are not part of the Git source tree. Source checkouts use the project owner's private `.local/rompatcher` folder instead.

The InstallServer assets are pinned by size and SHA-256. Selection follows the supplied S60 resources: the Symbian 9.1 binary for N73, the Symbian 9.2 binary for N93, N95, N95 8GB and E71, the Symbian 9.3/9.4 binary for E72 and 5800 XpressMusic, and the dedicated Nokia 3250 binary for 3250. Open4All is a build-time byte patch verified against the stock `efile.exe`. A missing or modified asset, an unknown model or an unmatched stock module is refused without changing the active ROM.

## Updates

**Updating to 0.3.4** requires one run of **Setup Engine.cmd** to prepare the private QEMU installation. Stay online for the download. Setup checks the existing engine in place and keeps your phones.

- **Portable update** — Stop all phones, close extra windows and choose **Help > Check for updates**. Confirm the update. If setup did not run automatically, close the emulator and run **Setup Engine.cmd** once.
- **Manual update** — Close the emulator, wait for the engine to stop and back up your installation. Extract the full Windows x64 ZIP over the application files. Keep the existing `.local` folder next to the executable. Run **Setup Engine.cmd**.

The updater verifies the archive and retries temporary connection failures once. If a check or download fails, choose **Open releases** to download the ZIP manually. Source checkouts open the release page for updates.

## Sound

Audio plays through the default host output. Check the phone profile, the volume in the Symbian app and the host volume mixer. DCT4 phones play keypad tones and supported sequences of notes sent by the phone. The 6630 and N70 audio DSP is not emulated.

On the 3650, 7650, N-Gage and N-Gage QD, open **Profiles > General > Personalise > Ringing tone**. Leave a ringtone highlighted for a moment to hear the preview. Scrolling stops playback. The emulator plays digital audio from the phone as well as Nokia Smart Messaging melodies.

To preview files separately, open **Files > Ringtones**. Select a tone from the imported firmware or choose **Open file**, then press **Play**. This player has its own volume control and plays up to 30 seconds of Nokia RNG or 45 seconds of MIDI, RIFF MIDI, PCM WAV or RTTTL. MIDI instruments in this player are synthesized on the host.

## Host camera

1. Start a supported phone and open **Camera** in Symbian. **Automatic camera access** is enabled by default. A Symbian app requesting the viewfinder starts the webcam. **Stop camera** appears in the header while it is on.
2. The emulator uses the default host webcam. To change it, open **Host camera**, stop the preview and select another device. The emulator remembers your choice. If that camera is unavailable, choose another one.
3. Use the phone controls to take photos. On N95 and N95 8GB, you can also open **Host camera** and click **Phone shutter**. **Save to host** saves a local JPEG and stops the preview.
4. Close the native viewfinder to release the webcam automatically, or click **Stop camera**. Disable **Automatic camera access** in the menu to use only manual sharing through **Host camera > Connect to phone**.

On the N93, select **Landscape** for a horizontal viewfinder. Use **Options** to switch between image and video modes. Press the center key to take a photo or start recording. Choose **Stop** to save a clip. You can reopen Camera in either mode.

The N93 recorder saves silent 640 × 480 Motion JPEG clips in an MP4 container using the filename supplied by the phone, which may end in `.3gp`. It does not use the microphone. The MMS size limit can shorten a clip and reduce its frame rate. The remaining time on the phone is an estimate. If the phone cannot play the clip, copy it to a PC and use a player with Motion JPEG support.

The emulator builds a camera adapter locally and uses a separate boot image. Your imported firmware files stay unchanged. Preview and still capture support vary by model and firmware. On N95 models the viewfinder can stay black after taking a photo. Close Camera and open it again if that happens.

## Delete one virtual phone

Stop the phone and choose **Files > Delete virtual phone**. Check the model, product code and firmware version before you confirm. This permanently deletes the selected instance, including apps, internal storage, virtual memory cards of all sizes and snapshots. Other firmware versions, phone profiles, skins and the original Phoenix files stay in place.

Use **Import ROM** to start over. To restore the supplied artwork and key regions, select a view and choose **Skin > Restore default**. Export your custom skin first if you want to keep a separate copy.

## Troubleshooting

- For startup issues, open the emulator and run `docs/support/Startup report.cmd`. Select a phone if prompted. The report is saved beside the executable.
- Under **Resources > RAM**, use **Default** for the Nokia N93 (128 MB) or N95 8GB (168 MB) if a custom value causes startup problems. Oversized settings from older versions now use the default automatically.

- Run `& ".\Setup Engine.cmd" --check` in PowerShell to check the host requirements without starting the engine.
- If the private QEMU installation is incomplete, close the emulator and run **Setup Engine.cmd**. Both `qemu-img.exe` and `qemu-system-x86_64.exe` must come from the verified release.
- If setup stops, check the last error in its window. For startup failures, check `vm.log` and `serial.log` under `.local/engine-setup/` during setup or `.local/vm/` after installation. Close any running emulator before retrying.
- Setup depends on public software archives. If an archive is unavailable, you can supply your own matching copy of `PDK_4_0a.zip` or `arm-2009q3-63-arm-none-symbianelf-i686-pc-linux-gnu.tar.bz2` in `.local/engine-inputs/` and rerun setup. The files must match the checksums in [Qembian's sources.lock](https://github.com/emgfc/qembian/blob/debcf0e8758983bef07d370a21ce4217b33b131b/sources.lock).

## From source

Use 64-bit Python 3.13 in a virtual environment. Install dependencies with `python -m pip install --require-hashes -r requirements-windows.txt`. Run `python -X utf8 setup_engine.py` once, then `python app.py`.
