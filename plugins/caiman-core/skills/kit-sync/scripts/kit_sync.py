#!/usr/bin/env python3
"""Install or update the Caiman workspace kit in a member's business folder.

  python3 kit_sync.py status     --folder "<business folder>"
  python3 kit_sync.py install    --folder "<business folder>" --zip "<kit zip>"
  python3 kit_sync.py install    --folder "<business folder>" --descriptor "<saved get_kit_download result>"
  python3 kit_sync.py download   --descriptor "<saved get_kit_download result>" --out "<folder>"
  python3 kit_sync.py tidy       --folder "<business folder>"
  python3 kit_sync.py move-aside --folder "<business folder>" --path ".claude/skills/<name>"

For a hosted folder, run the mounted kit's installer after each release:
  python3 "Install tools/install_kit.py" --refresh-only --project-root "<business folder>" --json
This runs the installer's after-update steps without placing the kit in the folder.
Repeat the command to resume a partial refresh. A completed refresh exits 0.

What it keeps: everything the member made. MEMORY.md, memory/, knowledge/, data, reports, outputs and every other file that
isn't part of the kit stay exactly as they are. CLIENT_RULES.md is the member's: earlier kits kept Caiman's own rules in it
too, and an install takes those out.

What it replaces: kit files. The old copy of each moves to _previous-kit/<date>/ inside the business folder first, so nothing
is deleted, and the summary names every file the member had changed and where their version is. A file an earlier kit shipped
and this one doesn't goes there too, also when a kit was unzipped by hand: Install tools/earlier-files.txt in the kit says
which files those were. CLAUDE.md is merged: only the section between the CAIMAN KIT START and CAIMAN KIT END lines is
replaced, and the member's own notes outside it stay as they are.

Kits through 1.4.0 put skills in .claude/skills/. A kit ships none now: an install moves those aside, also one the member changed, and
names it. The member's own skills stay. Older copies elsewhere (.agents/skills, .caiman-tools, the retired Skills/ folder, renamed
copies) move aside only when they are unchanged; move-aside moves a changed one if the member wants.

tidy does the putting aside alone, for the kit that is already in the folder: an older plugin's installer doesn't know what this kit
dropped, and unpacking a zip by hand puts nothing aside. The first sync after an update runs it by itself.

An install ends by reading the folder's saved reports into its database with the new kit (FACT_ETL.py sync), so the next Daily
Check starts current.

Downloads use this computer's HTTPS_PROXY / HTTP_PROXY / NO_PROXY settings. The
server or --sha256 can supply a checksum for the zip. A kit with a file manifest
also has its contents checked before any files are moved.

Standard-library Python 3.8+ in one file. The same program ships inside every kit
as "Install tools/install_kit.py", so a kit on the member's computer can update
itself.
"""
from __future__ import annotations

import argparse
from contextvars import ContextVar
import datetime as dt
import errno
import hashlib
import http.client
import json
import math
import os
import re
import shlex
import shutil
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from pathlib import Path

sys.dont_write_bytecode = True

PROGRAM_VERSION = '0.3.12'
TIER_NAMES = {'vip': 'Caiman VIP', 'gls-plus': 'Caiman GLS+'}
DOWNLOAD_HOST = 'tools.caimandata.ai'
DOWNLOAD_PATH_PREFIX = '/api/kit-download/'
PREVIOUS_DIR = '_previous-kit'
PLUGIN_OWN_SKILLS = ('caiman', 'kit-sync')
MAX_ZIP_BYTES = 1024 * 1024 * 1024
MAX_EXPANDED_BYTES = 2 * 1024 * 1024 * 1024
MAX_SKILL_COPY_FILES = 5000

# Top-level names a kit zip never writes into the business folder: the member's
# own records and Caiman's bookkeeping folders.
MEMBER_OWNED_TOP = {
    'client_rules.md', 'memory.md', 'memory', 'knowledge', 'caiman_current.md',
    '.caiman', '.claude', '.agents', '.git', PREVIOUS_DIR.lower(),
    'vip machine', 'gls plus workspace', 'gls_plus_config.json', 'first_week_state.json',
}
JUNK_FILES = {'.ds_store', 'thumbs.db', 'desktop.ini'}
JUNK_DIRS = {'__macosx', '__pycache__'}
# Where older kits and agents left skill copies. Caiman reads none of them now.
SKILL_COPY_FOLDERS = ('.claude/skills', '.agents/skills')
# Where the kit's own skills go (0.3.1 and later). The rest of .claude/ belongs to the member.
KIT_SKILLS = '.claude/skills'
TOOLS_CACHE = '.caiman-tools'
OLD_SKILLS_FOLDER = 'Skills'
# Errors that mean this program isn't allowed to change a place, as opposed to a file being busy or missing.
# Some Claude apps keep Claude's tools out of the .claude folder in the folders they share.
BLOCKED_ERRNOS = (errno.EACCES, errno.EPERM, errno.EROFS)
# Windows: the file is open in another program (a sharing or lock violation). Closing it lets a second run finish.
SHARING_ERRORS = (32, 33)
SKILLS_BY_HAND = "the caiman skill's references/setup-check.md says how"

# Ephemeral Cowork / cloud VM session mount path normalization.
SESSION_MOUNT = re.compile(r'^/sessions/[^/]+/mnt/([^/]+)((?:/.*)?)$')
SESSION_MOUNT_TEXT = re.compile(r'/sessions/[^/]+/mnt/([^/]+)((?:/[^\s"\']*)?)')


def portable_path(path):
    """Normalize ephemeral /sessions/<id>/mnt/<name>/... paths to $HOME/mnt/<name>/..."""
    text = str(path)
    if '/sessions/' not in text:
        return text
    match = SESSION_MOUNT.match(text) if text.startswith('/sessions/') else None
    if match:
        return '$HOME/mnt/' + match.group(1) + match.group(2)
    return SESSION_MOUNT_TEXT.sub(lambda m: '$HOME/mnt/' + m.group(1) + m.group(2), text)


def portable_values(value):
    if isinstance(value, str):
        return portable_path(value)
    if isinstance(value, list):
        return [portable_values(item) for item in value]
    if isinstance(value, tuple):
        return [portable_values(item) for item in value]
    if isinstance(value, dict):
        return {k: portable_values(v) for k, v in value.items()}
    return value


# The business's VIP Machine and the kit's template of it.
MACHINE_DIR = 'VIP Machine'
MACHINE_TEMPLATE = 'Operating Framework/VIP Machine'
# Its settings, once the sync has taken over what Caiman V2 needs from them. Left there, the installers of plugins 1.0.0 to 1.0.5
# look for the machine's programs beside them and stop the next kit half way.
MACHINE_SETTINGS = ('VIP Machine/config/brand.json', 'VIP Machine/.caiman-runtime-updates', 'VIP Machine/.caiman-engine.lock')
TAKEN_OVER = '.caiman/taken-over.json'
CLAUDE_FILE = 'CLAUDE.md'
CLAUDE_MOVED = 'CLAUDE.md as it was before this update'
BLOCK_START = ('<!-- CAIMAN KIT START: kit-sync replaces this section when the kit is updated. '
               'Keep your own notes outside it. -->')
BLOCK_END = '<!-- CAIMAN KIT END -->'
START_RE = re.compile(r'<!--\s*CAIMAN[\s_-]*KIT[\s_-]*(?:START|BEGIN)\b.*?-->', re.I | re.S)
END_RE = re.compile(r'<!--\s*CAIMAN[\s_-]*KIT[\s_-]*END\b.*?-->', re.I | re.S)
# The sections older kits added to CLAUDE.md: an installer's guide, and what Caiman 1.0.3 and 1.0.4 wrote for V2, whose weekly steps name
# scripts that are gone. The new section replaces them.
OLD_START_RE = re.compile(r'<!--\s*CAIMAN[\s_-]*(?:CURRENT[\s_-]*GUIDE[\s_-]*BEGIN|V2[\s_-]*(?:START|BEGIN))\s*-->', re.I)
OLD_END_RE = re.compile(r'<!--\s*CAIMAN[\s_-]*(?:CURRENT[\s_-]*GUIDE|V2)[\s_-]*END\s*-->', re.I)
GUIDE_TITLE_RE = re.compile(r'\s*(?:# (?:Caiman|This is a Caiman) (?:VIP|GLS\+)|For guided setup, a returning visit)')      # how each kit's CLAUDE.md began
# Pages earlier kits wrote and nothing keeps up now: a plan, a first-week record, and a note on which kit is here.
OLD_PAGES = ('CAIMAN PLAN.md', 'FIRST_WEEK_STATE.json', 'CAIMAN_CURRENT.md')

# CLIENT_RULES.md is the member's. Kits up to 1.0.5 kept a marked block of Caiman's own rules in it; an install takes them out.
RULES_FILE = 'CLIENT_RULES.md'
RULES_MOVED = 'CLIENT_RULES.md as it was before this update'
MEMBER_RULES_HEADING = '## My rules and answers'
RULES_START_RE = re.compile(r'<!--\s*CAIMAN[\s_-]*RULES[\s_-]*(?:START|BEGIN)\b.*?-->', re.I | re.S)
RULES_END_RE = re.compile(r'<!--\s*CAIMAN[\s_-]*RULES[\s_-]*END\b.*?-->', re.I | re.S)
# What happened to each item that was moved into _previous-kit (the "kind" in results).
KIND_OLDER = 'older kit files'
KIND_EDITED = 'kit files you had changed'
KIND_UNRECORDED = 'files already here under a kit file name'
KIND_IN_WAY = 'items in the way of kit files'
KIND_IN_WAY_FOLDER = 'files in the way of kit folders'
KIND_RETIRED = 'kit parts no longer in the kit'
KIND_RETIRED_EDITED = 'kit parts no longer in the kit that you had changed'
KIND_SIDE = 'older side-by-side kit copies'
KIND_SKILLS = 'unchanged skill copies from earlier Caiman kits'
KIND_ASIDE = 'skill copies moved aside at your request'
KIND_SKILL_CHANGED = 'skill copies you had changed'
# Kinds that can hold the member's own work. Each one is named on its own in the summary.
PERSONAL_KINDS = (KIND_EDITED, KIND_UNRECORDED, KIND_IN_WAY, KIND_IN_WAY_FOLDER, KIND_RETIRED_EDITED,
                  KIND_SKILL_CHANGED)

# Every file an earlier kit shipped (path -> the first characters of each SHA-256 it had), under RULES_LINES the lines Caiman's
# own rules had in CLIENT_RULES.md, and under GUIDE_LINES the lines of each kit's CLAUDE.md. SKILL_TREE and SKILL_PAGE + name are the skill folders (tree_digest) and SKILL.md
# files of kits from before October 2026. The table comes from the kit being installed, else from the one in the folder, and
# only recognizes copies: an unchanged one is Caiman's, anything else is the member's.
EARLIER_TABLE = 'Install tools/earlier-files.txt'
RULES_LINES, GUIDE_LINES, SKILL_TREE, SKILL_PAGE = 'rules lines', 'guide lines', 'skill tree ', 'skill page '
MARK = 10
_EARLIER = {}


def use_earlier_table(raw):
    _EARLIER.clear()
    for line in raw.decode('utf-8', 'replace').splitlines():
        if '|' in line and not line.startswith('#'):
            rel, marks = line.rsplit('|', 1)
            _EARLIER[rel] = frozenset(marks.split())


def shipped_before(rel, digest):
    """True when an earlier Caiman kit shipped exactly this file at this path."""
    return digest[:MARK] in _EARLIER.get(rel, ())


class KitSyncError(Exception):
    """A problem, explained in plain language, with what to do next."""
    exit_code = 1


class NeedsConfirmation(KitSyncError):
    """The member has to agree before this install can go ahead."""
    exit_code = 3


# ---------------------------------------------------------------- small helpers

def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def read_json(path):
    """Parsed JSON from a file, or None when it is missing or unreadable."""
    try:
        with open(path, 'r', encoding='utf-8-sig') as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def as_dict(value):
    return value if isinstance(value, dict) else {}


def json_bytes(value):
    return (json.dumps(value, indent=2, ensure_ascii=False) + '\n').encode('utf-8')


def norm_tier(value):
    """'vip' or 'gls-plus' from the spellings kits and servers use, else None."""
    if not isinstance(value, str):
        return None
    key = re.sub(r'[\s_]+', '-', value.strip().lower())
    return {'vip': 'vip', 'gls-plus': 'gls-plus', 'glsplus': 'gls-plus', 'gls+': 'gls-plus'}.get(key)


def tier_name(tier):
    return TIER_NAMES.get(tier, 'Caiman')


def parse_version(value):
    if isinstance(value, str):
        match = re.fullmatch(r'\s*v?(\d+)\.(\d+)(?:\.(\d+))?\s*', value)
        if match:
            return tuple(int(part or 0) for part in match.groups())
    return None


def now_utc():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')


def stamp():
    return dt.datetime.now().strftime('%Y%m%d-%H%M%S')


def clean_rel(name):
    """A safe relative path using '/' separators, or None when the path is unsafe."""
    if not isinstance(name, str):
        return None
    name = name.replace('\\', '/')
    if not name or name.startswith('/') or '\x00' in name:
        return None
    parts = [part for part in name.split('/') if part not in ('', '.')]
    if not parts or '..' in parts or re.match(r'^[A-Za-z]:', parts[0]):
        return None
    if any(ord(ch) < 32 for part in parts for ch in part):
        return None
    return '/'.join(parts)


def is_junk(rel):
    parts = rel.split('/')
    return (any(part.lower() in JUNK_DIRS for part in parts[:-1])
            or parts[-1].lower() in JUNK_FILES or parts[-1].lower() in JUNK_DIRS or parts[-1].endswith('.pyc'))


def member_owned(rel):
    if rel.startswith(KIT_SKILLS + '/'):
        return False                  # the kit's skills live here; the rest of .claude/ is the member's
    return rel.split('/')[0].lower() in MEMBER_OWNED_TOP


def kit_skill_dirs(files):
    """Names of the skills a kit (relative path -> data) installs in .claude/skills/."""
    lead = KIT_SKILLS + '/'
    return sorted({rel[len(lead):].split('/', 1)[0] for rel in files if rel.startswith(lead) and rel.count('/') >= 3})


def in_claude(rel):
    """True for .claude itself and everything inside it."""
    return rel == '.claude' or rel.startswith('.claude/')


def skill_of(rel):
    """The skill folder name of a path inside .claude/skills/, or None."""
    lead = KIT_SKILLS + '/'
    return rel[len(lead):].split('/', 1)[0] if rel.startswith(lead) and len(rel) > len(lead) else None


def claude_skills_access(root):
    """How far this program may go in the business folder's .claude/skills: 'ok', 'read-only' (it can look
    inside but not change anything there) or 'hidden' (it can't even look). Some Claude apps keep Claude's
    tools out of the .claude folder in the folders they share. Nothing here changes the folder."""
    path, deepest = root, None
    for part in KIT_SKILLS.split('/'):
        path = path / part
        try:
            info = os.lstat(str(path))
        except OSError as error:
            if error.errno in BLOCKED_ERRNOS:
                return 'hidden'
            break                                     # not there yet: the install creates it
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            return 'ok'                               # a link or a file in the way: the install deals with it
        try:
            os.listdir(str(path))
        except OSError as error:
            return 'hidden' if error.errno in BLOCKED_ERRNOS else 'ok'
        deepest = path
    if deepest is not None and not os.access(str(deepest), os.W_OK | os.X_OK):
        return 'read-only'
    return 'ok'


def skill_folder_access(folder):
    """How far this program may go in an existing skill folder: 'ok', 'read-only' (it can read everything there
    but not change it) or 'unreadable' (it can't read part of it). Another program may have part of it open, or
    its permissions keep this program out. A missing folder is 'ok'. Junk (.DS_Store, __pycache__ and the like)
    doesn't count. Nothing here changes the folder."""
    try:
        info = os.lstat(str(folder))
    except OSError as error:
        return 'unreadable' if error.errno in BLOCKED_ERRNOS else 'ok'
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        return 'ok'                                   # a link or a file in the way: the install deals with it
    pending, seen, access = [str(folder)], 0, 'ok'
    while pending:
        current = pending.pop()
        if not os.access(current, os.R_OK | os.X_OK):
            return 'unreadable'
        if not os.access(current, os.W_OK):
            access = 'read-only'
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    seen += 1
                    if seen > MAX_SKILL_COPY_FILES:
                        return access                 # too big to check here; a refusal shows up at install time
                    name = entry.name.lower()
                    if name in JUNK_FILES or name in JUNK_DIRS or name.endswith('.pyc'):
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        pending.append(entry.path)
                    elif entry.is_file(follow_symlinks=False) and not os.access(entry.path, os.R_OK):
                        return 'unreadable'
        except OSError as error:
            if error.errno in BLOCKED_ERRNOS:
                return 'unreadable'
            return access                             # gone or busy: the install says so if it matters
    return access


def skill_is_current(root, name, kit_files):
    """True when every file the kit ships in this skill is already in .claude/skills/<name>, byte for byte."""
    lead = '{}/{}/'.format(KIT_SKILLS, name)
    for rel, data in kit_files.items():
        if not rel.startswith(lead):
            continue
        path = root / rel
        try:
            st = os.lstat(str(path))
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode) or st.st_size != len(data) or path.read_bytes() != data:
                return False
        except OSError:
            return False
    return True


def exists(path):
    return path.exists() or path.is_symlink()


def unique_path(path):
    """path itself if it is free, otherwise 'name (2).ext', 'name (3).ext', ..."""
    if not exists(path):
        return path
    counter = 2
    while True:
        candidate = path.with_name('{} ({}){}'.format(path.stem, counter, path.suffix))
        if not exists(candidate):
            return candidate
        counter += 1


def write_new(path, data):
    """Create a new file. Never overwrites: some synced folders refuse overwrites. One a full disk cut short doesn't stay."""
    path.parent.mkdir(parents=True, exist_ok=True)
    made = False
    try:
        with open(path, 'xb') as handle:
            made = True
            handle.write(data)
    except OSError:
        if made:
            _discard(path)
        raise


def put_bookkeeping(path, data, history):
    """Keep the prior pointer readable until the replacement is fully written."""
    if exists(path):
        if path.is_symlink():
            raise KitSyncError("The installation record is a link. I didn't change it.")
        prior = path.read_bytes()
        if prior == data:
            return False
        write_new(unique_path(history / '{}-{}{}'.format(path.stem, stamp(), path.suffix)), prior)
    staged = path.with_name('.' + path.name + '-' + uuid.uuid4().hex + '.tmp')
    try:
        write_new(staged, data)
        os.replace(staged, path)
    except OSError:
        _discard(staged)
        raise
    return True


def frontmatter_name(skill_md):
    try:
        with open(skill_md, 'r', encoding='utf-8-sig', errors='replace') as handle:
            head = handle.read(8192)
    except OSError:
        return None
    head = head.replace('\r\n', '\n')
    if not head.startswith('---\n'):
        return None
    block = head[4:].split('\n---', 1)[0]
    match = re.search(r'^name:\s*["\']?([^"\'\n]+?)["\']?\s*$', block, re.M)
    return match.group(1).strip() if match else None


def plural(count, word, many=None):
    return '{} {}'.format(count, word if count == 1 else (many or word + 's'))


def listing(items, limit=6):
    items = list(items)
    shown = ', '.join(items[:limit])
    return shown + (', and {} more'.format(len(items) - limit) if len(items) > limit else '')


def names_in_words(names):
    names = list(names)
    if len(names) <= 1:
        return ''.join(names)
    return ', '.join(names[:-1]) + ' and ' + names[-1]


# ---------------------------------------------------------------- old skill copies

def tree_digest(entries):
    """SHA-256 over the sorted '<path>\\0<file SHA-256>\\n' lines of a skill copy."""
    digest = hashlib.sha256()
    for rel, value in sorted(entries):
        digest.update(rel.encode('utf-8') + b'\0' + value.encode('ascii') + b'\n')
    return digest.hexdigest()


def skill_folder_entries(folder):
    """(relative path, SHA-256) for every file in a skill folder, or None if it holds links or is huge."""
    entries = []
    stack = [('', str(folder))]
    while stack:
        rel_dir, cur = stack.pop()
        with os.scandir(cur) as it:
            children = sorted(it, key=lambda e: e.name)
        for entry in children:
            rel = f'{rel_dir}/{entry.name}' if rel_dir else entry.name
            if is_junk(rel):
                continue
            if entry.is_symlink():
                return None
            if entry.is_dir(follow_symlinks=False):
                stack.append((rel, entry.path))
            elif entry.is_file(follow_symlinks=False):
                entries.append((rel, sha256_file(Path(entry.path))))
                if len(entries) > MAX_SKILL_COPY_FILES:
                    return None
    entries.sort(key=lambda item: tuple(item[0].split('/')))
    return entries


def skill_zip_entries(path):
    """(relative path, SHA-256) for every file in a packed .skill archive, without its top folder."""
    with zipfile.ZipFile(path) as archive:
        infos = [info for info in archive.infolist() if not info.is_dir()]
        if len(infos) > MAX_SKILL_COPY_FILES:
            return None
        rels = [clean_rel(info.filename) for info in infos]
        if any(rel is None for rel in rels):
            return None
        tops = {rel.split('/', 1)[0] for rel in rels}
        strip = len(tops) == 1 and all('/' in rel for rel in rels)
        entries = []
        for info, rel in zip(infos, rels):
            sub = rel.split('/', 1)[1] if strip else rel
            if not is_junk(sub):
                entries.append((sub, sha256_bytes(archive.read(info))))
        return entries


def copy_state(path, names, current=None):
    """'unchanged' when path is exactly a copy an earlier Caiman release (or this plugin, through current:
    name -> SHA-256 values) shipped for one of names; 'link' for a link; otherwise 'changed' (it may hold the
    member's own edits)."""
    if path.is_symlink():
        return 'link'
    try:
        if path.is_dir():
            entries = skill_folder_entries(path)
        elif path.is_file() and path.name.endswith('.skill'):
            entries = skill_zip_entries(path)
        else:
            return 'changed'
    except (OSError, zipfile.BadZipFile, ValueError, RuntimeError):
        return 'changed'
    if not entries:
        return 'changed'
    tree = tree_digest(entries)
    for name in names:
        if shipped_before(SKILL_TREE + name, tree) or tree in (current(name) if current else ()):
            return 'unchanged'
        if len(entries) == 1 and entries[0][0] == 'SKILL.md' and shipped_before(SKILL_PAGE + name, entries[0][1]):
            return 'unchanged'
    return 'changed'


def plugin_skill_trees(plugin_root):
    """name -> fingerprint of this plugin's own copy of that skill, worked out when first asked for."""
    found = {}

    def lookup(name):
        if name not in found:
            folder = Path(plugin_root) / 'skills' / name if plugin_root else None
            try:
                entries = skill_folder_entries(folder) if folder is not None and folder.is_dir() else None
            except OSError:
                entries = None
            found[name] = (tree_digest(entries),) if entries else ()
        return found[name]
    return lookup


def find_skill_copies(root, plugin_names, plugin_root=None, kit_dirs=()):
    """Old skill copies: which ones to move aside (unchanged copies an earlier Caiman release or this plugin
    shipped) and which ones stay because they have changes. The kit's own skill folders in .claude/skills
    (kit_dirs) are left to the install. Nothing here changes the folder."""
    plugin_names = set(plugin_names)
    kit_dirs = set(kit_dirs)
    current = plugin_skill_trees(plugin_root)
    watch = plugin_names | {rel[len(SKILL_TREE):] for rel in _EARLIER if rel.startswith(SKILL_TREE)}
    move, kept = [], []
    for base in SKILL_COPY_FOLDERS:
        folder = root / base
        try:
            if folder.is_symlink() or not folder.is_dir():
                continue
            children = sorted(folder.iterdir(), key=lambda p: p.name)
        except OSError:
            continue                                  # the app may keep this program out of .claude
        for child in children:
            if is_junk(child.name):
                continue
            rel = base + '/' + child.name
            if base == KIT_SKILLS and child.name in kit_dirs:
                continue                              # the kit's own skill folder: the install handles it
            names = {child.name[:-6] if child.name.endswith('.skill') else child.name}
            try:
                if child.is_dir() and not child.is_symlink():
                    named = frontmatter_name(child / 'SKILL.md')
                    if named:
                        names.add(named)
                if not names & watch:
                    continue                          # the member's own skill: not Caiman's business
                state = copy_state(child, names, current)
            except OSError:
                continue
            if state == 'unchanged':
                move.append({'path': rel, 'dest': 'skills/' + child.name})
            elif names & plugin_names:
                kept.append({'path': rel, 'name': sorted(names & plugin_names)[0], 'state': state,
                             'shadows_plugin_skill': True})
    move_tools, kept_tools = tools_cache_copies(root)
    return {'move': move + move_tools, 'kept': kept + kept_tools}


def tools_cache_copies(root):
    """.caiman-tools/<skill>/<id>/ holds copies the Sep 28 kit unpacked. Unchanged ones move aside
    (the whole folder when everything in it is unchanged); changed or unknown items stay."""
    tools = root / TOOLS_CACHE
    if not exists(tools):
        return [], []
    if tools.is_symlink() or not tools.is_dir():
        return [], [{'path': TOOLS_CACHE, 'name': None, 'state': 'link' if tools.is_symlink() else 'unrecognized',
                     'shadows_plugin_skill': False}]
    move, kept = [], []
    try:
        name_dirs = sorted(tools.iterdir(), key=lambda p: p.name)
    except OSError:
        return [], []
    for name_dir in name_dirs:
        if is_junk(name_dir.name):
            continue
        name_rel = TOOLS_CACHE + '/' + name_dir.name
        if name_dir.is_symlink() or not name_dir.is_dir():
            kept.append({'path': name_rel, 'name': None, 'state': 'unrecognized', 'shadows_plugin_skill': False})
            continue
        subs = [p for p in sorted(name_dir.iterdir(), key=lambda p: p.name) if not is_junk(p.name)]
        unchanged, other = [], []
        for sub in subs:
            sub_rel = name_rel + '/' + sub.name
            if sub.is_dir() and not sub.is_symlink() and copy_state(sub, {name_dir.name}) == 'unchanged':
                unchanged.append(sub_rel)
            else:
                state = 'changed' if (sub.is_dir() and (sub / 'SKILL.md').is_file()) else 'unrecognized'
                other.append({'path': sub_rel, 'name': name_dir.name, 'state': state, 'shadows_plugin_skill': False})
        if other:
            move += [{'path': rel, 'dest': 'caiman-tools/' + rel[len(TOOLS_CACHE) + 1:]} for rel in unchanged]
            kept += other
        else:
            move.append({'path': name_rel, 'dest': 'caiman-tools/' + name_dir.name})
    if not kept:
        return [{'path': TOOLS_CACHE, 'dest': 'caiman-tools'}], []
    return move, kept


def old_skills_folder(root, retire, kit_files, left):
    """Packed (.skill) and unpacked copies in the retired Skills/ folder that no install record lists.
    Unchanged copies Caiman shipped are retired; anything else stays and is noted in left."""
    folder = root / OLD_SKILLS_FOLDER
    if folder.is_symlink() or not folder.is_dir():
        return []
    covered = set(retire)
    found = []
    for child in sorted(folder.iterdir(), key=lambda p: p.name):
        rel = OLD_SKILLS_FOLDER + '/' + child.name
        if is_junk(child.name) or rel in kit_files or rel in covered:
            continue
        if child.is_dir() and not child.is_symlink():
            inside = []
            stack = [(child.name, str(child))]
            while stack:
                p_rel, cur = stack.pop()
                with os.scandir(cur) as it:
                    for e in it:
                        r = f'{p_rel}/{e.name}'
                        if e.is_symlink() or not e.is_dir(follow_symlinks=False):
                            inside.append(f'{OLD_SKILLS_FOLDER}/{r}')
                        else:
                            stack.append((r, e.path))
            if inside and all(item in covered or is_junk(item) for item in inside):
                continue                              # already retired through an install record
            names = {child.name}
        elif child.is_file() and child.name.endswith('.skill'):
            names = {child.name[:-6]}
        else:
            continue                                  # not a skill copy (a member note, for example)
        if copy_state(child, names) == 'unchanged':
            found.append(rel)
        else:
            left.append({'path': rel, 'why': 'Skills folder'})
    return found


# ---------------------------------------------------------------- plugin and kit facts

def find_plugin(explicit_root=None):
    """The Caiman plugin's facts (version, skill names, and the tier when tier.json names one), or None when
    this program isn't running from the plugin. The member plugin names no tier: the membership's kit decides."""
    here = Path(__file__).resolve().parent
    candidates = []
    if explicit_root:
        candidates.append(Path(explicit_root).expanduser())
    candidates.append(here.parent.parent.parent)          # <plugin>/skills/kit-sync/scripts/
    if os.environ.get('CLAUDE_PLUGIN_ROOT'):
        candidates.append(Path(os.environ['CLAUDE_PLUGIN_ROOT']))
    candidates.append(here)                              # tier.json copied next to this file
    for root in candidates:
        data = as_dict(read_json(root / 'tier.json'))
        manifest = as_dict(read_json(root / '.claude-plugin' / 'plugin.json'))
        tier = norm_tier(data.get('tier'))
        if not tier and manifest.get('name') != 'caiman-core':
            continue
        skills_dir = root / 'skills'
        names = []
        if skills_dir.is_dir():
            names = sorted(p.name for p in skills_dir.iterdir() if (p / 'SKILL.md').is_file())
        version = data.get('version') or manifest.get('version')
        return {'root': str(root), 'tier': tier, 'version': version if isinstance(version, str) else None,
                'kit_folder': data.get('kit_folder'), 'kit_zip': data.get('kit_zip'), 'skills': names}
    if explicit_root:
        raise KitSyncError('There is no Caiman plugin in {} (no .claude-plugin/plugin.json named caiman-core). '
                           'Point --plugin-root at the Caiman plugin folder, or leave it out.'.format(explicit_root))
    return None


def _kit_facts(folder, pointer=None):
    manifest = as_dict(read_json(folder / 'RELEASE_MANIFEST.json'))
    entitlements = as_dict(read_json(folder / 'ENTITLEMENTS.json'))
    has_start = (folder / 'CLIENT_START.py').is_file()
    tier = (norm_tier(manifest.get('kit')) or norm_tier(manifest.get('tier'))
            or norm_tier(entitlements.get('plan_tier')) or norm_tier(as_dict(pointer).get('tier')))
    if tier is None and has_start:                # a kit from before it kept its own records
        tier = 'gls-plus' if (folder / 'GLS_GUIDED_SETUP.py').is_file() else 'vip'
    version = manifest.get('version') if isinstance(manifest.get('version'), str) else None
    release = manifest.get('release') if isinstance(manifest.get('release'), str) else None
    return bool(manifest or entitlements or has_start), tier, version, release


def core_version_of(manifest):
    """The Caiman plugin version a kit goes with (0.3.0 and later record it), or None."""
    value = manifest.get('core_version') or as_dict(manifest.get('plugin')).get('version')
    return value if isinstance(value, str) and parse_version(value) else None


def side_by_side_kit(root, pointer):
    """A kit an older installer put beside the business files (.caiman/kit-versions/<name>), or None."""
    candidates = []
    relative = pointer.get('guidance_relative')
    if isinstance(relative, str) and relative not in ('', '.'):
        rel = clean_rel(relative)
        if rel:
            candidates.append(rel)
    versions = root / '.caiman' / 'kit-versions'
    if versions.is_dir() and not versions.is_symlink():
        candidates += ['.caiman/kit-versions/' + p.name for p in sorted(versions.iterdir(), key=lambda p: p.name)
                       if p.is_dir() and not p.is_symlink()]
    for rel in dict.fromkeys(candidates):
        folder = root / rel
        if folder.is_symlink() or not folder.is_dir():
            continue
        present, tier, version, release = _kit_facts(folder, pointer)
        if present:
            return {'guide': rel, 'tier': tier, 'version': version, 'release': release}
    return None


def installed_kit(root):
    """What kit, if any, is already in the business folder."""
    pointer = as_dict(read_json(root / '.caiman' / 'active-guidance.json'))
    present, tier, version, release = _kit_facts(root, pointer)
    result = {'present': present, 'tier': tier, 'version': version, 'release': release,
              'core_version': core_version_of(as_dict(read_json(root / 'RELEASE_MANIFEST.json'))) if present else None,
              'layout': 'in-folder' if present else None, 'guide': '.' if present else None}
    if pointer.get('refresh_pending') is True:
        result['refresh_pending'] = pointer.get('refresh_step') or 'refresh'
        if pointer.get('refresh_prerequisite'):
            result['prerequisite'] = pointer['refresh_prerequisite']
    named = pointer.get('guidance_relative')
    if not present or (isinstance(named, str) and named not in ('', '.')):
        side = side_by_side_kit(root, pointer)
        if side:
            result.update(present=True, tier=side['tier'], version=side['version'], release=side['release'],
                          layout='side-by-side', guide=side['guide'])
    return result


class Kit:
    def __init__(self, source, files, tier, version, release, skills, notes, core_version=None, executables=()):
        self.source = source
        self.files = files            # relative path -> bytes
        self.tier = tier
        self.version = version
        self.release = release
        self.skills = skills
        self.notes = notes
        self.core_version = core_version
        self.executables = set(executables)    # kit files that ship executable

    @property
    def label(self):
        number = self.version
        if not number and self.release:
            match = re.search(r'-v(\d+)$', self.release)      # older kits name only a release, e.g. ...-vip-v37
            number = match.group(1) if match else None
        return '{} kit {}'.format(tier_name(self.tier), number or self.release or '(no version)')


def read_kit_zip(zip_path, hint_folder=None):
    path = Path(zip_path).expanduser()
    if not path.is_file():
        raise KitSyncError("I couldn't find the kit zip at {}. Check the file name and where it was saved.".format(path))
    try:
        if path.stat().st_size > MAX_ZIP_BYTES:
            raise KitSyncError('{} is far larger than a Caiman kit, so I stopped. Use the kit zip from your '
                               'Caiman membership downloads.'.format(path.name))
        with zipfile.ZipFile(path) as archive:
            return _read_kit(archive, path, hint_folder)
    except zipfile.BadZipFile:
        raise KitSyncError("{} isn't a complete zip file. It may still be downloading or be damaged. "
                           "Download it again, then retry.".format(path.name)) from None
    except OSError as error:
        raise KitSyncError("I couldn't read {} ({}). If it's in a cloud-synced folder, make it available "
                           "offline or copy it somewhere local first.".format(path.name, error.strerror or error)) from None


def _check_archive_files(path, manifest, files):
    """Check the original zip only. Installed files may contain member edits."""
    def reject(reason):
        raise KitSyncError("{} doesn't match its RELEASE_MANIFEST.json ({}). Get a fresh copy of the kit zip "
                           "and repeat the install. Nothing was changed.".format(path.name, reason))

    declared = as_dict(manifest.get('files'))
    if not declared:
        if manifest.get('source_file_count_excluding_manifest'):
            reject('missing file list')
        return  # Older kits predate the file manifest.
    checksums = manifest.get('source_tree_sha256') or any(
        isinstance(entry, str) or 'sha256' in as_dict(entry) for entry in declared.values())
    tree = hashlib.sha256()
    for rel, entry in sorted(declared.items()):
        digest = entry.get('sha256') if isinstance(entry, dict) else entry
        size = as_dict(entry).get('bytes')
        if checksums:
            if not isinstance(digest, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', digest):
                reject('invalid checksum for ' + rel)
            tree.update(rel.encode('utf-8') + b'\0' + bytes.fromhex(digest))
        if rel == '.gitignore' and rel not in files:
            continue  # The kit service omits this file from the download.
        if rel not in files:
            reject('missing ' + rel)
        data = files[rel]
        if (size is not None and size != len(data)) or (checksums and sha256_bytes(data) != digest.lower()):
            reject('changed ' + rel)
    if 'source_file_count_excluding_manifest' in manifest:
        if (manifest['source_file_count_excluding_manifest'] != len(declared)
                or set(files).difference(declared, {'RELEASE_MANIFEST.json'})):
            reject('the file list differs')
        if manifest.get('source_tree_sha256') and tree.hexdigest() != manifest['source_tree_sha256']:
            reject('the kit revision differs')


def _read_kit(archive, path, hint_folder):
    notes = []
    entries = []
    for info in archive.infolist():
        if info.is_dir():
            continue
        rel = clean_rel(info.filename)
        if rel is None:
            raise KitSyncError("The kit zip contains a file path that points outside its folder ({!r}), so I didn't "
                               "install it. Download the kit again from your Caiman account.".format(info.filename))
        if is_junk(rel):
            continue
        if stat.S_ISLNK(info.external_attr >> 16):
            notes.append('Skipped a link inside the zip: ' + rel)
            continue
        entries.append((rel, info))
    markers = [rel for rel, _ in entries
               if rel.rsplit('/', 1)[-1] in ('RELEASE_MANIFEST.json', 'ENTITLEMENTS.json', 'CLIENT_START.py')]
    roots = sorted({m.rsplit('/', 1)[0] if '/' in m else '' for m in markers},
                   key=lambda r: (0 if not r else r.count('/') + 1, r))
    if not roots:
        raise KitSyncError("{} doesn't look like a Caiman kit: it has no ENTITLEMENTS.json, RELEASE_MANIFEST.json "
                           "or CLIENT_START.py. Use the kit zip from your Caiman membership downloads.".format(path.name))
    if hint_folder and hint_folder in roots:
        prefix = hint_folder
    else:
        depth = 0 if not roots[0] else roots[0].count('/') + 1
        shallow = [r for r in roots if (0 if not r else r.count('/') + 1) == depth]
        if len(shallow) > 1:
            raise KitSyncError('{} holds more than one kit ({}). Use the single kit zip for this '
                               'membership.'.format(path.name, ', '.join(shallow)))
        prefix = shallow[0]
    lead = prefix + '/' if prefix else ''
    files, folded, total, outside = {}, {}, 0, 0
    executables = set()
    for rel, info in entries:
        if lead and not rel.startswith(lead):
            outside += 1
            continue
        sub = rel[len(lead):]
        if sub.lower() in folded:
            raise KitSyncError('The kit zip has two files whose names differ only in capital letters ({} and {}). '
                               'Download the kit again from your Caiman account.'.format(folded[sub.lower()], sub))
        folded[sub.lower()] = sub
        total += info.file_size
        if total > MAX_EXPANDED_BYTES:
            raise KitSyncError('{} unpacks to far more than a Caiman kit, so I stopped. Use the kit zip from your '
                               'Caiman membership downloads.'.format(path.name))
        files[sub] = archive.read(info)
        if (info.external_attr >> 16) & 0o111:
            executables.add(sub)
    if outside:
        notes.append('Ignored {} in the zip outside the kit folder.'.format(plural(outside, 'file')))

    def parsed(name):
        try:
            return as_dict(json.loads(files[name].decode('utf-8-sig'))) if name in files else {}
        except (ValueError, UnicodeError):
            return {}

    manifest = parsed('RELEASE_MANIFEST.json')
    _check_archive_files(path, manifest, files)
    entitlements = parsed('ENTITLEMENTS.json')
    tier = (norm_tier(manifest.get('kit')) or norm_tier(manifest.get('tier'))
            or norm_tier(entitlements.get('plan_tier')))
    if tier is None and 'CLIENT_START.py' in files:
        tier = 'gls-plus' if 'GLS_GUIDED_SETUP.py' in files else 'vip' if 'GUIDED_SETUP.py' in files else None
    if tier is None:
        raise KitSyncError("I couldn't tell which membership {} is for (VIP or GLS+). Use the kit zip from your "
                           "Caiman membership downloads.".format(path.name))
    skills = entitlements.get('skills') if isinstance(entitlements.get('skills'), list) else []
    version = manifest.get('version') if isinstance(manifest.get('version'), str) else None
    release = manifest.get('release') if isinstance(manifest.get('release'), str) else None
    return Kit(path.name, files, tier, version, release,
               sorted({s for s in skills if isinstance(s, str) and s}), notes, core_version_of(manifest), executables)


# ---------------------------------------------------------------- downloading

class HttpsOnlyRedirects(urllib.request.HTTPRedirectHandler):
    """Follow the server's redirects, but never to a non-secure address. Remembers the last address."""
    last_url = None

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlsplit(newurl).scheme.lower() != 'https':
            raise KitSyncError('The Caiman server sent the download to a non-secure address, so I stopped. '
                               'Get a fresh download link and try again.')
        self.last_url = newurl
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def make_opener():
    """An opener that uses the computer's proxy settings (HTTPS_PROXY, HTTP_PROXY, NO_PROXY)."""
    context = ssl.create_default_context()
    extra = [os.environ.get(name) for name in ('SSL_CERT_FILE', 'REQUESTS_CA_BUNDLE', 'CURL_CA_BUNDLE')]
    try:
        import certifi  # optional; helps Python installs that ship without certificates
        extra.append(certifi.where())
    except ImportError:
        pass
    for cafile in extra:
        if cafile and os.path.isfile(cafile):
            try:
                context.load_verify_locations(cafile=cafile)
            except (OSError, ssl.SSLError):
                pass
    redirects = HttpsOnlyRedirects()
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler(urllib.request.getproxies()),
        urllib.request.HTTPSHandler(context=context),
        redirects)
    opener.caiman_redirects = redirects
    return opener


def last_url(opener, url):
    """Where the download last went: the link itself, or where the server redirected it."""
    return getattr(getattr(opener, 'caiman_redirects', None), 'last_url', None) or url


def proxy_in_use(url):
    host = urllib.parse.urlsplit(url).hostname or ''
    proxy = urllib.request.getproxies().get(urllib.parse.urlsplit(url).scheme or 'https')
    if not proxy:
        return None
    try:
        if urllib.request.proxy_bypass(host):
            return None
    except Exception:
        pass
    parts = urllib.parse.urlsplit(proxy if '://' in proxy else 'http://' + proxy)
    return '{}:{}'.format(parts.hostname, parts.port) if parts.port else str(parts.hostname)


def redact(text):
    """Keep signed download links out of messages."""
    return re.sub(r'(https?://[^/\s?#]+)[^\s]*', r'\1/...', str(text))


ZIP_WHERE = 'on caimandata.ai: Get Caiman, then Advanced, then Download your kit'


def network_setting(host):
    """The Claude setting that lets a Claude session's own workspace reach host, by the names the app shows now, then the older app's."""
    return ("open Claude's Settings > Capabilities > Create and edit files and turn on Use the internet while "
            "making files. Under Allowed websites > Manage, add {}. Older versions call this Code execution and file "
            "creation > Allow network egress. On Team or Enterprise, ask the organization owner to allow the site. "
            "Start a new task with the business folder attached and ask Claude to check Caiman setup again".format(host))


def network_message(url, reason):
    proxy = proxy_in_use(url)
    route = ' through the proxy {} (from HTTPS_PROXY)'.format(proxy) if proxy else ''
    detail = redact(reason)
    host = urllib.parse.urlsplit(url).hostname or DOWNLOAD_HOST
    tunnel = re.search(r'tunnel (?:connection )?failed:?(?: response)?\s*(\d{3})|(\d{3}) from proxy after CONNECT', detail, re.I)
    code = int(tunnel.group(1) or tunnel.group(2)) if tunnel else None
    if code == 407 or re.search(r'\b407\b', detail):
        return http_message(407, 'Proxy Authentication Required')
    if code == 403:
        # The network's proxy refused to connect to the host: a network setting, not the server.
        return ("The network proxy refused the connection to {} (HTTP {}). If this ran in Claude's workspace, {}. "
                "If it ran directly on your computer (Claude Code), ask your network administrator to allow {}. "
                "You can install from the kit zip ({}). Report downloads still need access.".format(
                    host, code, network_setting(host), host, ZIP_WHERE))
    if code is not None:
        return ("I couldn't reach the Caiman server{} ({}): the server or the network may be down or slow. Try again "
                'in a few minutes, or use the kit zip from your Caiman account.'.format(route, detail))
    if isinstance(reason, ssl.SSLCertVerificationError) or 'CERTIFICATE_VERIFY_FAILED' in detail:
        return ("The secure connection to the Caiman server{} couldn't be verified ({}). If this network uses a "
                "proxy that inspects HTTPS, set SSL_CERT_FILE to that proxy's certificate file. On a Mac with "
                "Python from python.org, run 'Install Certificates.command' once. You can also download the kit "
                "zip from your Caiman account and use it instead.".format(route, detail))
    if isinstance(reason, (socket.timeout, TimeoutError)) or 'timed out' in detail.lower():
        return ('The connection to the Caiman server{} timed out. Check the internet connection and try again, '
                'or use the kit zip from your Caiman account.'.format(route))
    if proxy:
        return ("I couldn't reach the Caiman server through the proxy {} ({}). Check the HTTPS_PROXY setting "
                "(it may need a user name and password), or use the kit zip from your Caiman account.".format(proxy, detail))
    return ("I couldn't reach the Caiman server ({}). Check the internet connection and retry the setup check "
            "from the same workspace. You can also install from the kit zip in your Caiman account.".format(detail))


def http_message(code, reason, host=DOWNLOAD_HOST):
    if code in (401, 403):
        return ('The download was refused (HTTP {}). The link may have expired or this membership may not include '
                "this kit. Get a fresh link with the Caiman connector's get_kit_download tool and try it right away. "
                'If still refused, run the setup check with --check-download to test access to {}.'.format(code, host))
    if code in (404, 410):
        return ('The download link has expired or was not found (HTTP {}). Get a fresh link with the Caiman '
                "connector's get_kit_download tool and run the install right away.".format(code))
    if code == 407:
        return ('The network proxy asked for a login (HTTP 407). Put the proxy user name and password in '
                'HTTPS_PROXY (http://user:password@proxy:port), or use the kit zip from your Caiman account.')
    if code >= 500:
        return ('The Caiman server had a problem (HTTP {}). Try again in a few minutes, or use the kit zip from '
                'your Caiman account.'.format(code))
    return 'The Caiman server answered HTTP {} ({}). Get a fresh download link and try again.'.format(code, reason)


def load_descriptor(value):
    """Find the download details (download_url, sha256, ...) in a saved get_kit_download result."""
    text = value.strip()
    if text[:1] not in ('{', '['):
        path = Path(value).expanduser()
        try:
            text = path.read_text(encoding='utf-8-sig')
        except OSError as error:
            raise KitSyncError("I couldn't read the saved download details at {} ({}). Save the full result of the "
                               "Caiman connector's get_kit_download tool to that file.".format(path, error.strerror or error)) from None
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if data is None:
        # The tool's result is a sentence followed by the details as JSON. Read the first JSON object in it.
        decoder = json.JSONDecoder()
        for match in re.finditer(r'[{\[]', text):
            try:
                candidate, _ = decoder.raw_decode(text, match.start())
            except ValueError:
                continue
            if _find_download(candidate, 0):
                data = candidate
                break
    if data is None:
        raise KitSyncError("The saved download details aren't readable. Save the full result of the Caiman "
                           "connector's get_kit_download tool to a file and try again.")
    found = _find_download(data, 0)
    if not found:
        raise KitSyncError("The saved download details have no download link (download_url). Save the full result "
                           "of the Caiman connector's get_kit_download tool and try again.")
    return found


def _find_download(value, depth):
    if depth > 8:
        return None
    if isinstance(value, dict):
        url = value.get('download_url') or value.get('downloadUrl')
        if isinstance(url, str) and url.strip():
            return value
        children = value.values()
    elif isinstance(value, list):
        children = value
    elif isinstance(value, str) and value.strip()[:1] in ('{', '['):
        try:
            return _find_download(json.loads(value), depth + 1)
        except ValueError:
            return None
    else:
        return None
    for child in children:
        found = _find_download(child, depth + 1)
        if found:
            return found
    return None


def check_download_url(url):
    parts = urllib.parse.urlsplit(url.strip())
    try:
        port = parts.port
    except ValueError:
        port = -1
    if (parts.scheme != 'https' or (parts.hostname or '').lower() != DOWNLOAD_HOST
            or parts.username or parts.password or port not in (None, 443)
            or not parts.path.startswith(DOWNLOAD_PATH_PREFIX)):
        raise KitSyncError("That download link doesn't point at the Caiman kit service (https://{}{}...), so I "
                           "didn't use it. Get a fresh link with the Caiman connector's get_kit_download tool, or "
                           "use the kit zip from your Caiman account.".format(DOWNLOAD_HOST, DOWNLOAD_PATH_PREFIX))


def _discard(path):
    """Remove this program's own failed or incomplete download."""
    try:
        os.unlink(path)
    except OSError:
        pass


def fetch(url, dest, expected_sha256=None, expected_bytes=None, opener=None):
    """Save url to dest. Checks size and checksum only when they were provided."""
    opener = opener or make_opener()
    request = urllib.request.Request(url, headers={
        'Accept': 'application/zip, application/octet-stream;q=0.9, */*;q=0.5',
        'User-Agent': 'caiman-kit-sync/' + PROGRAM_VERSION})
    digest, size = hashlib.sha256(), 0
    try:
        with opener.open(request, timeout=_step_timeout(60)) as response, open(dest, 'wb') as out:
            for chunk in iter(lambda: response.read(1024 * 1024), b''):
                if not _remaining():
                    raise TimeoutError('The install budget expired during download.')
                size += len(chunk)
                if size > MAX_ZIP_BYTES:
                    raise KitSyncError('The download is far larger than a Caiman kit, so I stopped. Get a fresh '
                                       'download link and try again.')
                digest.update(chunk)
                out.write(chunk)
    except KitSyncError:
        _discard(dest)
        raise
    except urllib.error.HTTPError as error:
        _discard(dest)
        host = urllib.parse.urlsplit(last_url(opener, url)).hostname or DOWNLOAD_HOST
        raise KitSyncError(http_message(error.code, error.reason, host)) from None
    except urllib.error.URLError as error:
        _discard(dest)
        raise KitSyncError(network_message(last_url(opener, url), error.reason)) from None
    except (socket.timeout, TimeoutError, ssl.SSLError) as error:
        _discard(dest)
        raise KitSyncError(network_message(last_url(opener, url), error)) from None
    except http.client.HTTPException as error:
        _discard(dest)
        raise KitSyncError('The download was cut off before it finished ({}). Get a fresh download link and try '
                           'again.'.format(type(error).__name__)) from None
    except OSError as error:
        _discard(dest)
        raise KitSyncError("The download couldn't be saved ({}). Check that there is free disk space and try "
                           "again.".format(error.strerror or error)) from None
    problem = None
    if isinstance(expected_bytes, int) and not isinstance(expected_bytes, bool) and expected_bytes > 0 \
            and size != expected_bytes:
        problem = 'is {:,} bytes, but the Caiman server said it would be {:,} bytes'.format(size, expected_bytes)
    elif expected_sha256 and digest.hexdigest() != expected_sha256.strip().lower():
        problem = "doesn't match the checksum the Caiman server gave for it"
    if problem:
        _discard(dest)
        raise KitSyncError('The downloaded kit {}, so I did not install it. The download was probably cut off or '
                           'changed on the way. Nothing in the business folder was changed. Get a fresh download '
                           'link and try again.'.format(problem))
    return {'path': str(dest), 'bytes': size, 'sha256': digest.hexdigest()}


def download_kit(descriptor=None, url=None, sha256=None, out_dir=None, expected_tier=None, file_name=None):
    details = load_descriptor(descriptor) if descriptor else {}
    link = url or details.get('download_url') or details.get('downloadUrl')
    if not isinstance(link, str) or not link.strip():
        raise KitSyncError("There's no download link. Pass --descriptor with the saved result of the Caiman "
                           "connector's get_kit_download tool, or --zip with a kit zip.")
    check_download_url(link)
    offered = norm_tier(details.get('tier') or details.get('kit'))
    if expected_tier and offered and offered != expected_tier:
        raise KitSyncError('The Caiman server offered the {} kit, but this plugin is {}. Ask the connector for the '
                           '{} kit (get_kit_download with kit "{}").'.format(tier_name(offered), tier_name(expected_tier),
                                                                            tier_name(expected_tier), expected_tier))
    checksum = sha256 or details.get('sha256')
    if checksum is not None and not (isinstance(checksum, str) and re.fullmatch(r'[0-9a-fA-F]{64}', checksum.strip())):
        checksum = None
    size = details.get('bytes', details.get('size_bytes'))
    folder = Path(out_dir).expanduser() if out_dir else Path(tempfile.mkdtemp(prefix='caiman-kit-'))
    folder.mkdir(parents=True, exist_ok=True)
    name = file_name or 'caiman-{}-kit.zip'.format(offered or expected_tier or 'caiman')
    dest = unique_path(folder / name)
    result = fetch(link.strip(), dest, checksum, size if isinstance(size, int) else None)
    result['checksum_checked'] = bool(checksum)
    return result


# ---------------------------------------------------------------- CLAUDE.md merge

def _spans(text, start_re, end_re):
    """(start, end) of each complete section. A START without its own END is left alone."""
    starts = list(start_re.finditer(text))
    ends = list(end_re.finditer(text))
    spans = []
    for index, start in enumerate(starts):
        limit = starts[index + 1].start() if index + 1 < len(starts) else len(text)
        end = next((e for e in ends if start.end() <= e.start() < limit), None)
        if end:
            spans.append((start.start(), end.end()))
    return spans


def kit_section(kit_text):
    body = kit_text
    for pattern in (START_RE, END_RE, OLD_START_RE, OLD_END_RE):
        body = pattern.sub('', body)
    return '{}\n{}\n{}'.format(BLOCK_START, body.strip('\n').rstrip(), BLOCK_END)


def without_old_kit_text(text, kit_text=''):
    """text without the lines an earlier kit's CLAUDE.md had, or None when it holds none.

    Kits used to be that whole file, and a member wrote their notes above, below or between its lines. The table has every such
    line, and any other line is the member's and stays.
    """
    own = {line.strip() for line in kit_text.splitlines()}

    def shipped(line):
        return line.strip() in own or shipped_before(GUIDE_LINES, sha256_bytes(line.strip().encode('utf-8', 'surrogateescape')))
    lines = text.split('\n')
    if not any(GUIDE_TITLE_RE.match(line) and shipped(line) for line in lines):
        return None
    kept, went = [], False
    for line in lines:              # a blank line or a table's rule goes with the line above it
        went = bool(line.strip()) and shipped(line) or went and not line.strip('|-: \r')
        if not went:
            kept.append(line)
    return '\n'.join(kept)


def earlier_kit_text_left(root):
    """True when CLAUDE.md still holds an earlier kit's CLAUDE.md outside the Caiman section.

    An update by an older kit-sync can leave it there; the next install replaces it.
    """
    try:
        existing = (root / CLAUDE_FILE).read_bytes().decode('utf-8', 'surrogateescape')
    except OSError:
        return False
    spans = _spans(existing, START_RE, END_RE)
    if not spans:
        return False
    # Merging the Caiman section with itself changes nothing else, so only earlier kit text would go.
    _merged, how = merge_claude_md(existing, existing[spans[0][0]:spans[0][1]])
    return how.startswith('replaced the previous kit version')


def merge_claude_md(existing, kit_text):
    """Return (new text, what happened). Only the Caiman section is replaced.

    The section is found by its START/END lines, so edits or extra spaces inside it
    never stop an update. Text outside the section is the member's and is kept.
    """
    section = kit_section(kit_text)
    if existing is None:
        return section + '\n', 'created'
    spans = []
    for start, end in sorted(_spans(existing, START_RE, END_RE) + _spans(existing, OLD_START_RE, OLD_END_RE)):
        if spans and start < spans[-1][1]:
            spans[-1] = (spans[-1][0], max(end, spans[-1][1]))
        else:
            spans.append((start, end))
    rest, cursor = [], 0
    for start, end in spans:
        rest.append(existing[cursor:start])
        cursor = end
    rest.append(existing[cursor:])
    rest = ''.join(rest)

    notes = without_old_kit_text(rest, kit_text) if rest.strip() else ''
    if notes is not None:                 # nothing outside the section, or an older kit CLAUDE.md with or without the member's notes in it
        notes = notes.strip('\n')
        merged = section + '\n' + ('\n' + notes + '\n' if notes.strip() else '')
        if merged == existing:
            return existing, 'unchanged'
        return merged, ('updated the Caiman section' if not rest.strip() else 'replaced the previous kit version' + (
            '; your own notes are kept below the Caiman section' if notes.strip() else ''))
    if not spans:
        separator = '' if existing.startswith('\n') else '\n'
        return section + '\n' + separator + existing, 'added the Caiman section above your notes'
    pieces, cursor = [], 0
    for index, (start, end) in enumerate(spans):
        pieces.append(existing[cursor:start])
        if index == 0:
            pieces.append(section)
        elif existing[end:end + 1] == '\n':
            end += 1                      # drop the line break left by a duplicate section
        cursor = end
    pieces.append(existing[cursor:])
    merged = ''.join(pieces)
    if merged == existing:
        return existing, 'unchanged'
    return merged, 'updated the Caiman section; your notes outside it are unchanged'


# ---------------------------------------------------------------- CLIENT_RULES.md: Caiman's own rules come out

def rules_line_key(line):
    """A rules line as it is compared with the earlier templates: trimmed, spaces collapsed, a spaced long dash read as ': '."""
    text = re.sub(r'\s+[\u2014\u2013]\s+', ': ', line.strip())
    return re.sub(r'\s+', ' ', text)


def shipped_rules_line(line):
    """True for a line an earlier kit's rules template copied into CLIENT_RULES.md, word for word."""
    key = rules_line_key(line)
    return bool(key) and shipped_before(RULES_LINES, sha256_bytes(key.encode('utf-8', 'surrogateescape')))


def rule_label(line):
    """A short name for a moved line in the summary: the bold words it starts with, else its first words."""
    found = re.match(r'\s*(?:[-*]\s+|\d+\.\s+)?\*\*([^*]+?)\*\*', line)
    if found:
        return found.group(1).strip().rstrip('.:')
    words = line.strip().lstrip('-*#0123456789. ').split()
    return ' '.join(words[:6]) + ('...' if len(words) > 6 else '')


def _comment_spans(lines):
    """{first: last} for each comment that spans lines: from a line that opens <!-- without closing it to the line with
    its -->, or to the end when it never closes."""
    spans, index, count = {}, 0, len(lines)
    while index < count:
        opened = lines[index].rfind('<!--')
        if opened != -1 and '-->' not in lines[index][opened + 4:]:
            last = index + 1
            while last < count and '-->' not in lines[last]:
                last += 1
            spans[index] = min(last, count - 1)
            index = last + 1
            continue
        index += 1
    return spans


def _block_inner(segment):
    """The text between a rules block's START and END lines."""
    start = RULES_START_RE.match(segment)
    ends = list(RULES_END_RE.finditer(segment))
    return segment[start.end() if start else 0:ends[-1].start() if ends else len(segment)]


def without_caiman_rules(existing):
    """(CLIENT_RULES.md without Caiman's own rules, the member's lines found among them). Kits up to 1.0.5 kept a marked block of
    Caiman's rules in this file, and the first ones copied them in line by line. They are in the kit's own guides now, so this
    file holds only the member's. A line in the block that no kit shipped is the member's: it goes under MEMBER_RULES_HEADING.
    Everything else stays as it is, line endings too."""
    bom, crlf = existing.startswith('\ufeff'), '\r\n' in existing
    before = text = existing.lstrip('\ufeff').replace('\r\n', '\n')
    found = []
    for start, end in reversed(_spans(text, RULES_START_RE, RULES_END_RE)):
        found = [line for line in _block_inner(text[start:end]).split('\n') if line.strip() and not shipped_rules_line(line)] + found
        text = '\n\n'.join(part for part in (text[:start].rstrip('\n'), text[end:].lstrip('\n')) if part)
    lines = text.split('\n')
    comments, drop, about, index = _comment_spans(lines), set(), False, 0
    while index < len(lines):
        last = comments.get(index, index)             # a comment over several lines goes only as a whole
        if lines[index].startswith(('# ', '## ')):
            about = rules_line_key(lines[index]).lower() == '## about this business'
        elif not about and lines[index].strip() and not lines[index].startswith('#') and all(
                shipped_rules_line(line) for line in lines[index:last + 1]):
            drop.update(range(index, last + 1))
        index = last + 1
    for number, line in enumerate(lines):             # and a heading of Caiman's with nothing left under it
        if line.startswith('## ') and shipped_rules_line(line) and rules_line_key(line).lower() != MEMBER_RULES_HEADING.lower():
            end = next((k for k in range(number + 1, len(lines)) if lines[k].startswith(('# ', '## '))), len(lines))
            under = [k for k in range(number + 1, end) if lines[k].strip()]
            if under and all(k in drop for k in under):
                drop.add(number)
    kept = []
    for number, line in enumerate(lines):
        if number in drop or (not line.strip() and kept and not kept[-1].strip() and number - 1 in drop):
            continue
        kept.append(line)
    text = '\n'.join(kept)
    fresh = [line for line in dict.fromkeys(found) if line not in kept]
    if fresh:
        heading = next((k for k, line in enumerate(kept) if rules_line_key(line).lower().startswith(MEMBER_RULES_HEADING.lower())), None)
        if heading is None:
            text = text.rstrip('\n') + '\n\n' + MEMBER_RULES_HEADING + '\n' + '\n'.join(fresh) + '\n'
        else:
            end = next((k for k in range(heading + 1, len(kept)) if kept[k].startswith(('# ', '## '))), len(kept))
            last = max(k for k in range(heading, end) if kept[k].strip())
            text = '\n'.join(kept[:last + 1] + fresh + kept[last + 1:])
    if text == before:
        return None, []
    text = text if text.endswith('\n') else text + '\n'
    return ('\ufeff' if bom else '') + (text.replace('\n', '\r\n') if crlf else text), fresh


def client_rules_plan(root):
    """(new CLIENT_RULES.md bytes, the member's lines taken out of Caiman's block) when it still holds Caiman's own rules, else None."""
    path = root / RULES_FILE
    try:
        if path.is_symlink() or not path.is_file():
            return None
        text, found = without_caiman_rules(path.read_bytes().decode('utf-8', 'surrogateescape'))
    except OSError:
        return None
    return None if text is None else (text.encode('utf-8', 'surrogateescape'), found)


# ---------------------------------------------------------------- the install

class PreviousKit:
    """_previous-kit/<date>/ for this run, created only when something is moved."""

    def __init__(self, root, dry_run):
        self.root = root
        self.dry_run = dry_run
        self.folder = None
        self.moved = []

    def _folder(self):
        if self.folder is None:
            base = self.root / PREVIOUS_DIR
            day = dt.date.today().isoformat()
            name, counter = day, 1
            while exists(base / name):
                counter += 1
                name = '{}-{}'.format(day, counter)
            self.folder = base / name
            if not self.dry_run:
                self.folder.mkdir(parents=True)
        return self.folder

    @property
    def relative(self):
        return self.folder.relative_to(self.root).as_posix() if self.folder else None

    def put_back(self, item):
        """Move something this run moved aside back where it was, when the change it made room for was refused.
        A folder a refused write left there, holding only empty folders, gives way. The empty folders the move
        made in _previous-kit go too. Raises OSError when it can't, and then everything stays as it is."""
        source, target = self.root / item['moved_to'], self.root / item['path']
        if exists(target):
            if target.is_symlink() or not target.is_dir() or not _only_empty_folders(target):
                raise OSError(errno.EEXIST, 'something is already there', str(target))
            for folder in sorted((p for p in target.rglob('*')), key=lambda p: -len(p.parts)) + [target]:
                folder.rmdir()
        os.rename(str(source), str(target))
        self.moved.remove(item)
        parent = source.parent
        while self.folder is not None and (parent == self.folder or self.folder in parent.parents):
            try:
                parent.rmdir()                        # only an empty folder
            except OSError:
                break
            if parent == self.folder:
                self.folder = None
            parent = parent.parent

    def move(self, rel, kind, dest_rel=None):
        source = self.root / rel
        dest = unique_path(self._folder() / (dest_rel or rel))
        if not self.dry_run:
            made, parent = [], dest.parent
            while not exists(parent):
                made.append(parent)                   # deepest first
                parent = parent.parent
            dest.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.rename(source, dest)
            except OSError as error:
                for folder in made:                   # the empty folders this move made
                    try:
                        folder.rmdir()
                    except OSError:
                        break
                if error.errno in BLOCKED_ERRNOS:
                    problem = KitSyncError("I'm not allowed to move {} into {} ({}): the Claude app or the folder's "
                                           'permissions protect it.'.format(rel, PREVIOUS_DIR, error.strerror or error))
                else:
                    problem = KitSyncError("I couldn't move {} into {} ({}). If it's open in another program, close "
                                           'it and run the install again.'.format(rel, PREVIOUS_DIR,
                                                                                   error.strerror or error))
                problem.errno, problem.strerror = error.errno, error.strerror
                problem.winerror = getattr(error, 'winerror', None)
                raise problem from None
        self.moved.append({'kind': kind, 'path': rel, 'moved_to': dest.relative_to(self.root).as_posix()})


def replace_member_file(root, rel, data, previous, kind):
    """Put data in place of the member's file rel, keeping the old one in _previous-kit. The new file is written first,
    beside the old one under a temporary name, so a write that fails (a full disk, a folder that refuses new files)
    leaves the old file where it was; then the old file moves into _previous-kit and the new one takes its name. Nothing
    is overwritten, and when the last step is refused the old file is put back."""
    target = root / rel
    temp = unique_path(target.with_name('.{}.caiman-new'.format(target.name)))
    try:
        write_new(temp, data)
    except OSError as error:
        if not isinstance(error, FileExistsError):
            _discard(temp)                        # a part written before the disk filled up
        raise
    try:
        previous.move(rel, kind)
    except KitSyncError:
        _discard(temp)
        raise
    try:
        os.rename(str(temp), str(target))
    except OSError as error:
        try:
            previous.put_back(previous.moved[-1])
        except OSError:
            raise KitSyncError("I couldn't put the new {} in place ({}). Your previous one is at {} and the new one "
                               'beside it as {}: rename that one to {}, or run the install again.'.format(
                                   rel, error.strerror or error, previous.moved[-1]['moved_to'],
                                   temp.relative_to(root).as_posix(), target.name)) from None
        _discard(temp)
        raise


def _discard(path):
    """Remove a temporary file this run made, when the folder allows it."""
    try:
        os.remove(str(path))
    except OSError:
        pass


def _only_empty_folders(folder):
    """True when a folder holds nothing but folders, themselves empty or holding only empty folders."""
    try:
        return all(path.is_dir() and not path.is_symlink() for path in folder.rglob('*'))
    except OSError:
        return False


_LISTED = {}     # listed name -> clean_rel of it. A long-used folder's records name the same few hundred files over and over


def _listed_rel(name):
    """clean_rel for a file name in an install record or a kit manifest, worked out once per command."""
    if name not in _LISTED:
        _LISTED[name] = clean_rel(name)
    return _LISTED[name]


def recorded_kit_files(root):
    """Files earlier installs placed directly in the business folder: path -> the SHA-256 values they had."""
    found = {}
    folder = root / '.caiman' / 'kit-installations'
    if not folder.is_dir():
        return found
    for record_path in sorted(folder.glob('*.json')):
        record = as_dict(read_json(record_path))
        if record.get('guidance_relative', '.') not in ('.', '', None):
            continue                      # an older side-by-side copy; handled with .caiman/kit-versions
        for name, value in as_dict(record.get('files')).items():
            rel = _listed_rel(name)
            if not rel:
                continue
            digest = value.get('sha256') if isinstance(value, dict) else value
            hashes = found.setdefault(rel, set())
            if isinstance(digest, str) and re.fullmatch(r'[0-9a-fA-F]{64}', digest):
                hashes.add(digest.lower())
    return found


def _manifest_kit_entries(root):
    """(hashes, sizes) from the installed kit's RELEASE_MANIFEST.json."""
    hashes, sizes = {}, {}
    for name, info in as_dict(as_dict(read_json(root / 'RELEASE_MANIFEST.json')).get('files')).items():
        rel = _listed_rel(name)
        info_d = as_dict(info)
        digest = info_d.get('sha256')
        if rel and isinstance(digest, str) and re.fullmatch(r'[0-9a-fA-F]{64}', digest):
            hashes.setdefault(rel, set()).add(digest.lower())
            sz = info_d.get('bytes')
            if isinstance(sz, int) and not isinstance(sz, bool):
                sizes[rel] = sz
    return hashes, sizes


def manifest_kit_versions(root):
    """path -> the SHA-256 the installed kit's RELEASE_MANIFEST.json lists for each of its files."""
    return _manifest_kit_entries(root)[0]


def earlier_kit_candidate(rel, kit_paths):
    """True for a file an update moves to _previous-kit when it is an unchanged kit file: one the kit no longer has, outside
    CLAUDE.md, the member's own places and .gitignore."""
    return not (rel in kit_paths or rel == CLAUDE_FILE or member_owned(rel) or rel.rsplit('/', 1)[-1] == '.gitignore')


def manifest_kit_leftovers(root, kit_paths, *, include_current=True):
    """Unchanged files listed in the folder's prior RELEASE_MANIFEST.json (or archived manifests under
    _previous-kit/) that the incoming/installed kit no longer ships.

    Covers folders unpacked by hand (no .caiman/kit-installations/ record) and heals folders previously
    upgraded before a prior manifest was consulted. Only byte-identical unchanged kit copies are returned;
    member-modified files and member-owned paths always stay in place.
    """
    sources = []
    if include_current:
        sources.append(manifest_kit_versions(root))
    prev_dir = root / PREVIOUS_DIR
    if prev_dir.is_dir() and not prev_dir.is_symlink():
        for mpath in sorted(prev_dir.glob('*/RELEASE_MANIFEST.json')):
            if not mpath.is_symlink():
                sources.append(manifest_kit_versions(mpath.parent))
    manifest_map = {}
    for entries in sources:
        for rel, digests in entries.items():
            manifest_map.setdefault(rel, set()).update(digests)
    found = []
    for rel, digests in sorted(manifest_map.items()):
        if not digests or not earlier_kit_candidate(rel, kit_paths):
            continue
        path = root / rel
        try:
            st = os.lstat(str(path))
            if not stat.S_ISLNK(st.st_mode) and stat.S_ISREG(st.st_mode) and sha256_file(path) in digests:
                found.append(rel)
        except OSError:
            pass
    return found


def earlier_kit_leftovers(root, kit_paths):
    """Unchanged files earlier kits left that this kit no longer has: after an update by an older kit-sync, or when a kit was
    unzipped by hand over another. The VIP Machine's programs and pages count too, wherever that kit had put them: nothing
    runs them now. Its settings, saved reports and results are the member's and stay."""
    found = []
    for rel in sorted(_EARLIER):
        places = [rel] if earlier_kit_candidate(rel, kit_paths) else []
        if rel.startswith(MACHINE_TEMPLATE + '/'):
            places.append(MACHINE_DIR + rel[len(MACHINE_TEMPLATE):])
        for place in places:
            path = root / place
            try:
                st = os.lstat(str(path))
                if stat.S_ISREG(st.st_mode) and shipped_before(rel, sha256_file(path)):
                    found.append(place)
            except OSError:
                pass
    return found


def edited_kit_skills(root, kit_paths):
    """SKILL.md pages of skills this kit no longer has that the member changed: Claude would go on loading them. The path is one a
    kit used, and the page still carries the version tag the build puts in its description."""
    found = []
    for rel in sorted(rel for rel in _EARLIER if skill_of(rel) and rel.count('/') == 3 and rel.endswith('/SKILL.md') and rel not in kit_paths):
        path = root / rel
        try:
            if stat.S_ISREG(os.lstat(str(path)).st_mode) and re.search(r'\(Caiman \d+\.\d+\.\d+\)', path.read_text(encoding='utf-8', errors='replace')[:4000]) \
                    and not shipped_before(rel, sha256_file(path)):
                found.append(rel)
        except OSError:
            pass
    return found


def known_kit_versions(root, recorded):
    """path -> SHA-256 values of the copies Caiman put at that path: install records, the files the
    installed kit lists (a skill the member copied in by hand, for example), plus the entry-point forwarders
    older installers wrote (.caiman/entrypoint-history)."""
    known = {rel: set(hashes) for rel, hashes in recorded.items() if hashes}
    for rel, hashes in manifest_kit_versions(root).items():
        known.setdefault(rel, set()).update(hashes)
    folder = root / '.caiman' / 'entrypoint-history'
    if folder.is_dir() and not folder.is_symlink():
        for path in sorted(folder.glob('*.json')):
            record = as_dict(read_json(path))
            rel = clean_rel(record.get('entrypoint'))
            digest = record.get('after_sha256')
            if rel and isinstance(digest, str) and re.fullmatch(r'[0-9a-fA-F]{64}', digest):
                known.setdefault(rel, set()).add(digest.lower())
    return known


def replaced_kind(rel, path, known, data=b''):
    """Why the file at rel is being replaced: an older kit copy, one the member changed, or one with no record.

    An unchanged copy of a file any earlier kit shipped is an older kit copy too, with or without a record. So is the first
    part of data, the new kit's file: an install that was stopped left it."""
    hashes = known.get(rel) or set()
    try:
        there = path.read_bytes()
    except OSError:
        return KIND_UNRECORDED
    digest = hashlib.sha256(there).hexdigest()
    if digest in hashes or shipped_before(rel, digest) or rel == 'RELEASE_MANIFEST.json' or data.startswith(there):
        return KIND_OLDER
    return KIND_EDITED if hashes else KIND_UNRECORDED


def ensure_workspace_id(root, dry_run):
    path = root / '.caiman' / 'workspace-id.json'
    data = as_dict(read_json(path))
    try:
        if data.get('schema') == 'caiman.workspace-id.v1':
            return str(uuid.UUID(str(data.get('id'))))
    except ValueError:
        pass
    new_id = str(uuid.uuid4())
    if not dry_run:
        put_bookkeeping(path, json_bytes({'schema': 'caiman.workspace-id.v1', 'id': new_id}),
                        root / '.caiman' / 'history')
    return new_id


def restore_execute_bits(root, rels):
    """Kit files that ship executable but lost the execute bit get it back (their bytes were already right)."""
    for rel in rels:
        try:
            os.chmod(root / rel, 0o755)
        except OSError:
            pass


def _kit_copies_only(folder, rel, hashes):
    """True when every file in this skill folder at a path a Caiman kit uses is a copy some kit put there: the
    new kit's, the installed kit's, or one an install recorded (a member who copied the kit's skills in by hand,
    for example). Files at paths no kit uses are the member's additions and stay. Such a folder is updated file
    by file, like one kit-sync placed."""
    seen = False
    try:
        for path in sorted(folder.rglob('*')):
            if path.is_dir() and not path.is_symlink():
                continue
            child = rel + '/' + path.relative_to(folder).as_posix()
            if is_junk(child) or child not in hashes:
                continue                              # system junk, or a file the member added
            if path.is_symlink() or not path.is_file() or sha256_file(path) not in hashes[child]:
                return False
            seen = True
    except OSError:
        return False
    return seen


def _placed_by_kit_sync(folder, rel, recorded):
    """True when an earlier kit-sync install placed files in this skill folder. Such a folder is updated file by
    file: kit files are replaced (changed ones saved and named), and files the member added stay."""
    lead = rel + '/'
    return any(name.startswith(lead) for name in recorded)


_INSTALL_DEADLINE = ContextVar('install_deadline', default=None)
_MOUNTED_KIT = ContextVar('mounted_kit', default=None)


def _refresh_script(root, name):
    # Hosted data may contain obsolete copies of the tools. Never fall back to them.
    mounted = _MOUNTED_KIT.get()
    path = (mounted or root) / name
    if mounted and (path.is_symlink() or not path.is_file()):
        raise KitSyncError('Check the mounted kit. {} is missing or linked.'.format(name))
    return path


def _refresh_command(script):
    # Keep the runner's isolated Python environment in the spawned processes.
    return [sys.executable] + (['-I'] if _MOUNTED_KIT.get() else []) + ['-B', str(script)]


def _remaining(limit=None):
    deadline = _INSTALL_DEADLINE.get()
    remaining = max(0., deadline - time.monotonic()) if deadline is not None else 60.
    return remaining if limit is None else min(remaining, limit)


def _step_timeout(limit=None):
    seconds = _remaining(limit)
    if seconds < .05:
        raise TimeoutError('Install paused before starting the next step.')
    return seconds


def _child_budget(timeout):
    # Give the child time to save its own checkpoints before our process timeout.
    return '{:.3f}'.format(timeout - min(timeout * .15, 3.))


_SCRIPT_BYTES_CACHE = {}


def _supports_flag(root, script, flag):
    """Pre-release copies can have the same kit number but different CLI options."""
    try:
        path = root / script
        st = os.stat(str(path))
        key = (str(path), int(st.st_mtime_ns), int(st.st_size))
        raw = _SCRIPT_BYTES_CACHE.get(key)
        if raw is None:
            if len(_SCRIPT_BYTES_CACHE) >= 32:
                _SCRIPT_BYTES_CACHE.clear()
            raw = path.read_bytes()
            _SCRIPT_BYTES_CACHE[key] = raw
        return flag.encode('ascii') in raw
    except OSError:
        return False


def kit_in_folder(root):
    """The kit a folder holds, as if read from its zip: every file its manifest lists, as it is there now."""
    manifest, files = as_dict(read_json(root / 'RELEASE_MANIFEST.json')), {}
    for rel in list(as_dict(manifest.get('files'))) + ['RELEASE_MANIFEST.json']:
        try:
            files[rel] = (root / rel).read_bytes()
        except OSError:
            continue
    text = files.pop(CLAUDE_FILE, b'').decode('utf-8', 'surrogateescape')
    for start, end in _spans(text, START_RE, END_RE)[:1]:      # Caiman's section; the rest of the page is the member's
        files[CLAUDE_FILE] = text[start:end].encode('utf-8', 'surrogateescape')
    tier = norm_tier(manifest.get('kit') or manifest.get('tier'))
    if not tier or 'CLIENT_START.py' not in files:
        raise KitSyncError('There is no whole Caiman kit in this folder to tidy up after. Install it with kit-sync.')
    return Kit('the kit in this folder', files, tier, manifest.get('version'), manifest.get('release'), [], [], core_version_of(manifest))


def install(folder, kit, plugin=None, tier=None, switch_tier=False, dry_run=False, source_label=None,
            max_seconds=60, *, started=None, tidy=False):
    """Budget the entire install. Never interrupt a paired move and replacement. tidy: only put aside what earlier kits left."""
    started = time.monotonic() if started is None else started
    if not math.isfinite(max_seconds) or max_seconds <= 0:
        raise KitSyncError('--max-seconds must be a positive number.')
    token = _INSTALL_DEADLINE.set(started + max_seconds - min(2., max_seconds * .05))
    try:
        result = _install(folder, kit, plugin, tier, switch_tier, dry_run, source_label, tidy)
        if result.get('refresh_pending'):
            result.update(status='partial', partial=True, elapsed_seconds=round(time.monotonic() - started, 2))
        return result
    finally:
        _INSTALL_DEADLINE.reset(token)


def _install(folder, kit, plugin, tier, switch_tier, dry_run, source_label, tidy=False):
    root = Path(folder).expanduser()
    if not root.is_dir():
        raise KitSyncError("I can't find the business folder {}. Check the path, or create the folder first "
                           "(with the member's OK on its name and place).".format(root))
    root = root.resolve()
    use_earlier_table(kit.files.get(EARLIER_TABLE, b''))
    want = tier or (plugin or {}).get('tier')
    if want and kit.tier != want:
        expected_zip = (plugin or {}).get('kit_zip') if want == (plugin or {}).get('tier') else None
        raise KitSyncError('This zip is the {} kit, but this plugin is {}. Use the {} kit zip{} from the Caiman '
                           'membership downloads.'.format(tier_name(kit.tier), tier_name(want), tier_name(want),
                                                          ' ({})'.format(expected_zip) if expected_zip else ''))
    # Check this plugin's release against the incoming archive, even on a fresh install.
    expected = _expected_kit_revision(plugin, kit.tier, kit.core_version, kit.version)
    if expected:
        incoming = as_dict(json.loads(kit.files.get('RELEASE_MANIFEST.json', b'{}')))
        if incoming.get('source_tree_sha256') != expected:
            raise KitSyncError('This plugin expects a different revision of {}. '
                               'Use the zip and plugin from the same build. Nothing was changed.'.format(kit.label))
    current = installed_kit(root)
    have_core = parse_version(current.get('core_version') or '')
    new_core = parse_version(kit.core_version or '')
    if current.get('refresh_pending') and current['tier'] == kit.tier:
        have_number = str(current.get('version') or '').lstrip('v')
        new_number = str(kit.version or '').lstrip('v')
        if have_number.isdecimal() and (not new_number.isdecimal() or int(new_number) < int(have_number)):
            raise KitSyncError('The unfinished refresh needs kit {} or later. Nothing was changed.'.format(have_number))
    if current['present'] and have_core and (not new_core or new_core < have_core):
        raise KitSyncError("The kit in this business folder goes with Caiman {}, and {} goes with {}, so I didn't "
                           'install it. Nothing in the business folder was changed. Use a kit that goes with Caiman {} '
                           'or later.'.format(current['core_version'], kit.label,
                                              'Caiman ' + kit.core_version if new_core else 'an older Caiman',
                                              current['core_version']))
    if current['present'] and current['tier'] and current['tier'] != kit.tier and not switch_tier:
        raise NeedsConfirmation(
            'This business folder has the {} kit, and this install is the {} kit. Switching keeps all of the '
            "member's own files and moves the {} kit files to {}/. Ask the member to confirm the switch, then run "
            'the install again with --switch-tier.'.format(tier_name(current['tier']), tier_name(kit.tier),
                                                            tier_name(current['tier']), PREVIOUS_DIR))
    notes = list(kit.notes)
    plugin_version = (plugin or {}).get('version')
    # A kit must go with this Caiman or a newer one. Without a plugin (the kit's own Install tools copy),
    # this program's version sets the floor.
    floor, who = PROGRAM_VERSION, 'this installer (Caiman {})'.format(PROGRAM_VERSION)
    if parse_version(plugin_version or '') and parse_version(plugin_version) >= parse_version(PROGRAM_VERSION):
        floor, who = plugin_version, 'this plugin ({})'.format(plugin_version)
    if not kit.core_version or not parse_version(kit.core_version) or parse_version(kit.core_version) < parse_version(floor):
        raise KitSyncError('This kit ({}) goes with an older Caiman than {}, so I didn\'t install it. Nothing in the '
                           'business folder was changed. The Caiman server may not have the new kits yet: try again '
                           'later, or use the kit zip that goes with Caiman {}.'.format(kit.label, who, floor))
    if plugin_version and kit.core_version and parse_version(plugin_version) \
            and parse_version(kit.core_version) != parse_version(plugin_version):
        note = 'This kit goes with Caiman {} and the Caiman plugin here is {}. They work best when they match.'.format(
            kit.core_version, plugin_version)
        if parse_version(plugin_version) < parse_version(kit.core_version):
            note += (' In Claude, open Plugins > Add > Manage marketplaces > caimandata-AI-plugin > '
                     'Check for updates. Start a new task in this business folder. If the old version persists, '
                     'follow the plugin update steps in TROUBLESHOOTING.md.')
        notes.append(note)
    if current['present'] and parse_version(current['version'] or '') and parse_version(kit.version or '') \
            and parse_version(kit.version) < parse_version(current['version']):
        notes.append('This replaces a newer kit ({}) with {}.'.format(current['version'], kit.version))

    skill_names = set((plugin or {}).get('skills') or []) | set(kit.skills) | set(PLUGIN_OWN_SKILLS)
    recorded = recorded_kit_files(root)
    known = known_kit_versions(root, recorded)
    previous = PreviousKit(root, dry_run)
    counts = {'added': 0, 'updated': 0, 'unchanged': 0}
    counted = {}     # rel -> which count ('added' or 'updated') a planned write is in
    skipped = []
    changes = []     # (action, rel, data or kind); run after the plan is complete
    exec_fixes = []  # unchanged kit files that ship executable but lost the execute bit
    planned_moves = set()
    # Some Claude apps keep this program out of .claude/. Then everything else is installed, and the kit's
    # skills are left for the member to add by hand (skills_blocked in the result).
    skills_access = claude_skills_access(root)
    hidden = skills_access == 'hidden'

    # 0. The kit's skills go in .claude/skills/<name>. A copy already there that no kit-sync install placed
    #    (an older kit's copy, or one the member made or changed) moves to _previous-kit as a whole folder,
    #    so the kit's version goes into a clean folder. Unchanged Caiman copies are recognized by content.
    #    A skill folder this program can't read or change (another program has it open, or its permissions
    #    keep this program out) is left as it is, and everything else is installed. It's named (skills_blocked:
    #    locked) when it needs a change; one that already holds the kit's files needs none.
    skill_dirs = kit_skill_dirs(kit.files)
    closed = set() if skills_access != 'ok' else {name for name in skill_dirs
                                                   if skill_folder_access(root / KIT_SKILLS / name) != 'ok'}
    locked = {name for name in closed if not skill_is_current(root, name, kit.files)}
    kit_hashes = None
    verified_unchanged = set()
    checked_ancestors = set()
    folder_moves = []
    for name in ([] if hidden else [name for name in skill_dirs if name not in closed]):
        rel = KIT_SKILLS + '/' + name
        path = root / rel
        try:
            st = os.lstat(str(path))
        except OSError:
            continue
        if not stat.S_ISLNK(st.st_mode) and stat.S_ISDIR(st.st_mode):
            if _placed_by_kit_sync(path, rel, recorded):
                continue
            if kit_hashes is None:
                kit_hashes = {r: set(hashes) for r, hashes in known.items()}
                for r, data in kit.files.items():
                    if r.startswith(KIT_SKILLS + '/'):
                        kit_hashes.setdefault(r, set()).add(sha256_bytes(data))
            if _kit_copies_only(path, rel, kit_hashes):
                continue                              # placed by kit-sync or Caiman's own copies: file by file below
        state = copy_state(path, {name})
        kind = KIND_SKILLS if state == 'unchanged' else (KIND_IN_WAY if state == 'link' else KIND_SKILL_CHANGED)
        folder_moves.append((rel, kind))
    moved_folders = tuple(rel + '/' for rel, _ in folder_moves)

    # 1. Update both ways into the kit first. A cached plugin may still say
    # "current" while the rest of the files or the learning refresh are pending.
    for rel in sorted(kit.files, key=lambda name: (name != 'CLIENT_START.py', name)):
        data = kit.files[rel]
        if rel == CLAUDE_FILE or (hidden and in_claude(rel)) or skill_of(rel) in locked:
            continue
        if member_owned(rel):
            skipped.append(rel)
            continue
        if rel.startswith(moved_folders):
            changes.append(('write', rel, data))      # its folder moves aside first (step 0)
            counts['updated'] += 1
            counted[rel] = 'updated'
            continue
        parts = rel.split('/')
        for depth in range(1, len(parts)):
            ancestor = '/'.join(parts[:depth])
            if ancestor in planned_moves:
                break
            if ancestor in checked_ancestors:
                continue
            path = root / ancestor
            try:
                ast = os.lstat(str(path))
            except OSError:
                checked_ancestors.add(ancestor)
                continue
            if stat.S_ISLNK(ast.st_mode):
                raise KitSyncError('"{}" in the business folder is a link to another place, so I stopped before '
                                   'changing anything. Replace the link with a normal folder, then run the install '
                                   'again.'.format(ancestor))
            if not stat.S_ISDIR(ast.st_mode):
                changes.append(('move', ancestor, KIND_IN_WAY_FOLDER))
                planned_moves.add(ancestor)
                break
            checked_ancestors.add(ancestor)
        target = root / rel
        try:
            tst = os.lstat(str(target))
        except OSError:
            tst = None
        if tst is not None:
            if stat.S_ISLNK(tst.st_mode) or stat.S_ISDIR(tst.st_mode):
                changes.append(('move', rel, KIND_IN_WAY))
                changes.append(('write', rel, data))
                counts['updated'] += 1
                counted[rel] = 'updated'
            else:
                try:
                    same = stat.S_ISREG(tst.st_mode) and tst.st_size == len(data) and target.read_bytes() == data
                except OSError:
                    same = False
                if same:
                    counts['unchanged'] += 1
                    verified_unchanged.add(rel)
                    if rel in kit.executables and not os.access(str(target), os.X_OK):
                        exec_fixes.append(rel)
                else:
                    changes.append(('move', rel, replaced_kind(rel, target, known, data)))
                    changes.append(('write', rel, data))
                    counts['updated'] += 1
                    counted[rel] = 'updated'
        else:
            changes.append(('write', rel, data))
            counts['added'] += 1
            counted[rel] = 'added'

    # 2. Kit parts that are no longer shipped, older side-by-side kit copies, and old skill copies.
    retire, retire_edited = [], []
    for rel, digests in sorted(recorded.items()):
        if (rel in kit.files or rel == CLAUDE_FILE or member_owned(rel) or (hidden and in_claude(rel))
                or skill_of(rel) in closed):
            continue
        path = root / rel
        if path.is_file() and not path.is_symlink():
            retire.append(rel)
            try:
                digest = sha256_file(path)
                if digests and digest not in digests and not shipped_before(rel, digest):          # a kit unzipped over another isn't an edit
                    retire_edited.append(rel)
            except OSError:
                pass
    # Files earlier kits left with no install record: an unchanged copy the new kit no longer has is retired; a changed one
    # stays where it is (earlier_kit_candidate says which places stay).
    retiring = set(retire)
    retire += [rel for rel in earlier_kit_leftovers(root, kit.files) if rel not in retiring]
    retiring = set(retire)
    # Fallback for kits unpacked by hand (no .caiman/kit-installations/) or prior upgrades that left unchanged
    # retired files on disk: retire byte-identical copies listed in RELEASE_MANIFEST.json / _previous-kit/.
    retire += [rel for rel in manifest_kit_leftovers(root, kit.files, include_current=True) if rel not in retiring]
    edited = [rel for rel in ([] if hidden else edited_kit_skills(root, kit.files)) if rel not in retire]
    retire += edited
    retire_edited += edited
    retire += [rel for rel in OLD_PAGES if (root / rel).is_file() and not (root / rel).is_symlink()]
    left_in_place = []
    retire += old_skills_folder(root, retire, kit.files, left_in_place)
    retire = whole_folders(root, retire, kit.files)
    if (root / TAKEN_OVER).is_file():
        retire += [rel for rel in MACHINE_SETTINGS if exists(root / rel) and not (root / rel).is_symlink() and rel not in retire]
    folder_roots = [rel for rel, _ in folder_moves]
    retire = [rel for rel in retire if not any(rel == f or rel.startswith(f + '/') for f in folder_roots)]
    side_copies = root / '.caiman' / 'kit-versions'
    move_side_copies = side_copies.is_dir() and not side_copies.is_symlink() and any(side_copies.iterdir())
    copies = find_skill_copies(root, skill_names, (plugin or {}).get('root'), skill_dirs)

    def _overlaps(a, b):
        return a == b or a.startswith(b + '/') or b.startswith(a + '/')
    planned = retire + folder_roots
    copies['move'] = [item for item in copies['move'] if not any(_overlaps(item['path'], rel) for rel in planned)]

    # When the app doesn't let this program change .claude/, every change there is left out.
    claude_writes = [rel for action, rel, _data in changes if action == 'write' and in_claude(rel)]
    claude_others = ([rel for rel in retire if in_claude(rel)] + [item['path'] for item in copies['move']
                                                                  if in_claude(item['path'])]
                     + [rel for action, rel, _data in changes if action == 'move' and in_claude(rel)])
    blocked = None
    if hidden and skill_dirs:
        blocked = {'why': 'hidden', 'skills': list(skill_dirs), 'left': []}
    elif skills_access == 'read-only' and (claude_writes or claude_others or folder_moves):
        blocked = {'why': 'read-only', 'left': sorted(set(claude_others) - set(claude_writes)),
                   'skills': sorted({skill_of(rel) for rel in claude_writes} | {skill_of(rel) for rel, _kind in folder_moves}
                                    - {None})}
    if blocked:
        for rel in claude_writes:
            counts[counted.pop(rel)] -= 1
        changes = [change for change in changes if not in_claude(change[1])]
        retire = [rel for rel in retire if not in_claude(rel)]
        copies['move'] = [item for item in copies['move'] if not in_claude(item['path'])]
        folder_moves = []
        exec_fixes = [rel for rel in exec_fixes if not in_claude(rel)]
    elif locked:
        blocked = {'why': 'locked', 'skills': sorted(locked), 'left': [], 'partly_updated': []}

    # 3. CLAUDE.md: replace only the Caiman section.
    claude_plan = None
    if CLAUDE_FILE in kit.files:
        target = root / CLAUDE_FILE
        existing = None
        if target.is_file():
            existing = target.read_bytes().decode('utf-8', 'surrogateescape')
        merged, how = merge_claude_md(existing, kit.files[CLAUDE_FILE].decode('utf-8', 'replace'))
        if how != 'unchanged':
            claude_plan = (merged.encode('utf-8', 'surrogateescape'), how, existing is not None or exists(target))

    # 3b. CLIENT_RULES.md: Caiman's own rules, which earlier kits kept in it, come out. The member's lines stay.
    rules_plan = client_rules_plan(root)

    # 4. Is there anything to do at all?
    plan_empty = (not changes and not retire and not move_side_copies and not copies['move'] and not folder_moves
                  and claude_plan is None and rules_plan is None)
    pointer = as_dict(read_json(root / '.caiman' / 'active-guidance.json'))
    same_version = (current['present'] and current['layout'] == 'in-folder' and current['tier'] == kit.tier
                    and current['version'] == kit.version)
    bookkeeping_ok = (pointer.get('guidance_relative') == '.' and pointer.get('refresh_step') != 'kit_files'
                      and (root / '.caiman' / 'workspace-id.json').is_file())
    result = {'folder': str(root), 'tier': kit.tier, 'version': kit.version, 'release': kit.release,
              'kit': kit.label, 'source': source_label or kit.source, 'dry_run': dry_run, 'counts': counts,
              'skipped_member_paths': skipped, 'notes': notes,
              'skill_copies_kept': copies['kept'],
              'left_in_place': left_in_place, 'skills_installed': skills_in_place(skill_dirs, blocked),
              'skills_folder': KIT_SKILLS, 'skills_blocked': blocked,
              'leftover_install_folders': leftover_install_folders(root)}
    if plan_empty and same_version and (bookkeeping_ok or tidy):
        if not dry_run:
            restore_execute_bits(root, exec_fixes)
        result.update(status='current', moved=[], claude_md='unchanged', previous_kit_folder=None, your_files=[],
                      retired_files_that_were_edited=[], client_rules=None)
        if not dry_run and not tidy and current.get('refresh_pending'):
            _finish_install_refresh(root, result, pointer)
        result['message'] = _summary(result, current, kit, dry_run, already_current=True)
        return result

    if not dry_run and not _remaining():
        counts.update(added=0, updated=0)
        result.update(refresh_pending='kit_files', message='Install paused after planning. No files changed. '
                      'Repeat the same install with more time.')
        return result
    # 5. Do it. Only renames into _previous-kit and new files: nothing is deleted or overwritten in place.
    #    Changes inside .claude/ come last: if the app refuses one, everything else is already done.
    written = []
    written_payloads = {}

    def apply(action, rel, payload):
        if action == 'move':
            previous.move(rel, payload)
            return
        if not dry_run:
            write_new(root / rel, payload)
            if rel in kit.executables:
                try:
                    os.chmod(root / rel, 0o755)
                except OSError:
                    pass
        written.append(rel)
        written_payloads[rel] = payload

    try:
        # A hard stop may occur after the final write, before the install record.
        # The next run must finish bookkeeping even if every kit file now matches.
        if not dry_run and not tidy:
            _save_refresh_step(root, pointer, 'kit_files')
        for rel in retire:
            if not in_claude(rel):
                previous.move(rel, KIND_RETIRED_EDITED if rel in retire_edited else KIND_RETIRED)
        if move_side_copies:
            previous.move('.caiman/kit-versions', KIND_SIDE, 'kit-versions')
        for item in copies['move']:
            if not in_claude(item['path']):
                previous.move(item['path'], KIND_SKILLS, item['dest'])
        for action, rel, payload in changes:
            if not in_claude(rel):
                apply(action, rel, payload)
                # Keep each move with its write: check the time after a write only.
                if action == 'write' and not dry_run and not _remaining():
                    for key in ('added', 'updated'):
                        counts[key] = sum(counted.get(name) == key for name in written)
                    result.update(refresh_pending='kit_files', moved=previous.moved,
                                  previous_kit_folder=previous.relative,
                                  message='Install paused after {} files. Repeat the same install to finish '
                                          'before using this kit.'.format(len(written)))
                    return result
        claude_how = 'unchanged'
        if claude_plan is not None:
            data, claude_how, had_file = claude_plan
            if had_file:
                previous.move(CLAUDE_FILE, CLAUDE_MOVED)
            if not dry_run:
                write_new(root / CLAUDE_FILE, data)
        client_rules = None
        if rules_plan is not None:
            data, found = rules_plan
            if dry_run:
                previous.move(RULES_FILE, RULES_MOVED)
            else:
                replace_member_file(root, RULES_FILE, data, previous, RULES_MOVED)
            client_rules = {'kept_from_block': found, 'saved_at': previous.moved[-1]['moved_to']}
        # Changes inside .claude/, skill by skill: when the app or the folder refuses one, that skill is left as it
        # is (or partly updated) and the others still go in. Old copies and retired parts there that can't move stay
        # where they are. When the first file written there is refused, the app doesn't let this program write in
        # .claude/ at all: nothing more is tried there, so no other skill loses a file it can't get back.
        kit_skills = set(skill_dirs)

        def kit_skill(rel):
            name = skill_of(rel)
            return name if name in kit_skills else None
        steps = ([(kit_skill(rel), False, rel, lambda rel=rel: previous.move(
                     rel, KIND_RETIRED_EDITED if rel in retire_edited else KIND_RETIRED)) for rel in retire if in_claude(rel)]
                 + [(None, False, item['path'], lambda item=item: previous.move(item['path'], KIND_SKILLS, item['dest']))
                    for item in copies['move'] if in_claude(item['path'])]
                 + [(kit_skill(rel), False, rel, lambda rel=rel, kind=kind: previous.move(rel, kind, 'skills/' + rel.rsplit('/', 1)[1]))
                    for rel, kind in folder_moves]
                 + [(kit_skill(rel), action == 'write', rel,
                     lambda action=action, rel=rel, payload=payload: apply(action, rel, payload))
                    for action, rel, payload in changes if in_claude(rel)])
        refused, done, wrote, detail = set(), {}, set(), None
        wrote_any = in_use = stopped = False
        for skill, writes, rel, step in steps:
            if stopped or (skill is not None and skill in refused):
                continue
            try:
                step()
            except (OSError, KitSyncError) as error:
                if getattr(error, 'errno', None) not in BLOCKED_ERRNOS:
                    raise
                detail = detail or getattr(error, 'strerror', None) or str(error)
                in_use = in_use or getattr(error, 'winerror', None) in SHARING_ERRORS
                refused.add(skill)
                if writes and previous.moved and previous.moved[-1]['path'] == rel:
                    # Its old copy was moved aside just before: put it back, so the skill keeps that file.
                    try:
                        previous.put_back(previous.moved[-1])
                        done[skill] -= 1
                    except OSError:
                        pass
                stopped = writes and not wrote_any and not in_use
                if stopped:
                    # Whole skill folders this run moved aside, for skills nothing was written to, go back too.
                    for item in [item for item in previous.moved if item['path'].startswith(KIT_SKILLS + '/')
                                 and item['path'].count('/') == KIT_SKILLS.count('/') + 1]:
                        name = item['path'].rsplit('/', 1)[1]
                        if name in wrote:
                            continue
                        try:
                            previous.put_back(item)
                            done[name] = done.get(name, 1) - 1
                        except OSError:
                            pass
            else:
                done[skill] = done.get(skill, 0) + 1
                wrote_any = wrote_any or writes
                if writes:
                    wrote.add(skill)
        partly = {skill for skill in refused if done.get(skill)}
        changed_any = any(done.values())
        if detail is not None:
            # Keep what was done, and leave the rest to the member.
            done = set(written)
            moved = {item['path'] for item in previous.moved}
            pending = [rel for action, rel, _data in changes if action == 'write' and in_claude(rel) and rel not in done]
            for rel in pending:
                counts[counted.pop(rel)] -= 1
            left = ([rel for rel in retire if in_claude(rel) and kit_skill(rel) is None and rel not in moved]
                    + [item['path'] for item in copies['move'] if in_claude(item['path']) and item['path'] not in moved])
            skills = ({kit_skill(rel) for rel in pending} | refused) - {None}
            if in_use or (changed_any and not stopped):
                # The app lets this program change .claude/: what it refused is a folder or file another program
                # has open, or one whose permissions keep it out. Running the update again finishes it.
                blocked = {'why': 'locked', 'detail': detail, 'left': left, 'partly_updated': sorted(partly - {None}),
                           'skills': sorted(set((blocked or {}).get('skills') or ()) | skills)}
            else:
                # Every change it tried in .claude/ was refused, or the first file it wrote there: the app doesn't let
                # it in, so the member adds the kit's skills by hand.
                blocked = {'why': 'refused', 'detail': detail, 'left': left,
                           'skills': sorted(set((blocked or {}).get('skills') or ()) | skills)}
        if not dry_run:
            restore_execute_bits(root, exec_fixes)
        workspace_id = ensure_workspace_id(root, dry_run)
        record_rel = None
        if not dry_run and not tidy:           # tidying places nothing, so there is nothing to record
            placed = set(written)
            verified_bytes = {r: kit.files[r] for r in verified_unchanged if r in kit.files}
            verified_bytes.update(written_payloads)
            record_rel = _record_install(root, kit, workspace_id, previous.relative, source_label,
                                         (lambda rel: bool(blocked) and in_claude(rel) and rel not in placed),
                                         left_for_member=bool(blocked) and blocked['why'] != 'locked',
                                         verified_bytes=verified_bytes)
            needs_refresh = counts['updated'] > 0 or counts['added'] > 0 or pointer.get('refresh_pending') is True
            pointer = {'schema': 'caiman.active-guidance.v1', 'tier': kit.tier,
                       'workspace_id': workspace_id, 'guidance_relative': '.',
                       'install_record': {'path': record_rel}}
            if needs_refresh:
                pointer['refresh_pending'] = True
            put_bookkeeping(root / '.caiman' / 'active-guidance.json', json_bytes(pointer),
                            root / '.caiman' / 'history')
    except KitSyncError as error:
        done = ''
        if previous.moved or written:
            done = (' Part of the kit was already installed; anything moved is in {}/. Run the same install again '
                    'to finish. It picks up where it stopped.'.format(previous.relative or PREVIOUS_DIR))
        raise KitSyncError('{}{}'.format(error, done)) from None
    except OSError as error:
        raise KitSyncError("a file couldn't be written ({}), so only part of the kit was installed. Anything moved "
                           'is in {}/. Fix the cause (for example free disk space or folder permissions) and run the '
                           'same install again; it picks up where it stopped.'.format(
                               error.strerror or error, previous.relative or PREVIOUS_DIR)) from None

    result.update(status='planned' if dry_run else 'installed', moved=previous.moved,
                  previous_kit_folder=previous.relative, claude_md=claude_how, client_rules=client_rules,
                  retired_files_that_were_edited=retire_edited, install_record=record_rel,
                  skills_blocked=blocked, skills_installed=skills_in_place(skill_dirs, blocked))
    result['your_files'] = personal_items(previous.moved, retire_edited)
    if not dry_run and not tidy and pointer.get('refresh_pending') is True:
        _finish_install_refresh(root, result, pointer)
    result['message'] = _summary(result, current, kit, dry_run)
    return portable_values(result)


def refresh_only(folder, tier=None):
    """Use the release beside this installer and checkpoint only in the business folder."""
    mounted = Path(__file__).resolve().parent.parent
    manifest = as_dict(read_json(mounted / 'RELEASE_MANIFEST.json'))
    kit_tier = norm_tier(manifest.get('kit') or manifest.get('tier'))
    release = manifest.get('release')
    revision = manifest.get('source_tree_sha256')
    if not (kit_tier and core_version_of(manifest) and isinstance(release, str) and release
            and isinstance(revision, str) and re.fullmatch(r'[0-9a-f]{64}', revision)):
        raise KitSyncError('Run --refresh-only from Install tools/install_kit.py in the mounted release.')
    root = Path(folder).expanduser().resolve()
    if not root.is_dir() or root == mounted or mounted in root.parents or root in mounted.parents:
        raise KitSyncError('Choose an existing business folder outside the mounted kit.')
    for rel in ('.caiman', '.caiman/history', '.caiman/active-guidance.json', 'Reports', 'outputs'):
        if (root / rel).is_symlink():
            raise KitSyncError('Cannot refresh a linked workspace path: ' + rel)
    marker = root / '.caiman' / 'active-guidance.json'
    pointer = read_json(marker) if marker.exists() else {'schema': 'caiman.active-guidance.v1', 'tier': kit_tier}
    if not isinstance(pointer, dict) or not pointer:
        raise KitSyncError('Check the unreadable .caiman/active-guidance.json before refreshing.')
    if any(t and t != kit_tier for t in (tier, norm_tier(pointer.get('tier')), _detect_folder_tier(root))):
        raise KitSyncError('The mounted kit does not match the business folder tier.')
    if pointer.get('refresh_step') == 'kit_files':
        raise KitSyncError('Finish the interrupted kit file installation before refreshing.')
    kit = Kit(str(mounted), {}, kit_tier, manifest.get('version'), release, [], [], core_version_of(manifest))
    result = dict(tier=kit.tier, version=kit.version, release=release, folder=str(root))
    # Older installs also set refresh_completed. Only trust it for this exact mounted build.
    identity = dict(release=release, source_tree_sha256=revision)
    if pointer.get('hosted_refresh') != identity:
        pointer.pop('refresh_step', None)
        pointer['hosted_refresh'] = identity
    elif pointer.get('refresh_completed') is True and not pointer.get('refresh_pending'):
        return dict(result, status='current', message='This kit release is already refreshed.')
    token = _MOUNTED_KIT.set(mounted)
    try:
        _finish_install_refresh(root, result, pointer)
    finally:
        _MOUNTED_KIT.reset(token)
    if result.get('refresh_pending'):
        message = 'Refresh paused at {}. '.format(result['refresh_pending'])
        message += result.get('prerequisite') or 'Repeat the same refresh command to resume.'
        return dict(result, status='partial', partial=True, message=message)
    return dict(result, status='refreshed', message='The after-update steps are complete.')


def _save_refresh_step(root, pointer, key, prerequisite=None):
    # Resume is safe only after the named prerequisite has been resolved.
    pointer.pop('refresh_prerequisite', None)
    if key:
        pointer.pop('refresh_completed', None)
        pointer.update(refresh_pending=True, refresh_step=key)
        if prerequisite:
            pointer['refresh_prerequisite'] = portable_path(prerequisite)
    else:
        pointer['refresh_completed'] = True
        pointer.pop('refresh_pending', None)
        pointer.pop('refresh_step', None)
    put_bookkeeping(root / '.caiman' / 'active-guidance.json', json_bytes(pointer),
                    root / '.caiman' / 'history')


def _finish_install_refresh(root, result, pointer):
    """After the files: read the folder's saved reports into its database with the new kit. The step is saved first, so a run
    that is cut off, or needs something, is picked up by the same install again."""
    key = 'fact_store_synced'
    _save_refresh_step(root, pointer, key)
    if _remaining() < .05:
        result['refresh_pending'] = key
        return
    detail = _refresh_fact_store_after_update(root)
    if detail:
        result[key] = detail
        if detail.get('status') in ('needs_attention', 'partial') or detail.get('reason') == 'timed_out_or_error' or str(detail.get('reason') or '').startswith('rc_'):
            result['refresh_pending'] = key
            if detail.get('prerequisite'):
                result['prerequisite'] = detail['prerequisite']
                _save_refresh_step(root, pointer, key, detail['prerequisite'])
            return
    _save_refresh_step(root, pointer, None)


def _refresh_fact_store_after_update(root):
    """Build/sync `.caiman/v6/fact_store.sqlite` with SQLite rollback protection
    on kit update when Reports/ exist so upgraded folders immediately get V6 SQLite speedups."""
    if os.environ.get('CAIMAN_FACT_STORE', '').strip().lower() in ('0', 'false', 'no', 'off'):
        return {'status': 'skipped', 'reason': 'disabled_by_env'}
    if os.environ.get('CAIMAN_SKIP_KIT_SYNC_ETL', '').strip().lower() in ('1', 'true', 'yes', 'on'):
        return {'status': 'skipped', 'reason': 'skipped_by_env'}
    etl_script = _refresh_script(root, 'FACT_ETL.py')
    if not etl_script.is_file() or etl_script.is_symlink():
        return None
    if not (root / 'Reports').is_dir():
        return {'status': 'skipped', 'reason': 'no_reports_dir'}
    try:
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONIOENCODING='utf-8')
        cmd = _refresh_command(etl_script) + ['sync', '--project-root', str(root)]
        if _supports_flag(etl_script.parent, etl_script.name, '--if-stale'):
            cmd.append('--if-stale')
        if _supports_flag(etl_script.parent, etl_script.name, '--max-seconds'):
            cmd.extend(['--max-seconds', _child_budget(_step_timeout())])
        proc = subprocess.run(cmd, capture_output=True, encoding='utf-8', errors='replace', env=env, cwd=str(root), timeout=_step_timeout())
        if proc.returncode in (0, 1) and proc.stdout:
            data = json.loads(proc.stdout)
            if proc.returncode == 0 and isinstance(data, dict) and data.get('status') == 'ok':
                return {'status': 'synced', 'db_path': data.get('db_path', '.caiman/v6/fact_store.sqlite'),
                        **{key: data[key] for key in ('rebuilt', 'earlier_kit_files_put_aside', 'could_not_open', 'could_not_open_count') if data.get(key)}}
            if isinstance(data, dict) and data.get('status') == 'partial':
                detail = {'status': 'partial', 'stage': data.get('stage'), 'reason': 'sync_pending'}
                finance = as_dict(as_dict(data.get('kinds')).get('finances'))
                if finance.get('needs_more_time') or data.get('needs_more_time'):
                    detail.update(needs_more_time=True, prerequisite=(
                        'Finance sync needs more time to reach its next checkpoint. Run this in the business '
                        'folder before repeating the install. ' + (data.get('resume_command') or
                        'python3 FACT_ETL.py sync --project-root . --if-stale --max-seconds 60')))
                return detail
        if proc.returncode:
            # ETL writes errors to stderr. Carry its specific recovery action
            # through install, status and the workspace's blocked-brand list.
            try:
                failure = as_dict(json.loads(proc.stderr or '{}'))
            except ValueError:
                failure = {}
            if failure.get('status') == 'needs_attention' and failure.get('prerequisite'):
                return {'status': 'partial', 'reason': failure.get('reason') or 'sync_needs_attention',
                        'prerequisite': failure['prerequisite']}
            if re.search(r'disk i/o error|readonly database|permission denied|unable to open database',
                         proc.stderr or '', re.I):
                return {'status': 'partial', 'reason': 'database_access',
                        'prerequisite': 'Check disk space and folder access. For blocked SQLite recovery in '
                                        'Cowork, use an authorized local Mac session or ask the folder owner to '
                                        'allow deleting in the business folder. Preserve the database and journal.'}
            if proc.returncode == 2:
                return {'status': 'partial', 'reason': 'sync_needs_attention',
                        'prerequisite': 'Check the fact store sync error in the business folder and resolve it '
                                        'before resuming the upgrade.'}
        return {'status': 'skipped', 'reason': f'rc_{proc.returncode}'}
    except Exception:
        return {'status': 'skipped', 'reason': 'timed_out_or_error'}


def whole_folders(root, retire, kit_files):
    """Move a folder in one step when everything in it is a retired kit part.

    That leaves no empty folders behind, and needs no deleting, which some synced
    folders don't allow.
    """
    retire_set = set(retire)
    kit_folders = {'/'.join(rel.split('/')[:depth]) for rel in kit_files for depth in range(1, rel.count('/') + 1)}
    candidates = sorted({'/'.join(rel.split('/')[:depth]) for rel in retire_set for depth in range(1, rel.count('/') + 1)},
                        key=lambda name: (name.count('/'), name))

    def covered(rel):
        return any(rel == item or rel.startswith(item + '/') for item in retire_set)

    chosen = []
    for name in candidates:
        if name in kit_folders or name in retire_set or any(name.startswith(c + '/') for c in chosen):
            continue
        folder = root / name
        if folder.is_symlink() or not folder.is_dir():
            continue
        inside = [p.relative_to(root).as_posix() for p in folder.rglob('*') if p.is_file() or p.is_symlink()]
        if inside and all(covered(rel) or is_junk(rel) for rel in inside):
            chosen.append(name)
    return chosen + [rel for rel in retire if not any(rel == c or rel.startswith(c + '/') for c in chosen)]


def saved_location(moved, rel):
    """Where rel ended up in _previous-kit, following a move of the file itself or of a folder holding it."""
    for item in moved:
        if rel == item['path']:
            return item['moved_to']
        if rel.startswith(item['path'] + '/'):
            return item['moved_to'] + rel[len(item['path']):]
    return None


def personal_items(moved, retire_edited):
    """Everything moved that can hold the member's own work, each with where it is now."""
    items = [{'path': item['path'], 'saved_at': item['moved_to'], 'why': item['kind']}
             for item in moved if item['kind'] in PERSONAL_KINDS]
    listed = {item['path'] for item in items}
    for rel in retire_edited:
        if rel not in listed:
            items.append({'path': rel, 'saved_at': saved_location(moved, rel), 'why': KIND_RETIRED_EDITED})
    return items


def skills_in_place(skill_dirs, blocked):
    """How many of the kit's skills are in .claude/skills/ after the install (0 when the program couldn't look)."""
    if not blocked:
        return len(skill_dirs)
    if blocked['why'] == 'hidden':
        return 0
    return len(skill_dirs) - len(blocked['skills'])


def _record_install(root, kit, workspace_id, previous_rel, source_label, leave_out=None, left_for_member=False,
                    verified_bytes=None):
    """leave_out: kit files to leave off the record, because this install couldn't place them. left_for_member:
    the app doesn't let this program into .claude/, so the member adds the kit's skills by hand."""
    files = {}
    verified = verified_bytes or {}
    for rel in sorted(kit.files):
        if member_owned(rel) or (leave_out and leave_out(rel)):
            continue
        path = root / rel
        try:
            payload = verified.get(rel)
            if payload is not None:
                st = os.lstat(str(path))
                if not stat.S_ISLNK(st.st_mode) and stat.S_ISREG(st.st_mode) and st.st_size == len(payload):
                    files[rel] = sha256_bytes(payload)
                    continue
            files[rel] = sha256_file(path) if path.is_file() else None
        except OSError:
            files[rel] = None
    record = {
        'schema': 'caiman.kit-install.v2',
        'status': 'COMPLETE_ARCHIVE_INSTALLED',
        'tier': kit.tier, 'version': kit.version, 'release': kit.release,
        'installed_at': now_utc(), 'installed_by': 'kit-sync ' + PROGRAM_VERSION,
        'source': source_label or kit.source,
        'workspace_id': workspace_id, 'guidance_relative': '.',
        'previous_kit_folder': previous_rel,
        'about': 'Files placed by this install. Status uses their checksums to recognize earlier kit scripts.',
        'files': files,
    }
    if left_for_member:
        record['skills_left_for_member'] = True
    folder = root / '.caiman' / 'kit-installations'
    path = unique_path(folder / '{}-{}-{}.json'.format(kit.tier, kit.version or 'unversioned', stamp()))
    write_new(path, json_bytes(record))
    return path.relative_to(root).as_posix()


def _detect_folder_tier(root):
    """Which membership's kit a folder has: its own records, else what an old kit left there, else None."""
    tier = norm_tier(installed_kit(root).get('tier'))
    return tier or ('vip' if (root / MACHINE_DIR).is_dir() else 'gls-plus' if (root / 'Manual Operating Framework').is_dir() else None)


# ---------------------------------------------------------------- the summary

def _personal_line(item, dry_run, blocked_skills=()):
    path, saved, why = item['path'], item['saved_at'] or PREVIOUS_DIR + '/', item['why']
    verb = 'would be saved' if dry_run else 'is saved'
    if why == KIND_EDITED and path.startswith(KIT_SKILLS + '/') and path.count('/') >= 3:
        name = path.split('/')[2]
        return ('You had changed {} in the {} skill; your version {} at {}. To keep a change for good, put it in '
                "CLIENT_RULES.md, where updates leave it.".format(path, name, verb, saved))
    if why == KIND_EDITED:
        return 'You had changed {}; your version {} at {}.'.format(path, verb, saved)
    if why == KIND_RETIRED_EDITED:
        return 'You had changed {}, which the kit no longer includes; your version {} at {}.'.format(path, verb, saved)
    if why == KIND_SKILL_CHANGED:
        name = path.rsplit('/', 1)[-1]
        placed = ("The kit's current {} skill is installed in its place.".format(name) if name not in blocked_skills
                  else "The kit's {} skill isn't fully in its place yet (see Skills above).".format(name))
        return ("{} differs from every copy of the {} skill Caiman shipped, so it may have your changes; it {} at {}. "
                "{} To keep a change for good, put it in CLIENT_RULES.md, where updates "
                'leave it.'.format(
                    path, name, verb, saved, placed))
    if why == KIND_UNRECORDED:
        return ('{} was already here, with no record of a Caiman install putting it there, so it may be yours. The '
                'kit uses that name, so this copy {} at {}.'.format(path, verb, saved))
    what = 'folder' if why == KIND_IN_WAY_FOLDER else 'file'
    return '{} was in the way of a kit {}; it {} at {}.'.format(path, what, verb, saved)


def _kept_line(item, when='done'):
    """One plain sentence about a skill copy that stays where it is: after an install ('done'), in a
    dry run ('plan'), or in a status check before an install ('status')."""
    path, name, state = item['path'], item.get('name'), item['state']
    leave = {'done': 'I left it', 'plan': 'the install would leave it', 'status': 'the install leaves it'}[when]
    if item.get('shadows_plugin_skill'):
        if state == 'link':
            return ('{} is a link to another folder, so {} as it is. Claude may use what it points to instead of '
                    "Caiman's updated {} skill. I can move the link to {}/ (nothing is deleted) so Caiman's version "
                    'is used.'.format(path, leave, name, PREVIOUS_DIR))
        return ("{} is your own edited version of the {} skill (it doesn't match any copy Caiman shipped), so {} "
                "where it is. Claude may use your version instead of Caiman's updated {} skill. I can move it to "
                "{}/ (nothing is deleted) so Caiman's version is used.".format(path, name, leave, name, PREVIOUS_DIR))
    if state == 'changed':
        return ('{} differs from the copy Caiman unpacked there, so it may have your changes; {} in place. Caiman '
                'no longer uses {}.'.format(path, leave, TOOLS_CACHE))
    return "{} isn't a copy Caiman made, so {} in place.".format(path, leave)


# What an earlier install left in the business folder (a member's session unpacked the kit into
# _kit-install/ inside the business folder, and it stayed there after the install): named in the summary, never moved.
# Each item is the exact kit zip or unpacked kit found; a folder is named as a whole only when it holds nothing else, so
# a member's own folder (Reports/, outputs/) that happens to hold a kit zip is never called removable.
LEFTOVER_SKIP = {'.claude', '.caiman', '.git', PREVIOUS_DIR, 'VIP Machine', 'Install tools', 'Operating Framework'}
KIT_ZIP_NAME = re.compile(r'caiman.*kit.*\.zip$|kit.*caiman.*\.zip$', re.IGNORECASE)
LEFTOVER_LIMIT = 5
LEFTOVER_ENTRIES = 300     # entries read in any one folder
LEFTOVER_WALK = 3000       # entries read under one top folder to tell whether it holds only kit files


def _is_unpacked_kit(path):
    """A folder that is an unpacked Caiman kit: its own Install tools/install_kit.py, and no .caiman folder (a business
    folder, set up with a kit, has one)."""
    return (os.path.isfile(os.path.join(path, 'Install tools', 'install_kit.py'))
            and not os.path.isdir(os.path.join(path, '.caiman')))


def _leftover_items(folder, rel, depth=0):
    """The kit zips and unpacked kits in one folder, looking two levels further down: [(relative path, kind)]."""
    items = []
    try:
        entries = sorted(os.scandir(str(folder)), key=lambda entry: entry.name)[:LEFTOVER_ENTRIES]
    except OSError:
        return items
    for entry in entries:
        try:
            if entry.is_file(follow_symlinks=False):
                if KIT_ZIP_NAME.search(entry.name):
                    items.append((rel + entry.name, 'kit_zip'))
            elif entry.is_dir(follow_symlinks=False):
                if _is_unpacked_kit(entry.path):
                    items.append((rel + entry.name + '/', 'unpacked_kit'))
                elif depth < 2:
                    items += _leftover_items(entry.path, rel + entry.name + '/', depth + 1)
        except OSError:
            continue
    return items


def _only_kit_files(top, root, items):
    """True when every file under top is one of the kit zips found or inside one of the unpacked kits found."""
    kit_dirs = [os.path.join(str(root), path.rstrip('/')) for path, kind in items if kind == 'unpacked_kit']
    zips = {os.path.join(str(root), path) for path, kind in items if kind == 'kit_zip'}
    seen = 0
    for here, dirs, files in os.walk(str(top), followlinks=False):
        if any(here == d or here.startswith(d + os.sep) for d in kit_dirs):
            dirs[:] = []
            continue
        seen += len(dirs) + len(files)
        if seen > LEFTOVER_WALK:
            return False
        for name in files:
            path = os.path.join(here, name)
            if path not in zips and name not in ('.DS_Store', 'Thumbs.db', 'desktop.ini'):
                return False
    return True


def leftover_install_folders(root):
    """What an earlier install left in the business folder: each Caiman kit zip or unpacked kit (a folder with its own
    Install tools/install_kit.py and no .caiman) found in the folders directly in it, up to three levels down. A
    folder that holds nothing but those is named as a whole ({'path': '<folder>/', 'only_kit_files': True, ...});
    otherwise each zip or unpacked kit is named on its own, so a member's folder is never called removable. Only named
    in the install summary; this program never moves or deletes anything. [{'path', 'kit_zip', 'unpacked_kit',
    'only_kit_files'}]"""
    found = []
    try:
        tops = sorted(os.scandir(str(root)), key=lambda entry: entry.name.lower())
    except OSError:
        return found
    for top in tops:
        try:
            if top.name in LEFTOVER_SKIP or not top.is_dir(follow_symlinks=False):
                continue
        except OSError:
            continue
        if _is_unpacked_kit(top.path):
            items = [(top.name + '/', 'unpacked_kit')]
        else:
            items = _leftover_items(top.path, top.name + '/')
        if not items:
            continue
        if items[0][0] == top.name + '/' or _only_kit_files(top.path, root, items):
            found.append({'path': top.name + '/', 'kit_zip': any(kind == 'kit_zip' for _p, kind in items),
                          'unpacked_kit': any(kind == 'unpacked_kit' for _p, kind in items), 'only_kit_files': True})
        else:
            for path, kind in items:
                found.append({'path': path, 'kit_zip': kind == 'kit_zip', 'unpacked_kit': kind == 'unpacked_kit',
                              'only_kit_files': False})
        if len(found) >= LEFTOVER_LIMIT:
            return found[:LEFTOVER_LIMIT]
    return found


def _leftover_line(item):
    if item.get('only_kit_files'):
        holds = ' and '.join(part for part, there in (('a Caiman kit zip', item.get('kit_zip')),
                                                      ('an unpacked kit', item.get('unpacked_kit'))) if there)
        return ('Left over from an earlier install: {} holds only kit files ({}). Caiman doesn\'t use it and leaves it as '
                'it is, so you can delete that folder.'.format(item['path'], holds or 'kit files'))
    what = 'a Caiman kit zip' if item.get('kit_zip') else 'an unpacked copy of the Caiman kit'
    return ('Left over from an earlier install: {} is {}. Caiman doesn\'t use it and leaves it as it is, so you can delete '
            'it (only that {}: the folder it is in holds other files).'.format(
                item['path'], what, 'file' if item.get('kit_zip') else 'folder'))


def _summary(result, current, kit, dry_run, already_current=False):
    counts = result['counts']
    if already_current:
        lines = ['The {} is already installed in {}, and no {}kit file needed changing.'.format(
            kit.label, result['folder'], 'other ' if result.get('skills_blocked') else '')]
    else:
        if dry_run:
            verb = 'Would install'
        elif not current['present']:
            verb = 'Installed'
        elif current.get('tier') and current['tier'] != kit.tier:
            verb = 'Switched to'
        elif current.get('version') == kit.version and current.get('layout') == 'in-folder':
            # A new build can have the same public kit number.
            verb = 'Refreshed'
        else:
            verb = 'Updated to'
        lines = ['{} the {} in {}.'.format(verb, kit.label, result['folder']),
                 '- Kit files: {} added, {} updated, {} already current.'.format(counts['added'], counts['updated'],
                                                                                   counts['unchanged'])]
        if current.get('layout') == 'side-by-side':
            lines.append('- The kit an older installer had put in {} was replaced by this kit in the business folder '
                         'itself.'.format(current['guide']))
    if result.get('refresh_pending'):
        if result.get('prerequisite'):
            lines.append('- The kit refresh is blocked. ' + str(result['prerequisite']))
            lines.append('After resolving this, finish the install before using recommendations.')
        else:
            lines.append('- The kit files are in place. Repeat the same install to resume the unfinished refresh '
                         'before using recommendations.')
    blocked = result.get('skills_blocked')
    if blocked:
        lines.append('- ' + _blocked_line(blocked, dry_run))
    elif result.get('skills_installed'):
        lines.append('- Skills: {} {} in {}/, where Claude finds them.'.format(
            plural(result['skills_installed'], 'Caiman skill'), 'would be' if dry_run else 'are', KIT_SKILLS))
    where = result.get('previous_kit_folder') or PREVIOUS_DIR
    moved = [item for item in result.get('moved') or [] if item['kind'] not in (CLAUDE_MOVED, RULES_MOVED)]
    grouped = [item for item in moved if item['kind'] not in PERSONAL_KINDS]
    if grouped:
        lines.append('- {} to {}/ ({}):'.format('Would move' if dry_run else 'Moved', where,
                                                'nothing would be deleted' if dry_run else 'nothing was deleted'))
        groups = {}
        for item in grouped:
            groups.setdefault(item['kind'], []).append(item['path'])
        for kind, paths in groups.items():
            lines.append('  - {}: {}'.format(kind, listing(paths)))
    unrecorded = [item for item in result.get('your_files') or [] if item['why'] == KIND_UNRECORDED]
    shown_items = [item for item in result.get('your_files') or []
                   if not (item['why'] == KIND_UNRECORDED and len(unrecorded) > 8)]
    for item in shown_items:
        lines.append('- ' + _personal_line(item, dry_run, (result.get('skills_blocked') or {}).get('skills') or ()))
    if len(unrecorded) > 8:
        lines.append('- {} files were already here under kit file names, with no record of a Caiman install putting '
                     'them there, so some may be yours: {}. The kit uses those names, so these copies {} in {}/.'.format(
                         len(unrecorded), listing([item['path'] for item in unrecorded]),
                         'would be saved' if dry_run else 'are saved', where))
    for item in result.get('skill_copies_kept') or []:
        lines.append('- ' + _kept_line(item, 'plan' if dry_run else 'done'))
    for item in result.get('left_in_place') or []:
        lines.append("- {} differs from what Caiman shipped, so {} in place. Caiman no longer uses the {} "
                     'folder.'.format(item['path'], 'the install would leave it' if dry_run else 'I left it',
                                      OLD_SKILLS_FOLDER))
    if result.get('claude_md', 'unchanged') != 'unchanged':
        saved = next((item['moved_to'] for item in result.get('moved') or [] if item['kind'] == CLAUDE_MOVED), None)
        lines.append('- CLAUDE.md: {}.{}'.format(result['claude_md'], ' The previous version {} kept at {}.'.format(
            'would be' if dry_run else 'is', saved) if saved else ''))
    if result.get('client_rules'):
        lines += ['- ' + line for line in _rules_lines(result['client_rules'], dry_run)]
    synced = as_dict(result.get('fact_store_synced'))
    if synced.get('could_not_open'):
        lines.append("- {} couldn't be opened, so what only {} missing for now: {}. An online-only file has to be downloaded to this computer first. The "
                     'next sync tries again.'.format(plural(synced.get('could_not_open_count'), 'saved report'), 'it holds is' if synced.get('could_not_open_count') == 1 else 'they hold is', listing(synced['could_not_open'])))
    aside = as_dict(synced.get('earlier_kit_files_put_aside'))
    if aside:
        lines.append("- The old VIP Machine's settings moved to {}/ too: Caiman has what it needs from them in its own files now.".format(aside.get('now_in')))
    if result.get('skipped_member_paths'):
        lines.append("- Left alone (these belong to the member, not the kit): " + listing(result['skipped_member_paths'], 10))
    for item in result.get('leftover_install_folders') or []:
        lines.append('- ' + _leftover_line(item))
    for note in result.get('notes') or []:
        lines.append('- Note: ' + note)
    # CLAUDE.md and CLIENT_RULES.md hold the member's notes: when one was merged, it is one of the files named above.
    claude_merged = any(item['kind'] in (CLAUDE_MOVED, RULES_MOVED) for item in result.get('moved') or [])
    personal = bool(result.get('your_files')) or claude_merged
    if personal:
        lines.append('- Apart from the files named above, your own files {} as they were.'.format(
            'would stay' if dry_run else 'were left'))
    else:
        lines.append('- Your own files {} as they were.'.format('would stay' if dry_run else 'were left'))
    if not dry_run and not result.get('refresh_pending'):
        if blocked and blocked['skills']:
            lines.append("Next: give the member the skills step above, then carry on with the member's request "
                         "(CLIENT_START.py) or run Caiman V2 (`python3 -m caiman_v2 run --brand-dir . --out-dir outputs/v2`).")
        else:
            lines.append("Next: carry on with the member's request (CLIENT_START.py) or run Caiman V2 "
                         "(`python3 -m caiman_v2 run --brand-dir . --out-dir outputs/v2`).")
    return '\n'.join(lines)


def _rules_lines(rules, dry_run):
    """The summary lines for CLIENT_RULES.md when Caiman's own rules came out of it."""
    lines = ["CLIENT_RULES.md: Caiman's own rules {} out of it, because the kit's guide holds them now. Your rules {} as they were. The file "
             'as it was {} at {}.'.format('would come' if dry_run else 'came', 'would stay' if dry_run else 'stay',
                                          'would be' if dry_run else 'is', rules['saved_at'])]
    if rules['kept_from_block']:
        lines.append('{} you had written among them {} kept under "{}": {}.'.format(
            plural(len(rules['kept_from_block']), 'line'), 'would be' if dry_run else 'is' if len(rules['kept_from_block']) == 1 else 'are',
            MEMBER_RULES_HEADING.lstrip('# '), names_in_words([rule_label(line) for line in rules['kept_from_block']])))
    return lines


def _blocked_line(blocked, dry_run):
    """The summary line for kit skills the app didn't let this program install in .claude/skills/."""
    if not blocked['skills']:
        return ("Old Caiman skills in {}/ {}: {}. Claude still loads them, and this kit has replaced them. Run the update again once nothing holds "
                'those folders, or delete them by hand.'.format(KIT_SKILLS, "wouldn't move" if dry_run else "couldn't be moved", listing(blocked['left'])))
    rest = 'Everything else would be installed.' if dry_run else 'Everything else was installed.'
    by_hand = 'Add {} by hand: {}.'.format('it' if len(blocked['skills']) == 1 else 'them', SKILLS_BY_HAND)
    if blocked['why'] == 'hidden':
        return ("Skills: this app doesn't let me look inside .claude/ in the business folder, so the kit's {} {} "
                'installed or checked in {}/. {} {}'.format(
                    plural(len(blocked['skills']), 'skill'), "can't be" if dry_run else "couldn't be", KIT_SKILLS,
                    rest, by_hand))
    if blocked['why'] == 'locked':
        skills = blocked['skills']
        partly = [name for name in blocked.get('partly_updated') or () if name in skills]
        whole = [name for name in skills if name not in partly]
        one = len(skills) == 1
        if skills:
            what = []
            if whole:
                what.append('{} {} updated'.format(listing(whole), "wouldn't be" if dry_run else
                                                   ("wasn't" if len(whole) == 1 else "weren't")))
            if partly:
                what.append('{} {} only partly updated (the old versions of what changed are in {}/)'.format(
                    listing(partly), 'was' if len(partly) == 1 else 'were', PREVIOUS_DIR))
            parts = ["Skills: I couldn't read or change everything in {} in {}/, so {}. Another program may have {} "
                     "open, or {} permissions may not allow changes. {} Close that program or fix the permissions, "
                     'then run the update again to finish {}.'.format(
                         'one skill folder' if one else '{} skill folders'.format(len(skills)), KIT_SKILLS,
                         ' and '.join(what), 'it' if one else 'them', 'its' if one else 'their', rest,
                         'it' if one else 'them')]
        else:
            parts = ["Skills: the kit's skills in {}/ are in place.".format(KIT_SKILLS)]
        if blocked.get('left'):
            parts.append('Old copies there that the install would have moved to {}/ stayed{}: {}.'.format(
                PREVIOUS_DIR, '' if skills else (" (another program may have them open, or their permissions may not "
                                                 "allow changes; run the update again once they're free)"),
                listing(blocked['left'])))
        return ' '.join(parts)
    if blocked['why'] == 'read-only':
        cause = "this app doesn't let me change .claude/ in the business folder"
    else:
        cause = "this app doesn't let me write in .claude/ ({})".format(blocked.get('detail') or 'not allowed')
    parts = []
    if blocked['skills']:
        count = len(blocked['skills'])
        parts.append("Skills: {}, so {} of the kit's skills {} installed or updated in {}/: {}. {} {}".format(
            cause, count, "wouldn't be" if dry_run else ("wasn't" if count == 1 else "weren't"), KIT_SKILLS,
            listing(blocked['skills']), rest, by_hand))
    else:
        parts.append("Skills: the kit's skills in {}/ are current, but {}.".format(KIT_SKILLS, cause))
    if blocked.get('left'):
        parts.append('Old copies there that the install would have moved to {}/ stayed: {}.'.format(
            PREVIOUS_DIR, listing(blocked['left'])))
    return ' '.join(parts)


# ---------------------------------------------------------------- status

def _expected_kit_revision(plugin, tier, core, version):
    if not plugin or not plugin.get('root') or plugin.get('version') != core:
        return None
    versions = as_dict(read_json(Path(plugin['root']) / 'skills/caiman/references/kits.json'))
    if versions.get('plugin') != core or str(as_dict(versions.get('kits')).get(tier)) != str(version):
        return None
    return as_dict(versions.get('source_tree_sha256')).get(tier)


def _different_kit_revision(root, current, plugin):
    """Compare shipped revisions only. Editing a member file never changes the revision."""
    expected = _expected_kit_revision(plugin, current.get('tier'), current.get('core_version'), current.get('version'))
    return bool(expected and expected != as_dict(read_json(root / 'RELEASE_MANIFEST.json')).get('source_tree_sha256'))


def _script_repair(root, shipped, sizes, recorded):
    """A missing script or a known earlier copy needs a repair. Unknown edits belong to the member."""
    # kit-sync writes the completion marker after checking every installed file.
    # A script restored with its old modification time still has a new change time.
    try:
        marker = os.lstat(root / '.caiman' / 'active-guidance.json')
    except OSError:
        marker = None
    backups = root / PREVIOUS_DIR
    has_backups = not backups.is_symlink() and backups.is_dir()
    changed = {}
    folders = {root: True}
    for rel, current in shipped.items():
        if not rel.endswith('.py') or in_claude(rel) or member_owned(rel):
            continue
        path = root / rel
        try:
            if path.parent not in folders:
                folders[path.parent] = path.parent.resolve() == path.parent
            if not folders[path.parent]:
                continue
            info = os.lstat(path)
            if not stat.S_ISREG(info.st_mode):
                continue
            placed = recorded.get(rel, set())
            if (marker and current <= placed and info.st_size == sizes.get(rel)
                    and info.st_mtime_ns < marker.st_mtime_ns and info.st_ctime_ns < marker.st_ctime_ns):
                continue
            prior = placed - current
            if prior or has_backups or rel in _EARLIER:
                digest = sha256_file(path)
                if digest in prior or (digest not in current and shipped_before(rel, digest)):
                    return rel + ' is from an earlier install'
                if digest not in current and not prior:
                    changed[rel] = digest
        except (FileNotFoundError, NotADirectoryError):
            return rel + ' is missing'
        except (OSError, RuntimeError):
            continue
    # A kit first unpacked by hand has no install record. Only a changed file
    # without earlier recorded copies warrants looking for its saved manifest.
    if changed and has_backups:
        for path in backups.glob('*/RELEASE_MANIFEST.json'):
            if path.parent.is_symlink() or path.is_symlink():
                continue
            files = as_dict(as_dict(read_json(path)).get('files'))
            for rel, digest in changed.items():
                if as_dict(files.get(rel)).get('sha256') == digest:
                    return rel + ' is from an earlier kit'
    return None


def kit_status(folder, plugin=None, tier=None):
    root = Path(folder).expanduser()
    if not root.is_dir():
        raise KitSyncError("I can't find the business folder {}. Check the path, or create the folder first."
                           .format(root))
    root = root.resolve()
    table = root / EARLIER_TABLE
    use_earlier_table(table.read_bytes() if table.is_file() else b'')
    current = installed_kit(root)
    want_tier = tier or (plugin or {}).get('tier')
    want_version = (plugin or {}).get('version')
    names = set((plugin or {}).get('skills') or []) | set(PLUGIN_OWN_SKILLS)
    listed = as_dict(read_json(root / 'ENTITLEMENTS.json')).get('skills')
    listed = sorted(name for name in listed if isinstance(name, str)) if isinstance(listed, list) else []
    names |= set(listed)
    have = parse_version(current.get('core_version') or '')
    kit_has_skills = bool(listed and have and have >= (0, 3, 1))
    skills_access = claude_skills_access(root)
    copies = find_skill_copies(root, names, (plugin or {}).get('root'), listed if kit_has_skills else ())
    need = parse_version(want_version or '')
    side = current.get('layout') == 'side-by-side'
    if not current['present']:
        verdict = 'missing'
        advice = 'There is no Caiman kit in this folder yet. Install it with kit-sync.'
    elif want_tier and current['tier'] and current['tier'] != want_tier:
        verdict = 'other-tier'
        advice = ('This folder has the {} kit, but this plugin is {}. Switching keeps the member\'s files; '
                  'confirm with the member before installing with --switch-tier.'.format(tier_name(current['tier']),
                                                                                         tier_name(want_tier)))
    elif side or have is None or (need is not None and have < need):
        verdict = 'older'
        advice = ('The kit is older than this plugin. Update it with kit-sync.' if need is not None else
                  'The kit is from before Caiman 0.3.1. Update it with kit-sync from the Caiman plugin.')
        if side:
            advice = ('An older installer put this kit beside the business files in {}. Update it with kit-sync: the '
                      'current kit goes into the business folder itself, the member\'s files stay, and the older copy '
                      'moves to {}/.'.format(current['guide'], PREVIOUS_DIR))
    elif current.get('refresh_pending'):
        verdict = 'refresh_pending'
        advice = ('The kit refresh is blocked. ' + str(current['prerequisite']) if current.get('prerequisite')
                  else 'The kit refresh is unfinished. Repeat the same install before using recommendations.')
    elif need is not None and have > need:
        verdict = 'newer'
        advice = 'The kit is newer than this plugin. Update the Caiman plugin when you can; the kit can stay.'
    elif _different_kit_revision(root, current, plugin):
        verdict = 'older'
        advice = ('This kit has the same version number but a different build. Run kit-sync install again '
                  'with the current kit before using recommendations.')
    else:
        verdict = 'current'
        advice = 'The kit is current.'
    manifest_hashes, manifest_sizes = (_manifest_kit_entries(root) if current['present'] and not side else ({}, {}))
    recorded = None
    if verdict == 'current' and manifest_hashes:
        recorded = recorded_kit_files(root)
        repair = _script_repair(root, manifest_hashes, manifest_sizes, recorded)
        if repair:
            verdict = 'older'
            advice = repair + '. Run kit-sync install again with the current kit to repair the folder.'
    missing_skills, older_skills = [], []
    # Skill folders this program can't read (another program has them open, or their permissions keep this
    # program out) are named, not checked. One it can read but not change is checked like any other.
    access = ({name: skill_folder_access(root / KIT_SKILLS / name) for name in listed}
              if kit_has_skills and skills_access == 'ok' else {})
    locked = [name for name in listed if access.get(name) == 'unreadable']
    if verdict == 'current' and kit_has_skills and skills_access != 'hidden':
        listed_open = [name for name in listed if name not in locked]
        missing_skills = [name for name in listed_open if not (root / KIT_SKILLS / name / 'SKILL.md').is_file()]
        if missing_skills:
            verdict = 'skills-missing'
            advice = ('The kit is current, but {} of its skills {} missing from {}/ ({}). {}'.format(
                len(missing_skills), 'is' if len(missing_skills) == 1 else 'are', KIT_SKILLS, listing(missing_skills),
                'Run the kit-sync install again to put them back.' if skills_access == 'ok' else
                "This app doesn't let me change .claude/, so add {} by hand ({}).".format(
                    'it' if len(missing_skills) == 1 else 'them', SKILLS_BY_HAND)))
        else:
            older_skills = skills_not_as_shipped(root, listed_open, shipped=manifest_hashes, sizes=manifest_sizes)
            if older_skills:
                verdict = 'skills-older'
                advice = ("The kit is current, but {} of its skills in {}/ {} the kit's version ({}): an older copy, "
                          'or one with changes. {}'.format(
                              len(older_skills), KIT_SKILLS, "isn't" if len(older_skills) == 1 else "aren't",
                              listing(older_skills),
                              'Run the kit-sync install again: it puts the kit\'s version in place and saves the copy '
                              'there in {}/, naming any that had changes.'.format(PREVIOUS_DIR)
                              if skills_access == 'ok' else
                              "This app doesn't let me change .claude/, so add {} by hand ({}).".format(
                                  'it' if len(older_skills) == 1 else 'them', SKILLS_BY_HAND)))
        stuck = [name for name in missing_skills + older_skills if access.get(name) == 'read-only']
        if stuck:
            advice += (' I can read but not change {} ({}): another program may have {} open, or {} permissions may not '
                       'allow changes. Close that program or fix the permissions first.'.format(
                           'one of those skill folders' if len(stuck) == 1 else '{} of those skill folders'.format(
                               len(stuck)), listing(stuck), 'it' if len(stuck) == 1 else 'them',
                           'its' if len(stuck) == 1 else 'their'))
    if verdict == 'current' and earlier_kit_text_left(root):
        verdict = 'claude-md-older'
        advice = ("The kit is current, but CLAUDE.md still has an earlier Caiman kit's instructions below the Caiman "
                  "section, and they contradict the current kit. Run kit-sync tidy: it takes them out and "
                  "keeps the member's own notes.")
    if verdict == 'current' and client_rules_plan(root):
        verdict = 'rules-older'
        advice = ("The kit is current, but CLIENT_RULES.md still holds Caiman's own rules from an earlier kit. Run kit-sync tidy: "
                  "it takes them out and leaves the member's lines as they are.")
    if verdict == 'current' and locked:
        verdict = 'skills-locked'
        advice = ("The kit is current, but I can't read everything in {} in {}/ ({}), so I can't check {}. Another "
                  'program may have {} open, or {} permissions may not allow it. Close that program or fix the '
                  'permissions, then check again.'.format(
                      'one skill folder' if len(locked) == 1 else '{} skill folders'.format(len(locked)), KIT_SKILLS,
                      listing(locked), 'it' if len(locked) == 1 else 'them', 'it' if len(locked) == 1 else 'them',
                      'its' if len(locked) == 1 else 'their'))
    if verdict == 'current' and kit_has_skills and skills_access == 'hidden':
        verdict = 'skills-blocked'
        advice = ("The kit is current, but this app doesn't let me look inside .claude/ in the business folder, so I "
                  "can't check the kit's skills in {}/.{} If Claude doesn't list the kit's skills in this folder, add "
                  'them by hand ({}).'.format(KIT_SKILLS, " The last kit install couldn't put them there either."
                                              if as_dict(last_install_record(root)).get('skills_left_for_member') else '',
                                              SKILLS_BY_HAND))
    # Files earlier kits left behind that the current kit no longer ships (including manual-unzip upgrades).
    kit_paths = set(manifest_hashes) if current['present'] and not side else set()
    leftovers = sorted(set(earlier_kit_leftovers(root, kit_paths)) | set(edited_kit_skills(root, kit_paths))
                       | set(manifest_kit_leftovers(root, kit_paths, include_current=False))) if kit_paths else []
    if verdict == 'current' and leftovers:
        verdict = 'old-files'
        advice = ('The kit is current, but {} an earlier kit left {} still here. Run kit-sync tidy: it moves them to '
                  '{}/.'.format(plural(len(leftovers), 'file'), 'is' if len(leftovers) == 1 else 'are', PREVIOUS_DIR))
    elif verdict == 'current' and copies['move']:
        advice += ' Running the install again tidies up the old copies listed below.'
    if side:
        shown = ('release ' + current['release']) if current['release'] else (current['version'] or 'no version')
        kit_line = '{} ({}), installed beside the business files in {} by an older installer'.format(
            tier_name(current['tier']), shown, current['guide'])
    else:
        shown = current['version'] or (current['release'] and 'release ' + current['release']) or 'no version'
        kit_line = '{} ({})'.format(tier_name(current['tier']), shown) if current['present'] else 'none'
    lines = ['Business folder: {}'.format(root),
             'Kit in this folder: {}'.format(kit_line),
             'This plugin: {}'.format('{} {}'.format(tier_name(want_tier), want_version or '').strip() if want_tier
                                      else ('Caiman {}'.format(want_version) if want_version else 'not found')),
             advice]
    if copies['move']:
        lines.append('Unchanged skill copies from earlier Caiman kits (the install moves them to {}): {}'.format(
            PREVIOUS_DIR, ', '.join(item['path'] for item in copies['move'])))
    if leftovers:
        lines.append('Files from earlier kits: ' + listing(leftovers))
    for item in copies['kept']:
        lines.append(_kept_line(item, 'status'))
    if skills_access != 'ok' and verdict in ('missing', 'older', 'other-tier'):
        lines.append("This app doesn't let me {} .claude/ in the business folder, so an install leaves the kit's "
                     'skills for the member to add by hand ({}).'.format(
                         'look inside' if skills_access == 'hidden' else 'change', SKILLS_BY_HAND))
    if (not kit_has_skills and skills_access != 'hidden' and (root / KIT_SKILLS).is_dir()
            and not (root / KIT_SKILLS).is_symlink()):
        for child in sorted((root / KIT_SKILLS).iterdir(), key=lambda p: p.name):
            if SKILL_TREE + child.name in _EARLIER and child.is_dir() and not child.is_symlink():
                if copy_state(child, {child.name}) != 'unchanged':
                    lines.append('{}/{} differs from every copy Caiman shipped, so it may have your changes. The '
                                 "install saves it in {}/ and puts the kit's version in its place.".format(
                                     KIT_SKILLS, child.name, PREVIOUS_DIR))
    return portable_values({'folder': str(root), 'status': verdict, 'installed': current, 'plugin_tier': want_tier,
            'refresh_pending': current.get('refresh_pending'),
            'prerequisite': current.get('prerequisite'),
            'plugin_version': want_version, 'missing_skills': missing_skills, 'older_skills': older_skills,
            'locked_skills': locked,
            'old_skill_copies': [item['path'] for item in copies['move']],
            'skill_copies_kept': copies['kept'], 'earlier_kit_files': leftovers,
            'skills_folder_access': skills_access, 'message': '\n'.join(lines)})


def skills_not_as_shipped(root, names, shipped=None, sizes=None):
    """Kit skills with a file in .claude/skills/ that isn't the installed kit's version (RELEASE_MANIFEST.json's
    checksums). Files the member added to a skill folder don't count."""
    if shipped is None:
        shipped, sizes = _manifest_kit_entries(root)
    elif sizes is None:
        sizes = {}
    prefix = KIT_SKILLS + '/'
    by_skill = {}
    for rel in shipped:
        if rel.startswith(prefix):
            rest = rel[len(prefix):]
            if '/' in rest:
                skill_name = rest.split('/', 1)[0]
                by_skill.setdefault(skill_name, []).append(rel)
    differ = []
    for name in sorted(names):
        for rel in sorted(by_skill.get(name, ())):
            path = root / rel
            try:
                st = os.lstat(str(path))
                if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
                    ok = False
                elif rel in sizes and st.st_size != sizes[rel]:
                    ok = False
                else:
                    ok = sha256_file(path) in shipped[rel]
            except OSError:
                ok = False
            if not ok:
                differ.append(name)
                break
    return differ


def last_install_record(root):
    """The newest kit install record in the business folder, or None."""
    newest = None
    folder = root / '.caiman' / 'kit-installations'
    if folder.is_dir() and not folder.is_symlink():
        for path in folder.glob('*.json'):
            record = as_dict(read_json(path))
            if newest is None or str(record.get('installed_at') or '') > str(newest.get('installed_at') or ''):
                newest = record
    return newest


# ---------------------------------------------------------------- move-aside

ASIDE_PLACES = ('.claude/skills/', '.agents/skills/', OLD_SKILLS_FOLDER + '/')


def kit_owns_skill(root, name):
    """True when the installed kit (0.3.1 or later) ships this skill in .claude/skills/."""
    have = parse_version(core_version_of(as_dict(read_json(root / 'RELEASE_MANIFEST.json'))) or '')
    listed = as_dict(read_json(root / 'ENTITLEMENTS.json')).get('skills')
    return bool(have and have >= (0, 3, 1) and isinstance(listed, list) and name in listed)


def move_aside(folder, paths, dry_run=False):
    """Move skill copies the member no longer wants into _previous-kit/<date>/ (only after they agree)."""
    root = Path(folder).expanduser()
    if not root.is_dir():
        raise KitSyncError("I can't find the business folder {}. Check the path.".format(root))
    root = root.resolve()
    chosen = []
    for raw in paths:
        rel = clean_rel(raw)
        allowed = rel and (rel == TOOLS_CACHE or rel.startswith(TOOLS_CACHE + '/')
                           or any(rel.startswith(place) and len(rel) > len(place) for place in ASIDE_PLACES))
        if not allowed:
            raise KitSyncError('move-aside only moves old skill copies: something inside .claude/skills/, '
                               '.agents/skills/, Skills/ or .caiman-tools/. {} is not one of those, so nothing was '
                               'moved.'.format(raw))
        try:
            present = exists(root / rel)
        except OSError as error:
            if error.errno not in BLOCKED_ERRNOS:
                raise
            raise KitSyncError("This app doesn't let me into {}, so nothing was moved. The member can move it out "
                               'of the business folder by hand.'.format(rel)) from None
        if not present:
            raise KitSyncError("There's nothing at {} in the business folder, so nothing was moved.".format(rel))
        if rel.startswith(KIT_SKILLS + '/') and rel.count('/') == 2 and kit_owns_skill(root, rel.rsplit('/', 1)[1]):
            raise KitSyncError("{} is the kit's own copy of that skill, and Caiman needs it. To use a change of your "
                               "own, put it in CLIENT_RULES.md, where updates leave "
                               'it.'.format(rel))
        chosen.append(rel)
    previous = PreviousKit(root, dry_run)
    for rel in dict.fromkeys(chosen):
        if rel.startswith(('.claude/skills/', '.agents/skills/')):
            dest = 'skills/' + rel.split('/', 2)[2]
        elif rel.startswith(TOOLS_CACHE):
            dest = 'caiman-tools' + rel[len(TOOLS_CACHE):]
        else:
            dest = rel
        previous.move(rel, KIND_ASIDE, dest)
    lines = ['{} to {}/ ({}):'.format('Would move' if dry_run else 'Moved', previous.relative or PREVIOUS_DIR,
                                      'nothing would be deleted' if dry_run else 'nothing was deleted')]
    for item in previous.moved:
        lines.append('- {} -> {}'.format(item['path'], item['moved_to']))
        name = item['path'].split('/')[2] if item['path'].startswith(('.claude/skills/', '.agents/skills/')) else None
        if name:
            name = name[:-6] if name.endswith('.skill') else name
            lines.append("  Claude now uses Caiman's own {} skill.".format(name))
    return {'folder': str(root), 'status': 'planned' if dry_run else 'moved', 'moved': previous.moved,
            'previous_kit_folder': previous.relative, 'message': '\n'.join(lines)}


# ---------------------------------------------------------------- command line

def _add_common(parser):
    parser.add_argument('--tier', help='vip or gls-plus. Normally the kit decides; use this to insist on one.')
    parser.add_argument('--plugin-root', help='The Caiman plugin folder, when this file was copied elsewhere.')
    parser.add_argument('--json', action='store_true', help='Print the result as JSON.')


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)

    status = commands.add_parser('status', help='Show which kit is in the business folder and whether it is current.')
    status.add_argument('--folder', '--root', '--project-root', dest='folder', required=True,
                        help='The business folder.')
    _add_common(status)

    install_cmd = commands.add_parser('install', help='Install or update the kit in the business folder.')
    install_cmd.add_argument('--max-seconds', type=float, default=60.,
                             help='Share this time across the install and refresh. Repeat a partial install to resume.')
    install_cmd.add_argument('--folder', '--root', '--project-root', dest='folder', required=True,
                             help='The business folder.')
    source = install_cmd.add_mutually_exclusive_group(required=True)
    source.add_argument('--zip', help='A kit zip the member supplied.')
    source.add_argument('--descriptor', help="The saved result of the Caiman connector's get_kit_download tool.")
    source.add_argument('--url', help='A Caiman kit download link, or - to read it from stdin (use --sha256 with it when you have one).')
    install_cmd.add_argument('--sha256', help='Checksum to check the zip or download against, when you have one.')
    install_cmd.add_argument('--switch-tier', action='store_true',
                             help='Replace the other tier\'s kit in this folder (only after the member agrees).')
    install_cmd.add_argument('--dry-run', action='store_true', help='Show what would change without changing anything.')
    _add_common(install_cmd)

    refresh = commands.add_parser('refresh-only', help='Run after-update steps from a mounted kit without installing it.')
    refresh.add_argument('--project-root', dest='folder', required=True, help='The hosted business folder.')
    refresh.add_argument('--max-seconds', type=float, default=60., help='Time budget. Repeat to resume.')
    refresh.add_argument('--tier', help='Require the mounted kit to be vip or gls-plus.')
    refresh.add_argument('--json', action='store_true', help='Print the result as JSON.')

    download = commands.add_parser('download', help='Download the kit zip from the Caiman server without installing it.')
    group = download.add_mutually_exclusive_group(required=True)
    group.add_argument('--descriptor', help="The saved result of the Caiman connector's get_kit_download tool.")
    group.add_argument('--url', help='A Caiman kit download link, or - to read it from stdin.')
    download.add_argument('--sha256', help='Checksum to check the download against, when you have one.')
    download.add_argument('--out', '--staging', dest='out', help='Folder to save the zip in (default: a temporary folder).')
    _add_common(download)

    tidy = commands.add_parser('tidy', help='Put aside what earlier kits left in the folder and this kit no longer has. Needs no download.')
    tidy.add_argument('--folder', '--root', '--project-root', dest='folder', required=True, help='The business folder.')
    tidy.add_argument('--dry-run', action='store_true', help='Show what would move without moving anything.')
    _add_common(tidy)

    aside = commands.add_parser('move-aside', help="Move an old skill copy the member doesn't want into _previous-kit/ "
                                                   '(only after the member agrees).')
    aside.add_argument('--folder', '--root', '--project-root', dest='folder', required=True, help='The business folder.')
    aside.add_argument('--path', action='append', required=True,
                       help='The copy to move, for example ".claude/skills/advertising-agent". Repeat for more.')
    aside.add_argument('--dry-run', action='store_true', help='Show what would move without moving anything.')
    _add_common(aside)

    return parser


def _emit(result, as_json):
    result = portable_values(result)
    if as_json:
        print(json.dumps(result, indent=2, default=str))
    else:
        print(result['message'])


def _resume_install(args, path):
    """Reuse a downloaded ZIP without ever echoing a signed URL or a descriptor."""
    def quote(value):
        value = portable_path(value)
        if value.startswith('$HOME/'):
            return '"$HOME"/' + shlex.quote(value[6:])
        return shlex.quote(value)

    cmd = ['python3', str(Path(__file__).resolve()), 'install', '--folder', str(Path(args.folder).expanduser().resolve()),
           '--zip', str(path.resolve()), '--max-seconds', str(args.max_seconds), '--json']
    for key, value in (('--tier', args.tier), ('--plugin-root', args.plugin_root), ('--sha256', args.sha256)):
        if value:
            cmd.extend([key, value])
    if args.switch_tier:
        cmd.append('--switch-tier')
    return ' '.join(quote(part) for part in cmd)


def main(argv=None):
    started = time.monotonic()
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ['--refresh-only']:
        argv[0] = 'refresh-only'
    args = build_parser().parse_args(argv)
    as_json = getattr(args, 'json', False)
    downloaded_dir = None
    token = None
    keep_download = False
    stopped = {'status': 'Kit check stopped: ', 'download': 'Kit download stopped: ',
               'refresh-only': 'Kit refresh stopped: ',
               'tidy': 'Nothing was tidied: ', 'move-aside': 'Nothing was moved: '}.get(args.command, 'Kit install stopped: ')
    try:
        if args.command in ('install', 'refresh-only'):
            if not math.isfinite(args.max_seconds) or args.max_seconds <= 0:
                raise KitSyncError('--max-seconds must be a positive number.')
            token = _INSTALL_DEADLINE.set(started + args.max_seconds)
        tier = None
        if args.tier:
            tier = norm_tier(args.tier)
            if not tier:
                raise KitSyncError('--tier must be vip or gls-plus.')
        if args.command == 'refresh-only':
            result = refresh_only(args.folder, tier)
            _emit(result, as_json)
            return 1 if result.get('refresh_pending') else 0
        if args.command == 'tidy':
            kit = kit_in_folder(Path(args.folder).expanduser().resolve())
            _emit(install(args.folder, kit, dry_run=args.dry_run, source_label=kit.source, tidy=True), as_json)
            return 0
        if args.command == 'move-aside':
            _emit(move_aside(args.folder, args.path, args.dry_run), as_json)
            return 0
        if getattr(args, 'url', None) == '-':
            args.url = sys.stdin.readline().strip()     # the link is a password: on stdin it is in no argument list
        plugin = find_plugin(args.plugin_root)
        if args.command == 'status':
            _emit(kit_status(args.folder, plugin, tier), as_json)
            return 0
        want_tier = tier or (plugin or {}).get('tier')
        file_name = (plugin or {}).get('kit_zip') if (plugin and (not tier or tier == plugin['tier'])) else None
        if args.command == 'download':
            result = download_kit(args.descriptor, args.url, args.sha256, args.out, want_tier, file_name)
            result['message'] = 'Downloaded the kit zip to {} ({:,} bytes{}).'.format(
                result['path'], result['bytes'], ', checksum matched' if result['checksum_checked'] else '')
            _emit(result, as_json)
            return 0
        if args.zip:
            zip_path, source_label = Path(args.zip).expanduser(), Path(args.zip).name
            if args.sha256:
                if not re.fullmatch(r'[0-9a-fA-F]{64}', args.sha256.strip()):
                    raise KitSyncError('--sha256 must be the 64-character SHA-256 value.')
                if zip_path.is_file() and sha256_file(zip_path) != args.sha256.strip().lower():
                    raise KitSyncError("{} doesn't match the checksum you gave, so I didn't install it. It may be "
                                       'incomplete or a different file. Nothing was changed. Download the zip again '
                                       'from the Caiman account.'.format(zip_path.name))
        else:
            downloaded_dir = Path(tempfile.mkdtemp(prefix='caiman-kit-'))
            fetched = download_kit(args.descriptor, args.url, args.sha256, downloaded_dir, want_tier, file_name)
            zip_path, source_label = Path(fetched['path']), 'Caiman server download'
        kit = read_kit_zip(zip_path, (plugin or {}).get('kit_folder'))
        try:
            result = install(args.folder, kit, plugin, tier, args.switch_tier, args.dry_run, source_label,
                             args.max_seconds, started=started)
        except KitSyncError:
            keep_download = downloaded_dir is not None
            raise
        if result.get('refresh_pending'):
            keep_download = downloaded_dir is not None
            key = 'after_prerequisites_command' if result.get('prerequisite') else 'resume_command'
            result[key] = _resume_install(args, zip_path)
            result['message'] += '\n' + result[key]
        _emit(result, as_json)
        return 1 if result.get('refresh_pending') else 0
    except KitSyncError as error:
        message = str(error)
        if keep_download and downloaded_dir is not None:
            saved = next(downloaded_dir.glob('*.zip'), None)
            if saved:
                message += ('\nThe downloaded kit is saved at {}. To use it again without a new link, run the '
                            'install with --zip "{}".'.format(saved, saved))
        if as_json:
            print(json.dumps({'status': 'needs-confirmation' if error.exit_code == 3 else 'error',
                              'message': message}, indent=2))
        else:
            print(("Needs the member's OK: " if error.exit_code == 3 else stopped) + message)
        return error.exit_code
    except OSError as error:
        where = getattr(error, 'filename', None)
        message = ("a file or folder couldn't be read or changed ({}{}), so I stopped. Fix the cause (for example the "
                   'folder\'s permissions) and run the same command again.'.format(
                       error.strerror or error, ': ' + str(where) if where else ''))
        if as_json:
            print(json.dumps({'status': 'error', 'message': message}, indent=2))
        else:
            print(stopped + message)
        return 1
    finally:
        if token is not None:
            _INSTALL_DEADLINE.reset(token)
        if downloaded_dir is not None and not keep_download:
            shutil.rmtree(downloaded_dir, ignore_errors=True)


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')          # on Windows it would stop at the first arrow
    raise SystemExit(main())
