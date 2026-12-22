Put dlc_emu here. It doesn't come with this tool.

Download the latest release zip from https://github.com/drakmor/dlc_emu/releases
and put it in this folder as it is. The tool takes the files it needs out of the zip
the first time you set a game up.

Or unzip it yourself and copy its "nolog" and "log" folders here, so you have:

  modules\nolog\libSceAppContent.sprx
  modules\nolog\libSceNpEntitlementAccess.sprx
  modules\nolog\libSceGameUpdate.sprx
  modules\log\   the same three files (only needed for --log)

dlc_emu is a separate project, with its own license (GPL-3.0).
