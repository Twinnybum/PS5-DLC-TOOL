#!/usr/bin/env python3
# PS5 DLC Tool
# Copyright (C) 2026 PS5 DLC Tool contributors
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify it under the terms of
# the GNU General Public License as published by the Free Software Foundation, version 3.
# It is distributed WITHOUT ANY WARRANTY; see the LICENSE file for details.
"""PS5 DLC Tool: sets up dlc_emu for PS5 games through ShadowMountPlus, over FTP.

Run ./\"DLC Tool.sh\" for a menu, or run one of these:

  python3 dlc_tool.py list                  PS5 games, and which have the DLC unlock
  python3 dlc_tool.py setup GAME            find the game's DLC and unlock it (asks first)
  python3 dlc_tool.py add GAME ID [ID ...]  add DLC by hand: an ID or a PS Store link
  python3 dlc_tool.py remove GAME           take the DLC unlock off again (asks first)
  python3 dlc_tool.py settings              change the PS5's address or FTP port
  python3 dlc_tool.py start-ftp             start ftpsrv on the PS5 (needs payloads/ftpsrv-ps5.elf)

GAME is a title ID (PPSA01234) or words from the game's name.

Everything it changes on the PS5 is inside /data/homebrew/backports/<TITLE_ID>/.
Before it replaces or removes a file there, it saves a copy in games/<TITLE_ID>/backups/.
"""
import argparse
import contextlib
import ftplib
import hashlib
import io
import ipaddress
import json
import re
import shutil
import socket
import sys
import time
import zipfile
from pathlib import Path

if sys.version_info < (3, 9):
    sys.exit('PS5 DLC Tool needs Python 3.9 or newer, and this is Python %d.%d. '
             'Get the latest from https://www.python.org/downloads/' % sys.version_info[:2])

VERSION = '1.0.0'
DEFAULT_FTP_PORT = 2121     # ftpsrv's port
DEFAULT_LOADER_PORT = 9021  # the jailbreak's payload loader (used by start-ftp)
FTP_PORT = DEFAULT_FTP_PORT             # this run's ports, from settings.ini or --port
LOADER_PORT = DEFAULT_LOADER_PORT

HERE = Path(__file__).resolve().parent
SETTINGS_FILE = HERE / 'settings.ini'
GAMES_DIR = HERE / 'games'
PRESETS_DIR = HERE / 'presets'
MODULES_DIR = HERE / 'modules'
FTPSRV_ELF = HERE / 'payloads' / 'ftpsrv-ps5.elf'
DLC_EMU_URL = 'https://github.com/drakmor/dlc_emu/releases'
FTPSRV_URL = 'https://github.com/ps5-payload-dev/ftpsrv/releases'

BACKPORTS = '/data/homebrew/backports'
SMP_DIR = '/data/shadowmount'
MODULES = ('libSceAppContent.sprx', 'libSceNpEntitlementAccess.sprx', 'libSceGameUpdate.sprx')
SELF_MAGIC = b'\x4f\x15\x3d\x1d'
IMAGE_EXTS = ('.ffpkg', '.exfat', '.ffpfs', '.ffpfsc')
DEFAULT_SCAN_PATHS = (['/data/homebrew', '/data/etaHEN/games']
                      + [f'/mnt/{dev}{i}/{sub}' for dev, count in (('ext', 2), ('usb', 8))
                         for i in range(count) for sub in ('homebrew', 'etaHEN/games')]
                      + [f'/mnt/usb{i}' for i in range(8)] + ['/mnt/ext0', '/mnt/ext1'])
MOUNTED_IMAGES = ('/mnt/shadowmnt', '/mnt/shadowmnt/pfsc')
NOT_SCANNED = {'libc.prx', 'libscefios2.prx'}       # standard libraries every game ships
UNITY_METADATA = ('Media/Metadata', 'Data/Managed/Metadata', 'Media/Data/Managed/Metadata')
MAX_SCAN_BYTES = 1536 << 20
MAX_ENTRIES = 400           # dlc_emu reads at most 32 KiB of ini
INI_LIMIT = 32 * 1024
SECTIONS = ('NONE', 'PSGD', 'PSAC', 'PSAL', 'PSCONS', 'PSVC', 'PSSUBS')
KIND_RANK = {'folder': 3, 'image': 2, 'installed': 1}

TITLE_ID_RE = re.compile(r'PPSA\d{5}')
CONTENT_ID_RE = re.compile(r'[A-Z]{2}\d{4}-[A-Z0-9]{9}_\d{2}-[A-Z0-9]{16}')
CONTENT_ID_IN_TEXT = re.compile(r'(?<![A-Z0-9])[A-Z]{2}\d{4}-[A-Z0-9]{9}_\d{2}-[A-Z0-9]{16}(?![A-Z0-9])')
# How dlc_emu's own find_codes.py spots IDs inside program files...
BIN_CONTENT_ID = re.compile(
    rb'(?<![A-Z0-9])([A-Z]{2}[0-9]{4}-[A-Z0-9]{9}_[0-9]{2}-[A-Z0-9]{16})(?![A-Z0-9])')
BIN_LABEL = re.compile(rb'(?:^|\x00)([A-Z0-9]{16})(?=\x00|$)')
# ...plus the same full IDs stored as UTF-16 text.
BIN_CONTENT_ID_16 = re.compile(
    rb'(?<![A-Z0-9]\x00)((?:[A-Z]\x00){2}(?:[0-9]\x00){4}-\x00(?:[A-Z0-9]\x00){9}_\x00'
    rb'(?:[0-9]\x00){2}-\x00(?:[A-Z0-9]\x00){16})(?![A-Z0-9]\x00)')
# Program files are full of 16-character filler that fits the label pattern but is never a DLC:
# one character repeated (7777777777777777) or a run of the alphabet (0123456789ABCDEF).
FILLER_RUNS = ('0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789',
               '0123456789' * 3)

INTERACTIVE = False         # True when someone can answer questions


class Stop(Exception):
    """A message for the user that ends the current action."""


def say(*parts):
    print(*parts, flush=True)


def prompt(text):
    try:
        return input(text).strip()
    except EOFError:
        return None


def ask(question):
    """Yes/no question: True or False, or None when nobody can answer."""
    if not INTERACTIVE:
        return None
    answer = prompt(f'{question} (y/n) ')
    if answer is None:
        return None
    return answer.lower() in ('y', 'yes')


def go_ahead(question, yes):
    if yes:
        return True
    answer = ask(question)
    if answer is None:     # no one to ask (Windows counts an empty input as a console, too)
        say('\nThat was a preview; nothing was changed. Add --yes to do it.')
    return bool(answer)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def mb(n):
    return f'{n / 1048576:.1f} MB'


def brief(names, limit=6):
    names = list(names)
    return ', '.join(names[:limit]) + (f' and {len(names) - limit} more' if len(names) > limit else '')


# ---------------------------------------------------------------- settings (settings.ini)

def load_settings():
    """settings.ini as {key: value}; empty when there isn't one yet."""
    values = {}
    try:
        text = SETTINGS_FILE.read_text(encoding='utf-8-sig')
    except OSError:
        return values
    for raw_line in text.splitlines():
        line = raw_line.split('#', 1)[0].strip()
        if '=' in line:
            key, value = (part.strip() for part in line.split('=', 1))
            values[key.lower()] = value
    return values


def save_settings(values):
    lines = ['# PS5 DLC Tool settings. Change them with S in the menu, or edit this file.',
             f'ps5_ip = {values.get("ps5_ip", "")}',
             f'ftp_port = {values.get("ftp_port") or DEFAULT_FTP_PORT}',
             f'loader_port = {values.get("loader_port") or DEFAULT_LOADER_PORT}']
    SETTINGS_FILE.write_text('\n'.join(lines) + '\n', encoding='utf-8')


def valid_address(text):
    try:
        ipaddress.ip_address(text)
        return True
    except ValueError:
        return bool(re.fullmatch(r'[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*', text))


def valid_port(text):
    return str(text).isdigit() and 0 < int(text) < 65536


def port_arg(text):
    if not valid_port(text):
        raise argparse.ArgumentTypeError('a port is a number from 1 to 65535')
    return text


def ask_address(current=None):
    """Ask for the PS5's address: the answer, or None when nobody answers."""
    say("The PS5 shows its address under Settings > Network > Connection Status >"
        ' View Connection Status (IPv4 Address).')
    while True:
        answer = prompt(f"PS5's IP address{f' [{current}]' if current else ''}: ")
        if answer is None:
            return None
        if not answer and current:
            return current
        if answer and valid_address(answer):
            return answer
        say(f'"{answer}" isn\'t an address; one looks like 192.168.1.23.')


def ask_port(current):
    while True:
        answer = prompt(f'FTP port [{current}]: ')
        if answer is None:
            return None
        if not answer:
            return str(current)
        if valid_port(answer):
            return answer
        say('A port is a number from 1 to 65535, like 2121.')


def change_settings(ps5=None, port=None):
    """The settings command (and S in the menu). Returns 0 when something was saved."""
    saved = load_settings()
    if ps5 or port:
        if ps5:
            if not valid_address(ps5):
                raise Stop(f'"{ps5}" isn\'t an address; one looks like 192.168.1.23.')
            saved['ps5_ip'] = ps5
        if port:
            saved['ftp_port'] = port
    else:
        if not INTERACTIVE:
            raise Stop('Use:  python3 dlc_tool.py settings --ps5 <address> [--port <FTP port>]')
        address = ask_address(saved.get('ps5_ip'))
        port = ask_port(saved.get('ftp_port') or DEFAULT_FTP_PORT) if address else None
        if not port:
            say('Nothing changed.')
            return 1
        saved.update(ps5_ip=address, ftp_port=port)
    if not saved.get('ps5_ip'):
        raise Stop("Set the PS5's address too:  python3 dlc_tool.py settings --ps5 <address>")
    save_settings(saved)
    say(f"Saved: PS5 at {saved['ps5_ip']}, FTP port {saved.get('ftp_port') or DEFAULT_FTP_PORT}"
        f'  ({SETTINGS_FILE})')
    return 0


def apply_settings(ps5=None, port=None):
    """Settle this run's PS5 address and ports. On the first run, asks for the address and saves it."""
    global FTP_PORT, LOADER_PORT
    saved = load_settings()
    for key in ('ftp_port', 'loader_port'):
        if saved.get(key) and not valid_port(saved[key]):
            raise Stop(f"{SETTINGS_FILE}: {key} = {saved[key]} isn't a port number (1-65535).")
    FTP_PORT = int(port or saved.get('ftp_port') or DEFAULT_FTP_PORT)
    LOADER_PORT = int(saved.get('loader_port') or DEFAULT_LOADER_PORT)
    if ps5:
        if not valid_address(ps5):
            raise Stop(f'"{ps5}" isn\'t an address; one looks like 192.168.1.23.')
        if not saved.get('ps5_ip'):
            saved['ps5_ip'] = ps5
            save_settings(saved)
            say(f"Saved {ps5} as the PS5's address in {SETTINGS_FILE.name}.")
        return ps5
    if saved.get('ps5_ip'):
        if not valid_address(saved['ps5_ip']):
            raise Stop(f"{SETTINGS_FILE}: ps5_ip = {saved['ps5_ip']} isn't an address.")
        return saved['ps5_ip']
    if not INTERACTIVE:
        raise Stop("The PS5's address isn't set yet. Run ./\"DLC Tool.sh\", or run:\n"
                   "  python3 dlc_tool.py settings --ps5 <the PS5's IP address>")
    say('First, the tool needs to know where your PS5 is on your network.')
    address = ask_address()
    if not address:
        raise Stop('No address given, so nothing was done.')
    saved['ps5_ip'] = address
    save_settings(saved)
    say('Saved. You can change it any time: S in the menu, or "python3 dlc_tool.py settings".')
    return address


# ---------------------------------------------------------------- the PS5 over FTP

class PS5:
    """One FTP session with ftpsrv on the PS5."""

    def __init__(self, ip, raw=True):
        self.ftp = ftplib.FTP()
        try:
            self.ftp.connect(ip, FTP_PORT, timeout=30)
            self.ftp.login()
        except (OSError, EOFError, ftplib.Error) as e:
            raise ConnectionError(str(e) or type(e).__name__) from None
        if raw:
            self._self_mode_off()

    def _self_mode_off(self):
        # ftpsrv unpacks signed programs (eboot.bin, .sprx) as it sends them,
        # unless its SELF mode is off. Off means downloads are the real bytes.
        try:
            for _ in range(2):
                if 'disabled' in self.ftp.sendcmd('SELF').lower():
                    return
        except ftplib.error_perm:
            return          # a server without SELF mode never unpacks anything
        self.close()
        raise Stop("Couldn't switch off the FTP server's SELF conversion, so nothing was changed.")

    def listing(self, path):
        """{name: facts} for a folder, or None if it isn't there."""
        try:
            self.ftp.cwd(path)
            return {name: facts for name, facts in self.ftp.mlsd() if name not in ('.', '..')}
        except ftplib.error_perm:
            return None

    def read(self, folder, name, progress=None):
        self.ftp.cwd(folder)
        buf = bytearray()

        def take(chunk):
            buf.extend(chunk)
            if progress:
                progress(len(buf))
        self.ftp.retrbinary('RETR ' + name, take, blocksize=1 << 20)
        return buf

    def read_file(self, path):
        """A small file's bytes, or None if it isn't there."""
        folder, name = path.rsplit('/', 1)
        try:
            return bytes(self.read(folder or '/', name))
        except ftplib.error_perm:
            return None

    def mkdir(self, path):
        self.ftp.voidcmd('MKD ' + path)

    def rmdir(self, path):
        self.ftp.cwd(path.rsplit('/', 1)[0] or '/')     # don't sit inside the folder being removed
        self.ftp.voidcmd('RMD ' + path)

    def delete(self, folder, name):
        self.ftp.cwd(folder)
        reply = self.ftp.sendcmd('DELE ' + name)       # ftpsrv answers 226, which ftplib.delete() rejects
        if not reply.startswith('2'):
            raise ftplib.error_reply(reply)

    def put(self, folder, name, data):
        """Upload under a temporary name, check it, then move it into place."""
        temp = name + '.uploading'
        self.ftp.cwd(folder)
        self.ftp.storbinary('STOR ' + temp, io.BytesIO(data))
        if sha(self.read(folder, temp)) != sha(data):
            self.delete(folder, temp)
            raise Stop(f'{folder}/{name}: the uploaded copy came back different, so it was removed.')
        if name in (self.listing(folder) or {}):
            self.delete(folder, name)
        self.ftp.cwd(folder)
        self.ftp.sendcmd('RNFR ' + temp)
        self.ftp.voidcmd('RNTO ' + name)
        if sha(self.read(folder, name)) != sha(data):
            raise Stop(f'{folder}/{name} reads back different after the rename.')

    def close(self):
        try:
            self.ftp.quit()
        except Exception:
            self.ftp.close()


def ftp_is_up(ip):
    try:
        with socket.create_connection((ip, FTP_PORT), timeout=4):
            return True
    except OSError:
        return False


def start_ftp(ip):
    """Send ftpsrv to the jailbreak's payload loader and wait for it to answer."""
    if ftp_is_up(ip):
        say('The FTP server is already running.')
        return True
    if not FTPSRV_ELF.is_file():
        say(f"The FTP server's file isn't here ({FTPSRV_ELF}), so it can't be started from here.")
        say(f'Get ftpsrv-ps5.elf from {FTPSRV_URL} and put it in the payloads folder,')
        say('or start an FTP server on the PS5 some other way.')
        return False
    payload = FTPSRV_ELF.read_bytes()
    try:
        with socket.create_connection((ip, LOADER_PORT), timeout=6) as s:
            s.sendall(payload)
    except OSError as e:
        say(f"Couldn't reach the PS5's payload loader ({ip}, port {LOADER_PORT}): {e}")
        say('Jailbreak the PS5 first, then try again.')
        return False
    say('Sent the FTP server to the PS5. Waiting for it to start...')
    for _ in range(15):
        time.sleep(1)
        if ftp_is_up(ip):
            say('The FTP server is running.')
            return True
    say("It still isn't answering after 15 seconds. Check the PS5's screen for an error.")
    return False


@contextlib.contextmanager
def session(ip, raw=True):
    try:
        ps5 = PS5(ip, raw)
    except ConnectionError as e:
        say(f"Can't reach the PS5's FTP server ({ip}, port {FTP_PORT}): {e}")
        if not FTPSRV_ELF.is_file():
            raise Stop('Start an FTP server on the PS5 (ftpsrv is the one this tool is tested with), '
                       'and check the address and port: S in the menu, or "python3 dlc_tool.py settings".'
                       ) from None
        if not (ask('Start the FTP server on the PS5 now?') and start_ftp(ip)):
            raise Stop('Start it with "python3 dlc_tool.py start-ftp" once the PS5 is jailbroken, '
                       'and check the address and port: S in the menu, or "python3 dlc_tool.py settings".'
                       ) from None
        try:
            ps5 = PS5(ip, raw)
        except ConnectionError as e2:
            raise Stop(f'Still no FTP connection: {e2}') from None
    try:
        yield ps5
    finally:
        ps5.close()


# ---------------------------------------------------------------- finding games

class Game:
    def __init__(self, title_id, name, content_id='', kind='folder', source='', files=None, retail=True):
        self.title_id = title_id      # e.g. PPSA01234
        self.name = name
        self.content_id = content_id  # e.g. UP1234-PPSA01234_00-GAMEMAINCONTENT1
        self.kind = kind              # folder, image, installed or unknown
        self.source = source          # where the game lives on the PS5
        self.files = files            # where its files can be read right now (None: they can't)
        self.retail = retail          # False for homebrew apps

    @property
    def prefix(self):
        """The first 20 characters every DLC ID of this game starts with."""
        if CONTENT_ID_RE.fullmatch(self.content_id):
            return self.content_id[:20]
        return f'UP9000-{self.title_id}_00-'

    @property
    def own_label(self):
        return self.content_id[-16:] if CONTENT_ID_RE.fullmatch(self.content_id) else ''

    @property
    def dest(self):
        return f'{BACKPORTS}/{self.title_id}'

    @property
    def local(self):
        return GAMES_DIR / self.title_id


def param_json(ps5, path):
    data = ps5.read_file(path)
    if not data:
        return None
    try:
        value = json.loads(data.decode('utf-8-sig', 'replace'))
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def title_name(pj):
    loc = pj.get('localizedParameters')
    loc = loc if isinstance(loc, dict) else {}
    for lang in ['en-US', 'en-GB', loc.get('defaultLanguage')] + list(loc):
        entry = loc.get(lang) if isinstance(lang, str) else None
        if isinstance(entry, dict) and entry.get('titleName'):
            return ' '.join(str(entry['titleName']).split())
    return '(no name)'


def looks_retail(sce_sys, pj):
    """Store games carry PSN and trophy data in sce_sys; homebrew apps usually don't.
    Media apps like Netflix have a nonzero applicationCategoryType."""
    if str(pj.get('applicationCategoryType', 0)) != '0':
        return False
    if sce_sys is None:
        return True
    names = {n.lower() for n in sce_sys}
    return bool(names & {'npbind.dat', 'nptitle.dat', 'trophy2', 'trophy', 'uds'})


def smp_settings(ps5):
    """ShadowMountPlus's scan folders, scan depth and manual.lst entries."""
    paths, depth, section = [], 1, ''
    text = (ps5.read_file(SMP_DIR + '/config.ini') or b'').decode('utf-8-sig', 'replace')
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line[0] in '#;':
            continue
        if line.startswith('['):
            section = line.strip('[]').strip().lower()
        elif section == 'scan' and '=' in line:
            key, value = (part.strip() for part in line.split('=', 1))
            if key.lower() == 'path' and value.startswith('/') and value.rstrip('/'):
                paths.append(value.rstrip('/'))
            elif key.lower() == 'depth' and value in ('1', '2'):
                depth = int(value)
    manual = []
    text = (ps5.read_file(SMP_DIR + '/manual.lst') or b'').decode('utf-8-sig', 'replace')
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if line.startswith('/') and line.rstrip('/'):
            manual.append(line.rstrip('/'))
    return paths or list(DEFAULT_SCAN_PATHS), depth, manual


def find_games(ps5):
    """Every PS5 title ShadowMountPlus can launch, one per title ID, store games first."""
    scan_paths, depth, manual = smp_settings(ps5)
    games, images = {}, []

    def keep(game):
        old = games.get(game.title_id)
        if old is None or ((game.files is not None, KIND_RANK[game.kind])
                           > (old.files is not None, KIND_RANK[old.kind])):
            games[game.title_id] = game

    def game_folder(path, kind='folder', source=None):
        """Record the game in this folder; False if there isn't one."""
        pj = param_json(ps5, path + '/sce_sys/param.json')
        if pj is None:
            return False
        title_id = str(pj.get('titleId', '')).upper()
        if TITLE_ID_RE.fullmatch(title_id):          # PS5 games only; dlc_emu is PS5-only
            keep(Game(title_id, title_name(pj), str(pj.get('contentId', '')).upper(), kind,
                      source or path, path, looks_retail(ps5.listing(path + '/sce_sys') or {}, pj)))
        return True

    def walk(root, levels):
        for name, facts in sorted((ps5.listing(root) or {}).items()):
            path = f'{root}/{name}'
            kind = facts.get('type', '').lower()
            if kind == 'dir' and name.lower() != 'backports':
                if not game_folder(path) and levels > 1:
                    walk(path, levels - 1)
            elif kind == 'file' and name.lower().endswith(IMAGE_EXTS):
                images.append(path)

    for root in scan_paths:
        walk(root, depth)
    for path in manual:
        if path.lower().endswith(IMAGE_EXTS):
            images.append(path)
        else:
            game_folder(path)

    # A disc image's files can only be read while it's mounted (normally while the game runs).
    mounted = {}
    for root in MOUNTED_IMAGES:
        for name, facts in (ps5.listing(root) or {}).items():
            if facts.get('type', '').lower() == 'dir' and name.lower() != 'pfsc':
                mounted[name] = f'{root}/{name}'
    for image in dict.fromkeys(images):
        filename = image.rsplit('/', 1)[1]
        stem = filename.rsplit('.', 1)[0]
        mount = next((p for n, p in mounted.items() if n.startswith((filename + '_', stem + '_'))), None)
        if mount:
            mounted = {n: p for n, p in mounted.items() if p != mount}
            if game_folder(mount, 'image', image):
                continue
        match = TITLE_ID_RE.search(filename.upper())
        if match:
            keep(Game(match.group(0), f'(disc image) {filename}', '', 'image', image, None, True))
    for path in mounted.values():
        game_folder(path, 'image', path)

    # Games installed from a PKG get backports too.
    for name, facts in (ps5.listing('/user/app') or {}).items():
        title_id = name.upper()
        if (facts.get('type', '').lower() != 'dir' or not TITLE_ID_RE.fullmatch(title_id)
                or title_id in games):
            continue
        pj = param_json(ps5, f'/user/appmeta/{name}/param.json')
        if pj is None:
            continue
        files = f'/system_ex/app/{name}'
        readable = 'eboot.bin' in (ps5.listing(files) or {})
        keep(Game(title_id, title_name(pj), str(pj.get('contentId', '')).upper(), 'installed',
                  f'/user/app/{name}', files if readable else None,
                  looks_retail(ps5.listing(files + '/sce_sys') if readable else None, pj)))
    return sorted(games.values(), key=lambda g: (not g.retail, g.name.startswith('('), g.name.lower()))


def lookup_game(ps5, query):
    games = find_games(ps5)
    wanted = query.strip()
    if TITLE_ID_RE.fullmatch(wanted.upper()):
        title_id = wanted.upper()
        for game in games:
            if game.title_id == title_id:
                return game
        saved = GAMES_DIR / title_id
        if ((saved / 'dlc_emu.ini').exists() or (saved / 'installed.json').exists()
                or (PRESETS_DIR / f'{title_id}.ini').exists()):
            say(f"{title_id} isn't on the PS5 right now; carrying on with what's saved for it.")
            return Game(title_id, title_id, kind='unknown')
        raise Stop(f'No game with the title ID {title_id} was found on the PS5.')
    words = wanted.lower().split()
    hits = [g for g in games if all(w in g.name.lower() for w in words)]
    if len(hits) > 1:
        narrower = ([g for g in hits if g.name.lower() == wanted.lower()]
                    or [g for g in hits if g.retail])
        if len(narrower) == 1:
            hits = narrower
    if not hits:
        raise Stop(f'No game on the PS5 matches "{query}". "python3 dlc_tool.py list --all" shows them all.')
    if len(hits) > 1:
        raise Stop(f'More than one game matches "{query}": '
                   + '; '.join(f'{g.name} ({g.title_id})' for g in hits) + '. Use the title ID instead.')
    return hits[0]


def cant_read(game):
    if game.kind == 'image':
        return (f"{game.name} is a disc image, and its files can only be read while it's running. "
                'Start the game, run this again, then fully close the game and start it once more.')
    if game.kind == 'installed':
        return f"Couldn't read {game.name}'s files (/system_ex/app/{game.title_id})."
    return f"Couldn't find {game.title_id}'s files on the PS5."


# ---------------------------------------------------------------- searching a game for DLC IDs

class Progress:
    """Shows how much of a download has arrived."""

    def __init__(self, name, size):
        self.name, self.size, self.last = name, size, 0.0
        self.live = sys.stdout.isatty()
        if not self.live:
            say(f'  reading {name}' + (f' ({mb(size)})' if size else '') + '...')

    def __call__(self, done):
        if self.live and time.monotonic() - self.last > 0.2:
            self.last = time.monotonic()
            total = f' of {mb(self.size)}' if self.size else ''
            print(f'\r  reading {self.name}: {mb(done)}{total}   ', end='', flush=True)

    def finish(self):
        if self.live:
            print(f'\r  read {self.name}' + ' ' * 40, flush=True)


def size_of(facts):
    try:
        return int(facts.get('size', ''))
    except ValueError:
        return None


def scan_targets(ps5, game):
    """The game's program files worth searching: [(folder, name, size)]."""
    root, out = game.files, []
    top = ps5.listing(root) or {}
    for name in ('eboot.bin', 'eboot2.bin'):
        if name in top:
            out.append((root, name, size_of(top[name])))
    for folder, listing in ((root, top), (root + '/sce_module', ps5.listing(root + '/sce_module') or {})):
        for name, facts in sorted(listing.items()):
            low = name.lower()
            if (facts.get('type', '').lower() == 'file' and low.endswith(('.prx', '.sprx'))
                    and low not in NOT_SCANNED):
                out.append((folder, name, size_of(facts)))
    for sub in UNITY_METADATA:      # Unity games keep their text in global-metadata.dat
        listing = ps5.listing(f'{root}/{sub}') or {}
        if 'global-metadata.dat' in listing:
            out.append((f'{root}/{sub}', 'global-metadata.dat', size_of(listing['global-metadata.dat'])))
            break
    return out


def find_ids_in(data):
    ids = [m.group(1).decode('ascii') for m in BIN_CONTENT_ID.finditer(data)]
    ids += [m.group(1).decode('utf-16-le') for m in BIN_CONTENT_ID_16.finditer(data)]
    labels = [m.group(1).decode('ascii') for m in BIN_LABEL.finditer(data)]
    return ids, labels


def could_be_label(label):
    """False for filler that only looks like a DLC label (see FILLER_RUNS)."""
    if len(set(label)) == 1:
        return False
    return not any(label in run or label[::-1] in run for run in FILLER_RUNS)


def drop_filler(ids, labels):
    """Set aside IDs and labels whose 16-character label is filler: (ids, labels, skipped)."""
    skipped = sorted({x[-16:] for x in ids + labels if not could_be_label(x[-16:])})
    return ([x for x in ids if could_be_label(x[-16:])],
            [x for x in labels if could_be_label(x)], skipped)


def scan_game(ip, game):
    """Search the game's program files for DLC IDs: (ids, labels, report lines)."""
    raw = game.kind != 'installed'    # an installed game's files are encrypted; ftpsrv unpacks them
    ids, labels, report = [], [], []
    with session(ip, raw=raw) as ps5:
        targets = scan_targets(ps5, game)
        if not targets:
            raise Stop(f"Couldn't find {game.name}'s program files in {game.files}.")
        say(f'Searching {game.name} for DLC IDs ({len(targets)} file{"s" * (len(targets) > 1)})...')
        for folder, name, size in targets:
            if size and size > MAX_SCAN_BYTES:
                report.append(f'{folder}/{name}: skipped, {mb(size)} is too big')
                continue
            progress = Progress(name, size)
            try:
                data = ps5.read(folder, name, progress)
            except ftplib.error_perm as e:
                progress.finish()
                report.append(f'{folder}/{name}: could not be read ({e})')
                continue
            progress.finish()
            found_ids, found_labels = find_ids_in(data)
            if name == 'global-metadata.dat':
                found_labels = []       # Unity's code names (CHINESELUNISOLAR...), never DLC labels
            found_ids, found_labels, skipped = drop_filler(found_ids, found_labels)
            line = (f'{folder}/{name}: {mb(len(data))}, {len(set(found_ids))} full IDs, '
                    f'{len(set(found_labels))} labels')
            if skipped:
                line += f'; skipped {brief(skipped)} (filler, not DLC IDs)'
            report.append(line)
            del data
            ids += found_ids
            labels += found_labels
    return ids, labels, report


def build_entries(game, ids, labels):
    """[(content_id, note)], one per label: this game's full IDs first, then others, then bare labels."""
    ordered = sorted(dict.fromkeys(ids), key=lambda cid: (not cid.startswith(game.prefix),
                                                          game.title_id not in cid))
    out, seen = [], {game.own_label}
    for cid in ordered:
        if cid[-16:] not in seen:
            seen.add(cid[-16:])
            out.append((cid, 'full ID found in the game'))
    for label in dict.fromkeys(labels):
        if label not in seen:
            seen.add(label)
            out.append((game.prefix + label, 'label found in the game; it may not be a DLC'))
    return out


def write_report(game, report, entries):
    lines = [f'DLC search of {game.name} ({game.title_id}), {time.strftime("%Y-%m-%d %H:%M")}', '']
    lines += report + ['', f'{len(entries)} DLC candidates:']
    lines += [f'  {cid}   ({note})' for cid, note in entries]
    (game.local / 'scan-report.txt').write_text('\n'.join(lines) + '\n', encoding='utf-8')


# ---------------------------------------------------------------- the DLC list (dlc_emu.ini)

def parse_ini(text):
    """Read a dlc_emu.ini the way dlc_emu does: (valid entries, problems).
    Raises Stop for the two mistakes that make dlc_emu ignore the whole file."""
    entries, problems, current = [], [], None
    for number, raw_line in enumerate(text.split('\n'), 1):
        line = raw_line.split('\r', 1)[0]
        if number == 1:
            line = line.lstrip('\ufeff')
        line = line.split('#', 1)[0].strip(' \t')
        if not line:
            continue
        if line.startswith('['):
            end = line.find(']')
            if end < 0:
                raise Stop(f'dlc_emu.ini line {number}: a "[" without "]" makes dlc_emu ignore the whole file.')
            section = line[1:end].strip(' \t').upper()
            if not section:
                raise Stop(f'dlc_emu.ini line {number}: an empty "[]" makes dlc_emu ignore the whole file.')
            if section in SECTIONS:
                current = {'section': section, 'line': number}
                entries.append(current)
            else:
                current = None
                problems.append(f'line {number}: unknown section [{section}], so dlc_emu skips that block')
        elif current is not None and '=' in line:
            key, value = (part.strip(' \t') for part in line.split('=', 1))
            current[key.lower().replace('_', '').replace('-', '')] = value
    good, labels = [], set()
    for entry in entries:
        cid = entry.get('contentid', '')
        label = entry.get('label') or entry.get('entitlementlabel') or cid[-16:]
        where = f'line {entry["line"]}'
        if cid and not CONTENT_ID_RE.fullmatch(cid):
            problems.append(f'{where}: "{cid}" isn\'t a valid DLC ID (36 characters, capital letters)')
        elif not label and not entry.get('servicelabel'):
            problems.append(f'{where}: the [{entry["section"]}] block has no content_id')
        elif label and label in labels:
            problems.append(f'{where}: {label} is listed twice; dlc_emu skips the second one')
        else:
            labels.add(label)
            entry['label'] = label
            good.append(entry)
    return good, problems


def ini_labels(path):
    entries, _ = parse_ini(path.read_text(encoding='utf-8', errors='replace'))
    return {e['label'] for e in entries}


def write_ini(path, game, entries):
    path.parent.mkdir(parents=True, exist_ok=True)
    text = (f'# dlc_emu.ini for {game.name} ({game.title_id})\n'
            f'# Made by dlc_tool.py on {time.strftime("%Y-%m-%d")}.\n'
            '# Each [PSAL] block marks one DLC as owned. Delete a block to drop that DLC,\n'
            f'# or add more with:  python3 dlc_tool.py add {game.title_id} <DLC ID>\n')
    text += ''.join(f'\n# {note}\n[PSAL]\ncontent_id={cid}\n' for cid, note in entries)
    with path.open('w', encoding='utf-8', newline='\n') as f:     # Path.write_text(newline=) is 3.10+
        f.write(text)


def append_entries(path, entries):
    text = path.read_text(encoding='utf-8', errors='replace')
    with path.open('a', encoding='utf-8', newline='\n') as f:
        if text and not text.endswith('\n'):
            f.write('\n')
        for cid, note in entries:
            f.write(f'\n# {note}\n[PSAL]\ncontent_id={cid}\n')


def nothing_found(game):
    return (f"No DLC IDs turned up in {game.name}'s program files. Some games keep them in their data instead.\n"
            "Look its add-ons up on the PS Store in a browser: each add-on page's address ends with its ID.\n"
            f'Add them with:  python3 dlc_tool.py add {game.title_id} <ID or store link>   (menu option 2)\n'
            'and then set it up again.')


def prepare_list(ip, game, rescan):
    """Make sure games/<TITLE_ID>/dlc_emu.ini exists. Returns its path, or None if there's nothing to list."""
    path = game.local / 'dlc_emu.ini'
    preset = PRESETS_DIR / f'{game.title_id}.ini'
    if not path.exists() and preset.exists():
        game.local.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(preset, path)
        say(f'Using the hand-made DLC list for {game.name} from presets/ '
            "(searching this game's program files doesn't find its DLC).")
        if not rescan:
            return path
    elif path.exists() and not rescan:
        say(f'Using the DLC list saved earlier: {path}')
        say('  (add --rescan, or use "Search the game for DLC again", to look for more)')
        return path
    if game.files is None:
        if path.exists():
            say(cant_read(game) + ' Keeping the saved list.')
            return path
        raise Stop(cant_read(game))
    ids, labels, report = scan_game(ip, game)
    entries = build_entries(game, ids, labels)
    game.local.mkdir(parents=True, exist_ok=True)
    write_report(game, report, entries)
    if path.exists():
        have = ini_labels(path)
        new = [e for e in entries if e[0][-16:] not in have]
        room = max(0, MAX_ENTRIES - len(have))
        if new:
            append_entries(path, new[:room])
            say(f'The search found {min(len(new), room)} new ID(s); added them to the saved list.')
        else:
            say("The search found nothing that isn't in the list already.")
        return path
    if not entries:
        say(nothing_found(game))
        return None
    if len(entries) > MAX_ENTRIES:
        say(f'Found {len(entries)} candidates; keeping the first {MAX_ENTRIES} (dlc_emu reads at most 32 KB).')
    write_ini(path, game, entries[:MAX_ENTRIES])
    return path


def summarize(path, limit=20):
    entries, problems = parse_ini(path.read_text(encoding='utf-8', errors='replace'))
    say(f'{len(entries)} DLC in the list ({path}):')
    for entry in entries[:limit]:
        say('  ' + (entry.get('contentid') or entry['label']))
    if len(entries) > limit:
        say(f'  ...and {len(entries) - limit} more')
    for problem in problems:
        say('  warning: ' + problem)
    return entries


def add_ids(ip, game, texts):
    """Add DLC IDs (or PS Store links, or bare 16-character labels) to the game's saved list."""
    found = []
    for text in texts:
        for part in text.replace(',', ' ').split():
            match = CONTENT_ID_IN_TEXT.search(part.upper())
            if match:
                found.append(match.group(0))
            elif re.fullmatch(r'[A-Z0-9]{16}', part.upper()):
                found.append(game.prefix + part.upper())
            else:
                raise Stop(f'"{part}" isn\'t a DLC ID. One looks like UP1234-PPSA01234_00-ABCDEFGH12345678; '
                           "pasting the add-on's PS Store link works too.")
    if not found:
        raise Stop('Nothing to add.')
    path = game.local / 'dlc_emu.ini'
    if not path.exists():
        try:
            prepare_list(ip, game, rescan=False)    # search the game first, so its own finds are kept
        except Stop as e:
            say(str(e))
        if not path.exists():
            write_ini(path, game, [])
    have = ini_labels(path)
    new = [cid for cid in dict.fromkeys(found) if cid[-16:] not in have]
    if new:
        append_entries(path, [(cid, 'added by hand') for cid in new])
    say(f'Added {len(new)} DLC to {path}' + (f' ({len(found) - len(new)} were listed already)'
                                            if len(found) > len(new) else '') + '.')
    return bool(new)


def show_list(game):
    path = game.local / 'dlc_emu.ini'
    if not path.exists():
        say('There is no DLC list for this game yet; "Set up" makes one.')
        return
    summarize(path, limit=60)
    say('You can edit that file in any text editor. Afterwards, run "Set up" again to send it to the PS5.')


# ---------------------------------------------------------------- installing and removing

def game_lib(ps5, game):
    """The game's own fakelib (fakelib2 first, as ShadowMountPlus checks): (folder, file names)."""
    if game.files is None or game.kind == 'installed':
        return None, []
    top = ps5.listing(game.files) or {}
    for name in ('fakelib2', 'fakelib'):
        if top.get(name, {}).get('type', '').lower() == 'dir':
            folder = f'{game.files}/{name}'
            files = sorted(n for n, f in (ps5.listing(folder) or {}).items()
                           if f.get('type', '').lower() == 'file')
            return folder, files
    return None, []


def lib_name(dest_listing, own_folder):
    if 'fakelib2' in dest_listing:
        return 'fakelib2'
    if 'fakelib' in dest_listing:
        return 'fakelib'
    return 'fakelib2' if own_folder and own_folder.endswith('/fakelib2') else 'fakelib'


def competing_backports(ps5, game):
    """Backport folders ShadowMountPlus would pick instead of (or that would be hidden by) ours."""
    scan_paths, _, _ = smp_settings(ps5)
    out = []
    for root in dict.fromkeys(scan_paths + [BACKPORTS.rsplit('/', 1)[0]]):
        folder = f'{root}/backports'
        for name in ps5.listing(folder) or {}:
            path = f'{folder}/{name}'
            if name.upper().startswith(game.title_id) and path != game.dest:
                out.append(path)
    return out


def backup(ps5, game, stamp, folder, name):
    where = folder[len(BACKPORTS):].strip('/').replace('/', '_') or 'backports'
    saved = game.local / 'backups' / stamp / where / name
    saved.parent.mkdir(parents=True, exist_ok=True)
    saved.write_bytes(ps5.read(folder, name))
    return saved


def unpack_dlc_emu_zip():
    """Copy dlc_emu's modules out of its release zip (in modules/, or next to the tool).
    Returns the builds ('nolog', 'log') it unpacked."""
    wanted = {m.lower(): m for m in MODULES}
    for zip_path in sorted(set(MODULES_DIR.glob('*.zip')) | set(HERE.glob('*.zip'))):
        builds = []
        try:
            with zipfile.ZipFile(zip_path) as z:
                found = {}
                for info in z.infolist():
                    parts = info.filename.replace('\\', '/').lower().split('/')
                    if (len(parts) >= 2 and parts[-2] in ('nolog', 'log') and parts[-1] in wanted
                            and info.file_size < (16 << 20)):
                        found.setdefault(parts[-2], {})[wanted[parts[-1]]] = info
                builds = [b for b, files in found.items() if len(files) == len(MODULES)]
                for build in builds:
                    for name, info in found[build].items():
                        data = z.read(info)
                        if data[:4] != SELF_MAGIC:
                            raise Stop(f'{zip_path.name}: {build}/{name} is not a signed module.')
                        out = MODULES_DIR / build / name
                        out.parent.mkdir(parents=True, exist_ok=True)
                        out.write_bytes(data)
        except (zipfile.BadZipFile, OSError):
            continue
        if builds:
            say(f"Unpacked dlc_emu's modules ({', '.join(sorted(builds))}) from {zip_path.name}.")
            return builds
    return []


def module_files(build):
    """dlc_emu's three modules for this build ('nolog' or 'log'): {name: bytes}."""
    folder = MODULES_DIR / build
    if not all((folder / m).is_file() for m in MODULES):
        unpack_dlc_emu_zip()
    if not all((folder / m).is_file() for m in MODULES):
        raise Stop(f"dlc_emu's modules aren't here yet ({folder}); they don't come with this tool.\n"
                   f'Download the latest dlc_emu release (the .zip file) from {DLC_EMU_URL}\n'
                   f'and put it in {MODULES_DIR}  (no need to unzip it). Then try again.')
    out = {}
    for name in MODULES:
        data = (folder / name).read_bytes()
        if data[:4] != SELF_MAGIC:
            raise Stop(f'modules/{build}/{name} is not a signed module; refusing to send it.')
        out[name] = data
    return out


def save_manifest(game, lib, carried, build):
    game.local.mkdir(parents=True, exist_ok=True)
    (game.local / 'installed.json').write_text(json.dumps({
        'title_id': game.title_id, 'name': game.name, 'folder': game.dest, 'lib': lib,
        'carried': carried, 'build': build, 'when': time.strftime('%Y-%m-%d %H:%M:%S')}, indent=2),
        encoding='utf-8')


def load_manifest(game):
    try:
        return json.loads((game.local / 'installed.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def install(ip, game, ini_path, build, yes, modules):
    ini = ini_path.read_bytes()
    if len(ini) > INI_LIMIT:
        raise Stop(f'{ini_path} is {len(ini)} bytes; dlc_emu reads at most {INI_LIMIT}. Remove some entries.')
    entries, _ = parse_ini(ini.decode('utf-8', 'replace'))
    if not entries:
        raise Stop('The DLC list has no usable entries, so there is nothing to install.')
    if game.kind == 'image' and game.files is None:
        raise Stop(cant_read(game))
    with session(ip) as ps5:
        others = competing_backports(ps5, game)
        if others:
            raise Stop('There is already a backport folder for this game: ' + ', '.join(others)
                       + f'.\nShadowMountPlus uses only one per game, so either that one or {game.dest} '
                       'would be ignored. Nothing was changed; move or merge that folder first.')
        dest_listing = ps5.listing(game.dest) or {}
        own_folder, own_files = game_lib(ps5, game)
        lib = lib_name(dest_listing, own_folder)
        libdir = f'{game.dest}/{lib}'
        wanted = {(game.dest, 'dlc_emu.ini'): ini}
        for module, data in modules.items():
            wanted[(libdir, module)] = data
        carried = []
        for name in own_files:      # our fakelib replaces the game's own one, so bring its files along
            if name in MODULES:
                say(f'  note: {game.name} ships its own {name}; the dlc_emu one replaces it.')
            elif name.lower() != 'libkernel.sprx':    # ShadowMountPlus strips that one anyway
                wanted[(libdir, name)] = bytes(ps5.read(own_folder, name))
                carried.append(name)
        if game.files is None:
            say(f"  note: {game.name}'s files can't be read, so a fakelib folder of its own couldn't be checked.")

        listings = {}

        def current(folder):
            if folder not in listings:
                listings[folder] = ps5.listing(folder)
            return listings[folder]
        mkdirs = [p for p in (BACKPORTS, game.dest, libdir) if current(p) is None]
        plan = []
        for (folder, name), data in wanted.items():
            here = current(folder) or {}
            if name not in here:
                action = 'add'
            elif sha(ps5.read(folder, name)) == sha(data):
                action = 'same'
            else:
                action = 'replace'
            plan.append((action, folder, name, data))
        extras = []
        for folder, shown_as in ((game.dest, ''), (libdir, lib + '/')):
            ours = {n for (f, n) in wanted if f == folder} | {lib}
            extras += [shown_as + n for n in sorted(current(folder) or {}) if n not in ours]

        say(f'\nDLC unlock for {game.name} ({build} build of dlc_emu), on the PS5:')
        for path in mkdirs:
            say(f'  make folder   {path}')
        for action, folder, name, data in plan:
            label = {'add': 'add', 'same': 'keep (same)', 'replace': 'replace'}[action]
            why = ' (from the game\'s own fakelib)' if name in carried else ''
            say(f'  {label:13} {folder}/{name}{why}')
        if extras:
            say(f'  leave alone   {len(extras)} other item(s) in {game.dest}: {brief(extras)}')
            say("                (they aren't part of the DLC unlock; ShadowMountPlus saves copies "
                'of game files there while the game runs)')
        if not mkdirs and all(action == 'same' for action, *_ in plan):
            save_manifest(game, lib, carried, build)
            say('Already set up like this; nothing to change.')
            return True
        if not go_ahead('Make these changes on the PS5?', yes):
            return False

        stamp = time.strftime('%Y%m%d-%H%M%S')
        for path in mkdirs:
            ps5.mkdir(path)
        for action, folder, name, data in plan:
            if action == 'replace':
                say(f'  saved the old {name} to {backup(ps5, game, stamp, folder, name)}')
            if action != 'same':
                ps5.put(folder, name, data)
                say(f'  wrote {folder}/{name}')
        for (folder, name), data in wanted.items():
            if sha(ps5.read(folder, name)) != sha(data):
                raise Stop(f'{folder}/{name} does not match after installing.')
    save_manifest(game, lib, carried, build)
    say(f'Done; every file reads back correctly. Fully close {game.name} if it is open, then start it.')
    return True


def remove(ip, game, yes):
    with session(ip) as ps5:
        dest_listing = ps5.listing(game.dest)
        if dest_listing is None:
            say(f'{game.name} has no DLC unlock on the PS5 ({game.dest} doesn\'t exist).')
            return True
        lib = 'fakelib2' if 'fakelib2' in dest_listing else 'fakelib'
        libdir = f'{game.dest}/{lib}'
        lib_listing = ps5.listing(libdir) or {}
        manifest = load_manifest(game)
        if manifest is not None:
            carried = manifest.get('carried') or []
        else:   # set up some other way: treat exact copies of the game's own fakelib files as ours
            own_folder, own_files = game_lib(ps5, game)
            carried = [n for n in own_files if n in lib_listing and n not in MODULES
                       and sha(ps5.read(own_folder, n)) == sha(ps5.read(libdir, n))]
        targets = [(game.dest, n) for n in ('dlc_emu.ini', 'dlc_emu.log') if n in dest_listing]
        targets += [(libdir, n) for n in list(MODULES) + list(carried) if n in lib_listing]
        if not targets:
            say(f'None of the DLC unlock files are in {game.dest}; nothing to remove.')
            return True
        say(f'\nRemove the DLC unlock for {game.name}:')
        for folder, name in targets:
            say(f'  remove        {folder}/{name}')
        say('  then remove the folders, if nothing else is left in them')
        if not go_ahead('Remove it?', yes):
            return False
        stamp = time.strftime('%Y%m%d-%H%M%S') + '-removed'
        for folder, name in targets:
            backup(ps5, game, stamp, folder, name)
            ps5.delete(folder, name)
            say(f'  removed {folder}/{name}')
        for folder in (libdir, game.dest):
            left = ps5.listing(folder)
            if left is None:
                continue
            if left:
                say(f"  left {folder} in place, because it also holds things that aren't "
                    f'part of the DLC unlock: {brief(sorted(left))}')
                break
            ps5.rmdir(folder)
            say(f'  removed the empty folder {folder}')
    with contextlib.suppress(OSError):
        (game.local / 'installed.json').unlink()
    say(f'Done. Copies of the removed files are in {game.local / "backups" / stamp}.')
    return True


def unlock_status(ps5, game, backports_listing):
    if game.title_id not in backports_listing:
        return ''
    dest_listing = ps5.listing(game.dest) or {}
    lib = 'fakelib2' if 'fakelib2' in dest_listing else 'fakelib'
    lib_listing = ps5.listing(f'{game.dest}/{lib}') or {}
    modules = sum(m in lib_listing for m in MODULES)
    if 'dlc_emu.ini' in dest_listing and modules == len(MODULES):
        try:
            entries, _ = parse_ini((ps5.read_file(game.dest + '/dlc_emu.ini') or b'').decode('utf-8', 'replace'))
        except Stop:
            return 'ON, but its list has errors'
        return f'ON ({len(entries)} DLC)'
    if 'dlc_emu.ini' in dest_listing or modules:
        return 'partly set up'
    return ''


def all_statuses(ps5, games):
    backports_listing = ps5.listing(BACKPORTS) or {}
    return {g.title_id: unlock_status(ps5, g, backports_listing) for g in games}


def print_games(games, statuses, show_all):
    shown = [g for g in games if g.retail or show_all]
    say(f'  #  {"Game":40} {"Title ID":10} DLC unlock')
    for number, game in enumerate(shown, 1):
        name = game.name if len(game.name) <= 40 else game.name[:37] + '...'
        note = '   (start it to read its files)' if game.files is None and game.kind == 'image' else ''
        say(f'{number:3}  {name:40} {game.title_id:10} {statuses.get(game.title_id) or "-"}{note}')
    hidden = len(games) - len(shown)
    if hidden:
        say(f'     (plus {hidden} homebrew or non-game app{"s" * (hidden > 1)}, not shown)')
    return shown


# ---------------------------------------------------------------- commands and the menu

def do_setup(args, game, rescan):
    build = 'log' if args.log else 'nolog'
    modules = module_files(build)       # before the search, so a missing download shows up first
    path = prepare_list(args.ps5, game, rescan)
    if path is None:
        return False
    summarize(path)
    return install(args.ps5, game, path, build, args.yes, modules)


def refresh_status(args, game, statuses):
    try:
        with session(args.ps5) as ps5:
            statuses[game.title_id] = unlock_status(ps5, game, ps5.listing(BACKPORTS) or {})
    except (Stop, OSError, EOFError, ftplib.Error):
        pass


def game_menu(args, game, statuses):
    while True:
        say(f'\n{game.name} ({game.title_id})   DLC unlock: {statuses.get(game.title_id) or "off"}')
        say('  1  Set up the DLC unlock (or update it)')
        say('  2  Add a DLC by hand (its ID or PS Store link)')
        say('  3  Search the game for DLC again')
        say('  4  Show the DLC list')
        say('  5  Remove the DLC unlock')
        say('  B  Back to the game list')
        choice = prompt('Choose: ')
        if choice is None or choice.lower() in ('b', 'back', 'q'):
            return
        try:
            if choice in ('1', '3'):
                do_setup(args, game, rescan=(choice == '3'))
            elif choice == '2':
                text = prompt('Paste the DLC ID(s) or PS Store link(s), separated by spaces: ')
                if text and add_ids(args.ps5, game, [text]) and ask('Send the updated list to the PS5 now?'):
                    do_setup(args, game, rescan=False)
            elif choice == '4':
                show_list(game)
                continue
            elif choice == '5':
                remove(args.ps5, game, args.yes)
            else:
                say('Type 1 to 5, or B.')
                continue
        except Stop as e:
            say(str(e))
        except (OSError, EOFError, ftplib.Error) as e:
            say(f'The connection to the PS5 failed ({type(e).__name__}: {e}). Try again.')
        refresh_status(args, game, statuses)


def menu_settings(args):
    """S in the menu: change the settings, then use them. True if anything changed."""
    try:
        if change_settings() != 0:
            return False
        args.ps5 = apply_settings()
    except Stop as e:
        say(str(e))
        return False
    return True


def menu(args):
    global INTERACTIVE
    INTERACTIVE = True
    say(f'PS5 DLC Tool {VERSION}   (PS5 at {args.ps5}, FTP port {FTP_PORT})')
    games, statuses, show_all = None, {}, args.all
    while True:
        if games is None:
            try:
                with session(args.ps5) as ps5:
                    say('\nLooking for games on the PS5...')
                    games = find_games(ps5)
                    statuses = all_statuses(ps5, games)
            except (Stop, OSError, EOFError, ftplib.Error) as e:
                say(str(e))
                choice = prompt("\nT to try again, S to change the PS5's address or FTP port, or Q to quit: ")
                if choice and choice.lower() == 't':
                    continue
                if choice and choice.lower() == 's':
                    menu_settings(args)
                    continue
                return 1
        say('')
        shown = print_games(games, statuses, show_all)
        choice = prompt("\nType a game's number, A to show/hide homebrew, R to refresh, "
                        'S for settings, or Q to quit: ')
        if choice is None or choice.lower() in ('q', 'quit', 'exit'):
            return 0
        if choice.lower() == 'r':
            games = None
        elif choice.lower() == 's':
            if menu_settings(args):
                games = None
        elif choice.lower() == 'a':
            show_all = not show_all
        elif choice.isdigit() and 1 <= int(choice) <= len(shown):
            game_menu(args, shown[int(choice) - 1], statuses)
        else:
            say('Type one of the numbers in the list.')


def main(argv=None):
    global INTERACTIVE
    with contextlib.suppress(AttributeError, ValueError):
        sys.stdout.reconfigure(errors='replace')
    ap = argparse.ArgumentParser(prog='dlc_tool.py', description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('command', nargs='?', default='menu',
                    choices=('menu', 'list', 'setup', 'add', 'remove', 'settings', 'start-ftp'))
    ap.add_argument('game', nargs='?', help='title ID, or words from the name')
    ap.add_argument('ids', nargs='*', help='for add: DLC IDs or PS Store links')
    ap.add_argument('--yes', action='store_true', help="don't ask before changing anything")
    ap.add_argument('--rescan', action='store_true', help='search the game for DLC again (keeps the list)')
    ap.add_argument('--log', action='store_true', help="use dlc_emu's logging build")
    ap.add_argument('--all', action='store_true', help='list homebrew apps too')
    ap.add_argument('--ps5', metavar='IP', help="the PS5's address (saved in settings.ini on the first run)")
    ap.add_argument('--port', type=port_arg, metavar='PORT',
                    help=f'the FTP server\'s port (default {DEFAULT_FTP_PORT}, or as saved)')
    ap.add_argument('--version', action='version', version=f'PS5 DLC Tool {VERSION}')
    args = ap.parse_args(argv)
    INTERACTIVE = sys.stdin.isatty() or args.command in ('menu', 'settings')
    try:
        if args.command == 'settings':
            return change_settings(args.ps5, args.port)
        args.ps5 = apply_settings(args.ps5, args.port)
        if args.command == 'menu':
            return menu(args)
        if args.command == 'start-ftp':
            return 0 if start_ftp(args.ps5) else 1
        if args.command == 'list':
            with session(args.ps5) as ps5:
                say('Looking for games on the PS5...')
                games = find_games(ps5)
                statuses = all_statuses(ps5, games)
            print_games(games, statuses, args.all)
            return 0
        if not args.game:
            raise Stop(f'Which game? For example:  python3 dlc_tool.py {args.command} PPSA01234')
        query = args.game if args.command == 'add' else ' '.join([args.game] + args.ids)
        with session(args.ps5) as ps5:
            game = lookup_game(ps5, query)
        say(f'{game.name} ({game.title_id})')
        if args.command == 'setup':
            do_setup(args, game, args.rescan)
        elif args.command == 'add':
            if not args.ids:
                raise Stop('Put the DLC ID(s) or PS Store link(s) after the game.')
            if add_ids(args.ps5, game, args.ids):
                say(f'Send the new list to the PS5 with:  python3 dlc_tool.py setup {game.title_id}')
        elif args.command == 'remove':
            remove(args.ps5, game, args.yes)
        return 0
    except Stop as e:
        say(str(e))
        return 1
    except KeyboardInterrupt:
        say('\nStopped.')
        return 1
    except (OSError, EOFError, ftplib.Error) as e:
        say(f'The connection to the PS5 failed ({type(e).__name__}: {e}). Run the same command again.')
        return 1


if __name__ == '__main__':
    sys.exit(main())
