Optional: put ftpsrv-ps5.elf here.

With it, the tool can start the PS5's FTP server for you: it offers to when it can't
connect, and "python dlc_tool.py start-ftp" does it straight away. It sends the file to
the jailbreak's payload loader on port 9021 (change loader_port in settings.ini if
yours is different).

Download it from https://github.com/ps5-payload-dev/ftpsrv/releases

You can also start ftpsrv any other way. The tool only needs it running.
ftpsrv is a separate project, with its own license.
