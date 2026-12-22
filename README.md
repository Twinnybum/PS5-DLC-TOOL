# PS5 DLC Tool

A small Windows tool that sets up [dlc_emu](https://github.com/drakmor/dlc_emu) for games on a jailbroken PS5 running [ShadowMountPlus](https://github.com/drakmor/ShadowMountPlus). Pick a game from a menu: the tool finds the game's DLC IDs, writes its `dlc_emu.ini`, and puts everything in the right place on the PS5 over FTP. It shows what it's about to change, asks first, and backs up anything it replaces.

dlc_emu does the actual work. It replaces three system libraries, so the game sees the DLC listed in `dlc_emu.ini` as owned. This tool is a front end for setting it up.

> [!WARNING]
> Not affiliated with Sony Interactive Entertainment, any game publisher, or the authors of dlc_emu, ShadowMountPlus or ftpsrv. Use it at your own risk; see the [disclaimer](#disclaimer).

## Features

- **Finds your games the way ShadowMountPlus does:** its scan folders, `manual.lst`, mounted disc images and installed games. Homebrew and media apps stay hidden unless you ask for them.
- **Searches for DLC IDs** in the game's `eboot.bin`, its `sce_module` libraries and, for Unity games, `global-metadata.dat`. It uses the same patterns as dlc_emu's `find_codes.py`, and skips filler that only looks like an ID.
- **Previews every change and asks first.** Nothing on the PS5 changes until you say yes.
- **Backs up** every file before replacing or removing it, and **checks every file it writes** by reading it back.
- **Keeps games with their own `fakelib` working.** ShadowMountPlus uses one fakelib folder per game, so the tool copies the game's own fakelib files in next to dlc_emu's.
- **Add DLC by hand** from a DLC ID, its 16-character label, or a PS Store link.
- **Presets:** hand-made DLC lists for games the search can't handle.
- **Removes the unlock** again in one step.

## Requirements

- **A jailbroken PS5 with ShadowMountPlus.** Its backports folder is what makes this work.
- **An FTP server running on the PS5:** [ftpsrv](https://github.com/ps5-payload-dev/ftpsrv). The tool switches off ftpsrv's SELF conversion so it gets files unchanged; other FTP servers may not work.
- **dlc_emu's release zip.** It isn't included; see [Installation](#installation).
- **A Windows PC on the same network, with Python 3.9 or newer** from [python.org](https://www.python.org/downloads/). Tick "Add python.exe to PATH" when you install it. On macOS or Linux, `python3 dlc_tool.py` should work too, but it's untested.
- **PS5 games only** (title IDs starting with PPSA). dlc_emu doesn't work with PS4 games.

Tested on one console with etaHEN, ShadowMountPlus 1.7 beta 12, ftpsrv 0.23 and dlc_emu 0.3, and with Python 3.9 to 3.14 on Windows 10.

## Installation

1. Download the tool's zip from this repository's **Releases** page and unzip it anywhere on your PC.
2. Download dlc_emu's latest release zip from [its Releases page](https://github.com/drakmor/dlc_emu/releases) and put it in the tool's `modules` folder. You don't need to unzip it: the tool takes what it needs from the zip the first time you set a game up.
3. Optional: put `ftpsrv-ps5.elf` from [ftpsrv's Releases page](https://github.com/ps5-payload-dev/ftpsrv/releases) in the `payloads` folder. The tool can then start the FTP server for you.
4. Jailbreak the PS5 and start the FTP server.
5. Double-click **`DLC Tool.bat`**. The first time, it asks for your PS5's IP address. The PS5 shows it under **Settings > Network > Connection Status > View Connection Status**.

## Using it

### The menu

```text
PS5 DLC Tool 1.0.0   (PS5 at 192.168.1.23, FTP port 2121)

Looking for games on the PS5...

  #  Game                                     Title ID   DLC unlock
  1  Example Fighter                          PPSA01234  ON (6 DLC)
  2  Example Racer                            PPSA05678  -
  3  (disc image) PPSA09876.exfat             PPSA09876  -   (start it to read its files)
     (plus 12 homebrew or non-game apps, not shown)

Type a game's number, A to show/hide homebrew, R to refresh, S for settings, or Q to quit: 2

Example Racer (PPSA05678)   DLC unlock: off
  1  Set up the DLC unlock (or update it)
  2  Add a DLC by hand (its ID or PS Store link)
  3  Search the game for DLC again
  4  Show the DLC list
  5  Remove the DLC unlock
  B  Back to the game list
```

To unlock a game's DLC:

1. Type the game's number, then **1**. The tool searches the game for DLC IDs, lists what it found and what it will change on the PS5, and asks before changing anything.
2. Fully close the game if it's running, then start it. ShadowMountPlus shows an "Emulators applied" notification as the game starts.

### Commands

Everything in the menu also works from a command prompt in the tool's folder:

| Command | What it does |
| --- | --- |
| `python dlc_tool.py` | Opens the menu |
| `python dlc_tool.py list` | Lists your PS5 games and which have the DLC unlock |
| `python dlc_tool.py setup GAME` | Finds the game's DLC and sets up the unlock (asks first) |
| `python dlc_tool.py add GAME ID [ID ...]` | Adds DLC to the game's list by hand: IDs, labels or PS Store links |
| `python dlc_tool.py remove GAME` | Takes the unlock off again (asks first) |
| `python dlc_tool.py settings` | Changes the PS5's address or the FTP port |
| `python dlc_tool.py start-ftp` | Sends `payloads/ftpsrv-ps5.elf` to the PS5's payload loader (port 9021) |

`GAME` is a title ID (`PPSA01234`) or words from the game's name.

| Option | What it does |
| --- | --- |
| `--yes` | Makes the changes without asking |
| `--rescan` | Searches the game again and adds anything new to its list |
| `--log` | Uses dlc_emu's logging build, for troubleshooting |
| `--all` | Lists homebrew apps too |
| `--ps5 IP` | Uses this address for the PS5 (saved on the first run) |
| `--port PORT` | Uses this FTP port |
| `--version` | Shows the version |

### When the search finds nothing

The search only finds IDs that are in the game's program files. If it comes up empty, or the DLC stays locked:

- **Look the add-on up on the PS Store** in a browser. The address of an add-on's page ends with its content ID, for example `.../product/UP1234-PPSA01234_00-ABCDEFGH12345678`. Paste the ID, or the whole link, into menu option 2 (or the `add` command), then set the game up again.
- **Some games keep their DLC IDs in data files** (Unity asset bundles, Unreal pak files and so on), and some also check an entitlement key. Once you've worked out what a game needs, save it as a preset.

### Presets

A preset is a ready-made `dlc_emu.ini` for one game, saved as `presets/<TITLE_ID>.ini`. When a game has no saved list yet, setting it up uses the preset instead of searching. See [`presets/README.txt`](presets/README.txt) for the format, and [dlc_emu's README](https://github.com/drakmor/dlc_emu) for everything an entry can contain.

## What it changes on the PS5

Everything goes in the game's backport folder; the game's own files are never touched:

```text
/data/homebrew/backports/PPSA01234/
├── dlc_emu.ini                          the DLC list
└── fakelib/
    ├── libSceAppContent.sprx            dlc_emu
    ├── libSceNpEntitlementAccess.sprx   dlc_emu
    ├── libSceGameUpdate.sprx            dlc_emu
    └── ...                              the game's own fakelib files, if it has any
```

ShadowMountPlus overlays that folder onto the game when it starts, so the game reads `dlc_emu.ini` from `/app0` and loads dlc_emu's libraries in place of the system's.

**To undo it**, choose **5** in the game's menu (or run `remove GAME`). The tool deletes those files, then removes the folders if nothing else is left in them.

On your PC, the tool keeps a few files per game in `games/<TITLE_ID>/`:

| File | What it is |
| --- | --- |
| `dlc_emu.ini` | The game's DLC list. Edit it in any text editor, then set the game up again. |
| `scan-report.txt` | What the last search read and found |
| `installed.json` | What was installed, so removing it takes everything off |
| `backups/` | Copies of every file replaced or removed on the PS5 |

## Good to know

- **Game updates:** while a game with a backport folder is running, ShadowMountPlus saves copies of some of the game's files in that folder (`eboot.bin`, `sce_sys` and so on). If you update the game later, those old copies hide the update's files. After updating a game, delete everything in its backport folder except `dlc_emu.ini` and `fakelib`.
- **Disc images** (`.exfat`, `.ffpkg` and similar) can only be read while the game is running. Start the game, set it up, then close it fully and start it again.
- **One backport folder per game:** ShadowMountPlus uses only one. If a game already has another backport folder (in another scan folder, or with a suffix), the tool stops instead of guessing.
- **DLC with content** (new maps, songs or story) also needs that DLC's actual files. dlc_emu only marks DLC as owned; it can't create the content.
- **Online checks:** if a game checks DLC ownership on its own servers, dlc_emu can't change that answer.
- **Logging build:** `--log` installs dlc_emu's logging build, which writes `/app0/dlc_emu.log` while the game runs. Set the game up again without `--log` when you're done.

## Troubleshooting

| Problem | What to try |
| --- | --- |
| "Python 3 isn't installed, or Windows can't find it" | Install Python from python.org and tick "Add python.exe to PATH" (or run the installer again and tick it). |
| "Can't reach the PS5's FTP server" | Check that the PS5 is jailbroken and the FTP server is running, and that the address and port are right (S in the menu). |
| "Couldn't switch off the FTP server's SELF conversion" | The FTP server kept converting files as it sent them. Use ftpsrv. |
| "dlc_emu's modules aren't here yet" | Put dlc_emu's release zip in the `modules` folder (see [Installation](#installation)). |
| "There is already a backport folder for this game" | Move or merge the folder the message names, then try again. |
| The game won't start after setup | Remove the unlock (5 in the game's menu), and please open an issue. |
| The DLC is still locked | See [When the search finds nothing](#when-the-search-finds-nothing). |

## Reporting problems

Open an issue on this repository's **Issues** tab. Include the tool's version, the game's title ID, what you did and what the tool printed. If the DLC search was involved, `games/<TITLE_ID>/scan-report.txt` helps too.

## Credits

- **[dlc_emu](https://github.com/drakmor/dlc_emu)** and **[ShadowMountPlus](https://github.com/drakmor/ShadowMountPlus)** by drakmor. dlc_emu does the unlocking; this tool only sets it up.
- **[ftpsrv](https://github.com/ps5-payload-dev/ftpsrv)** by ps5-payload-dev.

## License

PS5 DLC Tool is free software, released under the [GNU General Public License v3.0](LICENSE).

dlc_emu and ftpsrv are separate projects with their own licenses. Neither is included in this repository or its releases.

## Disclaimer

This project isn't affiliated with, authorized or endorsed by Sony Interactive Entertainment, any game publisher, or the authors of dlc_emu, ShadowMountPlus or ftpsrv. "PlayStation" and "PS5" are trademarks of Sony Interactive Entertainment Inc.

The software is provided as is, without warranty of any kind. Changing your console's software can cause problems, and you use this tool at your own risk. You're responsible for how you use it, and for following the laws and terms that apply to you.
