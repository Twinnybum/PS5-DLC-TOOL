# Changelog

Notable changes to PS5 DLC Tool. Version numbers follow [Semantic Versioning](https://semver.org/).

## 1.0.0 (2026-12-22)

First public release.

- Menu (`DLC Tool.bat`) and commands: `list`, `setup`, `add`, `remove`, `settings` and `start-ftp`.
- Finds PS5 games through ShadowMountPlus's scan folders, `manual.lst`, mounted disc images and installed games, and hides homebrew and media apps.
- Searches `eboot.bin`, `sce_module` libraries and Unity's `global-metadata.dat` for DLC IDs, and skips filler such as `7777777777777777`.
- Previews every change and asks first, backs up files it replaces or removes, and reads back everything it writes.
- Copies a game's own fakelib files into the unlock, since ShadowMountPlus uses one fakelib folder per game.
- Hand-made DLC lists (presets), and adding DLC by ID, label or PS Store link.
- Asks for the PS5's address on the first run and saves it in `settings.ini`; the FTP port can be changed.
- Takes dlc_emu's modules straight from its release zip.
