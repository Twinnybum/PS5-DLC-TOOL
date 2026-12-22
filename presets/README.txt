Presets: hand-made DLC lists, for games the search can't handle.

When a game has no saved list yet (games\<TITLE_ID>\dlc_emu.ini), setting it up copies
presets\<TITLE_ID>.ini there instead of searching the game. Make one when a game keeps
its DLC IDs somewhere the search doesn't look, such as Unity or Unreal data files.

A preset is an ordinary dlc_emu.ini. Each DLC is one block:

    # what this DLC is
    [PSAL]
    content_id=UP1234-PPSA01234_00-ABCDEFGH12345678

A content ID is 36 characters: the game's own 20-character prefix (the start of its
contentId, in sce_sys/param.json) followed by the DLC's 16-character label.

Lines starting with # are comments. dlc_emu's README describes everything else an entry
can contain (entitlement keys, other kinds of DLC and so on):
https://github.com/drakmor/dlc_emu

If a preset is in the way later, delete games\<TITLE_ID>\dlc_emu.ini and the game's
preset, then set the game up again to search it instead.
