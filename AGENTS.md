# Interfaz Symbian S60 Emulator

## Project layout

- The Windows entry point is `app.py`. The C# launcher starts the bundled Python runtime, or a development interpreter in a source checkout.
- `studio/devices.py` defines the built-in phones. `studio/profiles.py` persists only the name, product code and selected template for user profiles. Keep device IDs unique and storage independent of the template. Test that changing phones refreshes the skin and keyboard routes.
- `studio/variants.py`, `studio/early_import.py` and `studio/classic_import.py` identify Phoenix files. Keep version and language examples flexible. Validate a complete set before starting an import.
- `studio/library.py` selects bundled artwork. Skin coordinates are normalized to the original image. Test all views when changing input, orientation or display code.
- `machine.py` starts the local appliance. `setup_engine.py` builds it on first installation. Keep normal sessions offline and leave existing installations intact.
- `studio/runner.py` transfers helper files to the guest. `bridge.py`, the root `studio_*.py` helpers and `guest/` run on the engine side. Ship every helper an action references.

## Development

Use descriptive camelCase names, four spaces, and explicit blocks for branches and functions.
Avoid abbreviated identifiers, compound assignment, inline conditionals and single-line bodies.
Keep framework callbacks, wire keys, filenames and exported SDK names compatible.
Use Ruff for Python and the repository's clang-format configuration for native files.
Run the readability test alongside the functional suite.

Use 64-bit Python 3.13 on Windows. Run `python -m pip install --require-hashes -r requirements-windows.txt` in a virtual environment and start with `python app.py`.
Use `python setup_engine.py --check` to check prerequisites without starting a guest.
Read [engine setup](docs/engine.md) before testing a real import.

Run `python tools/run_tests.py` from the repository root. Tests that exercise upstream build tools use a pinned Qembian tree in an isolated checkout. Use synthetic inputs for regression tests. Never run tests against a user's phone data.

## Owner-managed work in Developer Options

The project owner maintains the offline patching feature in Developer Options. Do not modify, disable, remove, or revert it without the owner's explicit approval. This also applies to indirect changes during refactoring, merges, and updates.

If you find a technical issue or a conflict, explain its impact and discuss it with the owner before changing the affected code.

## Publication

When the owner requests publication, publish the same commit, version tag, release notes, Windows archive and checksum to both GitHub and Interfaz Git. Verify the branch, tag and release files on both services. Keep credentials outside the project.

Keep all user-facing text, documentation and comments in English. Keep the README short.
Use `python tools/package_windows.py` on a clean Windows checkout to make a release. Test a fresh extraction before publishing it.
Do not include local paths, private identities, credentials, generated disks, keys, SDKs, firmware, imported profiles or original photo collections. Only curated screenshots belong in `docs/gallery`. Keep source pictures and personal settings out of version control.
Preserve third-party notices. Do not promise that cloning a profile adds hardware support.
