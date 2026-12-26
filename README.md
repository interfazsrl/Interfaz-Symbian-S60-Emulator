# Interfaz Symbian S60 Emulator

<table width="100%">
  <tr>
    <td><strong>AI DISCLAIMER: The development of this project was partially assisted by the AI. Please do not remove the notice if you fork this project</strong></td>
  </tr>
</table>

Run Symbian S60 on Windows with [Qembian](https://github.com/emgfc/qembian). Choose from 16 phone profiles or create your own.

[Download for Windows x64](https://github.com/interfazsrl/Interfaz-Symbian-S60-Emulator/releases/latest) | [Engine setup](docs/engine.md)

1. **Download the release ending in `-win-x64.zip`, extract it and run `Setup Engine.cmd`.** Setup prepares a private copy of QEMU 11.2.0 and builds the engine. Stay online until setup finishes. Allow at least 40 GiB of free space.
2. Download the matching Nokia firmware files used for flashing with Phoenix. ROMs are not included.
3. Open **Interfaz Symbian S60 Emulator**, select a phone and choose **Import ROM** from the menu. Select the extracted files, confirm the import and click **Start**.

**Updating to 0.3.4?** Use **Help > Check for updates** or follow the [manual update steps](docs/engine.md#updates). Keep `.local` and run **Setup Engine.cmd** once if the updater has not already run it. Setup keeps your engine and phone data.

Open **Help > Engine check** to compare your installation with the tested configuration.

For a source checkout, follow [From source](docs/engine.md#from-source).

Use **Add profile** below the phone list to enter a name and product code. Choose a similar phone to reuse its controls and firmware file mapping. Compatibility varies by model and firmware.

Open **Resources** to monitor the phone, adjust performance or simulate motion. On the N95 and N95 8GB, set **Rotate screen** to **Automatic** in Symbian and choose **Sensors > Follow phone** in the emulator.

Use **Files** to transfer files or install a package on multiple phones. Open **Game Profiler**, **Session Recorder** or **Developer Options** to test your app. On supported S60 3rd Edition and S60 5th Edition profiles, **Developer Options > Offline ROM patches** can install the verified InstallServer replacement on C: and apply Open4All to a separate ROM variant while the phone is stopped, with a one-click return to the original state.

Select a 3650, 7650, N-Gage or N-Gage QD and open **Files > Ringtones** to preview melodies from your imported firmware or a local file.

Internet and Bluetooth are off by default. On supported phones, Symbian apps can start the host webcam automatically. Turn off **Hardware > Automatic camera access** to share it manually.

## Screenshots

<p>
  <img src="docs/gallery/ngage-notes.jpg" alt="N-Gage Notes" width="49%">
  <img src="docs/gallery/n93-landscape.jpg" alt="N93 in landscape mode" width="49%">
  <img src="docs/gallery/808-pureview.jpg" alt="808 PureView menu" width="49%">
  <img src="docs/gallery/6600-storage.jpg" alt="6600 memory card settings" width="49%">
  <img src="docs/gallery/7650.jpg" alt="7650 firmware version" width="49%">
  <img src="docs/gallery/e71.jpg" alt="E71 menu" width="49%">
  <img src="docs/gallery/5800-landscape.jpg" alt="5800 XpressMusic in landscape mode" width="49%">
  <img src="docs/gallery/5800-skin.jpg" alt="5800 XpressMusic skin editor" width="49%">
</p>

<table width="100%">
  <tr>
    <td><strong>Images DISCLAIMER: The phone images used on the skins for each profile included in this project (Ex, The Nokia N93, N95, 6600 front) were generated using AI, they may contain small differences between the real phone models.</strong></td>
  </tr>
</table>
