#!/usr/bin/env python3
"""Install or update the Caiman workspace kit in a member's business folder.

  python3 kit_sync.py status     --folder "<business folder>"
  python3 kit_sync.py install    --folder "<business folder>" --zip "<kit zip>"
  python3 kit_sync.py install    --folder "<business folder>" --descriptor "<saved get_kit_download result>"
  python3 kit_sync.py download   --descriptor "<saved get_kit_download result>" --out "<folder>"
  python3 kit_sync.py move-aside --folder "<business folder>" --path ".claude/skills/<name>"

For a hosted folder, run the mounted kit's installer after each release:
  python3 "Install tools/install_kit.py" --refresh-only --project-root "<business folder>" --json
This runs the installer's after-update steps without placing the kit in the folder.
Repeat the command to resume a partial refresh. A completed refresh exits 0.

What it keeps: everything the member made. MEMORY.md, memory/, knowledge/, data,
reports, outputs and every other file that isn't part of the kit stay exactly as
they are. In CLIENT_RULES.md only the marked block of Caiman's own rules is
replaced with the kit's; the member's lines outside it stay as they are (a file
without the block gets it in place of the rules an earlier kit copied in, and a
line the member wrote inside the block is kept below it as theirs).

After updating the kit, the installer regenerates its own derived results, Go
list and existing local dashboard from the saved inputs. A paused page refresh
can be retried without repeating any member decision.

What it replaces: kit files. Before a kit file is replaced, the old copy is moved
to _previous-kit/<date>/ inside the business folder, so nothing is deleted. The
summary names every file the member had changed and says where their version is.
CLAUDE.md is merged: only the section between the CAIMAN KIT START and CAIMAN KIT
END lines is replaced, and the member's own notes outside it stay as they are.

The membership's skills come with the kit and are installed in .claude/skills/,
where Claude finds them. An older copy of a kit skill there is saved in
_previous-kit/<date>/ first; the summary names it when the member had changed it.
Other old skill copies (.agents/skills, .caiman-tools, the retired Skills/ folder,
and renamed copies) move aside only when they are unchanged copies an earlier
Caiman release shipped. A copy with changes stays where it is, and the summary says
so; move-aside moves it later if the member wants Caiman's version instead.

On VIP, an install also brings the business's VIP Machine up to the new kit with
the kit's RUNTIME_UPDATE.py: replaced machine files are backed up first, and a
routine that is switched on without a schedule the member approved is switched off.

Downloads use this computer's HTTPS_PROXY / HTTP_PROXY / NO_PROXY settings. The
server or --sha256 can supply a checksum for the zip. A kit with a file manifest
also has its contents checked before any files are moved.

Standard-library Python 3.8+ in one file. The same program ships inside every kit
as "Install tools/install_kit.py", so a kit on the member's computer can update
itself.
"""
from __future__ import annotations

import argparse
from contextlib import closing
from contextvars import ContextVar
import datetime as dt
import errno
import hashlib
import http.client
import importlib.util
import json
import math
import os
import re
import shlex
import shutil
import socket
import sqlite3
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
# Kit parts retired in 0.3.0. Older business folders can have them even when no
# install record lists them.
RETIRED_TOP = ('Job controls', 'JOB CONTROLS.md')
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
SKILLS_BY_HAND = 'kit-sync\'s guide, "If the host won\'t let you write in .claude"'

# Ephemeral Cowork / cloud VM session mount path normalization (Caiman 0.5.8, FLAGS.md:2170).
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
ROUTINES = (('daily_brief', 'Daily brief'), ('weekly_loop', 'Weekly review'),
            ('dreaming_loop', 'Opportunity review'), ('health_check', 'Health check'))
ROUTINE_LABELS = dict(ROUTINES)
TASK_ID_KEYS = ('task_id', 'scheduled_task_id', 'scheduler_task_id', 'trigger_id')
MAX_ROUTINE_BYTES = 4 * 1024 * 1024

# Caiman 0.5.3 (t1dhz6): canonical V4 -> V5 replacement map covering all 50 retired
# .claude/skills/* entries in build.py:RETIRED_KIT_PARTS (49 unique skill slugs).
RETIRED_SKILL_REPLACEMENTS = {
    'advertising-agent': 'advertising',
    'alexa-audit': 'listing-copy',
    'amazon-ab-testing': 'image-aplus',
    'amazon-listing-optimizer': 'listing-copy',
    'amazon-url-video-ad': 'video-sbv',
    'brand-defense-audit': 'advertising',
    'brand-kit': 'image-aplus',
    'bulk-bid-optimizer': 'advertising',
    'canvas-design': 'image-aplus',
    'consolidate-memory': 'caiman',
    'dayparting': 'advertising',
    'fbm-shipment-confirm': 'returns-ops',
    'higgsfield-generate': 'image-aplus',
    'higgsfield-marketplace-cards': 'image-aplus',
    'higgsfield-product-photoshoot': 'image-aplus',
    'higgsfield-soul-id': 'image-aplus',
    'human-output-standard': 'operator-output',
    'image-stack-engine': 'image-aplus',
    'intent-sbv-builder': 'video-sbv',
    'inventory-planning': 'stock-profit',
    'keyword-research': 'advertising',
    'kw-harvester-negator': 'advertising',
    'listing-autotune': 'listing-copy',
    'margin-hunter': 'stock-profit',
    'market-research': 'sqp-structure',
    'motion-graphics-promo': 'video-sbv',
    'ngram-analysis': 'advertising',
    'okf-bundler': 'caiman',
    'owned-audience-email': 'operator-output',
    'pixar-storyboard': 'video-sbv',
    'ppc-cheat-sheet': 'advertising',
    'price-point-optimizer': 'pricing-deals',
    'restock-radar': 'stock-profit',
    'returns-cash-flow': 'returns-ops',
    'schedule': 'vip-machine',
    'search-term-dashboard': 'advertising',
    'seedance-ugc-ads': 'video-sbv',
    'self-check': 'operator-output',
    'skill-creator': 'caiman',
    'sku-scorecard': 'stock-profit',
    'sp-campaign-builder': 'advertising',
    'sqp-ctr-cvr-benchmarker': 'sqp-structure',
    'traffic-restore': 'advertising',
    'virtual-bundle-builder': 'returns-ops',
    'voltage-creative-pipeline': 'image-aplus',
    'voltage-ppc-master': 'advertising',
    'voltage-setup': 'caiman',
    'voltage-weekly-dashboard': 'vip-machine',
    'weekly-amazon-audit': 'vip-machine',
}
RETIRED_SKILL_PATH_ONLY = frozenset(('schedule',))
# Caiman 0.5.3 (t1dhz6): GLS+ has no .claude/skills/vip-machine; map VIP-only routine skills to the caiman plugin skill.
GLS_ONLY_RETIRED_OVERRIDES = {
    'schedule': 'caiman',
    'voltage-weekly-dashboard': 'caiman',
    'weekly-amazon-audit': 'caiman',
}
_ROUTINE_NON_SKILL_KEYS = frozenset((
    'trigger', 'mode', 'kind', 'id', 'task_id', 'scheduled_task_id',
    'scheduler_task_id', 'trigger_id', 'machine_task', 'status',
    'cadence', 'name', 'slug', 'schema', 'timezone', 'time_zone',
    'cron', 'frequency', 'day', 'days', 'time', 'type', 'tier',
))
_ROUTINE_PATH_KEYS = frozenset(('prompt_file', 'file', 'path', 'script', 'source_file'))
_ROUTINE_EXPLICIT_SKILL_KEYS = frozenset(('skill', 'skills', 'skill_name', 'retained_skill_name'))
_RETIRED_SKILL_PATH_RE = re.compile(
    r'(?:(?:\.claude|\.agents)[/\\]skills|(?:^|[\s"\'`(])skills)[/\\]([a-z0-9][a-z0-9-]*(?:[/\\][^\s"\'`(),;:]*)?)',
    re.I,
)
_RETIRED_SKILL_PHRASE_RE = re.compile(
    r'(?:\bskill\s*[:=]\s*["\'`]?([a-z0-9][a-z0-9-]*)["\'`]?|["\'`]?([a-z0-9][a-z0-9-]*)["\'`]?\s+skill\b)',
    re.I,
)
_RETIRED_BARE_SLUGS_RE = re.compile(
    r'(?<![A-Za-z0-9_-])('
    + '|'.join(re.escape(slug) for slug in sorted(RETIRED_SKILL_REPLACEMENTS, key=len, reverse=True)
               if slug not in RETIRED_SKILL_PATH_ONLY)
    + r')(?![A-Za-z0-9_-])',
    re.I,
)
KIND_ROUTINE_REMAP = 'routine files updated at your request'

CLAUDE_FILE = 'CLAUDE.md'
CLAUDE_MOVED = 'CLAUDE.md as it was before this update'
BLOCK_START = ('<!-- CAIMAN KIT START: kit-sync replaces this section when the kit is updated. '
               'Keep your own notes outside it. -->')
BLOCK_END = '<!-- CAIMAN KIT END -->'
START_RE = re.compile(r'<!--\s*CAIMAN[\s_-]*KIT[\s_-]*(?:START|BEGIN)\b.*?-->', re.I | re.S)
END_RE = re.compile(r'<!--\s*CAIMAN[\s_-]*KIT[\s_-]*END\b.*?-->', re.I | re.S)
# The section older installers added to CLAUDE.md. It is replaced by the new one.
OLD_START_RE = re.compile(r'<!--\s*CAIMAN[\s_-]*CURRENT[\s_-]*GUIDE[\s_-]*BEGIN\s*-->', re.I)
OLD_END_RE = re.compile(r'<!--\s*CAIMAN[\s_-]*CURRENT[\s_-]*GUIDE[\s_-]*END\s*-->', re.I)
CURRENT_NOTE = 'CAIMAN_CURRENT.md'
GENERATED_NOTE_MARKER = '<!-- CAIMAN_GENERATED_CURRENT_GUIDE -->'

# CLIENT_RULES.md holds the member's rules, and one marked block of Caiman's own rules that every install replaces
# with the kit's (Caiman 0.3.28). The block comes from the kit's rules template: VIP's Operating Framework/CLAUDE.md,
# GLS+'s CLIENT_RULES.template.md. Everything outside the block is the member's and stays as it is.
RULES_FILE = 'CLIENT_RULES.md'
RULES_MOVED = 'CLIENT_RULES.md as it was before this update'
RULES_TEMPLATES = ('Operating Framework/CLAUDE.md', 'CLIENT_RULES.template.md')
MEMBER_RULES_HEADING = '## My rules and answers'   # where the member's own rules go, below the block
RULES_START_RE = re.compile(r'<!--\s*CAIMAN[\s_-]*RULES[\s_-]*(?:START|BEGIN)\b.*?-->', re.I | re.S)
RULES_END_RE = re.compile(r'<!--\s*CAIMAN[\s_-]*RULES[\s_-]*END\b.*?-->', re.I | re.S)
# Lines Caiman's rules templates have put in CLIENT_RULES.md: the rule sections, section headings and note at the top that
# VIP kits 51 to 64 and GLS+ kits 45 to 58 copied in (never the business's own "About this business" lines), and every
# line inside the rules block since Caiman 0.3.28 (VIP kit 65, GLS+ kit 59). SHA-256 of each line as rules_line_key()
# reads it. In a CLIENT_RULES.md without the block these are replaced by it, since it carries their current form; a
# line inside the block that isn't here (or in the kit's block) is the member's and is kept outside it. Any other line
# is the member's and stays where it is. This list only recognizes copies, and nothing is refused because of it. When a
# kit changes a line of its block, the new line's SHA-256 goes here too (tests/v501_fixes/test_v501_kit.py checks it).
SHIPPED_RULES_LINES = frozenset((
    '001a16154cf32ce457f6895dbc4c30eada5df24d7dc6775f5fe97d1c80694e73',
    '026ffe8f74b7752a7fb13215043848129c0857e468f560aa53c6e02b813e611d',
    '0278c1a054eb205507e947c4ca573402d011eaaf950db622398bcfd1fea58580',
    '04463ac8dbe4b31cf53d61cb5ea8eb050f7e55799cb9c058cab2b565fe95adff',
    '04a7ee43cd5b9f8bfd751746d914d2833ca569e488223a857d5083e58f944d41',
    '05387a1e6204d2513028b1b1becbf8671c07a6b275949e4837d29d0e29a5a3c2',
    '0916ec1c56e5ec9a2dd6ef647f4a97a6b8377f4b04567a786c2576796134db64',
    '0bd1dd6842e32be7c6a563a3782b5df56bd2417c1eda62a58efbbef1de772311',
    '0cd4da5ffb06664cb1b51f09e2284cbdf66f9a464c8e5861e9ff588da7b09db8',
    '1500093468fc3038c33ee71f0d05cc2eed29f0a9d8cdc556d712a8a56b1c06d1',
    '16b90dfd18fd453f66115ae8a6b293d6fe87bbf77e0fabdccb121c72c68980c5',
    '1b7e730c662f7be2118fc0fd11cbd683dc7dc5a2ed1b9974afa9273cc6eeb9d9',
    '22468c3136e8e9d8b607cac5e781716a3963b18b5365b60d5f4552c64a6780be',
    '22f8e8be0861faf6677cd57351e0029420b2c8ce667bf6e3b6b03f8693f6cd28',
    '243c0297e356857dca5170e79827f4fcac596c45eab29a0f34224d72e4cc875f',
    '24e7f354e17b8c2c9eab069102e93a5a7f169774db0867ed5b9da6f913a06d5e',
    '268feec99c480543587a750d5a0d713e71b3bcfb27940adfa8da14dc5bda255a',
    '2aa3b0c7c344b39cf17965574a1c8674d26556f2175b9f3fc7fd48c9b1d3776c',
    '2be929a3283f4417c9695b90003861bfb5ca9f51fd2801e612f7d36e67b2bfc0',
    '2fe162089d8993712aa6438e3c931d8e18f8d01d8f8e11be11d6f812d8e310cf',
    '34e9534b454884b38784eacedd84c613d962f7db48c7ce500e7f67fad57f682c',
    '382963e88f9006565b71571caabb9d01fe9e2d0b6c7ec854055d94c1dfeafbcd',
    '3a3877fce3e4ed03a9f75f3fe160a0fb068b3bd3f77d6bc7ce0b5882ef886f62',
    '4e699a1a9c8d15325b67e1906544d3beeef8e6093b83be66df6270c82da46a27',
    '4f521623e5d0b2bca89ad859f095754beaad1d21d070bd805ad99c3448890394',
    '58d0ca2c169867696d6851c3a2c78d4ea5d368c04abcf11f0d9551e22a7866f3',
    '5b4e8c6c51f2204e155802281242713e7f1e98ff6946a256e534352ca4d71bff',
    '5b94f496f6a628d579ddaccd33f52387f1effe82baae2535888fc63559c3134c',
    '63ac05d424e3135a1880030ac1e4c2f8e32b1c6267a6fe1141fdb64f3ccb15a0',
    '67123ab963e20ce70f06733049c824389dca0b29a92ab504a78a362f511ebf32',
    '687dbb4d3a3b7b53a949d66397d9bc5b5b69be54edd867d64e5806f1308bf7fe',
    '699645f4370de2371238a9fab9174f5ce9193f16b069daf9d96272a35e1cc186',
    '6b9dd71d38804fcf574cd9656c0fdae0e47871882e560ec80fed4ac1aa91b1ef',
    '715a5b630da6397851f3a26f5e551a3cb092cdcae4bb7aabf86688b50eacd5d7',
    '74685408cc382f5da45cde029b3bb7f4b1a5d87dc354e6abc5bcad66fe24c8b1',
    '773ec7da8bb5733d626038b345370d6c18f914fccefd92e76f11dc457f7a116e',
    '89491dcb4866fe60ea64142ce27cfe48de86b9c63bdaf0c7d009efb5ce779fa6',
    '89f7740632e44b7f4ff54ce129ca6b22b48d08ca1454c1637ee3980742790516',
    '8b4526b9c4da8e9a2364c36c376efa341543be1dddc2280bc4f1997de4214bbc',
    '8c09e57fd49b4ca21563e2891404936bb01dd90832dfea633f9cbfe395624616',
    '8f175602c961779d55f0591c80ede3f6b993f55f6ec06919c54a7c0a0dadd45f',
    '921a9ff03bba42f1a1a900a680747109880ed83a9f2a6568f59bbcb9fc83ca96',
    '9371ebe5f7a30863e9d0de129c82f4eb220a790144dd56d864361548a4c51208',
    '93f8c19b1fb76656a13430434712fd48bd2a2359df44dd2d2d6494e97e54c84f',
    '96434f075626cfc73512443c5c9e90f3cf9715513284f3f9ce12392d8a9c67dd',
    '9746925532f4d893991eb981fbd476aa65921ed062a585bb05f14085cba99c6f',
    '9c89358a8dd35a79519c18a04e9e854028342bacb1b46eba7ef375bc5ecf156a',
    '9daea00af320579170014c637e6d4bc81d2fbdafc22d2bd7b72d0d3144696fe6',
    'ab93f1b8fa0088d56c464841d2225bd048c5e2e2ba8f4b0ef7b1951f2417b133',
    'ac1009243bd63efbd209a37b4461642e24c8ba2b995472dd41a97c0888eea551',
    'aee477749e0a6268bcbd9f3850a6f34636ab6b6ba804b0773188b18343013584',
    'af53d4287fb8bce0296d451473a6ad84f71779515d11e48f78dfb7dbc2f80d1f',
    'b1218018561f71fcd9f174b4bf02c1207bd7ddad2991225ae62f2f40d344fdbb',
    'b7c8ee10376890035cd7689110f654ee9fea16ba70f054697f2af2b4a2fc4a29',
    'ba5883aaa4c14465e58da4e10e0215fd4638b3569cc65c2b364661c093e73cdc',
    'bb48be9798fb6921e706ea0f20e929f1c4394c7df40750325ee68c8a446031e5',
    'bd5667144e0849ecd66887e8ec3474520aaca5fb6f38e8c15be22e800303f362',
    'bdbb2e187c847fd278b1bc0716844a4880e48890a9c4437c48372399e66659c0',
    'c631cd25ab59e602ec3b5602328e56909b21f2d47b079d3512234a84f1536caa',
    'c7440bdcfd12b79427f099a5ba7d3efae202ae9495d9e7a205d5bcaf234bdf39',
    'c75fc5ca67f19f89fbd06bae2ecc197fed3a1a16a6d2eaa8384d68c9aae800fd',
    'cb3b679a3f3110e57120a8a9f43160c1e85fd88ec4ff81523fbb414f7db6b127',
    'cc24be14ca24bd812f5368aecd8c008d9b9579028b10a53433a48a815a1ebacd',
    'cedddddf7d90be087b403331f54c512b8bba6e9da325e714cdbd85893db43b6b',
    'd01317a999237b0cb3c1bdbff3868fa8ce3bf0d16254ab9929de3e46fe6eff25',
    'd02ca6b4486069e845ba17529705de826a556c07757d361bb7d9fcfbac48ac94',
    'd1cb5fc5554c385a176d97770dcb224a87c0c603d8a9de4f0972916ce7f6ab33',
    'e1909b3d9cc0a1dad2fde52834f79d3767badb9b85c60fe88736753a60c612ff',
    'e2e5b4a0d3ef1412be946e05f8f34430f1bc66fe04b23bf646e2b5bfc926002b',
    'e6c04b89ceb05cd773db7f69bb5719bef860e56e01fbecf6713d52cd8438c273',
    'eefb65ba91a39f7760c4ba056300cdfa872a5dc5ca36afa29f9217fed990455a',
    'efec0fad35929d1cecb818b01296adce0201aea53ec7ba534f395a8832e236e4',
    'f22387b86640739d473bdcae5471d2e254c85c314341e05f90c561552c52a57f',
    'f30d70571df91cbe2d0f532f65eea419e42fb1750ff283c7386b52c308e2d862',
    'f8812eddd2e37f4e04e3354429e8894dc6beb2b5b60fc645956e42fc5f978511',
    'f9573fe17f8fb69a34249dce38f57d07ab23077f4ec6a3a0b43857be396fd721',
    'fac6837080512926991aaee9f6a181906d406128dbc87d6308d233bd15d9f68c',
    'fec37693ecf31208b97fca0d750d9f21190124f7f1e7d87e98db6e133366df32',
    # Caiman 0.5.2 GLS+ CLIENT_RULES.template.md dead-section-ref fixes:
    '301ddcf98cdddcbc02e04f29e6fad27dccec2c0cb57fba5aab9c0853453f4937',
    '39b887d7912a20246bf1191fe1ce9e1d84c9555fd9a962aacbb8c39542ce1c8f',
    '86f3f444fefdeaaf17f513c31590cb9063202911f749d7e8faf92f687ca4a944',
    '9d2e5d3e1040efe68db57006769a6e07f2b53a8b8a224965aee8b2eb650c9b05',
    'a8d7376d110892ca224d726c6a8bd7b7af6cf07782aceb311eaff1c421c3dda7',
    'ae90fc0a07e92d98625a3bd49a0a0bac10758b4f5145f35113261125fa039d3f',
    'b3aa34c889a3f274d675ed8af471946fa3cde4668c06eacd5c1d2fe88bb7a3e4',
    'b75306a5552e4ea17c2f2eb056ce5256b9f8d06dcf190a7b6053aafc6365e740',
    'd63092a6afb50f7f141711de9810990e7894af50bb80fa590c72d5742eceb755',
    'eb8c0170cc9345893ca6ef11ef5ade71505be16b169796382f14b9273bcc64a3',
    # VIP and GLS+ distinguish sellable stock from future supply.
    '82d4111684e9806b6276842a82b007e7c2d4e382224d01a8a791fda5af91802e',
    '60ab97774dec07be506a9fa50279c8d90c8cc08ffe1146fae7fd8347ff4276b5',
    # Caiman 1.0.1 (V2.10) VIP & GLS+ rules: V2 dashboard, Buy Box / stock tradeoffs, adaptive 30d rules.
    '9d6cf04febcc2bb96a27afdec6b258b50dca2b3a885eb06cef2c03f581d0dff9',
    '2293f91b88104d79905e5644b5ad7e4ebc31265724aaf026a1a50f69224dc8e3',
    '31b9becedcdd0a76da5a9d4c9d74060d1cbefaed35fb3bb3cd4838a11909ec61',
    '934b66aa63aa8a1ae060e33515da6bcb936539836f66ae37837f1630742895e2',
    'ae51182dfd78e00ba3d0cf7994e4bde8dbbdd38f4c01fe626401db693ca150d7',
))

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
KIND_RETIRED_ADDED = 'files you had added to kit parts no longer in the kit'
KIND_TIER_STATE = 'first-week progress from the other membership'
# Kinds that can hold the member's own work. Each one is named on its own in the summary.
PERSONAL_KINDS = (KIND_EDITED, KIND_UNRECORDED, KIND_IN_WAY, KIND_IN_WAY_FOLDER, KIND_RETIRED_EDITED,
                  KIND_SKILL_CHANGED, KIND_RETIRED_ADDED, KIND_TIER_STATE)
# Tier-specific progress that the other membership's guide can't read. Moved aside on a tier switch.
TIER_STATE_FILES = ('FIRST_WEEK_STATE.json',)

# Fingerprints of the skill copies earlier Caiman releases shipped (Core 0.2.22 to 0.2.33,
# VIP kits 23, 26 and 33 to 37 and GLS+ kits 17, 20 and 27 to 31, and since 0.3.12 the July 2026 VIP and GLS+ kits,
# the Aug 21 and Aug 25 VIP kits and the Sep 2 VIP+ kits: every kit on file, Oct 2026). kit-sync uses them only to recognize
# an unchanged old copy, so the member isn't told a copy is theirs when it isn't. Nothing
# is ever refused or blocked because of this list.
#   SHIPPED_SKILL_TREES: SHA-256 over the sorted lines "<path>\0<file SHA-256>\n" of every
#                        file in the skill folder (system junk such as __pycache__ left out).
#   SHIPPED_SKILL_MD:    SHA-256 of SKILL.md, for a copy that holds only SKILL.md.
# BEGIN SHIPPED SKILL FINGERPRINTS
SHIPPED_SKILL_TREES = {
    'advertising-agent': ('24633902d4c854275d39385ea250cde025a43c660e7687ab13eb32bc524f3ce6', '347493f2ca2de9db499642599955a3dbc380620de7a4eb8a8f98731dd805b520', '54928396ad8324820b486c172dc8329b8f762184953f8147b6363ba09624fb17', '5be5f5732f3c700d314bd1cafdd4c92c4c77edbe1ebb68ee0b740bcdbba467f0', '5e7cf7d863d3c1bbd3df77b9c1087146ebe160691cb7d17392012f63475709a8', '674433f23f875e2c01922f9be79af31258597ae0e5862d69ef0a71a79a07961e', '6aba3c530418d880ae4674b42798b57f37b056b5a71cfc104fbf48a3208b62db', '838831631ebe9b39b16f88b010d33703fe062baac2ad2d599794a674b90d0b2e', 'ba64d608ade8ae13f8419512a5e36b11dbc70a6b8a1c49b81142cb397239d9d1', 'cb2627e9709756c516390f0aab6d3fd2a73db21a557f88afa3914066c73d3964',),
    'alexa-audit': ('166ff0b929c710b25d82123488801a992e5dbeb23c87673690237f1bb03c7927', 'bc4500a1bbc13cbdeb020535e5c8d620a4ed952d49af058773f3b20130d03513', 'd622cdeade54aa7082779b14f7fcbac8097a9b27fe1b85ee769b125cab373f15', 'e6ffa25622c633b7997f8d082a3136b16a79c6f16786bb79eed7336a0d0aa187',),
    'amazon-ab-testing': ('7c35f854c0af65a0624e76a700d6203eb9a459fef79190e6c50257e3fb204d06', 'b32c133bd4f04e52d7a5e0eceef2a5c63b6cf40d914ca8d613c7944689e845d0', 'ccfdebaecc6b0bb94287db6a0715ee3afa594755a1a664e28a1029ae682e5b68', 'f0ce265a41114da256f370dbc5551de2e92848cd298e37d7af963c538ac9985f', 'fe432a02835c9b0cbf991575e010ff519da148ff87efc85ad6c20f880957c880',),
    'amazon-listing-optimizer': ('0ebb3c6dff46896c3b091312d5e68f2882e73f76f28ebe2035c618f693827604', '4b3fab8777d62d62c3eb28f74e3f51d2bc4d65a1c2247935786e5db9bb80ab20', '8bf0d6a6538ad87bdaf152679e43e5692b41bc5d42dd2579de22b80d28a6266a', '978b3f0aaa79465d388c2baf5df21a2f39938df3c4ecd59b133f2c1e6d4ce9e8', 'a1f2f881835d321d4deda67736fd926b6f6121c2ee9e0a6c496a2c406be070a0', 'dc68de58abc20a22a68c9efc5b05d91498cb427a6470ab2579681fb97972cadf', 'ded7dc50fe9a7124b3491607ab5c8a4a2c89715d52985fde5120efe941470a28', 'fc8ee92c9e13dbfe33329f3c7edf932c488ca8d7a372ed400e4a57015c8fc165',),
    'amazon-url-video-ad': ('08dbd4e4b17aaa8dee659ca9f78d142b517e42be926350bdc5cf1ba62cca4370',),
    'brand-defense-audit': ('20956f07f66a232d2ccc1d26b1ce3491083da01ce4164c76ce7ab0e4870e75b2', '3c188ab9abce157018d18c0696c8a5cd147373dad990708a7aa0bfeb6188f115', '3c86a025a6142e7c769d7291f289d73939bdc0895167e62e9c97806ea8ed5c0c', '531fc53efbdbfe4c5ca02878b43f60a8d5ae69aeb4d35cdbb2c29847828e3967', '81c7634f5406a2c0c7123028d9322f2d3aefb5a0a32aa0c73e96d99dd0dbf152', '9f77674f5aa4815f407815cd330a89001723b107d262f734439cbe3f35e5a270', 'c79220b62564168b4fbbd5443ed0798c50e248ba1d51b512348a00872ae59cee', 'ec17253c80d8c946a9b17090a41591dacca0444cabe0eb0904adbcaba7bbaae5',),
    'brand-kit': ('9d53987b3e1f872f16eaa2bed91b4d913100351b245a2d6a85d3fb263110a3d9', 'b9d312bb80ae4aba9441ccafb73b9cce46273ba9bad77a9f26aa42c5750f86e4', 'bd9b8dcedb9104765386bb90863df40ab29c6839136dfd43937e0a080321f313', 'c3f403425811c90bc810855b5d8b467d972b4e2c7d0c86fbeecd0eb15fa5e02b', 'de7aeeaf12feb053f7f698e2b89a1f9ac884e33412a65bd7484e3296d3c16e57',),
    'bulk-bid-optimizer': ('02db1efac717847619e219356d3d7912d47cf2753accf3b643e36707c63f6088', '206459cab39a63148d6c0d5e8db153c824dbef03935654068b51d4e997eac2ba', '3da1d0800adfd9faeba2098e9fc72f9c1930e3ff3e91eeda382e2573b00273f5', '87f30436010233640037d002ed994cb912352b0f0f7af669c388268e5d1ccc01', '8d15e8e6959d1ef5dab548ca890c381d9ade957369fecf9dd2aef18cad0dc5d3', 'd1a03e06d32f054b1937a818cded4f982df038b8b2bc11db997e810cc473bfe7',),
    'caiman': ('3f979024c08c4d9aef4f5e9b7ac6bbf22fc88c44770dfc4285b29b83082b63d3', '7cf572afdc1a0104688e8d85bedff946802a78f9f8a439910f8a926ed50f3f0f', '7f75596f2c7a18379d52debe4699afcb60ceec179b96f9e261cc1b25183b17d4', '87fb0dfcb0055971eea235e69c551387258cf813274c3759daca836dfd17976f', '9763e235573a8607a9baa9f97986c1b383f072235e9235734f09100c2581cd31', 'a33f50e848a3705885588b008857dc901ab59ad9cff65bbc1409122a0ec25cfc',),
    'canvas-design': ('c587873950149371786da437e6de987fda27d651c7d9e8c7b693e1281c44a3fd',),
    'consolidate-memory': ('f9557435a1e6263606542625dd49f32d4e7b8bcc763bafc1da9ad7c159b26981',),
    'dayparting': ('3a6b4e76d48cd888943ba5554cc23b93e801828aef795a834e71c6d4f1afffbd', '55d0f7fdc07e4dc8ea4b8abcdbc46d6eba984b4e9e73f4a6885886677f8fe51b', '8e5324c1c7400984ccfce9f9db3be6c1ce95dcb7e5cd9ddb02909d3242b313ef', 'a52cd8df7114493dc877efbaac64e3ee972cb8702637eb1e2b871347b2890403', 'a55e9676b1fa1dc271d3074623b3cabdc04af2e416f2f5b3c16be8f8d6a129c5', 'd75b2e59a0ddf91da73a1c3cf76b8e797e052839abc2bdc22c50f5383f0d95de', 'efb06451c10b9a27c3dbc59a3f2f5316f00d2a8b185d2ba22c4b028af582b752',),
    'docx': ('3d0157b32bbd4177797ff70a7232164f3f21c0bcb31395574863754a51a48ef9', 'e586e82bc9933902435060f809ec31af3875daff451aaaa8720aabb0f94be7fe',),
    'higgsfield-generate': ('0e327a06eeeb5e946421d4684bdc252fc99623d989824f3d70613aa506375743', '1b877a33c0f8e19266f397cbf295b4b8a0d9222e87aa9a404b28b30e517e9098',),
    'higgsfield-marketplace-cards': ('eaf580e088ae57904e5bc96b9039959b68ec016fe984cd01c3ddd591583e0b81',),
    'higgsfield-product-photoshoot': ('01ae10dbc7cf4127aeeb517136b0e9b3cb59609610df572f8c4ec4a5ca2a760c',),
    'higgsfield-soul-id': ('69ea930556fc9f11c6893fd5c1e07e878ff850a9908ebad591d420ecdd3c889a',),
    'image-stack-engine': ('13ec187d9f57e458d233f66ed43cdf47a47f650d79db6d492f4e6449cdc543b5', '17819b3424acaf4430ce2dcbd215f67c3305ef179e31db051a911be7f6eb010c', '436195102c1dce613b6019d2b3aa7a9be1529c4ea3bbe180549ee6b2d0a902ff', '50df74eed047d77db4555d20945d9c5ad9209f9593c9c50b5e598a5fc065a622', '597392e67237dee0b46075f683071e460b84c6e8da861dacd65fe8a69e2abbfa', '8a35bf35a056e33eab95198d48cb603c61051b0f789b40aef4cf79a34192d66c', 'd40fc1850f68f8901b99c6e44e2bcb7dbf224633d9e8c76dab221b3c85256686', 'da5a09df1a2028307764398184c5d4c7c2be9d83ab077c895fd3b5bc9f274fef', 'ef56741f70676d3da0b6610eab8f626aa954008111bc4b44e0983dc48c79e514', 'f4b92cacb466da7982b7cce90d71c41f5cdb65185428979d6edce5dc1fa01689',),
    'intent-sbv-builder': ('0a7906460a5c9a8af25d1b8820078ae4a4dff591b3905ebbeb62176409291f82', '319d2a1704b973609bf82bc04d17e1e922503c9b161254acc286b59e086b17d8', '32f0c1f5b3c0a237316e2616f6917445a8aff548a13490598f3b68ac904ca7b7', '3b6cd0754f76329e5b9ae0dc6a925dad2b34c373616a84b1a77e2b9c5668ff4b', '3e6b5b2a851b1a8f5fadb49ff411f6add6cbe8c46c20811457b664355d879275', '5686adbaac0acc59f9a066616b76e191cfbc45fe8afc3f391482449e28aced42', '9e823d07e8037b51aff122369b2c97813304b480ea9b2096c078aaacf457bae1', 'f4dbfaf99c8464f36e2f285d044830a3a16135fe8a9e5cca5d532a6171bdb3d9',),
    'inventory-planning': ('00a7e508b01ea8f668806d88b357fd44be7cc4b04eb11ef46dd62543c7483f41', '1979f1e8d0f5290e2885b80ad2700e7b4fe4608c4a58b69e4baf6fdc5f3cdd0e', '2751e119e8d8b8f701e75d06787e96eea8b01216f9595ede9f16e8f277c7bcee', '881ae6c722c37eb637ed7b11ff6a2e46f389745d941a7b8c0d67f68153c8f49b', 'b29b2c259009d49551dd6c51355d4d91067d993b4068282eed40ad3e2e11a079', 'c50297db23394659f4dd22747223e1ada9eedc9352dcafbf45addf24f9cbd6da', 'e11d9558248f29df00512a3b28739cc54d74b82b307f47d0ecd62cb5bc81fd42', 'f14ab2a67c17fc81d745c35e8ff60e93c3685ff06d4046cf1876a7b87943e320',),
    'keyword-research': ('1781cd4ce6600731eb9ad9a8b79d69ba4d16c5e7597e7411f7943e95a28aed51', '6cab13accffd789b4fe20e85d3ff6cd25b26cf0015173b3b4ea54aad1ffdc6fb', 'c88fa96e650a6fa3cd00fb3b1c53042a4108d278f6a82939ddd3e75d11a56258', 'f0f2fbe92ad6089e31847517dcf738c45d2050432f149c918bae359f5cdde18f',),
    'kit-sync': ('18801356d7cb8441b34b31608b89759f7a5d2e129c27e94055c3e34b607bad55', '85d3116acf2bdaf799f9cc992555098da948301856679c9860a69580193e6c02', 'ae2ffacb018351d3809cf7df90fb389035cf279a579a6b0007998ce36190eef6', 'afe656f7131a7ea7ed8ada60c796ef6bcf2a76f43ed2abb0affa90bd44780647', 'ee08a2405cecae19d43d0bac69020c504fff7f608bd79a98e99f2b89f9096aaf', 'f6d310b642f0b851980ef60dfa71fdae8f752b855f35060636194976b8ff3106',),
    'kw-harvester-negator': ('47515f9aa024081727d4a99ed8dd8b889c278159b3f1ed57bafd549e07ea07c7', '7fdf27ed009ae878198fbdf7fa2eda33794515b2520863fa8ec0f1ceabee319a', 'a0af1d8644fee87a98107da810dff4bb847fa49a376af414382ec0252ffad0ab', 'c07a788dde79889097b1daf169b14f07a1e1b1377e40cf9586175bd75ece0b38', 'c2fd748f724225ed663c3213e73a2bb4b8d42bbdd598717d5a17ed53038abec9', 'ef89e995c70c656fdcc52ddae73b538947992b01fe9a880280483abb5997bb8a',),
    'listing-autotune': ('1ab9a8ea49a78544f06b8e96198251a03c52b8ce342592d2c98d764c4d27792b', '30ee5df7a31f66a2498eabe1c09d5698b95556840cac33e0122e50b51d2e91e9', '986b0ca7d2c31fbfd5f6287faff80c7d90f67663f0ae8a41ca4b1e0ea07535fc', '9bae684cd1fac06470338a7daa1096c467e2d5c3a9784f95a849e065bcac5ac3', 'a7670dae3446eda79c25dfab06fee5396d786e844b95df2cd3e400242d5599a0', 'def16694ce40e9c1e8f55afae116a5b10d4517e0e62c3975aaad9057e6d2e1e4', 'e38b3ca48fff7b8ae6c640eb8799b0376bb193f05b93c97942bbf65020278253', 'e5d52cf81168c7212ddf910bbff1ddf4671adfcec01ca867fc9a31a2ebbc0603',),
    'margin-hunter': ('186326fc6f17ed23a1324fcff499bb3a15f77cebc76fa1cc4272717d6ec55de0', '87a97dbf075a58b7a8c07413fb81d2e1010058d4b51aef3d42b16089c5f88bf8', '9d4314d80933f1de719dd4bf213669adbb3f9d6c91e05a75b2accc17334d99b6', 'c6496b0ad92caf3ee816b4997ef8d272421782bacf3075dc830011e78ab3907c',),
    'market-research': ('1b03bd563bfa2807aabe53ab7bb3a2b6d2e81467d8a12bf88be12a6d0630dcd6', '3fad7c73dd331db4c1239b1d31f93be4cdabd76dc67c9c32b10e2b13a153a176', '6548429fca27ebc21858a8619ff34da1619c648bef22a237e64a5a40161eb5ed', '9cd88674b66956d96237bd94f2c57ed1ba3f597699147b2012191597dc511286', 'e4aae197ae1385a2f408f239da4d7f768b058e0daf9169bc3459e9c7b7797386', 'fc308d988e76ce6fdfb1af73955161afceefa30fa18a15c6084e7117d549d8a6',),
    'motion-graphics-promo': ('b022d310e299f100a2cb2f8422446fd8efb6b00c5e49c484186d6fbe5f6cd079',),
    'ngram-analysis': ('9d7cc38e5b06a72886f3589c3745c6cc2ed5c5434254ecc8453984207c839431', 'f2b2357fe7d201d4861d474992d58d55ed64de740ac4a1d5b44310d10607b3bb',),
    'okf-bundler': ('0a792469782685ff39f66e683f6a5245d32646f2fcd01d4ace0139f9de0ec372', '702cca73b794bf748e5cb73614723ae2619e753a7712f708592a522127e5b874',),
    'owned-audience-email': ('63477b661f835a488a4074062160aa4a8e8527894aca05a4b0d4d54953f08c01',),
    'pdf': ('f3cf190fe5d7dd3ac2382c6636c64a950aeeace461282216609c1ee324d89ef3',),
    'pixar-storyboard': ('83c825d9227a39fd289b086035d1425a4b0d37471526735412d05854ced8c8d1', '94c2bc45d56bb5115e342eab442d6a598373fe7b2e3ee1cd52cb2dae71e5a0c3', 'fa8fd3252f5470ab4733a06b8957b381788e8ae1a30b06c25588a61b1204fa5e',),
    'ppc-cheat-sheet': ('540dfae1a91aa2193b4e49e9a1492eb4be573a21d2bd480c2e8adec65fdd220e', '62485fada34441c4a372ccf12bd7b949c1bc1e987e559683a4516cb5dd3a0c65', '641c8b9859c99a4311d72c43d30a6a98c665731ebe93e64eb5006148b842a54b', 'aaf951721cdc1786e2c118b8f4ef69bed991937443f8ddece88d9c778268eea3', 'e248b91fc998cdc57800cda26fc15385c6ef47266865b162c1bbb95582b0803c',),
    'pptx': ('bc177d82a9a46de1e8184565c0cbcb53205e16992297f49c1b0865b100dea1d4',),
    'price-point-optimizer': ('c120d4a16c3a4bc7d8f7eda192496fd5530815fe0017750364ba553b362d1869', 'c5db28eb1913da546cbd4593f331bba22c6c14f3d0660feb751a0b0182f737d0',),
    'restock-radar': ('16de81bc4244cf5a9f8a8482e7d0522242bfe6414887d018037080660399276e', '827c2cf6d4f3427b24a2ec7c88f936c06c2a1aeb7f68a307980ebd94a2f6d9c6', '849778169e36cf73bcd0b10bc320f57fc87e8af2d7579c924e7ec5f01bc9c834', '8eb328c866bf5f1974a999afb0db00737169a4b28a53fc62938b4ef1a7071ea7', 'd435f09fda022037cf2a2a5173b1b7bb1c17354ecc523c89ccc217fe0d71d092',),
    'schedule': ('717ae0e44ec4f142f869e978fa12db8db1054a8cf919b0a74260cea365e2358f', '9bd2ff5a531e940afc021a5220fdd62f214e4c6547133976175ba5636138ff5d', 'f3beaf2f58502951be346fea658f4805fbc82a5d43bd53ef018ec172cbb9c3c6',),
    'search-term-dashboard': ('5338a3a6cc35f4e77c95c5df4243d93a0a1429adfa1ceb3c8413e27e8118d903', 'ee2d0144294a1c942f4d17fee80da3371d21c775af8ae6c76c31a129110816c5',),
    'seedance-ugc-ads': ('469317a112c4c741900838cd14496ec7d4fbb7ec058a20599b8d1bde5d9af7ed', '48c4a7d4354c3e041b12db072dae636ae8039898e4b94125ae8394d827b7ab6a', 'c9c04367b4b65c8704f3a3d709050dcd278235ab3c68573f3df397a2fa19e7c1',),
    'self-check': ('d5a2ce1c0e42f994fd8a4c30cc5446869b9e39919e691a8c3cf9a2fd3b2b1c24',),
    'skill-creator': ('1781b2b9b7cf849b8b803c5ff30612d6771da5fdf85e90f9e9fe8e2af11f50af', 'dccf877959554ce04bb0f2490a473ed9b1c9ca3a4c150c0a1cd9062f81e74986',),
    'sku-scorecard': ('00e63f4a7c76872fb3cfad7acacbf1c9e2ecfcbe0070faed989b221040f23725', '3f29a8e1eb41053af8f0cdf59681c6653e4181875c79417733493af97b62b43e', '750f3d0247f808a8f8919c04344a3d89983e74e91f6d7dedac65d4f0f0242a2a', '9255b0a3eb925b7e73c4425ac744ac39245abef701c28623968e8a06aa8b8cd2', 'bbb59b18fb5633e69ca2891a492cdf3a5327f4e3fc0c566e68071d1f42348530', 'd6ae7f6427ac2d901400216cf108c34cb22208dc13e538b1143f23c9b816d388',),
    'sp-campaign-builder': ('06cdf60290aa3c9a6eca9e7aaeeb2a7a0b61e650fd10645ee3d807dab3c22a21', '35ba78004c7832d50741aeb2b43fc4dc6a40a6c39147c5a7e46a95b847e1b63a', '4ad988f64ac43c1985650bf1b4637b33b8af614aecf1ae455595ada95f095eb3', '6a0e64839527e7c3cc2cfe34e50b416b7661db7ee2e85b74dddc85076bff6539', '8e81f9eefe7ed104f5064923eba0f9b3a9a54b0fcb8acf2421f3b63332ecb495', 'c0fa389c0967109594778c742f8e2a579860ed37e5b60ef024b6ec6b1e990ad0', 'd06e9eb310560e1ef8677fd717803edb6097a4e29a1ae98f716352f74a8eae26', 'df6636fee84fbd04533be8b936e5a83d465b367af8e1ddc52f0533b0541d200b',),
    'sqp-ctr-cvr-benchmarker': ('71f4918a0ae8f5fc871ceb1fddd6bf9186b8ce04bb4ddb16b351b838f4fca89b', 'c41d7ab7ccef1981684e5f42c59574f2f1dca73d414b1000d7c78c95f82d1520',),
    'vip-machine': ('2588016c784c75ccd08a98efdfc2eec447d0110c775aa875f6b95ad4b5786469', '55a839286cb3589b1c3bb95ce77fb7ba0350017da2c6503dd801dc7c5d938b45', 'a3d0b7271fc5a725677c878712236c9eef70cdb25cf80b65f58b90fe4c907f52', 'b590bf7cbf5316760c8cfb445b17e61dac6672dde5d93ce343d7b656952acbd0', 'c5e8bb4691a0ced75c9a0d096cad488ef74c11e226a0570e461d8d874ee85648', 'd8889b9f1d250eb0309b33195ddef276a3774207dbcc8e0dc2d6d8bf7c26023b',),
    'virtual-bundle-builder': ('8d635b9c03c11db88dd0babf4c75f503742e02956a4cb68f08631e1e82b033a8', '9da4daae1a5ee84bf9c2fd5c3a8d9160473dfcfd00463919339fac64658baaee',),
    'voltage-creative-pipeline': ('89fc17116e02449c944fb8c578c7e0ea143f984e44c04db6ec9eee8e2eb436cb', '9c33cbe4a8bdf09ad5d4702584e0d2bf60a473c5079bd39dc92f4ec56f32e1b0', 'a15dce21f70548525bc3273b3ef9f2958250790fd1eb53f23a7fe387dfbd6bd1', 'cadae20e03975d7ebb4dd61f1f3f4ea55233b567509038f46d5ed052e29d80a5', 'f359e5ad3f44e982a2f33368d18698a18c02220557d09823bb954028afc694e2',),
    'voltage-ppc-master': ('14b9b4734a34f8f5f5817c3756312a34aa5eebdcb850e49de337c60ab8d4e538', '21e9097de0c5393a7878f18e2aefa884eb5a6e2205d252a8c7c808e85e2b86c6', '2b49def7892369695990a19cbe8e54b0eddb0304a4648a6072bb55ee67a58cf4', '4c48b0138e5b36e94bdb40d470364e18666b68676cde53cc7fa9e63df6bb9a1b', '5b504b9d21e8dfbcb1934edfe56edb694a95c426fb809b29973bb6f3cf7026f6', '87688a14b9c39484152e1653093e2fa78384b37c73578e02b9a493bc4dd3f135', 'bd51426dfaf459c89d3f39ef3e7a20ea9debe256538f45e73cf39bcb75928261', 'ef06c6a60d504b68d800f98339463dd02f87ee7ace7b3f5b69ae48223ea9978d', 'f0488ec3108cb02f63c35030cbbe2fe6e35284cdfb40f39506a96e95ed3820e4', 'f4aa3e229c516008ac3b286954334b8ca9bde49df990581dcb7bb667d016c339',),
    'voltage-setup': ('2239ac1e3b4c73bafe26f3e2911e652c9a44cf825047ac0c7637568907edd53e', '3dcc3f2e5170336a30f6bb38a3fe91b4d1f0bf347ccf7f46a6b0066bd8dd04b6', '91184c9d8c33780b630cd641d1acc9b1696f90d107be3f31179129a0f3228a67', '9d3b3ac8d543097f7aea9d4b491352dda8c487813883632a7e9549b6f0c22bf4', 'a4f2104233c2b57de8ffa10f1c460f36317ac2c5c968bbb4cb457649f9bf6b11', 'f196aa3ecbe6e39b00d61fefdb880e6bf4f3dc1bfd5a2fc1cc81f43edd3c5dd7',),
    'voltage-weekly-dashboard': ('1079e2c345802a105d13fb470e343bfee44189aebe7f15440399d26fdeffeadf', '1494c49137cf486a3088a4d4f92997d93c2b261e37d7245ec93d9e4a3d945d41', '2f57c3fc3040308cab6a07fc4f3df8ad384d9b728aec2f42094a5a8b741f5ecf', '31fd1cc04f365a79b5b1788315518d7712ace1928a36a9182e1643b7701114a9', '407ec91bd7685ffcf929fdd83ebe653e642cb80ef3d85bbdf8b3aa3a3682e161', '61713c4eba8bdfc504779806e96f6acbe2aca2c5e0bb8e8914d647d93bef9df1', '6b2b81a887115c87f12c511340cf5d1e8420fae744fa63983f36cfd95089421b', '801f7194bdc4996f61307f96f0f710595e2867b40fd88b8563959a66ee640460', '8c6ccb2107f7bc7255a4c1d77cd97a02d68f95679c858cd1b6afb369d1ee7814', '97f6ed34e0333a28e4ee28f254f0c04be7bbb32c9e0908ef396100a467bad689', 'd5a431276ac987f8a26279902e3392b80633870a6553475bb9b6bdc38313432d',),
    'weekly-amazon-audit': ('1b26f603271f50c002869148c0bc90b092ea5966dd543952023c0e88c56163da', '3b9a6c5a934405039fa9530d985b4f9471fe2147ecc56ef51d8697ab2b69bb88', '565e5ac3c4b587089e9ca0bd0dbe9515d8c2a95310ca3ac39090a3d14c872046', '97293580a5287ca15393db48ba78b6be04ab35c5874a8640e90e53b50f6d1db6', 'b41ce95ef817e5f309fca45be04fa2dce7a998d254d715921a052292de20ff5b', 'bba529586e22e976ba7265bf7a4b6fb2bd2cd67f00c05655f3c398b8526bafeb', 'c63d652e208f7e663d0bae24b07dd061c734305f889d3d293d519b266c04d2f8',),
    'xlsx': ('56be7c794a8e39472fbbb5cc597375de5f20f5a7f45417c2d975496a67819bfd',),
}
SHIPPED_SKILL_MD = {
    'advertising-agent': ('053d74fe31805f8db3f3402963395dba8fef0cc6f171a666b8373b23931f5493', '05726c0b8db329ff1794a472458ed3f412a8263a817bf33711284e6aacb26a9f', '2f20aa4ed6b7faf427e972b732f7d95e7c7f927c28b4fa30b6ae9ada0ee54f4e', '4342a1cddf66627bf9602bba932ba761ef3d8504687a0de3a05639ff7d35c17e', '6d6b57b6392a7a619dc9967f3da7e072dd7f8c0d3d359c1da670f83cf6bf81a4', 'bfebd7cc17343fe0ad690d1a685f72d15471eb2476b15f58de3b0bdc5abb359b', 'eb19fc9d0fdb05bf83a1abafa9e5fcca592f8cb495f7b6e6a609a98dac04a83c',),
    'alexa-audit': ('351cb7f2d7f9159911000b5292ed265b4dab8a24a3876844dc8e900b38d0fc49', '7877999cbbe54a2b2b45f161fa0b6082494e4e3abcd39e4668ea6b07ccd2729e', '7fcec2ab33ff7e4ca00b03db060391b76900ee0ba2c9c92d5198fcdfef29d748', 'bc1a151849b8ff3cf985bbb3f173ba554e9e41c000158cc9fe94c4babcde8211',),
    'amazon-ab-testing': ('8064c46b8509152f9826163821a80d3810cf5bae90c4239c10ca88185e91954d', '9fe6ce198b470e1d266043b24b28fcf2b3d988b4eaecf894220350ad9e65047b', 'ac4cec615ffa71ff9c81a69b9bd8bf2848634eee51e3b24b37f30fa74df3164b',),
    'amazon-listing-optimizer': ('14802a97fbc9bd75e791a684d45596b1b03aa4117062841d7fbd682373b5e110', '24377ee825038a9dd94557dc911724da5c25694a9ede4572ee8496e2464ac321', '3ac33aa7c39cb47c53963151fdc9633b8861f6de18ca1355b559565c83c15983', 'c9c8b3e6fafdfa4be32d8a6e536dbe74fc17b8bb517ee214ac7ec9c18a7419f3', 'd4a221b34cdee9183eec4d33c48da48bdf230deabf5708ef51f9178f2ef48be1', 'fb299eee995d8de7cb9154bfd22eee809b9c7a2cb88945a2674be2a44be3a7ed',),
    'amazon-url-video-ad': ('4dbcc7b4c1448e5d5b3f1eec243291b95141707687c99a295718c125d34010df',),
    'brand-defense-audit': ('84168e51d18edb054bf12c364ab8b2c052d24a54b12d8dbf1fb283f96bfa406a', 'a5943c89624fcf5fc0af3ddf0b5a1f49920aa59e5c54c59824cc66e9c4244c98', 'b1d76b697977e64e003e2c0e60bdbff0222ee94640f689e58a96346542e16208', 'e377435dc6b86d58a8845af5566aa08db53dea4b267a9a1522cdd5975975bc81',),
    'brand-kit': ('38189de0b938f6c4b9b04012e61552251e7b4d45935f25723386e96910a95807', 'aa163bc93a58bdb86ce741ddb006b02edeca17dd26d6ef40f4b2af6801f6eced', 'b8678e2f32aef731a1c8e6fe2795e0e2beb786b9bf7e4f98da880fdd35f311fc',),
    'bulk-bid-optimizer': ('0864bb02ad58acbe795f9a87c1fc52dbe15f8ae666f1664dd885c9baf7186f3a', '1cffa79ea401c459c6edd9b62ba9b878eb1749a2582822fbf460ec016bbca9b0', 'fad62be788a661e2793a5ce320355b2334a087ba95b9f5af52c1cf4b0b651531', 'fd8f68045c49d3948611a577c0302d0137d57625cfd2a14a7456d2b275ec97a5',),
    'caiman': ('059293c7a61ce0b3177bd7b7da103d29a09427d73cbf6a8e442fa6b9ac79b3f8', '19b2d3df7ae7f1a72e4e3437ad7ceec559dd8351f18145a12d35e00e87e416b7', '6a03b6d41d814122057f1d23c1d29bb7b780c4d5aebe502b6ee43749b38cd772', '8e313f41aff9f3341d814c06d86483c35356510fa519acb591998d2155ca942c', 'c8967d2e8f4e5d78f22cf618aefed8a374d15c58735a5a8648b335e30bc01b19',),
    'canvas-design': ('cabbe1c20f31f20637b8ea41280034251898ff6d85eb1fa638fc64724d7d798d',),
    'consolidate-memory': ('7edd3cadeefc6461dfc487338bf751ae8f905e7c2dbf0b2eab13000d3659d132',),
    'dayparting': ('11d79c4494c68ad7cf2c2000a1be9c401244bf23db4307761b064c49ee9c25eb', '3bd2fa50829141c3a47bae58acffeb319b44b4cfdc59d29aa174a937122b4d6c', '56a27c441c5e215e479b73608b244e6ee54800f9a8f37d03e8e80157494ebca3', 'b595b627ee3b48aafab9106d8146a3f9afc9ce5dbe336b122e3dcc3179e287a0', 'f9a479ffb783f48b27b6cfd32322e3ff1ade25d143eb73d23fdc169a0c57dff1',),
    'docx': ('b069f12e6adfd28dc6d9eae739c925f82b378006cc2e060060cce53fe018daf5', 'b8100ad9ca151751fce52944a30a60f983f8c66c282e5a7542f731a80f9e0bbc',),
    'higgsfield-generate': ('c475e10410a0cff876d97d93ae4b7feea7dcd5fbb1fdadf693920260d707ee1e',),
    'higgsfield-marketplace-cards': ('897d51d8f907e717568c798c0ff326b55c9963554e33be5a8af39c25c36bb6a0',),
    'higgsfield-product-photoshoot': ('c87eb136b2e7b634766521c0df67c9cfd8971f61b332887578f87cb19f54149c',),
    'higgsfield-soul-id': ('3cf005fed0b6895739be6cacafa263b23667120cc94d05e62418684c0ec90b52',),
    'image-stack-engine': ('5264224d6f07ba109d8e5ae44e763523d83ac2e417cf2eabfcf94f5216bd9cb7', '61b1b073de4aab62811daa964ce2243139ced3ed1ef6ae3c6dbd193c6aa5749e', '6feea30715f26e89bcd2506dce22416504c79f1dcb09354e9248e240926e4d02', '83fd1fa900368dfbd9299e4a5bc1f6bcb4685f067b4e3b43ad4e37913debe2e9', '8e811c6114a8852349004bcd3fe1b79d582fb0ea6a444cdfd8ab821d81bc517e', 'a98bff5cf832015843b428611115ee47df54b6f2854998c7bee5ae79ea965b8e', 'e68f86cd4f0a3e50b43615319025fd209e65ed3edfb1108cae3b5c529346d469', 'f7f95eaebc621984674a7099e69c28773ab47ad48ecc5cbca1d5ceabd5d5302e',),
    'intent-sbv-builder': ('15a3fbc7c0f49a419df26c4de4eec6742cbfc6b627234912fd56989a46d3aa37', '21a9933cb04af1588f1d800039a6bf8acbd71a757511e59c0947cb7d74bbbb0f', '769e2a50cb9cca2a724e89644b35050c0bd175672496810b33bbe8cb60de411d', 'c73c1f657f88df5a8bed104e88d258358d5ab09c99980be1c751ce6d0f25e2fa', 'd0241f17e099899fc4ad94c323edab95f94c11e3923bd8a7a01df2a6af9eb2da', 'f682a5aefb63022f956afbf824f9574cf6caa310d9f568bad0f934e7ee4cbd08',),
    'inventory-planning': ('41da1b16c71ee468f4cceae59058ef97b6c56daaf62019290a181275e9f4fabb', '9ceb970df95d691677df1d93b7431ce33b16fd05e09d956b0ad7d81998f2bb5f', 'b3132ce71d6c63c309a322aedc260326cfc55a3aee4b5a17eae16d933a434cfe', 'cc3c645f92bbc5460176967f39fe624fe80d6d2cb6cd6de09e2cd1ca29d97104', 'dbc432c21ab906db3d8a1ed20a83b9ee02053b0ffce7eacc720fa293e3acfdd1', 'e1392f317d8708e6ba2f57594badd52538a405ff18a62ad1ec8af30d3b46cf4f',),
    'keyword-research': ('09c331cf7b52437b491f3e8e6dbcac114a8155178f3ee11918d82c2adf50b4e1', '1f7a64483fa341adb502296da81ddbf3c59ca7d4f11d16af4255a29338f5dbf8', '4bec7248b3fe548fbbdbd0dfd0020f9d448f074a85a55a9b4c2d26d43b1d5b79', '798c46678815fc0f604668bf06bded0d1f6f94d0a08978e5612bec42b7370276',),
    'kit-sync': ('01a244fc2c4ab7cca81549b38d3e872b5de765548167c7c2405920337e8cef76', '195fd37765064e7f53f369e88f82f04b6748e0dc1fb121055127dfd198cd5c31', '3a7714cd536c24c30bfbe29e68f3470868ed4304107fcd2ccaf801b751c7089c',),
    'kw-harvester-negator': ('00131805b2c01989772de429c603d3aa6e8c0f51af59e5303eeaef88a611b000', '1548e522efa3324c89fb69d902d52912c5de012b8177be5706691fb875095620', '94d7ee08c8619796c7b364073e470dee3e96bd216d66168b2a5ba81b0c633e7a', 'c2ba22eca54e8770992249daf2ebe983b89104db9e04963965817e4c41f601e8',),
    'listing-autotune': ('20c4fc0b428695d621a40590f3a7e3986159281c5b170ad0fe6450cf54fe2faf', '52ebbbd771dc544bd7818a47ebb2e5b8813d1e21949871f02389c8a51e6db4bf', '710f117fcfbf996a60324ce1f9a179fb72cf53fbbcdd5ba52241e540af871941', '97b0f857ce2bee2cff537a387f5ac1830dfbaeaaa578fb06c009b547b707cbb5', 'a59aca29990d26d2254c29d366b6b0a7831a7f094a64ee7a6a683df1fab1bab3', 'd7e775351e97690a3e5d3974a26efa84e9e8a95f8b493fa5bbf07990523005de',),
    'margin-hunter': ('5577f4bc5bf7c4a6f6c29367bc102e007dfb42bef14f9ec9b11ed453681b065a', 'abb26891aabafa8e1e9203233e009159f2e4009573e1afd9b89a6e70540446ac',),
    'market-research': ('508bc6c0338119ff58bb5da21630dffdcde74f6e48ebd38ab5f02e429ea70d2e', '601504c97f7f100a8f3a533f51f1991741aa538616649eb1c0b1bdaf280eec51', 'e43b02f4e948b19e6badac925f31b6c9713bf2a796ad4b0072890dab09207f56', 'edf2cea3ee16cd076b81225fd850aefdec812af1afb1feb95bd9cfce57f452e6',),
    'motion-graphics-promo': ('2f6fc2449ec0984b3fc8603e147a8fef20c104dc76cd2d0affed16eedaa53f87',),
    'ngram-analysis': ('e5fd3a476d4a1854145679b128be989750e2e25389df8a97b664e1fede54a7a0', 'f8ebd0ed3102f28d2873afe3e2220f9f75ee9767266c899e618b399f95dd30a6',),
    'okf-bundler': ('0e2182de4235f04a5932fdd397ca6cb5737e10206401bdba206751ced225863f', 'e8ba892f5c996bb5936306b5cf2ae3b9c24fc62dc0df038355281cf2942377c8',),
    'owned-audience-email': ('dcaa347fcb9401391ce5dcd97fbbeab13d8812012bc715e65e6871aada1a90c2',),
    'pdf': ('9f78b8359fbd4943ad260a7a1e436e5a96503406d6c34e99f69223d647d85b9c',),
    'pixar-storyboard': ('57bf8dc75d601d62399de591eb15ec4990c6f66701f329a3948648c383375384', 'da7a86698b80ecd1934c5da14ed3e2004f3976193ec90388750d8932f14c7976',),
    'ppc-cheat-sheet': ('2aedfe0a557a1e7eea299e8027aa71df7c33a52088520a12f6996084cf9a8ff8', 'efd7442d8339794d2011704b874a40e3757335c060d9a98549dfbef63dfde8f7',),
    'pptx': ('4a2b85ac99c6f2fba3fd89949136dc750978ea7570a4d3fe684e4511ec6ffed5',),
    'price-point-optimizer': ('5bba685b23d6b9d0f217de6c04e890c4d7f0d96f08e96b7e5c79ff58727ed488', 'd9b0eeb2fdb42f22b1c920840d5bed86edba19476474c64193ec65ceaab27843',),
    'restock-radar': ('0f2d0ca1d2735fa66479904818740945aee696385a132ca2fe049f43e078a2ce', '1305fd4efda2ae6dc15d08cfa93ca2006073ca60fe575c66d7ade32f25917021', 'a8dc14f1d82e6559b294e62ceb454cbf02a113009c915512e175af30c77e1d72', 'ab46466550b107a240971c5d1b759d6ffac8435ad53bec3522e7c77effe2a88c',),
    'schedule': ('1645577a02c7907052bd875c5b3650e384ae9505956267e5652f700a94507c07', '6c7fa470f64eb5045ba0a9b2ff27e3d6b836994e9138247ad001bea57705de15', 'ec0eaecbec48ba8fd3829f894ed666b7dbe2f4ad84772292c6aa29a585a3864a',),
    'search-term-dashboard': ('6c305682b0a7924e7e990c2c65b50e8623d034d0b0158c463dd3018389f4257f', '9a3087fd0d7a98602889ff42e51bb183b41bd616c18249379732c1fbf7cdfcbd',),
    'seedance-ugc-ads': ('518ae79cffbf405ef797f70509300a5f5f147c5e4762927c3aae513f0ae8be9e', '5e036df138194342ab5c70800004d6b500375f484aaa190e6f467d1eb6ba39ff',),
    'self-check': ('60ab1eb9496e0fa9ed4f368878e85be1d54a77152406b7d825d5e9fe3d8fe72b',),
    'skill-creator': ('96fef0082a8cfd00077e3517809ff6522a4ea21b8d779cf6c6497aeb84e51e8f', 'dcd4803e61e913e6fc27294184cd3a71f09f5e924ff20c8a9a20173e7b3c2bcf',),
    'sku-scorecard': ('0101ffc48a205e11d75c8d84458f3d5d9487455ccfed9d9ef1c8690cc0916697', 'ba68c739d6c9474cdf67cb6a224ae2c6540983b0551d77b2d6dfcd1fa70cbf68', 'c1c461f9739f1f9415dbbf26023905982daad6ff2b3adfb9a27554b484a4c1b6', 'ec140e0b69f9f8f141dbcbff12d2ca3eb36fdfc49f2bc2bc6a29e3de96acff4c',),
    'sp-campaign-builder': ('01b9bbbc90a9fd723c7071b4ee90b43ac41c7e0cb99b7b47dc16c8d720c2380c', '47173341c2990d95f6dc3dcaf697943e19602251d47421e828541369cfe06302', '6e032786431bc2d67d5d886bfe4763736e7d7ebf449bdb0208d13de0f7fb8371', '944e2700ee7722a26396a341b1a3eec1eafa8fc0ec3b26152c482d5c2b4df79c', 'dbc8af37f0901042365cad0c21480fc989b7a8d444a6e7d7d4eaaac0b7fb053a', 'e41910aee593e54c0f1bed09eba5fc0cd7c1830d420e6d4fb060cce760b4e0a5',),
    'sqp-ctr-cvr-benchmarker': ('97bc31d1c1ca08763fba578c556c78268d0bb6dd5ec41d01cd744953a2a462b8', 'b2f9be9319df0609e3ac6a087e39222a778ac941707f2f29b22ab6bcc77d17b7',),
    'vip-machine': ('2f91e1c3d0a468cffcb0c452bd01076fd002e6aeb7d96c905dc62987124fd7b4', '3102ffbae2b9af32ee7ffc8c907b657417e56c80de424151911dd6e2cda7844a', '59d1232029936c6a8f5501e00a85fc77ab3827ca64a5f26386dd2ad296f9aa7a', '7261c7f07919b4dbfaae45c7637af06fc3d7ea6b17ea0b64a458e104f410cb9d', 'a93750d29bef114b82f271b8653bb88fc42d10793c9a1f9b47e3f8f0542d7ad7', 'ca8c4f82c4cb81a5513dba658ea4032d8a0ad7ef5b873bde2943b4b8e79b471b',),
    'virtual-bundle-builder': ('22be6d7b6d586deb2365e2439a115d53eeaa502a0debb2338dfdc8b8b298dfc0', '8a3b572e61f222dcd2c0a3c37aaef500ff4202ce053c42cfd44d6410322794d3',),
    'voltage-creative-pipeline': ('1d3eff629ce658da98d95be04a0dcdcfa22ad93bcf3bb35b29df4bf8af82b98e', '668c065ef7864922090463f395c451b4ee90ba84327d20c167da7b456759eb53', '7eedf8f03da16cbcf473fdb4ac2218ce5e7a84081cade584fa6f108591d9bc6c',),
    'voltage-ppc-master': ('142da91bbc962db76e645a4a4c779b68e85d51089184cd13c3e8fd1114afb9b0', '1e327794553170868445e1d7d8018d9b567c26555d6bd82f370ebfbe45718ee9', '29f3e783adb00c3410efc603532cf578b7dfb6329d7c5521cd7ced6a523c60c0', '2c4834043f2893135b138e14052e09c8f651ed371cff1e02e058fe3e8852578f', '3c6151f6406c98a9dfd342c10710ff6261b9eebc361954c2806ccbc00ee99ca4', '40852fddbd761a4dd8f59b7420bc1adf857ab16ef7632f9f0ef9f35689e63d0f', 'e1d678354568fb6195946729ae9d904723e958d302053626a93e2009fee8f2d3',),
    'voltage-setup': ('01c02001c54b2cd4986592f5dabff668cf97e97809e7ab0e2f20e0925dc66301', '22e783f7e812098cc0df3e775c95b7a94eae71599a7ec1d3b660edd9e7198542', '7af6387dcc99907b52bdad56c1309a8f613dd6cc24cac8507c53ea805a681e56', '86af7eb1e6b286dd21ca3e431a5eddac8b343b3a5ff2d5b200798629e10652da', 'd2d94fc90bb5aef13d77580adf6b3ae88a416931ff25406c9139677409031020', 'e0eb84104e14c18270cd356d81e8290943f333ba0364af4575efc894b45d33f9',),
    'voltage-weekly-dashboard': ('152fe1cddfe56b3ae02c11b56c0859ce3624d631346ebb814514047ab3d93c4b', '21dd677e46000fa605050f3da9896e62ef03f95c83803422629d75123a82d2f5', '7006932c107062168318cbdd37b163ea73c363591400f6bb435b37d55d5c0ad9', '96becaf0db2a0bb1b7148da553e0102975dbf420ead39cf0304a4222dc422e0c', '9ce828f25dd3b143efd6f0fdff28f53b7a66700634c9b536ac4fedffa2a3564c', 'b5df8ed723218231b464eb172f8ba9d811871c9230fe88442aa672dedb581e81', 'ca3980f8241bbabfa41e6a7e8584a0072664cf8f5b2026f8a1710873802a0d4c', 'd5fef5aed8ce0f5e80f2b0515896091392c5990efbd2e34b4e3ec125b9ece1bb', 'dfac2ac7d365f975f895e1dd511ffc422b8b29e45d8b257992652470a8e9f304', 'ea2381b44b7d826be666540235cba63bb952f15783fb14f185217404cf8977d4',),
    'weekly-amazon-audit': ('2ee96963a0c633f6752f28bf51bbaf1913c0bc05d73d26092d3ff461594ca1af', '67c27dcc0c47b77daef2cc580f6431f3ce829ffc90b589226646b11875e200b4', 'a03ee440c63f13391a067c25a708d16d9c2a0f432672940761e6bd4a2b9f5afc', 'be96854c35897601270fe5873733856cabb8b6eda7beb4a34e528b525a3a38f1', 'e034f59b4f7da9ff930dc0dd4a8e592c682073532d34b11e17ef1c42d2bcfa1b',),
    'xlsx': ('db910caebd31fd6871876f098ec940dc0c3008855219615139faad9ac360241a',),
}
# END SHIPPED SKILL FINGERPRINTS

# CLAUDE.md as earlier kits shipped it (a whole kit file then). An unchanged one is old kit text, not the
# member's notes, even when no install record says so (for example a kit someone unzipped by hand).
SHIPPED_CLAUDE_MD = (
    '325bbbb160784b71f8848f7ab43dc28b28b8961053eac2a96b726b813ab53f8d',
    '38b2458cee494e4ab9dd5e103046def0b773788e66bcd917ce5925d7e82d6b47',
    '8ce99ae37d5770a9fd28236062cf7a142d208b07bd6adc78a38af498e7e0d3e4',
    '8d92178126040829f258a7ff6f0190be94ff728f116af749497fb712cbf302fc',
    'ad4ec00423e050d4d881e99f2b9142ac5bae3331506fd2a3d495825c584a412b',
    'e932239cf85c5260bd42e20306c59a7cb9eae84bb778b1f45219ffed4c2197ab',
    'ef47b26242dcd6598063b5604884232cd7e13925c2b9a6285444aac46ec21380',
    # The September 2026 VIP+ kits (contract 18), the per-business corrections that installed them,
    # and the earlier CLAUDE.md versions those corrections replaced.
    '04b732511499f13f3f294fc6e51d13ea580cc49d0bad7dff3f1b1c5c0e469ab8',
    '11350824d2fbabed69b186786c47acf4fa8e47a7f93b7497e2f8b4fab61be26f',
    '3af5d3a4efadd88324313a5e374a92f45033220e0a2c8f2a3a3e199d7a41c19f',
    '5d53ca65cd4fc1cc2e357c15925f833d604a3d6a2d3ba58b30ba14e4a8c3aca8',
    '7ea784d76b9da7e40bd34e51db477bfcd1ca2bc557f58312ded400b82bc92119',
    # The July 2026 VIP and GLS+ kits.
    '650ac0ec9474d302c61c5da7296d7c5ccc273c1c17bb38dfb1cdcf7ff888218a',
    'bb1aab1a04e19fcf9867caea645cae9083912213bfcded0a955939275fea8311',
    # Shipped VIP & GLS+ kits from Oct 2026 through 1.0.3 (VIP 118 / GLS+ 112).
    '73a826658ef4e21ceee131492ec5c95cb386cd08315a7b0ac2a58bf1432ac4bc',
    'f66d173f56084a75462a9c6f26b6a15b4bd01582305c85d059472fee89b6276d',
    '69432a461d43a174ab1f9fa0daa82032e63cbbc50ed4e495400700481965a845',
    '28c58a2b6efa49d5b2097b952a59fcd8cef169fd8d4cf3eeea4d12034aa74b41',
    '9bf518a2018a7fa91b7299b3771189c4adb661e124fbbdc8c697bef66d9a80ae',
    'c73fb6cecd2ff46e51183181e59270137783070a4cb16ca90e829a28c16b41e5',
    'dd1f767b08081fb10c8b0f71438320a38eba77eaa20d6bfac6c017886a753bab',
    '9bb838fa045a1204267aadcd4b2c2f89348e9d288896d81b67f330912a283bac',
    'e390cc9627184b207d6604caf8e2a8e7870e4cc2ea55e6a31097fd00bd0d9235',
    '7ca5a4be45e83de03e3f25cf693405c04301e125a8db5dbae2459712364f4e63',
    'b015c9f3f6c8165f750567bb15b77da869bebcf69ac346943da96af315341413',
    '5ec1842fb8aee77cdc37cd2aa5a53a562ed77119815b818da70d72efa414c6f1',
    '2452031346eb5bf5e9709c5c305690bb6920ba0212c59630943a844911d422a6',
    '69b21810b66733f4fd75cf4fdf33f0d6419f3bc9ea23c37cf7f12d2f273cae57',
    'edf45f8383252271b292ac0d19f0f540433c6e5aca284cde3cd83c4fca2c0b5d',
    '47e50670e3206a75cb3dd258250c91a5465b80e330423a5ef4db909c3392caa2',
    'f4d26756e86b4130c78ac081c206b1bfc45c17ae14fe08edfc0c62df50cbe81e',
    '83b68df7ca899f73409ca3f52cf65eb61737e2ba9f5a6fd1dfdeb447b2f2ec7c',
    'a44b2fbe52cd64d2a82ae51858dda9d711cb59b2a2064b5c06fdf4be3a40754c',
    'f74a7f8b0299e154f8b4844723ce9f5549f083a28d378209bba99b02c2bed232',
    '263ae725aa54fb4d6922f208469ca8449c643bf287defac4466d2d207b39ac54',
    '500243ce691b8ceb4520718010e5d07bd91a1423afd2b76a612553d17626f343',
    '3d9764d9f353e65f6713b9792834fbbcc9e8e9c46f217b77e89d43840ac9c99e',
    'a39188a41e8435de8914db216903b3946770dae0df20a1b333b61eea25baa672',
    '41cdf7cb4d23ea44c230607abab44930af11b680d45ca348a28bc92c21e1f827',
    '96c018f408a62d36d860b17e8fd6ed6ab3817c111bfab62557c60fbbbca5c669',
    '7b9cb711c57796186dfd8c3b8a9af4ab9809ced4bed553937aea9dae29fe4da0',
    '0ddd9d2f87b83c1143f0c16f6c45d6154aed6fd5c980e3967ed92e52b76f9526',
    '373f12f3a48bf301cda07348ab0bfc3a5fccf84ba08f0d3c53300186850a3a92',
    '0183503cd64c95c387ced8b8a9023f9b723f82aba526247c31e8cbe2b4b76468',
    '41f4365996cf0f6de7fb2390710a43803b4d7335e94ca13165a357f8bb86d87d',
    '94e01ef52dcca954a5ea9db1596bcc7159733ca27cc3f53ed495a9479582c29a',
    'fc07e88403a63a1f10a92d6ed002609f11651f53c7b904bce551214498050cdc',
    '063ce335930c6a50bea5b262819ba6f50bb794a5b5acb1afdb56711875cf93a2',
    '0edd964508aee9cf0f71ad1a14fec989e1f5dd25d1aacf8d806f7e400455b697',
    '2739c0e749a24eb33b4385fb446a64eb4c8880755698302add3e5d0536422c12',
    'b7b0ed39c28217c8ba339de60735b0dae5682f6e4e071f79f2e572667e899991',
    '79d26ea4cf213efdfc1f567e755bc4b58d82eda9b2ff3093e2bc3dc52f662135',
    # 0.5.0 through 0.6.3
    '2ccba52a4c28d90125dd6c6c2d39e97cad2abce0d12de342532871dd5d731db0',
    '5f85b0dfc327aa5f5ff49879bc1018557d04984ea9d418fc22ee22cf76120b56',
    '15938103c8536331eb27b50f82b47ad77b89f4db0275a9c9044ccd87845e79aa',
    '85b36f8f945b7962fd58a92bf0a236a40b5e6630c3353598317eddb1f4c3a328',
    'c54f4db5190b1728d1cc36790dfd2d3c150cb7778c7633407c4bab05756cdad3',
    'ab47dbcb8792b3e81b7e643c7472c44eca1402f8204559123df90bfe59665c94',
    '36b7945819007b4684e05984ae5863daec3fa16391becf33846368d98cf18013',
    '99998ecfd3e711fabff8b34ae0815b0292a0fa2979af19e725118b9fc4165815',
    'b7031b92323c024beca1356f64a1f5cc800bccf58ecf18859b0667be88c76afd',
    '2218158e53461edcda40d002395a9494a0f77ce9ede4c3b74991811deafe2cca',
    'b844eaff2f74f6f68866306937e3b6ae8d83d9f8f75205463561de8e5835e6a2',
    'eee032c894991d9a50acf976c3ad5bf91cab0298f6cd38e5a1d28b132129536c',
    '429eabfc63ea0cc1d11f1a6888d6845ec9670e9496e511f5df4d899cbd8f71ea',
    '5066e07a63da04d4e4360532bf6bd9888bd81f3f3feb154d82d0f77073955554',
    'aacaa8a7b7947e264a47a4124291b2225d2f1a5873ee694fa777dd90a975cff9',
    'e8a05cb1f74a96a80721e039292fd38a5854badae58f0b0a18fec6bd9d6fc828',
    '297ec4f82a3adebd03d0ac1c86b8aee385311c492375b8cf3aa755d4c243ba5c',
    '911fc2a0b432a9bf6aa5c1589520a9eff0a84aebbdfe1294f32e4cf2c6180e87',
    '9e0e98a003169bae4377774815048d40004f969d32722cf0005a2eec488fbb23',
    'd423d5abac14a324d8da842b037e82ac882684cb3e4f817850024c86582d16d7',
    '788f8f4e3099c86fd2bf6e93618e790e7642e8d89adf22c427bb48167281967c',
    '9f912e5d3ee515f0fb1f474d7943cc914ffa06b87d079dcf411e28e43a28b3b0',
    'b8d9075342ac6230d21b3453104dcdeb2e78799dc6093f50ae0eaabff3fe26d6',
    '366fd6568d163296a21e6b99e1f84bf6233de94f259035c20cb164a67f23afa8',
    'c46b7ea7f2de131d2d7bb5c8912d6c3ad68aac241d61993ea0762dca9d9f42f4',
    'd9774309cd2e17f79f128e99e6a89e16dac2e932276af987996a097cdb5fc0ff',
    '90866ace90f9dc067d40fce2dca1d5a9ca047386464a70e431ee33826ac2c7e6',  # 0.6.2 GLS+ 108
    'd0b9af185aa4c210fca7a52bf124eea59c8f43ebc9183b2bfb3b36374d7b4889',  # 0.6.2 VIP 114
    'dcaf4d349e7678e69fc732d8e9a3b9308872df35fc1f0ff6e6b687b13a9f964a',
    '4b8b161126c86357c4179b451fc323f681b1ef19b3bd6343441f809ea3935f01',
    'a0c095d3ec4199483eb9cb44fdb5095313e4959830bf41185e62a78a8940c34c',
    '85454605cd173be6c3368cc572ac6861f5fc44793807d86f4d6877dccb5a9b61',
    '3caeef53670feac6f0bec44da97561c3cebb78c60bc856b2f1bd4682c7d48372',
    '5ab0729ec45ebb24935a84ca1e6a37a3c1382899cb2a9bc10d346c6cff6c6244',
    '5e1b4441c0f3709b048a767143db86ead4ba6696a36a06c89e72e5a62d1910a5',
    '5ce7d2156dabc4d22fe11c13b04add14f97c7daee22b1424f517300d0606a0a4',
    '6350c5fb963865009398f2ab68a898c9df74e76a232ea1238b5c5d49420d6d4a',
    '81dc4aa680bbc4c79a5c851684bab1368b059451e1bb50ca3c95d227d45ab60b',
    '8f0f676477fd5406d0cbfb7d07a3ec8824e0120028c1c8ff45a6829c5d5660c0',
    'c516e0795e95a6c668350638ae97694f1e209cf0dcc17bb3e4693bc22358f588',
    # 1.0.0 through 1.0.3 (VIP 115-118 / GLS+ 109-112)
    '23cf7908d2ff6bedd9c3e12ed0a0c482d6b28fcc7244459b0fe4247bb61c5ba3',
    'cf181e1dd222f94bea0ca5b21f9a61995de04c6da0eff752f616efd553427fac',  # 1.0.0 GLS+ 109
    'd669e96769169a79781875b497bd71805f73422e4352cabd3b5be75806a0bb11',  # 1.0.0 VIP 115
    'b14bbf1d7bc6870a0a4266a9c6cc1fcbe39abf9fed3a99c1d86d9a5fe12084e6',
    '44c5dd3b1f7ee310401366079c8d477541458df3cc37cfda78aeaa08182d2627',
    '441d1395cc86d1476da64802d8b427cb9af97cdba392d6445e4032f70751cf62',
    '6bbe3fe1178429ec0697d45c58c2df83e81e908f0d033b2e8c103057fb2af802',  # 1.0.1 GLS+ 110
    '170b19ba2901f96fc182e4fec40235f4e3ded8fd5d635451b5577cc7988c4c9e',  # 1.0.1 VIP 116
    '30bf7c5923fc83d2fc403da3312061a5cc19c4962712fb05bf9477d4e205cdb4',
    '80c4a514ad4fc9334f9122323f30c7af2da73b83a2e28d65c445ca520bb653f7',
    '39082d88e27834e5a283bcf323282e15872fadc4478d5e4b91efefaecdc550b9',  # 1.0.2 GLS+ 111
    '5fc51f795320b96c329296a4920793501f80f90581eafd8a8c9164ecb3b7da47',  # 1.0.2 VIP 117
    '56229bff4abc6f95ff4ea1aae809fd957f43ea469f3779742295249257e96aab',  # 1.0.3 GLS+ 112
    'fe9bb830d56ef68934bb5854dd26bb06ca1d0ba0febff5935448bb8d16eb035d',  # 1.0.3 VIP 118
)
# Files of kit parts that are no longer shipped (RETIRED_TOP), as earlier kits shipped them.
SHIPPED_RETIRED_FILES = {
    'JOB CONTROLS.md': ('84876dde5ff91beda8064112709bd5cd3fd5ae3eeed0679c6ad0f7f2baae46b8', 'd1637e1b64bcc5ec4bf518defaaddb319070c510e5c784372d7790fd5187109c',),
    'Job controls/amazon_policy.py': ('95f02b224eff688a9121a4706298d9e48adbf158c713593a944acb9521ef96a1',),
    'Job controls/job_engine.py': ('6cc258a884670981b0d878764d5542b086b7481c06552df5d3a8abc01202d4e3',),
    'Job controls/portable-bundle.json': ('e9e18f44daf0e1b3dce56387067a4e88b24dcce1876d3d0f65714bba62272a6e',),
    'Job controls/portable-policy.json': ('8840a55f1b936470d0fb3c10392338a5198608088f11c7b064b5fbc6996d72b9',),
    'Job controls/portable_context.py': ('5251b002afcc569a660c8b68ceba6ef853e55eb81b1f2230618ce83374f4f886',),
    'Job controls/portable_guard.py': ('96ebfb0b709ed0aa1cb973ef58b9a3e87b4ebfb6391c737a8d8fdf8eb7911d8a',),
}
# BEGIN EARLIER KIT FILES
# Files the July, August and September 2026 kits shipped, other than CLAUDE.md and the skill copies: the July VIP
# and GLS+ kits, the Aug 21 (v5) and Aug 25 (V15) VIP kits, and the Sep 2 VIP+ kits and their updaters. Those
# kits kept no install records, so kit-sync recognizes their files by content: a file at one of these paths with
# one of these SHA-256 values is the kit's own unchanged copy. One the new kit replaces is named an older kit
# file; one the new kit no longer has is moved to _previous-kit, except in the VIP Machine template and
# .gitignore, which stay. Any other file at one of these paths may be the member's own: one the new kit no longer
# has stays where it is, and one the new kit replaces is set aside as a file with no record.
SHIPPED_EARLIER_FILES = {
    '.gitignore': ('4d7db2534e312799fd2e639c5348ceb3d0f3cb7f6ec6fa16a89d6aabbac384df', 'c640ec806cd8312d9fccce0dd1e3065ccb448fde0bd71d073c89202708d08f03', 'ee39d117e11bc949d91c5e82bf0ff50c4e03423f95e3b595313d4b51ccdf37fa',),
    'API PATHWAYS AND RECOVERY.md': ('4a6208b96dde316036747e9683a53eecd94411e43493fe4e49ed1ae0f6e32f0d', '6122870e88768ab1a7148437da3ae4dff6dd4beb1a77ab5cad79f784d831aad3', '706bdcc6b575f65ab2c653536fd8bfcc33b148c679cef66770c26cb510277422',),
    'Agent Knowledge/api/identity-and-reads.md': ('a4eb2f512f1712b2cbc1032645add135cd33029d8dc39f0b0262028f6e0cec4e',),
    'Agent Knowledge/api/index.md': ('e17d42423b4128112338e209dd9e533ccf2091acd612dabc2465c7f75216b2d6',),
    'Agent Knowledge/api/recovery.md': ('ea2f82f8310cc7bf72cc3845cbd94ac29e922ff5a2e667dc96bb10853e07b6b2',),
    'Agent Knowledge/cadence/daily.md': ('339ca119d4029e24b4ad9e726b342466212937b7e4a534c88c3aedcd67709993',),
    'Agent Knowledge/cadence/index.md': ('be3230a1154c4fcf20520e421f8f3dfcf5390f2f1546958e671085a64ae1a55f',),
    'Agent Knowledge/cadence/monthly.md': ('a491636acd4f6e9523a84cd4a33a8ef8a57a00b4a0d27f6c2a08acd823ddb044',),
    'Agent Knowledge/cadence/quarterly.md': ('f536b8dad3e7fc5a21d3a6301b591e7887ccddba44efecaf93942878131d7a43',),
    'Agent Knowledge/cadence/weekly.md': ('09b3ffa956850fd7400239f2743ebd92ea35654bfa7343a8fdd37d98227afde6', '33b577dad470da4190f4cc8f566e1a67de8a8ee07cabb95f3056c51a0b49ad3a', '7c8e6c389982984bcc6e354e14018d38a1269d2edec5761221dc939414eb803a',),
    'Agent Knowledge/communication/human-output-standard.md': ('5388cea1d63dc6b72b8ec60ca75fe8c9c3745bc8feaf6405a025c676f10df3c1',),
    'Agent Knowledge/communication/index.md': ('0ddf3ddab9e8fa568db0fcb166ffc6e251c9a6f95dd674afb43425da70bab37a',),
    'Agent Knowledge/dashboard/index.md': ('2a2229d0949205b302514ea3363c18cf45d5ee8b3e792e4b77c25db03cda86e5', 'e99c95e42f03f503e6a0fec1bf8d0294c2ff2d9afc1a13a9b273b0e3a53222f1', 'f03f24ecf14b13b7fa8903abc5343788ff91d13e1598e9fd7b706065fb09bd55',),
    'Agent Knowledge/dashboard/search-groups.md': ('475fdcfe8ec5447e87f678b660a46fc405e69d1192299b708624477dfa03fe1b', '95d06d21d1dd9c12d19e7f716d6fe58d7d2366a0a1d7d5b340f91604f2ee310b', 'a41cc30e2ac831b8884264d8d5f9cfb75cac4d6ac183b2163c6742a690d948f1',),
    'Agent Knowledge/dashboard/template-1-1.md': ('4451e848c3902a1a8c9fe5e2c10b2ff18f99706c6665658f186ca54a48be85e8', '50311c6c6a41508d084875826bebf41351f3c8f61b4f36253aa5418924274460',),
    'Agent Knowledge/evidence/decision-readiness.md': ('00b491b5150058982e5a78c27a0add42128d8212d0bdcd99e04e43644bf79411',),
    'Agent Knowledge/evidence/index.md': ('b5233992d5e52348ab4f3d7407c668468a27db4c89c93c49442b33066af81bc6',),
    'Agent Knowledge/governance/action-authority.md': ('df76d4948749630a0799548e04032e803de25b916a27a6b935a5f794392a7e1a',),
    'Agent Knowledge/governance/index.md': ('d13a543e8e8f300297abb1a50db702c65dae52f91fb3df072f6aa663e0c4a7e5',),
    'Agent Knowledge/index.md': ('8f0584bb2a913f55224581ae14149ef319fc63108a058b64c2fae93939134a09', 'de44ff9d7e6a4485e0f26da23e2c66a999fced81b43b34f33e4541ba6fdcc646', 'fc90ea56ef53ef0a5d0ed011a7e6645227ab9429b49a0fa9563a86dcb37869da',),
    'Agent Knowledge/log.md': ('015e35b09e83698c2eac842eb93457230d36836e6c418f6f6cb54fc6c5305ede', '2bdb007cba9fdc184912530aa782537dc6cbaeb631ec3846daf76604e98b8979',),
    'Agent Knowledge/recovery/common-problems.md': ('c825339455f9d47ed208ca03fd9ca957ebbf170dc9f465babc2f82cd06540849',),
    'Agent Knowledge/recovery/index.md': ('110bb2692aed041ed2ea69fdb4998a46ff7fcb5521989475b399966cba9036c7',),
    'Agent Knowledge/setup/index.md': ('3a5a978adfabb148971e55978d8dd2971b2d12e0e512e111ca3e55da6ad96b57',),
    'Agent Knowledge/setup/session-start.md': ('da9d05ac4349abf12a5fabf821dd9df7f4e9c343fa27df27f5b533b0897c143e', 'e3c28f0481f1c4fbb05b757cceb350e80fbf67e85ee4ae8c303591e18ad7ed4f',),
    'Agent Knowledge/updates/index.md': ('9f71f51d4719f127b90d1d3a32b7618bdf8d2cdce70c3f3089cdcfe75873704c',),
    'Agent Knowledge/updates/plugin-updates.md': ('e3c9dc389fd29550a5ecc01e6d50ccf4ea0b36c47b8d99cb11f15abc8c828428',),
    'BETA_RELEASE.json': ('f42fbc7fc18036d2f015976a7e0c418e47af95a3e3aa04cc448b67044360f86e',),
    'CLIENT_PACKAGE_INCORPORATION_MANIFEST.json': ('1e1c6c7bcbd41c773c4617638419f40cf9ec65896a644c77797e3784b1b22750', 'bc143f87a8abe78a41d2fc4812d12180d6a8cc6824343ff8f9d3101bf5de9bdf', 'ef701a4f712c8b2cbb78f0043e48a8bba7e942dde251be406a0b5a1724a9be35',),
    'COMMON PROBLEMS.md': ('484ceb5038143640e706eccd66e47fde7e81351e46c719a845e39177448e6b39', 'dc68bd8f2bb0594a25ff4c16ed73b1a7121a8ec2367ac8b7ceb160bbc7c6a04f',),
    'DASHBOARD 1.1 — ROLLBACK ONLY.md': ('b032516573c95e7ad2d99b684e05345fe93588629d50e8f45ba152a2e4406280',),
    'DASHBOARD 1.1.md': ('64af69178e3e829a0cf4f7d6db8bcf49b238e80dd6dd863a60d60fa5d1220f7e',),
    'DASHBOARD HOSTING CONTRACT.md': ('341fcf389f7c40f6898eaf4c4b3f64668829c0259b0031f9a5430a31979a52de', '511c0ba559673dc9e7d94135650ec239e2b0cc165a1244493e92554ced718897',),
    'Dashboard/AMAZON_ONLY_DASHBOARD_TEMPLATE_v1.1.html': ('1f24a0e0e7a5de2b77e0e9deb23930230fdcd9e68c4c2375b340676e9590d2bc', 'cbf07255f4da9f0cf58bcf6fc646a7f81775102187143652ed89989be9d654e0',),
    'Dashboard/DATA CONTRACT.md': ('4825dd00f68afe357bb2ecb9e9675cffbcfcb735511f2336e13e166d90c690b2', '8100e36798e3b0dde5babbb207a19df937cf51c941fe753bf44cf3518d266d6e',),
    'Dashboard/README.md': ('1e6633679db1d29cde83c0144bed1d6bb17c9956fb238f0f3f1ee19a2ae8fbed', 'ba66b4250764bb85b58ca6c30858b89eeac9078e28c9a89a5fd5a274e0bb1f55', 'ec3094ecf7eafa798cf2757584569770919648e74b614192d72175e763d217fa',),
    'Dashboard/SEARCH_GROUPING_PATTERN_DEMO.html': ('b41f8933f77a375d2b320a443d895dcbda91ff70a2856db77190b31802a6ba4f',),
    'Dashboard/accepted-source-set.template.json': ('2f2488f21becc1155846621f18b13ea7bd23b797ce69e4cabe8c2d2aae0cc826',),
    'Dashboard/dashboard-data.template.json': ('4d3da9edd254f30dc7485317cd4b309ae3d10bdb9ff4e63518d04bef4d11a693', '8af02f2b22b5b269b37d6c1b9d1d08fd3051a5ed3eacd53e28d88942bb5d0459',),
    'Dashboard/dashboard_v1_1.py': ('03cdea20ae2a4ee954a1c15106315553338abd85843c4dc4fb16cbbf43685df5', '6b61c3e0fbbc29b09abe412e45ab73a27e16c98cbf0f93eb9055ea8171645b86',),
    'Dashboard/identity-receipt.template.json': ('a3a1d62aaf047433d9981927ed192b320707d2c1c9e8b981c3eb9c90fe7a2413',),
    'Dashboard/search-term-grouping-config.example.json': ('d315f0c773067987a9739b27d02fe2d6990c723b86d8dab2d5c476496dd13b79',),
    'Dashboard/source-artifact.template.json': ('755d760a6c676010cb9a9bc3d4480fb9ae2085348a704ac3e9bab2415e7e2ad7',),
    'ENTITLEMENTS.json': ('4a4516271a61475d72f30952cb24069f64ec0b4b3ea485f97618669c6c72cd1b', '5144fed58946ef8016a4f70c84278f6e170ee7ab930fe4cd2e0cfd47e756ae4a', '52eca5f3c8f055b30b62c20666e0d97d1213de932d8b54a6f90d3b45b7f38658', '74b5b66eecef81e8f1eb778497a43a8f390b1a7110d33dae5823b49c2dd97e48', 'b4f5870485c9a8a886a555d68f78f8fd2e0d37aec668f02f03ceaa142de9f8e6',),
    'EVIDENCE CONTRACT.md': ('71bb54138bb266246262a9c931cc69837ffc35ce6697b4149fb0861239161b4b',),
    'FIRST WEEK.md': ('0415aa6dfa999a886a318d7ccfec97a648afd91f57fe1aff55ef822b5dd1837f', '05a7f872e3b74f5625bc39c1c2d4013d38d72def829128e033e04bd8960c5036', '12aab229018d3aa47195fc1f41bf2b9664f1bb7fdc5eae5ee51ff25acf16ed08', 'a22cdc2a34de8403358dc348cac0e15dabe20811cd8d3908f159f0b3c466b560', 'ae93149e0cdcce0ab407d98a22014717fd20860084ae1d41bb40c7df43ecf213', 'baac5dc20df19fccfc0a9eece9307f628f12b34da3c8d92be6c08a1ba6d084a5',),
    'FIRST_WEEK_STATE.template.json': ('5db7e4fab4965d2998223c68c21a8445621dc2f7041837b11d3174a24d5f447a', '79b1bee5d7aaaddf255e4f1a90f983822872f09d10c90964672e31fb8db936fd', 'c3ab2a88a1409dfe726265787df438d50e67604c95e00deb1318d528c2b3d5a2', 'cc87681fe1757c6d20391cb5815cc9bf2924fd84c6998f3db587dfdafaf06a61', 'd6ee3a5180bbc4cc8060097b59e8449f236ae9e5786c9910a703038e68fb4545',),
    'GLS_PLUS_CONFIG.template.json': ('087445987fc42cf8c971ada32758ade2598e3f4bac8dd2871d1de121909df07e',),
    'HUMAN OUTPUT STANDARD.md': ('b13135d486c84d244d40eb003f70a7e3dc522d2f27d88c461784fc2eff55c52d',),
    'MACHINE_ROOT_GUARD.py': ('486ed03d1a2995f7d838568b65de4c2e3d48e115b30758bcc5ddd4e22ebf38cd',),
    'MANUAL DATA GUIDE.md': ('a5ec01c31476bb900085cbff62623fadbaf2e2ea419fade80d32b9db870928ec',),
    'MIGRATION TO V17.md': ('27788a0d5e859f2292be6c7c785239b77bb1bafa094de0b8a4f5e4b025e456ed',),
    'MIGRATION TO V18.md': ('5419d2573951d8c7f18a62bfa1e50b37cbb2a1077232ec9bb1902942f9b47f28', '974ac91d9662fee1d258700947f9d5ce876e7392353216f638aa082628584668', 'eb96253d82a619af55491efd3c831ee740fdd1b5ef6046e456fa1914821e443f',),
    'MIGRATION V15 TO V16.md': ('cdefe38e8e165f78488720ce5ed42396f2e37f9981ad826b9d6f72bb21829a51',),
    'Manual Operating Framework/README.md': ('01b4fc9eddfe74c5f422523294d7c20c041ae0708a9e47f026bb58c7782c1775', '31d3e5ab4162da1d319a4be11b1ae3b30c31869cf20bbcf21b7c0aabea4302a0',),
    'Manual Operating Framework/engine/gls_manual.py': ('42c9a94d0ac191ea7ee728e14212ffd90a26442a22099a0603ab3a35574272ed', 'd285a91925e9ed0f77d83b182a21e7fbf82310ad5b85f46d3b2bbe10762beac2',),
    'Manual Operating Framework/engine/standard_dashboard_v3.py': ('c52c51d45d710d3aa3c4faffbaf5886962e538068c360959a1f15a53de7e2d3c',),
    'Manual Operating Framework/examples/config.example.json': ('8b55e033ad33605367f9b58bf009512391da729151c4b43cc41e9e72e6fb97d3',),
    'Manual Operating Framework/examples/weekly_bundle.example.json': ('3d16b94632a8b23a75f8779aba2f0252544c60141f525380b1104af905ad20e3', 'a52631f7353f9ad4dfa74b0d63274dece7f9350e2740356aeccfc7d4e7b2c35b',),
    'Manual Operating Framework/examples/weekly_bundle.ready.example.json': ('551b2a0cf28aa0c6a622aeb569cc9d254daec47e7b5bd73dcf0cd0155be205c6', '7ea7a0fe7993cabcfcc8661eb3bd06c513f0520e24fb186e5e90ed3e09ad1bee',),
    'Manual Operating Framework/schemas/weekly_bundle.schema.json': ('9eac5054de150915c54c0d89ae255f6baf10933850c368cc2dedd511f6924256', 'f7b3717224b28cfff6e95600012b9fdb4eb9bf3acf79cced71139eb5c660bfd8',),
    'OPERATOR BOARD.md': ('43bab0caa436ea16762aa01a12edb768770064ed7c72ac3b81dd3a0a0b6a6603',),
    'OPERATOR CADENCE.md': ('62f5246c8bc0fbc249a19237de45bdeacdc95d8a86c9c04bf4fc9f27b78d4c20', 'b11762cc6086ce86b8fd6d8b96800c380bfaba0eb7ee35b3166ba90087b4086c', 'e2cc30d45c82e7bb7a1ed526d4f34bccf357a34f3e46a536056976b98f966f75',),
    'OWNER QUICK START.md': ('2a922040466a6b6ec9beb013e9ff7ec6d83e3fb3c760113cc2007abf8abdbea8', '92384ee685c0a1746cb4a1c30f7ab28e19e2f22dba3f2cd54df19c4b3affd241', 'a16290378f10c67e7e473aec0e8d1af2178ced4bed6b52b706efcf072a9ffa65',),
    'Operating Framework/CLAUDE.md': ('56ec2e4c955565939ec8c698a22d53eed9774d4302f02ae97f29c826743cc9f9', 'a0a313ef734fc2a997f481ebb6f065f165ed6418a8312900510feacba88ccc17', 'afcb98485aabfc17031df67859077206c312993fed91fec6140b8f69dc399deb',),
    'Operating Framework/MEMORY.md': ('d5fb52c662f6b7f08c1f6d0002ff413b90cfa2fb61845526bbb33ddda55e17da',),
    'Operating Framework/README.md': ('5e12eb371f516b362b82ee672d871eb85f793d12e8c1ab5e9595757fce27c787', 'c0b5eee137ce09b65a231434e2cebb78ed697f0f089563ac7d81a242be1aee41', 'dded6e5b2f791d08d772d3c1898d0cac3a0d6a9808db13ffe5e9dd6ec120bdb9', 'de7031895807df1ee431096559bfa123deae92cfae06a73bd910c48dbcd34114',),
    'Operating Framework/VIP Machine/CONTRACT_ID.json': ('defdf51cd38be465bbb9f7973a20b7a273104e12d66379c4d2184d37755dbfc8',),
    'Operating Framework/VIP Machine/README.md': ('458736fecdb6bde936188f02e5fb8bf9276a00574db7ebafb7047385da4dfef4', '56a2878d56cae615ca6e7d161c06a7d1dc81035f55148aa729564d45cbb4cd01', '6702b4449b2b6298e0498e7bc613c0b07f746f398e9a03951d3a835c73eb7b2e', '91c4ef0e806b76599da53ba047028c6e16eb5e6474077d225f1f9568ff9a7d0b', 'b501aa71498adf5d971c65d9db3f748759bfea49593fb29a54294c3c958793d9', 'dfbd4f264f1d12a328cf155e661168ea87deb3a3bd2f8d741ea8a9811c9dcc05',),
    'Operating Framework/VIP Machine/config/brand.example.json': ('59ed5da02cd98315f839192a3eecf7ca5e33da085ce7524c62692bc986a64267', '83e33d065668c1fc97e96e197c5df9ac65c98c2ee37b8ad203077571b9caf8dc', 'de1e39114d7ebddad817aaf1ff0372294960f1783e975cc8a8d7adae7d804895',),
    'Operating Framework/VIP Machine/engine/adapters.py': ('b0ea908887d0d4f5d06d3838e19c0c802675906824e30b5373ed7c55b2aad7d6',),
    'Operating Framework/VIP Machine/engine/daily_brief.py': ('4cf617b2f1039339550ca33b672d6c539b830a6d0385151b3d2e1e35133c5204',),
    'Operating Framework/VIP Machine/engine/decision_engine.py': ('f1644f2fbbac9f52d42e7b25e078a8bf42807dd17096f4006ce4ba90a9e87fad',),
    'Operating Framework/VIP Machine/engine/evidence_registry.py': ('59d757798a09a87ae1219da8a640e18d5e1f564195a2cc55582c17838697058c',),
    'Operating Framework/VIP Machine/engine/gls_operator_adapter.py': ('7656f0b91c93086e557eeade70ca32ed58515fe9afd74e41338cb221671ff1e2',),
    'Operating Framework/VIP Machine/engine/history_engine.py': ('6a442b29707cd6df0ec303780f4d849cca2a4a6be9a99739c04a8795977cd84a',),
    'Operating Framework/VIP Machine/engine/operator_board.py': ('429cbb5e98911b4300edf9504c452f779c9a354db19daa8f55227a6412d2f4a9', '8d6b015dff7c7768368c2e77350d552bb14199508c11da0b83d80c76cef118ad',),
    'Operating Framework/VIP Machine/engine/source_adapters.py': ('270e7e161100e4a3d2a0543f078e634735e7bae3125e6b9ca451199d83f06868', '90cbc53d8d1b3aa31be55580c24e22b15b77f4a252f61b9a05b355c2b98babf8',),
    'Operating Framework/VIP Machine/engine/standard_dashboard_v3.py': ('25f2fed90b724395caee57a22d80b40394ea1daf5c1e4bec03555bc687fbf4f2', 'c52c51d45d710d3aa3c4faffbaf5886962e538068c360959a1f15a53de7e2d3c',),
    'Operating Framework/VIP Machine/engine/vip_dashboard.py': ('0df1173d9d0467cb5f96f4284563105e8604e21ef682df0f9a5d8e3fb5cf6291', '602c96856167b1d74efcc072809acd1b821c23b67e8f0bdfdb2ef20379970983', 'bba3a47262eddd5285d8845ec0ab5c087a8ae344ad2e0d62a53d76bc4cb99c43', 'c9d4ade806d35d20f8ed3321e73982d279f6fb24a2b287a95557d6b56f8cdfcb', 'f5dd9e729768014abd4910ffc940de48368d4a3c5e3e1e32fe8520412fd234e7',),
    'Operating Framework/VIP Machine/engine/vip_dashboard_host.py': ('013c08dc7e5cca1389bd17103deb147f2ea6a50629da70295040e323aabf6c07', 'd0fb4b6e9a1b72325ae0c755e1125c3fab6782b623a9d700d348fab8881227fb',),
    'Operating Framework/VIP Machine/engine/vip_machine.py': ('2fa77dc3bfdc77dd66aa081608064e2005dc302cc03bb8f480ab0ededbfab4a2', '68882c2b8a69e8d1268bc97fb14386f1a7adecc846ac3473476376e9dadecd0b', 'ab29b98b47a2accdef3daf98f49f2f7d0a54015f6215d22339c997f353b5f482', 'b48bc690196773ccf29dc9130fbd1f283c2bcc7b0fc4d2de9266cfc9b301b1c4', 'de4de42d7518fae11bbd53aece3a9f7558f8388c72aebf29ee56bd41bb67b220',),
    'Operating Framework/VIP Machine/engine/vip_operator_adapter.py': ('2d1cf7529045fea30e88d03f32c50fca8aa8e978f485ac7faf2b660525ffbea9', 'af4db1d5642b6cd2403af1472ca576870d3ca2d3b4d30d14b7abb224b8cc6f3f', 'b84fab85653b9da5e8e1fe20662c9e1d4b75854e0b35b247369b91609d65032f',),
    'Operating Framework/VIP Machine/schedules/README.md': ('777c679564401bb0eed5905a75c462df2567c5ef184a083cd67ebfe0a07ff69d', 'e605dd73bfa636ea67eaa8b2a6ac8756b52770659f0e6799b6c5c5f5a6e7bec1',),
    'Operating Framework/VIP Machine/schedules/daily-brief.prompt.md': ('5d4b79c4d91ee780e525b8031a0c7867b3d8b0138e456476634034800d3f4a30',),
    'Operating Framework/VIP Machine/schedules/dreaming-loop.prompt.md': ('1db1e76b417bf3fbb8817c47f70b3d2f330f230009189b4813a4319103fd1d50', 'e30a6ad040ff24707368ba2281c499d4733a4f553d03263a945985891f386de8',),
    'Operating Framework/VIP Machine/schedules/health-check.prompt.md': ('998149ba7fc6e772dd29df7e7e803a7681fce8305ec1b491c0482c298b362f9f', 'e3462b09510a62c6e3637e10200cb3363b561b909e60c8c22cd2c1ed38f81f74',),
    'Operating Framework/VIP Machine/schedules/weekly-loop.prompt.md': ('118989a4487d8fbadddee1c09209867183e757362019d4d61c82659773afd0d8', '22b7838f78c4db0850525dc0735b87a4720d282d08aa43c99e31ef47cbaf4c78', '4202bb36808f93988b0405a6edc18056b1f51ee7f363b76afcbe758b539a1f68',),
    'Operating Framework/VIP Machine/schemas/outcome-evidence.example.json': ('a26ed22f1905ed5e11dd5f210b7689e1b1ae91877ad8ae4ab549c736c6497fde',),
    'Operating Framework/VIP Machine/schemas/verification-evidence.example.json': ('c97b44fa889202aa52ce057fab51702c0b4f1ef4d62f5a6e589b8c7927642faa',),
    'Operating Framework/VIP Machine/templates/vip-deep-seed.md': ('354e569e3623240f70237edc1ffdce3a38654bdfc3d1b6653222d7abe4774688', 'c55dc408da63779fbf68cce7686b07673c4d988f01b9940d791ceec9d7770dde',),
    'Operating Framework/VIP Machine/templates/vip-dreaming-loop.md': ('4d96197dbab55aef2d23e89b4b4f080ab4628ac300aef274dc3e8d83b8110479', 'ef3b0ee3436ee905e0d55e847dbcb8ad2d8ed77acfb2848ec3e01d64ec1a535f',),
    'Operating Framework/VIP Machine/templates/vip-health-check.md': ('1c59253471067256fba20cb2de645416fec267151f01475c247b948602b5e012', 'f8b3d3cf348766646c16a835593b054cbba3c21326aeb563362c5de673a193c5',),
    'Operating Framework/VIP Machine/templates/vip-monthly-review.md': ('2f4fcf582a897f4f902d34292becfa5aae9d6784a384ca22a082d8f381e12092',),
    'Operating Framework/VIP Machine/templates/vip-quarterly-review.md': ('c7b12a3a6d04ab6ed2d837971ed3fe9d1dfcae2066ec1778231de7030461557f',),
    'Operating Framework/VIP Machine/templates/vip-weekly-loop.md': ('0fab2f6d608905f7f924e59966748fdcabec481af28712ff3c33f155ff10312d', 'aedcd79665974a96badb370028f605fa30323924ccb20a8ca56b9a06fe3a1cca', 'e3fc9ffa63891f460f5d621a4ec4dfe1ec45a3323519c365729c4fb4b83697bf',),
    'Operating Framework/memory/README.md': ('9ca31069366180b9d0d8624628cb0f6603a0111ed4370e87da29e4a7af32c75f',),
    'Operating Framework/memory/example-brand-profile.md': ('0a046210664f417a9a97c8e03a0527ddb5a71b7a79663e1fc93b111b6a797f73',),
    'PACKAGE_MANIFEST.sha256': ('9a4a1bedffe45f8d9a69301790bddd13c6d8b0be42ce160675a9c994a393326c',),
    'README.md': ('04cc583639d8b2996f7f46bb6d9a140042b71cd4612e749fb147e4cc76db86e1', '13086e28c4445c821db9cb7fe0ea5a70f8b06753eff1aaf8db6a3ea6709bb9f6', '6c82159c5e33e317289367d930e28ed1dfc5605b8f3934878bb242d48b6d6ae7', '91b2e6ec6767f4162041674b8ff2307be839dcb948e58fdfbfd6ca4f7ce0c33d', 'c3ce33ee41bb794181923c4dca8588e7e143e19891393f8796ae0ec899539c5a', 'c45aba8e4570c69915c755db9570d30204d472c16c608f12468fb3b0ae3c8c7d',),
    'RELEASE NOTES 2026-08-21.md': ('8d049b3979b9c2d2bafde3bfa9df1685c5072a21aaddd090bfdaedb6e44091cc',),
    'RELEASE NOTES 2026-08-25.md': ('13bc0fbeb2c95a3938c66ac6addf1204cac5110ee74e3a4bd002d5120c50d320', 'ab2545c4cc53a97468f64da1064564497323645aee9557f73c5111aa6a39059f',),
    'RELEASE NOTES 2026-08-26.md': ('bdb19048e49c65dc96015a54b8bff6ed1a702f5958a4b7c50d07eb87838168ec',),
    'RELEASE_MANIFEST.json': ('2b9b0119b6297a61c12f204c66ebe27bca3aa72c40e63e6e776621db27d686bb', '39fb962029a457913e85f2db42d73cba988fbb93757c7323475c3bfbc592170c', '46f6900ce13230d2d9f1c6f9676cdd934ad77571a69e55c18098cb7db39d5473', '61bd38e341942d4e6a33a773873a56cf86423c4e1f6a9823d1d6c0449324e581', '8a4117f525bb448aba7b09aaa2b350949f64b59dbeb704c3fb22022d3f7fe455', 'b343f8c6938f112e271b5a529e999fca8a796064ca19dbb1240fcef8d2db49f5', 'cc1e70444155d73fc4bd8afd0ba79d573d26bff42a58ac244ed55717737d101f', 'dc416c9ac797e6627ba62f244e1862d2153b2807ef5dfc6bdb3d37bcccf0b9e4', 'ed1154202c9c568f570fa4faee5c541651cd03e2f6f895c511bcb2ce17da57c6',),
    'ROADMAP.md': ('0c9e4cafe86a7438ac1b61e4e084a5b9d99fa9aaf426b0e111fcb0060f57d8aa',),
    'Reference/FULL VIP SETUP — REFERENCE.md': ('728ef9580e39f23025783a3400ab390d6332dbd13173d89c698b6d225e4c8e00',),
    'Reference/Skills Library - Overview.html': ('8821224f6999f03ff4c179f8f47dbe4050ab893c6e4f40457abee79f918173a4',),
    'Reference/TROUBLESHOOTING.md': ('948279b486c48ce1be4efc761f362a5f34acdd3bb77a72dbad9d181035455280',),
    'Reference/VIP DATA CONTRACTS.md': ('b8cfa34c3a177974b2b6c107ea3ebb45882b1d21b9c11376bc6c56e55163e03e',),
    'SKILLS.md': ('37144d9825ed0d3082f495d5f51f913377efc5ec1595b76b426cf72a024d3ced',),
    'STANDARD DASHBOARD V3.md': ('3d9b681bf2b8d4312c202c26a45fbf1757114eefbe5d0e30e7060f67ec597775', '6c52e3f88c40c6df3df178a5b4ea10b2b4ddc2a23de4c4b8ee8b93506b8aa7cc', 'dde7b4a249274dd3c47b3d96c3daf11ab12c9896c9f0b782bb819080a2d8943d',),
    'START HERE.md': ('0db6f457633e44bb67de3f99ecf596bf87dcff1527665dc3e5478e2fe25e8ea6', '518c9a88612df309ce952dd57fdd838a6c97c57c8ebed4eabc7a689e927a5f67', '728dd1770758e30536131ab0c13140cd37cceeb44d8d6e7b4ce08c71d130152e', '8c8fbe4fdda29bb6f813acd126c8f743aaadc681d9f8ac8f34ba967b06382e0f', '94cb6e2817614c34fdc123456aa0ebf893fb76c5f30ff258de31086ac15c662b', 'b0734db8aa06e1b837181ecd752ef857ddccdad4db6a4a6555abb7324c3f0359', 'e47cb662fe8874b01a8a6246c3390d8fcfdfef5ffcaed84fca25e5b4a8219b0a',),
    'SYNTHETIC_VIP_PLUS_PREVIEW.html': ('fb8cdd57b8e76b5720a6cd7b04cabdfb75e9b5be9599c894086e7f0abadeb3cd',),
    'Skills Library - Overview.html': ('3ab4f6544db39272f3ccb5e694fd2690961f3d643193808ebb3a68951d341b52', '8821224f6999f03ff4c179f8f47dbe4050ab893c6e4f40457abee79f918173a4', 'a0aa8849a4aac70ec006a363a429556b776eb3641e7b13eff34d52eabd21fe87',),
    'Skills Library - Overview.pdf': ('1a9b4af8aa7ed676b1b4fb1ecebbd28c35dff92426cd07c5ec7b20a1b9bbc42c', '931cd9ee292f69f8b82975c0d8a20d750d162cab6125e180778838a52bf26ceb',),
    'TROUBLESHOOTING.md': ('08f987155cd44d230e48a9b0f613602571e298ae7ac5838d5451d948f1ebed44', '4fecfbdc518ae3f14ff828080382f7aa053a6e5cf6c854c79f18b594dd2e35bb', '5438983d99c60598e87671fd689ae3500ca52df9246aaf7f8926661cc1524cb7', '8355ecdc261b583c864e3dca09a9392a419d3423d3e1d477a6b6f22be572b066', '8d71db3ce07c44b9a2e8770c2a96b88f94653c066604f9ac44bc1574abd596c5',),
    'UPDATES.md': ('135b86fd1d1f737920e393f7940a21b69af0af1f8de5a27d28722ddd143637bf', 'c7697de67bbec9e14b23d325c0b2fdffb94376b418fea3b852407ad1fa2023fc',),
    'VIP DATA CONTRACTS.md': ('751f2355e8cbb4a6d6d910b361235cc1d336f7415022ced924479036a55f9f14', 'b8cfa34c3a177974b2b6c107ea3ebb45882b1d21b9c11376bc6c56e55163e03e',),
    'VIP PLUS DASHBOARD PREVIEW.html': ('d13e9e348739aba07b54c7c1dab71da941987c50092ecab6998df2ff77f3137e',),
    'VIP Updates/2026-08-21/API PATHWAYS AND RECOVERY.md': ('706bdcc6b575f65ab2c653536fd8bfcc33b148c679cef66770c26cb510277422',),
    'VIP Updates/2026-08-21/Agent Knowledge/api/identity-and-reads.md': ('a4eb2f512f1712b2cbc1032645add135cd33029d8dc39f0b0262028f6e0cec4e',),
    'VIP Updates/2026-08-21/Agent Knowledge/api/index.md': ('e17d42423b4128112338e209dd9e533ccf2091acd612dabc2465c7f75216b2d6',),
    'VIP Updates/2026-08-21/Agent Knowledge/api/recovery.md': ('ea2f82f8310cc7bf72cc3845cbd94ac29e922ff5a2e667dc96bb10853e07b6b2',),
    'VIP Updates/2026-08-21/Agent Knowledge/cadence/daily.md': ('339ca119d4029e24b4ad9e726b342466212937b7e4a534c88c3aedcd67709993',),
    'VIP Updates/2026-08-21/Agent Knowledge/cadence/index.md': ('be3230a1154c4fcf20520e421f8f3dfcf5390f2f1546958e671085a64ae1a55f',),
    'VIP Updates/2026-08-21/Agent Knowledge/cadence/monthly.md': ('a491636acd4f6e9523a84cd4a33a8ef8a57a00b4a0d27f6c2a08acd823ddb044',),
    'VIP Updates/2026-08-21/Agent Knowledge/cadence/quarterly.md': ('f536b8dad3e7fc5a21d3a6301b591e7887ccddba44efecaf93942878131d7a43',),
    'VIP Updates/2026-08-21/Agent Knowledge/cadence/weekly.md': ('09b3ffa956850fd7400239f2743ebd92ea35654bfa7343a8fdd37d98227afde6',),
    'VIP Updates/2026-08-21/Agent Knowledge/dashboard/index.md': ('f03f24ecf14b13b7fa8903abc5343788ff91d13e1598e9fd7b706065fb09bd55',),
    'VIP Updates/2026-08-21/Agent Knowledge/dashboard/search-groups.md': ('475fdcfe8ec5447e87f678b660a46fc405e69d1192299b708624477dfa03fe1b',),
    'VIP Updates/2026-08-21/Agent Knowledge/evidence/decision-readiness.md': ('00b491b5150058982e5a78c27a0add42128d8212d0bdcd99e04e43644bf79411',),
    'VIP Updates/2026-08-21/Agent Knowledge/evidence/index.md': ('b5233992d5e52348ab4f3d7407c668468a27db4c89c93c49442b33066af81bc6',),
    'VIP Updates/2026-08-21/Agent Knowledge/governance/action-authority.md': ('df76d4948749630a0799548e04032e803de25b916a27a6b935a5f794392a7e1a',),
    'VIP Updates/2026-08-21/Agent Knowledge/governance/index.md': ('d13a543e8e8f300297abb1a50db702c65dae52f91fb3df072f6aa663e0c4a7e5',),
    'VIP Updates/2026-08-21/Agent Knowledge/index.md': ('de44ff9d7e6a4485e0f26da23e2c66a999fced81b43b34f33e4541ba6fdcc646',),
    'VIP Updates/2026-08-21/Agent Knowledge/log.md': ('2bdb007cba9fdc184912530aa782537dc6cbaeb631ec3846daf76604e98b8979',),
    'VIP Updates/2026-08-21/Agent Knowledge/setup/index.md': ('3a5a978adfabb148971e55978d8dd2971b2d12e0e512e111ca3e55da6ad96b57',),
    'VIP Updates/2026-08-21/Agent Knowledge/setup/session-start.md': ('e3c28f0481f1c4fbb05b757cceb350e80fbf67e85ee4ae8c303591e18ad7ed4f',),
    'VIP Updates/2026-08-21/Dashboard/README.md': ('ec3094ecf7eafa798cf2757584569770919648e74b614192d72175e763d217fa',),
    'VIP Updates/2026-08-21/Dashboard/SEARCH_GROUPING_PATTERN_DEMO.html': ('b41f8933f77a375d2b320a443d895dcbda91ff70a2856db77190b31802a6ba4f',),
    'VIP Updates/2026-08-21/Dashboard/search-term-grouping-config.example.json': ('d315f0c773067987a9739b27d02fe2d6990c723b86d8dab2d5c476496dd13b79',),
    'VIP Updates/2026-08-21/OPERATOR CADENCE.md': ('b11762cc6086ce86b8fd6d8b96800c380bfaba0eb7ee35b3166ba90087b4086c',),
    'VIP Updates/2026-08-21/RELEASE NOTES.md': ('8d049b3979b9c2d2bafde3bfa9df1685c5072a21aaddd090bfdaedb6e44091cc',),
    'VIP Updates/2026-08-21/Templates/vip-monthly-review.md': ('2f4fcf582a897f4f902d34292becfa5aae9d6784a384ca22a082d8f381e12092',),
    'VIP Updates/2026-08-21/Templates/vip-quarterly-review.md': ('c7b12a3a6d04ab6ed2d837971ed3fe9d1dfcae2066ec1778231de7030461557f',),
    'WEEK ONE CHECKPOINTS.md': ('0077604168142f240444ff4a0cfa6e2d9546bf13b35ddd06c7f3d431dd42220b', '1bf77b0c400ff8ecc29391fa1064e015ca7e73a9669ac902914dc4f8c85a9546', '23692f839cd06654e762faf0cdce19998dbc07c2176cf71f7df104e38138f8b2', '344febdb9042489c4837ddc9a296566dadeeb71ed222cac7a2e6875d096ad200', 'e9394befe38fc1306c56dcf7c5f191a75971b61fdd0419bce29b0af644a9cff1', 'ed94fe785927e4b73f05d4db1a38ccde33c3491023c0f40fb03b72f75049e723',),
    'WEEKLY CHECKLIST.md': ('7022fb9edc5a16b1d362ddc0691aa4e93ea5b24b66fffc5e375540a13cc02884',),
    "What's New — VIP Beta Upgrade — 2026-07-14.md": ('527969217e992cdaa2ab5484f18105f385e586c69438957a2168d930ec14c010',),
}
# END EARLIER KIT FILES
# BEGIN CAIMAN 1.0.0 RETIRED SCRIPTS
# Top-level V1 scripts the Caiman 1.0.0 VIP (v115) and GLS+ (v109) kits shipped that 1.0.3 and later no longer
# ship, with their stock SHA-256 values. A folder where 1.0.0 and then 1.0.3 were unzipped by hand has no install
# record and only the 1.0.3 RELEASE_MANIFEST.json, which doesn't list them, so kit-sync recognizes them by
# content like SHIPPED_EARLIER_FILES: an unchanged copy is moved to _previous-kit; an edited one stays put.
SHIPPED_100_RETIRED_SCRIPTS = {
    'CAIMAN_CYCLE.py': ('6cd5144343d042e6a1e3e1048f7bef575b1d1cefa1d9a60de3786bfb30cd8921',),
    'CAMPAIGN_INTENT.py': ('dd3a0488654e2b959b434a96dd5590feca5cbb97abbc0881047d739de3363899',),
    'CHANGE_BATCH.py': ('1d6f5ddf9c665fe817feaa45e83c3c4f87769a53b71d5f70b55dabb62e9f7ec2',),
    'CHANGE_READS.py': ('4f8709bb072a9e0e992e3f2dcc8c828c43ff8972bba723c3f79d08d0d3f3aca9',),
    'COMPETITOR_WATCH.py': ('5f19cc784e584702d3742da2695004efe4cf6bcdbb13c4de150d17ff08c06358',),
    'CONNECTED_REVIEW.py': ('b8ef6dca3f2eb72902cf7889ecb581f3ab55062eef0189b9a8ee0aec2a53b112',),
    'DAILY_CHECK.py': ('28189216cb7d1a61d86edc7cf16b5e641dfa4d4dbe6d459b97fd4bcfbc24880d',),
    'DECISION_BRIEF.py': ('692f1f3934c105b36d1ebebad612ebdcddd7af938a36b32a795e4ab94ffb30cb',),
    'DELIVERY_CHECK.py': ('41914d296ae168748071138f6d92783515cdfb151732b37a0fb979ae2612af4a',),
    'FINISH_LOCAL_WEEK.py': ('ac227c1260d89f8ea8fd3cbed3dc68e4111a5aaca758a6f31111a075ead11a21',),
    'FREEHAND_DOSSIER.py': ('2ba75d0cd3454ec635e04756e4c7e40ce2e3221daeb0993a399b6570babecdd1',),
    'GO_CARDS.py': ('7c57c4487dc72f071e2409fd503668f6a5ff5f4072c853a5be34dffa56d952c4',),
    'GROWTH_REVIEW.py': ('4627d6ca1cd1924797196713d81815efcc27ddccb1361f4b585dbfdcc202c190',),
    'LISTING_REVIEW.py': ('d910e89fd515b9e7a082991e9776450853c18578c6e7710c6a61a91a05290ca5',),
    'MEASURE_CHANGES.py': ('1a2863357633af9584180fe0f4f25b5948a0e83e20768b246bb2e556e9b9668b',),
    'MONEY_LEAKS.py': ('ed9eba845c4ebd66643a2257cbbb35ed6fd2a6637e46967a7fb160e8aea3997f',),
    'NEXT_STEP.py': ('4a55a5799e151cdc70371e1a8f59e0a3590a85adb02ea49c8cc6b9c6c42a8cfd',),
    'PLACEMENT_ENGINE.py': ('4942fd7a70bef7e11366d72721a6d4bb472538c542238405165758e1b173d420',),
    'PRE_PULL_SYNC.py': ('541e86b1c6bebcb24b882a0475f939c7e19d2bc036437919a1632b125d3b13f3',),
    'READ_ONLY_REVIEW.py': ('1cc5f125e62df567990ebbea29c7bd7a41bd1d80b4f04365478c9098ba021a03',),
    'RULE_CHECK.py': ('29d86d2ca97f499bc5787353dcb62ff985ff1a4280c9aa7be54a75ac98e54a82',),
}
# END CAIMAN 1.0.0 RETIRED SCRIPTS
for _rel, _digests in SHIPPED_100_RETIRED_SCRIPTS.items():
    SHIPPED_EARLIER_FILES[_rel] = tuple(sorted(set(SHIPPED_EARLIER_FILES.get(_rel, ())) | set(_digests)))
del _rel, _digests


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


# Caiman 0.3.51 (a member's flag, Nov 15): a file a skill ships as a blank template that a member's Claude, or the member,
# filled in where it lies. The brand-kit skill reads BRAND.md in the business folder, but a brand saved in the skill's own
# BRAND.md was put back to the blank template by every install, and the member's copy, put back by hand, made the skills
# check say "not the kit's version" in every session. A copy there that no Caiman release shipped and that isn't a blank
# template is the member's own: an install leaves it where it is, the install record leaves it out (so no later install
# takes it for an older kit copy) and the skills check doesn't count it.
MEMBER_KEPT_SKILL_FILES = (KIT_SKILLS + '/brand-kit/BRAND.md',)
BLANK_TEMPLATE_WORDS = ('template (not yet set up)', 'No brand has been captured yet')
# Caiman 0.3.51 (the second look): a brand the member filled in under the template's own title, or one that quotes its
# words, read as a blank template and was replaced. A blank template is short and has its title alone: a file with those
# words that is longer than this, or has a heading besides its first, is the member's.
BLANK_TEMPLATE_BYTES = 1500
# The one more check of 0.3.51: a few lines of the member's own under the template's title alone (its body gone) read as
# blank too. The template's body carries one of these; a short file without them that holds this much text besides the
# title line is the member's.
BLANK_TEMPLATE_BODY = ('INTAKE_INCOMPLETE', 'No brand has been captured yet', 'template shipped with the brand-kit skill')
BLANK_TEMPLATE_OWN_CHARS = 40
# Left by the one more check, built since: a line or two typed into the blank template, with its own text still around
# them, read as the blank template and was replaced (its copy kept in _previous-kit). With the kit's own copy of the
# template at hand, what a file holds beyond the template's words is what the member typed: this many characters of it
# make the file the member's. The review of this fix: that was weighed only in a file that still held four fifths of
# the template's words, so a brand typed under the template's first line and title, its paragraph deleted, was still
# replaced. It is weighed in every file that carries the template's mark now, against the kit's copy and the words
# below; the one older wording a kit has shipped (kits before 0.3.34: a long dash in its title) differs from today's by
# a few characters, so it still reads as blank.
BLANK_TEMPLATE_TYPED_CHARS = 12
# The blank template's own words as the brand-kit skill ships them (skills/shared/brand-kit/BRAND.md, the same since
# Caiman 0.3.34; the release tests keep the two in step), for a look that has no kit at hand: status judges the file
# in place as an install does.
BLANK_TEMPLATE_TEXT = (
    '<!-- INTAKE_INCOMPLETE -->\n'
    '# Brand Kit: template (not yet set up)\n'
    '\n'
    "This is the blank template shipped with the brand-kit skill. The member's own profile is saved as\n"
    '`BRAND.md` in their business folder, not here. The first time the brand-kit skill runs, Claude\n'
    'interviews the member (colors, typography, logo, imagery, voice/tone) and writes the profile there.\n'
    'You can also just say "set up my brand kit" to start the intake now.\n')
# Where the skill reads the member's own version of such a file: the business folder (the one more check of 0.3.51). A
# copy an earlier install moved to _previous-kit is named only while that place holds nothing of the member's.
MEMBER_KEPT_HOMES = {KIT_SKILLS + '/brand-kit/BRAND.md': 'BRAND.md'}


def members_own_copy(root, rel, known, data=None):
    """The bytes of the member's own copy of a blank template the kit ships (MEMBER_KEPT_SKILL_FILES), or None: a regular
    file at rel that isn't the kit's version (data), isn't a copy a Caiman release put there (known: path -> SHA-256
    values), isn't empty and isn't a blank template (blank_template: its words in a short file with one heading)."""
    if rel not in MEMBER_KEPT_SKILL_FILES:
        return None
    path = root / rel
    try:
        if path.is_symlink() or not path.is_file():
            return None
        raw = path.read_bytes()
    except OSError:
        return None
    if (data is not None and raw == data) or hashlib.sha256(raw).hexdigest() in ((known or {}).get(rel) or ()):
        return None
    return None if blank_template(raw, data) else raw


# Curly quotes are the straight ones typed by another keyboard or editor: the same words (the review of this fix: a blank
# template saved with curly quotes read as the member's own, was kept, and was named as the brand to save).
_SAME_QUOTES = {0x2018: "'", 0x2019: "'", 0x201C: '"', 0x201D: '"'}


def _word_counts(text):
    counts = {}
    for word in text.translate(_SAME_QUOTES).casefold().split():
        counts[word] = counts.get(word, 0) + 1
    return counts


def blank_template(raw, template=None):
    """True for a file that holds nothing, or a blank template's own words in a file as short as one (BLANK_TEMPLATE_BYTES)
    with no heading besides its first; unless the template's body is gone (BLANK_TEMPLATE_BODY) and the file holds text
    of its own besides the line with those words (BLANK_TEMPLATE_OWN_CHARS): the member wrote under the title. template
    (the kit's own copy of the file, when the caller has it): a file that carries the template's mark is the member's
    once what it holds beyond the template's own words adds up to BLANK_TEMPLATE_TYPED_CHARS characters, whether the
    template's paragraph is still there or was deleted; the same words wrapped or spaced another way, or with curly
    quotes, are still the blank template."""
    text = raw.decode('utf-8', errors='replace')
    if not text.strip():
        return True
    if not any(words.casefold() in text[:2000].casefold() for words in BLANK_TEMPLATE_WORDS):
        return False
    lines = text.splitlines()
    headings = sum(1 for line in lines if line.lstrip().startswith('#'))
    if len(raw) > BLANK_TEMPLATE_BYTES or headings > 1:
        return False
    if any(mark.casefold() in text.casefold() for mark in BLANK_TEMPLATE_BODY):
        mine = _word_counts(text)
        typed = None       # what the file holds beyond the template's own words, by the copy of the template nearest to it
        for words in ([template.decode('utf-8', errors='replace')] if template else []) + [BLANK_TEMPLATE_TEXT]:
            shipped = _word_counts(words)
            more = sum(len(word) * (count - shipped.get(word, 0)) for word, count in mine.items() if count > shipped.get(word, 0))
            typed = more if typed is None else min(typed, more)
        return typed < BLANK_TEMPLATE_TYPED_CHARS
    own = sum(len(line.strip()) for line in lines
              if not any(words.casefold() in line.casefold() for words in BLANK_TEMPLATE_WORDS))
    return own < BLANK_TEMPLATE_OWN_CHARS


def _run_order(name):
    """A _previous-kit run folder's place in the order they were made: 2026-11-15, then 2026-11-15-2 ... 2026-11-15-10
    (as text, -9 sorted after -10). A name of another shape comes first, as the oldest."""
    found = re.match(r'^(\d{4}-\d{2}-\d{2})(?:-(\d+))?$', name)
    return (1, found.group(1), int(found.group(2) or 1), name) if found else (0, '', 0, name)


def _plain_file(base, parts):
    """base/<parts> when it is a file reached through no link (a linked folder on the way could lead out of the business
    folder); else None."""
    path = base
    for part in parts:
        path = path / part
        if path.is_symlink():
            return None
    return path if path.is_file() else None


def members_own_aside(root, rel, known, data=None):
    """Where an earlier install put the member's own copy of a blank template (Caiman 0.3.51, the second look): the newest
    copy of rel under _previous-kit/<run>/ that is the member's (not the kit's version, not one a release shipped, not a
    blank template), as a path from the business folder; else None. An installer older than 0.3.51 put the template over
    a member's brand and kept theirs there, and nothing named it.

    The one more check of 0.3.51: it is named only when nothing of the member's would be written over by following it:
    the file in place isn't the member's own, and the place the skill reads their version from (MEMBER_KEPT_HOMES: BRAND.md
    in the business folder) is missing or a blank template. It looks in both places an install moves such a file to: the
    file alone (<run>/.claude/skills/<skill>/<file>) and a whole skill folder no install placed (<run>/skills/<skill>/
    <file>). Runs are taken newest first in the order they were made, and nothing is read through a link."""
    if rel not in MEMBER_KEPT_SKILL_FILES or members_own_copy(root, rel, known, data) is not None:
        return None
    home = MEMBER_KEPT_HOMES.get(rel)
    if home:
        place = root / home
        try:
            if place.is_symlink() or exists(place):
                if place.is_symlink() or not place.is_file() or not blank_template(place.read_bytes(), data):
                    return None           # the member's own is already where the skill reads it (or can't be judged)
        except OSError:
            return None
    base = root / PREVIOUS_DIR
    try:
        if base.is_symlink():
            return None
        runs = sorted((p for p in base.iterdir() if p.is_dir() and not p.is_symlink()),
                      key=lambda p: _run_order(p.name), reverse=True)
    except OSError:
        return None
    inside = rel[len(KIT_SKILLS) + 1:] if rel.startswith(KIT_SKILLS + '/') else None
    spots = [rel.split('/')] + ([['skills'] + inside.split('/')] if inside else [])
    for run in runs:
        for parts in spots:
            try:
                path = _plain_file(run, parts)
                if path is None:
                    continue
                raw = path.read_bytes()
            except OSError:
                continue
            if (data is not None and raw == data) or hashlib.sha256(raw).hexdigest() in ((known or {}).get(rel) or ()):
                continue
            if not blank_template(raw, data):
                return (Path(PREVIOUS_DIR) / run.name).as_posix() + '/' + '/'.join(parts)
    return None


def skill_is_current(root, name, kit_files, known=None):
    """True when every file the kit ships in this skill is already in .claude/skills/<name>, byte for byte (the member's
    own copy of a blank template counts: it stays as it is)."""
    lead = '{}/{}/'.format(KIT_SKILLS, name)
    for rel, data in kit_files.items():
        if not rel.startswith(lead):
            continue
        if members_own_copy(root, rel, known, data) is not None:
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
    """Create a new file. Never overwrites: some synced folders refuse overwrites."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, 'xb') as handle:
        handle.write(data)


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
        if tree in SHIPPED_SKILL_TREES.get(name, ()) or tree in (current(name) if current else ()):
            return 'unchanged'
        if len(entries) == 1 and entries[0][0] == 'SKILL.md' and entries[0][1] in SHIPPED_SKILL_MD.get(name, ()):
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
    watch = plugin_names | set(SHIPPED_SKILL_TREES)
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
    if tier is None and has_start:
        if (folder / 'GUIDED_SETUP.py').is_file():
            tier = 'vip'
        elif (folder / 'GLS_GUIDED_SETUP.py').is_file():
            tier = 'gls-plus'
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


def legacy_refresh(root, pointer):
    """Older Core wrote the install record before the refresh, with no pending
    flag. Its last step rebuilds existing Go lists, which now identify their
    inputs. Only infer interrupted work where the kit can do that rebuild."""
    if (pointer.get('refresh_pending') or pointer.get('refresh_completed')
            or pointer.get('guidance_relative') != '.' or not as_dict(pointer.get('install_record')).get('path')):
        return None
    latest = root / 'outputs/go-lines/latest.json'
    if (not (root / 'Reports').is_dir() or not latest.is_file() or latest.is_symlink()
            or not (root / 'GO_LINES.py').is_file() or (root / 'GO_LINES.py').is_symlink()):
        return None
    saved = read_json(latest)
    if (not isinstance(saved, dict) or saved.get('go_inputs_sha256')
            or not _supports_flag(root, 'GO_LINES.py', 'go_inputs_sha256')):
        return None
    return dict(refresh_pending=True, refresh_step='legacy_upgrade',
                refresh_prerequisite='The saved Go list predates the kit refresh. Repeat the install with '
                'Install tools/install_kit.py from the new kit archive, even if the older plugin says it is current.')


def installed_kit(root):
    """What kit, if any, is already in the business folder."""
    pointer = as_dict(read_json(root / '.caiman' / 'active-guidance.json'))
    pointer.update(legacy_refresh(root, pointer) or {})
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
        tier = 'vip' if 'GUIDED_SETUP.py' in files else ('gls-plus' if 'GLS_GUIDED_SETUP.py' in files else None)
    if tier is None:
        raise KitSyncError("I couldn't tell which membership {} is for (VIP or GLS+). Use the kit zip from your "
                           "Caiman membership downloads.".format(path.name))
    skills = entitlements.get('skills')
    if not isinstance(skills, list):
        skills = [item.get('name') for item in parsed('CAPABILITY_INDEX.json').get('skills') or []
                  if isinstance(item, dict)]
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


ZIP_WHERE = 'on caimandata.ai: Get Caiman, then Advanced, then Download your kit'   # Caiman 0.3.38


def network_setting(host):
    """The Claude setting that lets a Claude session's own workspace reach host, by the names the app shows now
    (Caiman 0.3.48), then the older app's."""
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


def _hash_forms(text):
    forms = {text, text.lstrip('\n'), text.strip('\n') + '\n', text.strip()}
    return {sha256_bytes(form.encode('utf-8', 'surrogateescape')) for form in forms if form}


def without_old_kit_text(text, old_kit_hashes):
    """text without an unchanged older kit CLAUDE.md at its start or end, or None if there is none.

    Older kits installed CLAUDE.md as a whole kit file. A member who added notes to it
    kept the old kit rules too; the install record's checksum of that file tells the
    unchanged kit text apart from the member's own additions, which stay.
    """
    if not old_kit_hashes or not text.strip():
        return None
    cuts = sorted({0, len(text)} | {index + 1 for index, char in enumerate(text) if char == '\n'})
    for cut in cuts[1:]:
        if _hash_forms(text[:cut]) & old_kit_hashes:
            return text[cut:]
    for cut in cuts[:-1]:
        if _hash_forms(text[cut:]) & old_kit_hashes:
            return text[:cut]
    return None


def _known_claude_hashes(root, recorded=None):
    """All SHA-256 values of unchanged kit CLAUDE.md files known for this folder:
    install records, historical shipped kits, the current RELEASE_MANIFEST.json,
    and any archived RELEASE_MANIFEST.json in _previous-kit/."""
    if recorded is None:
        recorded = recorded_kit_files(root)
    hashes = set(recorded.get(CLAUDE_FILE) or ()) | set(SHIPPED_CLAUDE_MD)
    hashes |= set(manifest_kit_versions(root).get(CLAUDE_FILE) or ())
    prev_dir = root / PREVIOUS_DIR
    if prev_dir.is_dir() and not prev_dir.is_symlink():
        for path in sorted(prev_dir.glob('*/RELEASE_MANIFEST.json')):
            if not path.is_symlink():
                hashes |= set(manifest_kit_versions(path.parent).get(CLAUDE_FILE) or ())
    return hashes


def earlier_kit_text_left(root, recorded=None):
    """True when CLAUDE.md still holds an earlier kit's CLAUDE.md, unchanged, outside the Caiman section.

    An update by an older kit-sync can leave it there; the next install replaces it.
    """
    try:
        existing = (root / CLAUDE_FILE).read_bytes().decode('utf-8', 'surrogateescape')
    except OSError:
        return False
    spans = _spans(existing, START_RE, END_RE)
    if not spans:
        return False
    old_hashes = _known_claude_hashes(root, recorded)
    # Merging the Caiman section with itself changes nothing else, so only earlier kit text would go.
    _merged, how = merge_claude_md(existing, existing[spans[0][0]:spans[0][1]], old_hashes)
    return how.startswith('replaced the previous kit version')


def merge_claude_md(existing, kit_text, old_kit_hashes=()):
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

    def unchanged_old_kit(text):
        forms = {text, text.lstrip('\n'), text.strip('\n') + '\n', text.strip()}
        return any(sha256_bytes(form.encode('utf-8', 'surrogateescape')) in old_kit_hashes for form in forms if form)

    if not rest.strip() or (old_kit_hashes and unchanged_old_kit(rest)):
        # Nothing of the member's outside the Caiman section(s), or only an untouched older kit CLAUDE.md.
        merged = section + '\n'
        if merged == existing:
            return existing, 'unchanged'
        return merged, ('replaced the previous kit version' if rest.strip() else 'updated the Caiman section')
    member_text = without_old_kit_text(rest, set(old_kit_hashes))
    if member_text is not None:
        # An older kit CLAUDE.md with the member's notes added to it: the old kit rules are
        # replaced by the Caiman section, and the member's notes stay below it.
        member_text = member_text.strip('\n')
        merged = section + '\n' + ('\n' + member_text + '\n' if member_text.strip() else '')
        if merged == existing:
            return existing, 'unchanged'
        return merged, ('replaced the previous kit version; your own notes are kept below the Caiman section'
                        if member_text.strip() else 'replaced the previous kit version')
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


# ---------------------------------------------------------------- CLIENT_RULES.md: Caiman's rules block

def rules_line_key(line):
    """A rules line as it is compared with the earlier templates: trimmed, spaces collapsed, a spaced long dash read as ': '."""
    text = re.sub(r'\s+[\u2014\u2013]\s+', ': ', line.strip())
    return re.sub(r'\s+', ' ', text)


def shipped_rules_line(line):
    """True for a line an earlier kit's rules template copied into CLIENT_RULES.md, word for word."""
    key = rules_line_key(line)
    return bool(key) and sha256_bytes(key.encode('utf-8', 'surrogateescape')) in SHIPPED_RULES_LINES


def rules_block_of(text):
    """The first complete Caiman rules block in text (START to END), or None."""
    text = (text or '').replace('\r\n', '\n')
    spans = _spans(text, RULES_START_RE, RULES_END_RE)
    return text[spans[0][0]:spans[0][1]] if spans else None


def kit_rules_block(files):
    """Caiman's rules block from a kit (relative path -> bytes): its rules template's block, or None."""
    for rel in RULES_TEMPLATES:
        if rel in files:
            block = rules_block_of(files[rel].decode('utf-8', 'replace'))
            if block:
                return block
    return None


def folder_rules_block(root):
    """The block of the rules template the business folder's kit has now (before an install replaces it), or None."""
    for rel in RULES_TEMPLATES:
        path = root / rel
        try:
            if path.is_file() and not path.is_symlink():
                block = rules_block_of(path.read_bytes().decode('utf-8', 'replace'))
                if block:
                    return block
        except OSError:
            continue
    return None


def _block_key(block):
    return '\n'.join(line.strip() for line in (block or '').replace('\r\n', '\n').split('\n') if line.strip())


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


def _bold_lead(line):
    return bool(re.match(r'\s*(?:[-*]\s+|\d+\.\s+)?\*\*[^*]+\*\*', line))


def _carry_out(text, members):
    """text with the member's lines from inside the block after the member's own rules, under "## My rules and answers"
    (added at the end when the file has no such heading). A line already outside the block isn't added twice."""
    lines = text.split('\n')
    bounds = _spans(text, RULES_START_RE, RULES_END_RE)
    inside, offset = set(), 0
    for number, line in enumerate(lines):
        if any(start <= offset + len(line) and offset < end for start, end in bounds):
            inside.add(number)
        offset += len(line) + 1
    already = {line for number, line in enumerate(lines) if number not in inside}
    fresh = [line for line in members if line not in already]
    if not fresh:
        return text
    heading = next((number for number, line in enumerate(lines) if number not in inside
                    and rules_line_key(line).lower().startswith(MEMBER_RULES_HEADING.lower())), None)
    if heading is None:
        while lines and not lines[-1].strip():
            lines.pop()
        return '\n'.join(lines + ['', MEMBER_RULES_HEADING] + fresh + [''])
    end = next((number for number in range(heading + 1, len(lines))
                if number in inside or lines[number].startswith(('# ', '## '))), len(lines))
    last = max(number for number in range(heading, end) if lines[number].strip())
    return '\n'.join(lines[:last + 1] + fresh + lines[last + 1:])


def merge_client_rules(existing, block, known_blocks=()):
    """CLIENT_RULES.md with Caiman's rules block current: (new text, or None when nothing changes; what happened).

    A block found by its START and END lines is replaced whole with the kit's (known_blocks: the ones a kit shipped; a
    block that is none of them is named). A line inside it that is none of the lines Caiman ships there (the kit's block,
    known_blocks, SHIPPED_RULES_LINES) is the member's, an edited Caiman line too: it is kept, in its order, after the
    member's rules under "## My rules and answers", below the block. A file without a block gets it, and the lines
    earlier kits' rules templates copied in word for word are replaced by it: they are Caiman's, and the block has their
    current form. Lines under "## About this business" never move, and a comment that spans lines moves only as a whole.
    Every other line is the member's and stays exactly as it is, in its order. A byte order mark and Windows line endings
    stay as they were."""
    bom = existing.startswith('\ufeff')
    crlf = '\r\n' in existing
    text = (existing[1:] if bom else existing).replace('\r\n', '\n')
    block = block.replace('\r\n', '\n').strip('\n')
    info = {'how': 'unchanged', 'moved': [], 'block_changed_by_member': False, 'kept_from_block': [],
            'kept_from_block_names': []}

    def finish(merged):
        if merged == text:
            return None, info
        if not merged.endswith('\n'):
            merged += '\n'
        if crlf:
            merged = merged.replace('\n', '\r\n')
        return ('\ufeff' if bom else '') + merged, info

    spans = _spans(text, RULES_START_RE, RULES_END_RE)
    if spans:
        known = [item.replace('\r\n', '\n') for item in known_blocks if item]
        caiman = {rules_line_key(line) for item in [block] + known for line in item.split('\n')}
        leads = {rule_label(line).lower() for item in [block] + known for line in item.split('\n') if _bold_lead(line)}
        members = []
        for start, end in spans:
            for line in _block_inner(text[start:end]).split('\n'):
                key = rules_line_key(line)
                if key and key not in caiman and not shipped_rules_line(line):
                    members.append(line)
        members = list(dict.fromkeys(members))
        pieces, cursor = [], 0
        for index, (start, end) in enumerate(spans):
            pieces.append(text[cursor:start])
            if index == 0:
                pieces.append(block)
            elif text[end:end + 1] == '\n':
                end += 1                          # a second copy of the block goes with its line break
            cursor = end
        pieces.append(text[cursor:])
        merged = _carry_out(''.join(pieces), members) if members else ''.join(pieces)
        if merged != text:
            info['how'] = 'updated'
            current = text[spans[0][0]:spans[0][1]]
            info['block_changed_by_member'] = _block_key(current) not in (
                {_block_key(item) for item in known} | {_block_key(block)})
            info['kept_from_block'] = members
            info['kept_from_block_names'] = list(dict.fromkeys(
                'your wording of {}'.format(rule_label(line)) if _bold_lead(line) and rule_label(line).lower() in leads
                else rule_label(line) for line in members))
        return finish(merged)

    lines = text.split('\n')
    count = len(lines)
    comments = _comment_spans(lines)
    in_comment = [False] * count
    for first, last in comments.items():
        for k in range(first, last + 1):
            in_comment[k] = True
    moved = [False] * count
    comment = [False] * count
    in_about = False
    index = 0
    while index < count:
        line = lines[index]
        if index in comments:                     # a comment that spans lines moves only as a whole
            last = comments[index]
            if not in_about and all(shipped_rules_line(lines[k]) for k in range(index, last + 1)):
                for k in range(index, last + 1):
                    moved[k] = comment[k] = True
            index = last + 1
            continue
        if line.startswith(('# ', '## ')):
            in_about = rules_line_key(line).lower() == '## about this business'
        elif not in_about and line.strip() and not line.strip().startswith('#') and shipped_rules_line(line):
            moved[index] = True
        index += 1
    # A template heading moves with its section when everything under it moved (or nothing is under it).
    for index, line in enumerate(lines):
        if in_comment[index] or not line.startswith('## ') or not shipped_rules_line(line):
            continue
        end = next((k for k in range(index + 1, count) if not in_comment[k] and lines[k].startswith(('# ', '## '))),
                   count)
        if all(moved[k] or not lines[k].strip() for k in range(index + 1, end)):
            moved[index] = True
    info['how'] = 'added'
    info['moved'] = [lines[k] for k in range(count) if moved[k] and lines[k].strip()]
    # Lines that stay under an earlier template's own rule headings: they differ from every copy on file, so they count as
    # the member's (and win over the block). The summary names them, so the member can take out any that were Caiman's.
    section, kept = None, []
    for k, line in enumerate(lines):
        if in_comment[k]:
            continue
        if line.startswith(('# ', '## ')):
            section = line if line.startswith('## ') and shipped_rules_line(line) else None
        elif section and not moved[k] and line.strip() and not line.lstrip().startswith(('#', '<!--')):
            kept.append(rule_label(line))
    info['kept_under_template_headings'] = list(dict.fromkeys(kept))
    info['labels'] = list(dict.fromkeys(
        'the template note at the top' if comment[k] or lines[k].lstrip().startswith('<!--') else rule_label(lines[k])
        for k in range(count) if moved[k] and lines[k].strip() and not lines[k].startswith('#')))
    anchor = next((k for k in range(count) if moved[k] and not comment[k]), None)
    out, pending, after_block = [], False, False

    def put(line):
        nonlocal pending, after_block
        blank = not line.strip()
        if blank and pending and (not out or not out[-1].strip()):
            return                                # a blank line a removal left next to another
        if after_block and not blank:
            out.append('')
        if not blank:
            pending = False
        after_block = False
        out.append(line)

    for k, line in enumerate(lines):
        if moved[k]:
            if k == anchor:
                if out and out[-1].strip():
                    out.append('')
                out.extend(block.split('\n'))
                after_block = True
            pending = True
            continue
        put(line)
    if anchor is None:
        while out and not out[-1].strip():
            out.pop()
        out += ([''] if out else []) + block.split('\n') + ['']
    return finish('\n'.join(out))


def client_rules_plan(root, kit):
    """(new CLIENT_RULES.md bytes, what happened) when the kit's rules block changes the folder's CLIENT_RULES.md, else
    None. A folder without CLIENT_RULES.md gets none here: setup makes it from the kit's template, block included."""
    block = kit_rules_block(kit.files)
    path = root / RULES_FILE
    if not block or path.is_symlink() or not path.is_file():
        return None
    existing = path.read_bytes().decode('utf-8', 'surrogateescape')
    merged, info = merge_client_rules(existing, block, [folder_rules_block(root)])
    if merged is None:
        return None
    return merged.encode('utf-8', 'surrogateescape'), info


def rules_block_due(root):
    """True when CLIENT_RULES.md lacks the rules block of the kit in the folder, or has another version of it (an
    older kit-sync installed the kit, or the file was made before Caiman 0.3.28). The next install puts it right."""
    block = folder_rules_block(root)
    path = root / RULES_FILE
    try:
        if not block or path.is_symlink() or not path.is_file():
            return False
        current = rules_block_of(path.read_bytes().decode('utf-8', 'surrogateescape'))
    except OSError:
        return False
    return current is None or _block_key(current) != _block_key(block)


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
            rel = clean_rel(name)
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
        rel = clean_rel(name)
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
    """True for a file the July to September 2026 kits shipped that an update moves to _previous-kit when it's
    unchanged: one the kit no longer has, outside CLAUDE.md, the member's own places, .claude, the VIP Machine
    template (a machine may have been set up in place there), .gitignore and the retired kit parts (moved on
    their own)."""
    return not (rel in kit_paths or rel == CLAUDE_FILE or member_owned(rel) or in_claude(rel)
                or rel.startswith(MACHINE_TEMPLATE + '/') or rel.rsplit('/', 1)[-1] == '.gitignore'
                or any(rel == top or rel.startswith(top + '/') for top in RETIRED_TOP))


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
    """Unchanged files the July to September 2026 kits, or the Caiman 1.0.0 retired V1 scripts, left that the
    installed kit no longer has. An update by an older kit-sync or a kit unzipped by hand leaves them; the next
    install moves them to _previous-kit."""
    found = []
    for rel, digests in sorted(SHIPPED_EARLIER_FILES.items()):
        if not earlier_kit_candidate(rel, kit_paths):
            continue
        path = root / rel
        try:
            st = os.lstat(str(path))
            if not stat.S_ISLNK(st.st_mode) and stat.S_ISREG(st.st_mode) and sha256_file(path) in digests:
                found.append(rel)
        except OSError:
            pass
    return found


def known_kit_versions(root, recorded):
    """path -> SHA-256 values of the copies Caiman put at that path: install records, the files the
    installed kit lists (a skill the member copied in by hand, for example), plus the entry-point forwarders
    older installers wrote (.caiman/entrypoint-history). The July to September 2026 kits' files
    (SHIPPED_EARLIER_FILES) aren't here: those kits kept no records, so replaced_kind uses them on their own."""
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


def replaced_kind(rel, path, known):
    """Why the file at rel is being replaced: an older kit copy, one the member changed, or one with no record.

    An unchanged copy of a file the July to September 2026 kits shipped is an older kit copy too. Those kits
    kept no install records, so any other file at such a path has no record: it may be the member's own."""
    hashes = known.get(rel) or set()
    earlier = SHIPPED_EARLIER_FILES.get(rel, ())
    if not hashes and not earlier:
        return KIND_UNRECORDED
    try:
        digest = sha256_file(path)
    except OSError:
        return KIND_UNRECORDED
    if digest in hashes or digest in earlier:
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


def current_note(kit):
    return ('{}\n# Caiman kit in this folder\n\n'
            '{}, installed {}.\n\n'
            'Guide folder: . (this business folder)\n\n'
            'The kit files live directly in this business folder. Caiman work starts with the caiman skill, which '
            "runs CLIENT_START.py from this folder with the member's request.\n\n"
            'Kit updates never change your own files: your lines in CLIENT_RULES.md (an update replaces only its '
            "block of Caiman's rules), MEMORY.md, memory/, knowledge/, and your data, reports and outputs. Kit files "
            'that an update replaces are kept in {}/.\n'
            ).format(GENERATED_NOTE_MARKER, kit.label, dt.date.today().isoformat(), PREVIOUS_DIR).encode('utf-8')


def _ensure_current_note(root, kit, notes):
    """A retry can find a new install record but still have the previous kit's guide."""
    path = root / CURRENT_NOTE
    if path.is_symlink():
        notes.append('{} is a link, so I left it as it is.'.format(CURRENT_NOTE))
        return
    if path.is_file():
        text = path.read_text(encoding='utf-8', errors='replace')
        if not text.startswith(GENERATED_NOTE_MARKER):
            notes.append('{} has your own notes in it, so I left it as it is.'.format(CURRENT_NOTE))
            return
        if ('\n{}, installed '.format(kit.label) in text
                and '\nGuide folder: . (this business folder)\n' in text):
            return  # A repeat install should keep the original installation date.
    put_bookkeeping(path, current_note(kit), root / '.caiman' / 'history')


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


def install(folder, kit, plugin=None, tier=None, switch_tier=False, dry_run=False, source_label=None,
            max_seconds=60, *, started=None):
    """Budget the entire install. Never interrupt a paired move and replacement."""
    started = time.monotonic() if started is None else started
    if not math.isfinite(max_seconds) or max_seconds <= 0:
        raise KitSyncError('--max-seconds must be a positive number.')
    token = _INSTALL_DEADLINE.set(started + max_seconds - min(2., max_seconds * .05))
    try:
        result = _install(folder, kit, plugin, tier, switch_tier, dry_run, source_label)
        if result.get('refresh_pending'):
            result.update(status='partial', partial=True, elapsed_seconds=round(time.monotonic() - started, 2))
        return result
    finally:
        _INSTALL_DEADLINE.reset(token)


def _install(folder, kit, plugin, tier, switch_tier, dry_run, source_label):
    root = Path(folder).expanduser()
    if not root.is_dir():
        raise KitSyncError("I can't find the business folder {}. Check the path, or create the folder first "
                           "(with the member's OK on its name and place).".format(root))
    root = root.resolve()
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
    kept_own = []    # blank templates the member filled in where they lie (members_own_copy): left as they are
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
    locked = {name for name in closed if not skill_is_current(root, name, kit.files, known)}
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
    startup = {'CLIENT_START.py': 0, 'NEXT_STEP.py': 1}
    for rel in sorted(kit.files, key=lambda name: (startup.get(name, 2), name)):
        data = kit.files[rel]
        if rel == CLAUDE_FILE or (hidden and in_claude(rel)) or skill_of(rel) in locked:
            continue
        if member_owned(rel):
            skipped.append(rel)
            continue
        own = members_own_copy(root, rel, known, data)
        if own is not None:
            kept_own.append(rel)                      # Caiman 0.3.51: the member's own copy of a blank template stays
        if rel.startswith(moved_folders):
            # its folder moves aside first (step 0); the member's own copy goes back into the new one
            changes.append(('write', rel, data if own is None else own))
            counts['updated'] += 1
            counted[rel] = 'updated'
            continue
        if own is not None:
            counts['unchanged'] += 1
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
                    changes.append(('move', rel, replaced_kind(rel, target, known)))
                    changes.append(('write', rel, data))
                    counts['updated'] += 1
                    counted[rel] = 'updated'
        else:
            changes.append(('write', rel, data))
            counts['added'] += 1
            counted[rel] = 'added'

    # 2. Kit parts that are no longer shipped, older side-by-side kit copies, and old skill copies.
    retire = [rel for rel in RETIRED_TOP if rel not in kit.files and exists(root / rel)]
    retire_edited = []
    retire_added = []
    for top in retire:
        base = root / top
        inside = [base] if base.is_file() else sorted(p for p in base.rglob('*') if p.is_file() and not p.is_symlink())
        for path in inside:
            rel = path.relative_to(root).as_posix()
            if is_junk(rel):
                continue
            digests = set(recorded.get(rel) or ()) | set(SHIPPED_RETIRED_FILES.get(rel, ()))
            if not digests:
                retire_added.append(rel)
                continue
            try:
                if sha256_file(path) not in digests:
                    retire_edited.append(rel)
            except OSError:
                pass
    for rel, digests in sorted(recorded.items()):
        if (rel in kit.files or rel == CLAUDE_FILE or member_owned(rel) or (hidden and in_claude(rel))
                or skill_of(rel) in closed):
            continue
        if any(rel == top or rel.startswith(top + '/') for top in RETIRED_TOP):
            continue
        path = root / rel
        if path.is_file() and not path.is_symlink():
            retire.append(rel)
            try:
                if digests and sha256_file(path) not in digests:
                    retire_edited.append(rel)
            except OSError:
                pass
    # Files the July to September 2026 kits shipped, which kept no install records: an unchanged copy the new kit
    # no longer has is retired; a changed one stays where it is (earlier_kit_candidate says which places stay).
    retiring = set(retire)
    retire += [rel for rel in earlier_kit_leftovers(root, kit.files) if rel not in retiring]
    retiring = set(retire)
    # Fallback for kits unpacked by hand (no .caiman/kit-installations/) or prior upgrades that left unchanged
    # retired files on disk: retire byte-identical copies listed in RELEASE_MANIFEST.json / _previous-kit/.
    retire += [rel for rel in manifest_kit_leftovers(root, kit.files, include_current=True) if rel not in retiring]
    left_in_place = []
    retire += old_skills_folder(root, retire, kit.files, left_in_place)
    retire = whole_folders(root, retire, kit.files)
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
    if hidden:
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
    tier_state = []
    if current['present'] and current['tier'] and current['tier'] != kit.tier:
        tier_state = [rel for rel in TIER_STATE_FILES if (root / rel).is_file() and not (root / rel).is_symlink()]

    # 3. CLAUDE.md: replace only the Caiman section.
    claude_plan = None
    if CLAUDE_FILE in kit.files:
        target = root / CLAUDE_FILE
        existing = None
        if target.is_file():
            existing = target.read_bytes().decode('utf-8', 'surrogateescape')
        old_hashes = _known_claude_hashes(root, recorded)
        kit_text = kit.files[CLAUDE_FILE].decode('utf-8', 'replace')
        merged, how = merge_claude_md(existing, kit_text, old_hashes)
        if how != 'unchanged':
            claude_plan = (merged.encode('utf-8', 'surrogateescape'), how, existing is not None or exists(target))

    # 3b. CLIENT_RULES.md: replace only Caiman's rules block (added, in place of Caiman's copied lines, when the
    #     file has none). The member's own lines stay as they are.
    rules_plan = client_rules_plan(root, kit)

    # 4. Is there anything to do at all?
    plan_empty = (not changes and not retire and not move_side_copies and not copies['move'] and not folder_moves
                  and not tier_state and claude_plan is None and rules_plan is None)
    pointer = as_dict(read_json(root / '.caiman' / 'active-guidance.json'))
    same_version = (current['present'] and current['layout'] == 'in-folder' and current['tier'] == kit.tier
                    and current['version'] == kit.version)
    bookkeeping_ok = (pointer.get('guidance_relative') == '.' and pointer.get('refresh_step') != 'kit_files'
                      and (root / '.caiman' / 'workspace-id.json').is_file())
    # Caiman 0.3.51 (the second look): a member's own copy of a blank template that an earlier install moved aside
    own_aside = [{'file': rel, 'copy': found, 'save_as': MEMBER_KEPT_HOMES.get(rel)} for rel, found in
                 ((rel, members_own_aside(root, rel, known, kit.files.get(rel))) for rel in MEMBER_KEPT_SKILL_FILES
                  if rel in kit.files and rel not in kept_own) if found]
    result = {'folder': str(root), 'tier': kit.tier, 'version': kit.version, 'release': kit.release,
              'kit': kit.label, 'source': source_label or kit.source, 'dry_run': dry_run, 'counts': counts,
              'skipped_member_paths': skipped, 'members_own_kept': kept_own, 'members_own_aside': own_aside, 'notes': notes,
              'skill_copies_kept': copies['kept'],
              'left_in_place': left_in_place, 'skills_installed': skills_in_place(skill_dirs, blocked),
              'skills_folder': KIT_SKILLS, 'skills_blocked': blocked,
              'leftover_install_folders': leftover_install_folders(root)}
    if plan_empty and same_version and bookkeeping_ok:
        if not dry_run:
            restore_execute_bits(root, exec_fixes)
            _ensure_current_note(root, kit, notes)
        result.update(status='current', moved=[], claude_md='unchanged', previous_kit_folder=None, your_files=[],
                      retired_files_that_were_edited=[], client_rules=None)
        result['retired_routine_refs'] = audit_routine_skills(root)
        if not dry_run and (current.get('refresh_pending') or _needs_learning_refresh(root)):
            _finish_install_refresh(root, result, pointer, kit)
        else:
            _check_runtime(root, kit, dry_run, result, pointer)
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
        if not dry_run:
            _save_refresh_step(root, pointer, 'kit_files')
        for rel in retire:
            if not in_claude(rel):
                previous.move(rel, KIND_RETIRED_EDITED if rel in retire_edited else KIND_RETIRED)
        if move_side_copies:
            previous.move('.caiman/kit-versions', KIND_SIDE, 'kit-versions')
        for item in copies['move']:
            if not in_claude(item['path']):
                previous.move(item['path'], KIND_SKILLS, item['dest'])
        for rel in tier_state:
            previous.move(rel, KIND_TIER_STATE)
        for action, rel, payload in changes:
            if not in_claude(rel):
                apply(action, rel, payload)
                # Keep each move with its write. Check the budget after both
                # startup scripts so the old plan can't outrank a pending update.
                between_routes = rel == 'CLIENT_START.py' and 'NEXT_STEP.py' in counted
                if action == 'write' and not dry_run and not between_routes and not _remaining():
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
            data, rules_info = rules_plan
            if dry_run:
                previous.move(RULES_FILE, RULES_MOVED)
            else:
                replace_member_file(root, RULES_FILE, data, previous, RULES_MOVED)
            client_rules = {'how': rules_info['how'], 'moved_lines': rules_info['moved'],
                            'moved_names': rules_info.get('labels') or [],
                            'kept_under_template_headings': rules_info.get('kept_under_template_headings') or [],
                            'kept_from_block': rules_info.get('kept_from_block') or [],
                            'kept_from_block_names': rules_info.get('kept_from_block_names') or [],
                            'block_changed_by_member': rules_info['block_changed_by_member'],
                            'saved_at': previous.moved[-1]['moved_to']}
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
        if not dry_run:
            placed = set(written)
            own_kept = set(kept_own)
            verified_bytes = {r: kit.files[r] for r in verified_unchanged if r in kit.files}
            verified_bytes.update(written_payloads)
            record_rel = _record_install(root, kit, workspace_id, previous.relative, source_label,
                                         (lambda rel: rel in own_kept or (bool(blocked) and in_claude(rel)
                                                                          and rel not in placed)),
                                         left_for_member=bool(blocked) and blocked['why'] != 'locked',
                                         verified_bytes=verified_bytes)
            needs_refresh = (counts['updated'] > 0 or counts['added'] > 0 or pointer.get('refresh_pending') is True
                             or _needs_learning_refresh(root))
            pointer = {'schema': 'caiman.active-guidance.v1', 'tier': kit.tier,
                       'workspace_id': workspace_id, 'guidance_relative': '.',
                       'install_record': {'path': record_rel}}
            if needs_refresh:
                pointer['refresh_pending'] = True
            put_bookkeeping(root / '.caiman' / 'active-guidance.json', json_bytes(pointer),
                            root / '.caiman' / 'history')
            _ensure_current_note(root, kit, notes)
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
    result['your_files'] = personal_items(previous.moved, retire_edited, retire_added)
    result['retired_routine_refs'] = audit_routine_skills(root)
    if not dry_run and pointer.get('refresh_pending') is True:
        _finish_install_refresh(root, result, pointer, kit)
    else:
        _check_runtime(root, kit, dry_run, result, pointer)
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
    for rel in ('.caiman', '.caiman/history', '.caiman/active-guidance.json', 'Reports', 'outputs',
                'outputs/go-lines', 'outputs/go-lines/latest.json', 'Operating Framework',
                MACHINE_DIR, MACHINE_TEMPLATE, MACHINE_DIR + '/health', MACHINE_TEMPLATE + '/health'):
        if (root / rel).is_symlink():
            raise KitSyncError('Cannot refresh a linked workspace path: ' + rel)
    # GO_LINES writes the account day's copy as well as latest.json.
    for dated in (root / 'outputs/go-lines').glob('????-??-??.json'):
        if dated.is_symlink():
            raise KitSyncError('Cannot refresh a linked workspace path: ' + dated.relative_to(root).as_posix())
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
        _finish_install_refresh(root, result, pointer, kit)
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


def _check_runtime(root, kit, dry_run, result, pointer):
    result['vip_machine'] = vip_machine_step(root, kit, dry_run)
    if not dry_run and (result.get('vip_machine') or {}).get('status') == 'needs_attention':
        _save_refresh_step(root, pointer, 'vip_machine', result['vip_machine'].get('prerequisite'))
        result['refresh_pending'] = 'vip_machine'
        if result['vip_machine'].get('prerequisite'):
            result['prerequisite'] = result['vip_machine']['prerequisite']


def _finish_install_refresh(root, result, pointer, kit):
    """Advance the saved stage before each slow subprocess. A short retry must
    not keep paying for a completed fact sync or Daily Check preview."""
    steps = (
            ('vip_machine', lambda root: vip_machine_step(root, kit, False)),
            ('fact_store_synced', _refresh_fact_store_after_update),
            ('daily_check_reads_needed', _check_daily_check_reads_needed),
            ('what_works_refreshed', _refresh_what_works_after_update),
            ('go_lines_rebuilt', _refresh_go_lines_after_update))
    keys = [key for key, _ in steps]
    start = pointer.get('refresh_step')
    start = keys.index(start) if start in keys else 0
    if start > keys.index('what_works_refreshed') and _needs_learning_refresh(root):
        start = keys.index('what_works_refreshed')
    for key, refresh in steps[start:]:
        _save_refresh_step(root, pointer, key)
        if _remaining() < .05:
            result['refresh_pending'] = key
            return
        detail = refresh(root)
        if detail:
            result[key] = detail
            reason = detail.get('reason') or ''
            if (detail.get('status') in ('needs_attention', 'partial')
                    or reason in ('timed_out_or_error', 'refresh_failed', 'no_go_lines_built')
                    or reason.startswith('rc_')):
                result['refresh_pending'] = key
                if detail.get('prerequisite'):
                    result['prerequisite'] = detail['prerequisite']
                    _save_refresh_step(root, pointer, key, detail['prerequisite'])
                return
    _touch_machine_health_after_update(root)
    _save_refresh_step(root, pointer, None)
    # Only local installs place tools in the member folder. A mounted kit
    # has an empty file map and its hosted runner owns the rendered page.
    # Caiman V2 kits render outputs/v2/Caiman Dashboard V2.html via caiman_v2 run (skip legacy DASHBOARD.py).
    if (root / 'caiman_v2').is_dir():
        result['dashboard_refresh'] = dict(status='skipped', reason='caiman_v2_primary')
    elif 'CLIENT_CONTEXT.py' in kit.files and (root / 'outputs/dashboard').is_dir():
        script = root / 'CLIENT_CONTEXT.py'
        if script.is_file() and not script.is_symlink():
            try:
                spec = importlib.util.spec_from_file_location('_installed_client_context', script)
                context = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(context)
                if hasattr(context, 'refresh_member_dashboard'):
                    result['dashboard_refresh'] = context.refresh_member_dashboard(
                        root, force=True, max_seconds=_remaining())
            except (ImportError, OSError, SyntaxError, ValueError, TypeError, AttributeError):
                result['dashboard_refresh'] = dict(status='error', next_step=(
                    'Rebuild the Caiman V2 dashboard with python3 -m caiman_v2 run --brand-dir . --out-dir outputs/v2.'))


def _find_today_daily_check_plan(root, now_utc=None):
    """Caiman 0.5.7: return YYYY-MM-DD of today's Daily Check plan.json under Reports/daily-check/, or None."""
    dc_base = root / 'Reports' / 'daily-check'
    try:
        bst = os.lstat(str(dc_base))
    except OSError:
        return None
    if stat.S_ISLNK(bst.st_mode) or not stat.S_ISDIR(bst.st_mode):
        return None
    now = now_utc or dt.datetime.now(dt.timezone.utc)
    today_utc = now.date()
    today_local = dt.date.today() if now_utc is None else today_utc
    cutoff_day = min(today_utc, today_local) - dt.timedelta(days=1)
    recent_cutoff = now.timestamp() - 18 * 3600.0
    candidates = []
    try:
        with os.scandir(str(dc_base)) as it:
            entries = sorted((e for e in it if len(e.name) == 10), key=lambda e: e.name, reverse=True)
    except OSError:
        return None
    for entry in entries:
        name = entry.name
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', name):
            continue
        try:
            d = dt.date.fromisoformat(name)
        except ValueError:
            continue
        if d < cutoff_day:
            break
        try:
            if entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
                continue
            plan_p = Path(entry.path) / 'plan.json'
            pst = os.lstat(str(plan_p))
            if stat.S_ISLNK(pst.st_mode) or not stat.S_ISREG(pst.st_mode):
                continue
        except OSError:
            continue
        if d in (today_local, today_utc):
            return name
        if abs((d - today_local).days) <= 1 or abs((d - today_utc).days) <= 1:
            if pst.st_mtime >= recent_cutoff:
                candidates.append(name)
    return candidates[0] if candidates else None


def _check_daily_check_reads_needed(root, now_utc=None):
    """Caiman 0.5.7: after a real kit update, if today's Daily Check already has a plan.json,
    run a strictly read-only `DAILY_CHECK.py plan --dry-run` (bounded timeout) to surface any
    additional reads needed on the updated kit without touching Reports/ or failing the install."""
    dc_script = _refresh_script(root, 'DAILY_CHECK.py')
    if not dc_script.is_file() or dc_script.is_symlink():
        return None
    plan_day = _find_today_daily_check_plan(root, now_utc=now_utc)
    if not plan_day:
        return None
    try:
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONIOENCODING='utf-8',
                   _CAIMAN_FACT_CURRENT_ONLY='1')
        proc = subprocess.run(
            _refresh_command(dc_script) + ['plan', '--dry-run', '--project-root', str(root), '--date', plan_day],
            capture_output=True, text=True, env=env, cwd=str(root), timeout=_step_timeout(25),
        )
    except Exception:
        return None
    if proc.returncode != 0 or not proc.stdout:
        return None
    try:
        data = json.loads(proc.stdout)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    to_make = data.get('to_make')
    if not isinstance(to_make, int) or isinstance(to_make, bool) or to_make <= 0:
        return None
    reads = [r.get('read') for r in (data.get('reads_to_make') or []) if isinstance(r, dict) and r.get('read')]
    return {
        'date': plan_day,
        'count': to_make,
        'reads': reads,
    }


def _refresh_go_lines_after_update(root):
    """Rebuild legacy outputs/go-lines/latest.json only on pre-V2 kits lacking caiman_v2."""
    if (root / 'caiman_v2').is_dir() or (_MOUNTED_KIT.get() is not None and (_MOUNTED_KIT.get() / 'caiman_v2').is_dir()):
        return {'status': 'skipped', 'reason': 'caiman_v2_primary'}
    gl_script = _refresh_script(root, 'GO_LINES.py')
    if not gl_script.is_file() or gl_script.is_symlink():
        return None
    # Hosted restores omit empty directories. A saved list still needs the
    # mounted release's precheck even when Reports was not restored.
    reports = (root / 'Reports').is_dir()
    saved_list = (reports or _MOUNTED_KIT.get() is not None) and (root / 'outputs/go-lines/latest.json').is_file()
    has_reports = reports and (
        (root / 'Reports' / 'daily-check').is_dir()
        or (root / 'outputs' / 'stop-line-checks.jsonl').is_file()
        or (root / 'Reviews' / 'weekly').is_dir()
    )
    if not saved_list and not has_reports:
        return {'status': 'skipped', 'reason': 'no saved reports yet'}
    try:
        # Only this final child can rebuild while the pending marker still
        # holds recommendations for every external reader of this folder.
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONIOENCODING='utf-8',
                   _CAIMAN_FACT_CURRENT_ONLY='1', _CAIMAN_INSTALL_GO_LINES='1')
        proc = subprocess.run(
            _refresh_command(gl_script) + ['build', '--save', '--precheck', '--project-root', str(root)],
            capture_output=True, text=True, env=env, cwd=str(root), timeout=_step_timeout(),
        )
    except Exception:
        return {'status': 'skipped', 'reason': 'timed_out_or_error'}
    if proc.returncode < 0:
        return {'status': 'skipped', 'reason': 'timed_out_or_error'}
    try:
        data = json.loads(proc.stdout)
    except (TypeError, ValueError):
        data = {}
    if proc.returncode and 'Traceback (most recent call last)' in (proc.stderr or ''):
        # A crashed reader has no successful checkpoint. Repeating the same
        # command cannot repair a code error. Never expose a member traceback.
        return {'status': 'needs_attention', 'reason': 'refresh_failed',
                'prerequisite': 'The Go list could not be rebuilt. Keep the saved reports and pause approvals. '
                                'Have support check the Go list failure before resuming this install.'}
    if proc.returncode != 0 or not isinstance(data, dict) or data.get('status') != 'ok':
        # An unseeded daily plan can have no recommendations to rebuild. A
        # pending stop check or earlier saved advice must never pass as fresh.
        blocked = as_dict(data).get('stop_check') or as_dict(data).get('partial')
        if (blocked or (root / 'outputs/go-lines/latest.json').is_file()
                or (root / 'outputs/stop-line-checks.jsonl').is_file() or (root / 'Reviews/weekly').is_dir()):
            detail = {'status': 'partial', 'reason': 'no_go_lines_built'}
            if as_dict(data).get('next_step'):
                detail['prerequisite'] = data['next_step']
            return detail
        return {'status': 'skipped', 'reason': 'no saved recommendations yet'}
    return {
        'status': 'rebuilt',
        'count': data.get('count', 0),
        'held_count': data.get('held_count', 0),
        'latest': data.get('latest'),
    }


def _needs_learning_refresh(root):
    """Rebuild prior learning summaries before the first proposal uses them.
    Keep the rule version aligned with MEASURE_CHANGES.WHAT_WORKS_RULES_VERSION."""
    mc_script = _refresh_script(root, 'MEASURE_CHANGES.py')
    if not mc_script.is_file() or mc_script.is_symlink():
        return None
    ww_path = root / 'outputs' / 'what-works.json'
    needs_summary = False
    if ww_path.is_file() and not ww_path.is_symlink():
        try:
            ww = json.loads(ww_path.read_text(encoding='utf-8', errors='replace'))
            # A legacy worker can only write version 6. Requiring newer output
            # from it would repeat the migration on every install.
            target = 7 if _supports_flag(mc_script.parent, mc_script.name, 'WHAT_WORKS_RULES_VERSION = 7') else 6
            if isinstance(ww, dict) and int(ww.get('rules_version') or 0) < target and (
                    (ww.get('results') or 0) > 0 or ww.get('price_tests') or
                    (root / 'outputs' / 'change-reads.jsonl').is_file()):
                needs_summary = True
            elif (isinstance(ww, dict) and int(ww.get('rules_version') or 0) == target
                  and not ww.get('money_scope')):
                # The calculations did not change. Re-render older dollar summaries once,
                # but only if this installed script can write the scope marker.
                amounts = (ww.get('price_tests') or {}).get('profit_monthly_by_currency') or any(
                    group.get(field) for group in ww.get('groups') or [] if isinstance(group, dict)
                    for field in ('measured_monthly_by_currency', 'measured_profit_monthly_by_currency',
                                  'measured_sell_out_cash_monthly_by_currency'))
                needs_summary = bool(amounts) and _supports_flag(mc_script.parent, mc_script.name, 'PATTERN_MONEY_SCOPE')
        except Exception:
            pass
    return needs_summary


def _save_prior_outcomes(root):
    """Preserve the pre-migration derived rows once, even across interrupted retries."""
    previous = root / 'outputs' / 'outcomes.jsonl'
    if not previous.is_file():
        return None
    history = root / '.caiman' / 'history'
    if any(p.is_symlink() for p in (previous, previous.parent, history, history.parent)):
        raise OSError('Outcomes backup must stay in the business folder.')
    data = previous.read_bytes()
    fingerprint = sha256_bytes(data)
    backup = history / ('outcomes-before-rules-6-' + fingerprint + '.jsonl')
    if backup.is_symlink():
        raise OSError('Outcomes backup cannot be a link.')
    if not backup.exists() or sha256_file(backup) != fingerprint:
        backup = unique_path(backup)
        write_new(backup, data)
        if sha256_file(backup) != fingerprint:
            raise OSError('Could not verify previous outcomes.')
    return backup.relative_to(root).as_posix()


def _refresh_what_works_after_update(root):
    if not _needs_learning_refresh(root):
        return None
    mc_script = _refresh_script(root, 'MEASURE_CHANGES.py')
    try:
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONIOENCODING='utf-8',
                   _CAIMAN_FACT_CURRENT_ONLY='1')
        try:
            backup = _save_prior_outcomes(root)
        except OSError:
            return {'status': 'partial', 'reason': 'backup_failed',
                    'prerequisite': 'Check that the prior outcomes are readable and .caiman/history is writable.'}
        cmd = _refresh_command(mc_script) + ['summary', '--project-root', str(root)]
        if _supports_flag(mc_script.parent, mc_script.name, '--skip-due'):
            cmd.append('--skip-due')
        if _supports_flag(mc_script.parent, mc_script.name, '--max-seconds'):
            cmd.extend(['--max-seconds', _child_budget(_step_timeout())])
        proc = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=str(root), timeout=_step_timeout())
        if proc.returncode in (0, 1) and proc.stdout:
            data = json.loads(proc.stdout)
            if isinstance(data, dict) and ((proc.returncode == 0 and data.get('status') == 'ok') or (
                    data.get('status') == 'partial' and data.get('summary_refreshed') is True)):
                result = {'status': 'refreshed', 'results': data.get('results'), 'what_works': data.get('what_works')}
                if backup:
                    result['previous_outcomes'] = backup
                for key in ('due_check', 'resume_command', 'next_step'):
                    if key in data:
                        result[key] = data[key]
                return result
    except Exception:
        return {'status': 'skipped', 'reason': 'timed_out_or_error'}
    return {'status': 'skipped', 'reason': 'refresh_failed'}


def _damaged_store_help():
    if _MOUNTED_KIT.get():
        return 'Preserve the damaged fact store and saved reports. Have the hosted folder checked before retrying.'
    return ('Preserve the damaged fact store and saved reports. With the member’s approval, close all database '
            'users and pause folder sync. Only on the local computer, in the business folder, run '
            'python3 "Install tools/install_kit.py" recover-fact-store --folder . --offline '
            'and repeat the install after a successful rebuild. Never delete database files by hand.')


def _recovery_files(root):
    """Work only in an offline, unlinked local folder with an idle rollback database."""
    def stop(error):
        raise error

    for folder, dirs, files in os.walk(root, onerror=stop):
        for name in dirs + files:
            path = Path(folder) / name
            meta = path.lstat()
            if (stat.S_ISLNK(meta.st_mode) or getattr(meta, 'st_file_attributes', 0) & 0x400
                    or (stat.S_ISREG(meta.st_mode) and meta.st_nlink != 1)):
                raise KitSyncError('Recovery requires a local folder without linked files or directories.')
    if any((root / '.caiman/locks').glob('*.lock')) or any((root / name).exists() for name in (
            '.caiman-history-seed.lock', '.caiman/pull-reports.lock.json', '.caiman/plan/.writer.lock')):
        raise KitSyncError('A folder lock is present. Wait for the other work to finish.')
    db = root / '.caiman/v6/fact_store.sqlite'
    if not db.is_file() or not (root / 'Reports').is_dir() or not (root / 'FACT_ETL.py').is_file():
        raise KitSyncError('Recovery requires the installed kit, saved Reports and an existing fact store.')
    sides = []
    for path in db.parent.iterdir():
        if path.name.casefold().startswith(db.name + '-') or path.name.casefold() == '.caiman-journal-probe':
            if path.name not in (db.name + '-journal', '.caiman-journal-probe') or not path.is_file() or path.stat().st_size:
                raise KitSyncError('Keep the database and all sidecars together. A journal or other sidecar needs review.')
            sides.append(path)
        if path.name.casefold().endswith('.lock'):
            raise KitSyncError('A fact store lock is present. Wait for the other work to finish.')
    return db, sorted(sides)


def _store_schema(conn):
    conn.execute('PRAGMA trusted_schema=OFF')
    objects = set(conn.execute("SELECT type, name FROM sqlite_master WHERE name NOT GLOB 'sqlite_*'"))
    required = {'schema_meta', 'ingested_files', 'daily_orders_lines', 'finance_events'}
    if (not all(('table', name) in objects for name in required)
            or conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchall()
            != [('caiman.fact-store.v6.0',)]):
        raise KitSyncError('Unrecognized database. Keep it and its reports together for review.')
    return objects


def _check_recovered_history(old, new, schema):
    """Require the saved sources and the readable facts to survive a rebuild."""
    # The covering index can still identify every report even if a page
    # belonging to the actual file table is unreadable.
    paths = 'SELECT rel_path FROM ingested_files ORDER BY rel_path'
    before = {p for p, in old.execute(paths) if p.startswith('Reports/')}
    if not before or not before.issubset(p for p, in new.execute(paths)):
        raise KitSyncError('Missing saved reports. Keep the original database and restore the reports before retrying.')
    for kind, name in schema:
        if kind != 'table' or name in ('schema_meta', 'ingested_files', 'ingested_file_meta'):
            continue
        # Check counts on the data pages. An index may still contain the
        # old keys even if the table itself cannot be read.
        query = 'SELECT count(*) FROM "' + name.replace('"', '""') + '" NOT INDEXED'
        try:
            count = old.execute(query).fetchone()[0]
        except sqlite3.DatabaseError as exc:
            if getattr(exc, 'sqlite_errorcode', 0) & 255 != sqlite3.SQLITE_CORRUPT or not old.in_transaction:
                raise
            continue
        if count and new.execute(query).fetchone()[0] < count:
            raise KitSyncError('Rebuild lost saved rows in {}. Check for missing or truncated reports. '
                               'The original is still in place.'.format(name))


def recover_fact_store(folder):
    """Explicit offline recovery only. Never use this path during install or a hosted refresh."""
    root = Path(folder).expanduser().absolute()
    if (_MOUNTED_KIT.get() or root.is_symlink() or getattr(root, 'is_junction', lambda: False)()
            or os.environ.get('CAIMAN_FACT_STORE', '').strip().lower() not in ('', '1', 'true', 'yes', 'on')):
        raise KitSyncError('Recovery requires the local business folder and its default fact store.')
    root = root.resolve(strict=True)
    db, sides = _recovery_files(root)
    before = db.stat()
    try:
        # Keep this descriptor open until SQLite releases its lock. Closing a
        # second descriptor for the same inode can release POSIX process locks.
        with db.open('rb') as source:
            header = source.read(20)
            if not header.startswith(b'SQLite format 3\0') or header[18:20] != b'\1\1':
                raise KitSyncError('Unknown or WAL database. Keep the database and sidecars together for review.')
            with closing(sqlite3.connect(db.as_uri() + '?mode=rw', uri=True, timeout=0)) as old:
                old.execute('BEGIN EXCLUSIVE')
                schema = _store_schema(old)
                if old.execute('PRAGMA quick_check(1)').fetchall() == [('ok',)]:
                    raise KitSyncError('The database passes SQLite quick_check. No rebuild was made.')
                archive = Path(tempfile.mkdtemp(prefix='recovery-', dir=str(db.parent)))
                backup = archive / db.name
                source.seek(0)
                digest = hashlib.sha256()
                with backup.open('xb') as out:
                    for chunk in iter(lambda: source.read(1024 * 1024), b''):
                        digest.update(chunk)
                        out.write(chunk)
                    out.flush()
                    os.fsync(out.fileno())
                if sha256_file(backup) != digest.hexdigest():
                    raise KitSyncError('Could not verify the backup. The original is still in place.')
                for path in sides:
                    (archive / path.name).touch(exist_ok=False)  # confirmed empty above
                # Keep the ETL probe and journals separate from the originals.
                stage = archive / 'rebuild'
                stage.mkdir()
                candidate = stage / db.name
                cmd = _refresh_command(root / 'FACT_ETL.py') + ['sync', '--project-root', str(root), '--db', str(candidate)]
                proc = subprocess.run(cmd, cwd=str(root), capture_output=True, text=True,
                                      env=dict(os.environ, CAIMAN_FACT_STORE='0', PYTHONDONTWRITEBYTECODE='1'))
                data = as_dict(json.loads(proc.stdout or '{}'))
                if proc.returncode or data.get('status') != 'ok' or not data.get('files_ingested'):
                    raise KitSyncError('The saved reports did not rebuild successfully. The original is still in place.')
                if (_recovery_files(root) != (db, sides) or not candidate.is_file()
                        or list(stage.glob(db.name + '-*'))):
                    raise KitSyncError('The database files changed during recovery. Keep all files for review.')
                with closing(sqlite3.connect(candidate.as_uri() + '?mode=ro', uri=True, timeout=0)) as new:
                    if (not schema.issubset(_store_schema(new))
                            or new.execute('PRAGMA integrity_check').fetchall() != [('ok',)]
                            or not new.execute("SELECT 1 FROM ingested_files WHERE rel_path LIKE 'Reports/%'").fetchone()):
                        raise KitSyncError('The new fact store failed verification. The original is still in place.')
                    _check_recovered_history(old, new, schema)
                replacement = candidate.stat()
                if ((before.st_uid, before.st_gid, before.st_mode) !=
                        (replacement.st_uid, replacement.st_gid, replacement.st_mode)):
                    raise KitSyncError('The new file has different ownership or permissions. The original is still in place.')
                if sha256_file(backup) != digest.hexdigest():
                    raise KitSyncError('The saved backup changed during recovery. The original is still in place.')
                after = db.stat()
                if (not os.path.samestat(before, after) or before.st_size != after.st_size
                        or before.st_mtime_ns != after.st_mtime_ns or before.st_ctime_ns != after.st_ctime_ns
                        or not old.in_transaction):
                    raise KitSyncError('The original database changed during recovery. Keep all files for review.')
                # A filesystem that cannot atomically replace a locked file
                # must fail here. Never retry without the lock or unlink first.
                os.replace(candidate, db)
    except (sqlite3.Error, ValueError) as error:
        raise KitSyncError('Recovery stopped. Keep the database, sidecars and saved reports together. {}'.format(error))
    saved = archive.relative_to(root).as_posix()
    return {'status': 'rebuilt', 'backup': saved, 'files_ingested': data['files_ingested'],
            'message': 'Rebuilt the fact store from saved reports. Original files saved in {}. Repeat the install.'.format(saved)}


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
        proc = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=str(root), timeout=_step_timeout())
        if proc.returncode in (0, 1) and proc.stdout:
            data = json.loads(proc.stdout)
            if proc.returncode == 0 and isinstance(data, dict) and data.get('status') == 'ok':
                return {'status': 'synced', 'db_path': data.get('db_path', '.caiman/v6/fact_store.sqlite')}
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
                        'prerequisite': _damaged_store_help() if failure.get('reason') == 'database_needs_attention'
                        else failure['prerequisite']}
            # Earlier ETL versions returned only an error string.
            if re.search(r'malformed|corrupt|not a database', proc.stderr or '', re.I):
                return {'status': 'partial', 'reason': 'database_needs_attention',
                        'prerequisite': _damaged_store_help()}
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


def _touch_machine_health_after_update(root):
    """Caiman 0.5.9: refresh checked_at on VIP Machine/health/status.json (both layouts) after kit update."""
    now_iso = dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    for rel in (('VIP Machine', 'health', 'status.json'), ('Operating Framework', 'VIP Machine', 'health', 'status.json')):
        hp = root.joinpath(*rel)
        if not hp.is_file() or hp.is_symlink():
            continue
        try:
            data = json.loads(hp.read_text(encoding='utf-8', errors='replace'))
            if isinstance(data, dict) and (data.get('status') or data.get('overall_status')):
                data['checked_at'] = now_iso
                hp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        except Exception:
            pass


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


def personal_items(moved, retire_edited, retire_added=()):
    """Everything moved that can hold the member's own work, each with where it is now."""
    items = [{'path': item['path'], 'saved_at': item['moved_to'], 'why': item['kind']}
             for item in moved if item['kind'] in PERSONAL_KINDS]
    listed = {item['path'] for item in items}
    for rel in retire_edited:
        if rel not in listed:
            items.append({'path': rel, 'saved_at': saved_location(moved, rel), 'why': KIND_RETIRED_EDITED})
    for rel in retire_added:
        if rel not in listed:
            items.append({'path': rel, 'saved_at': saved_location(moved, rel), 'why': KIND_RETIRED_ADDED})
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


# ---------------------------------------------------------------- the VIP Machine

def routines_on(machine):
    """Names of the routines switched on in the VIP Machine's settings."""
    config = as_dict(read_json(machine / 'config' / 'brand.json'))
    tasks = as_dict(as_dict(config.get('schedule')).get('tasks'))
    return [label for key, label in ROUTINES if as_dict(tasks.get(key)).get('enabled') is True]


def machine_known(root, machine):
    """Caiman 0.3.41 (FLAGS P123): (placed, shipped), each relative path in the VIP Machine -> SHA-256 values, as
    RUNTIME_UPDATE.py reads them: placed, the copies Caiman put in this machine (its copy records, the VIP Machine's
    update plans); shipped, the template files the kits installed here shipped (install records, the installed kit's
    manifest and the earlier ones kept in _previous-kit/<date>/)."""
    known, shipped = {}, {}
    prefix = MACHINE_TEMPLATE + '/'
    previous = [manifest_kit_versions(path.parent) for path in sorted((root / PREVIOUS_DIR).glob('*/RELEASE_MANIFEST.json'))]
    for found in [recorded_kit_files(root), manifest_kit_versions(root)] + previous:
        for rel, hashes in found.items():
            if rel.startswith(prefix):
                shipped.setdefault(rel[len(prefix):], set()).update(hashes)
    folder = root / '.caiman' / 'materialization'
    for path in sorted(folder.glob('*.json')) if folder.is_dir() else []:
        record = as_dict(read_json(path))
        where = str(record.get('machine_root') or '').replace('\\', '/').rstrip('/')
        if where.rsplit('/', 1)[-1] != machine.name:
            continue
        for item in record.get('files') or []:
            if isinstance(item, dict) and isinstance(item.get('path'), str) and isinstance(item.get('sha256'), str):
                known.setdefault(item['path'].replace('\\', '/'), set()).add(item['sha256'].lower())
    backups = machine / '.caiman-runtime-updates'
    for path in sorted(backups.glob('*/plan.json')) if backups.is_dir() else []:
        plan = as_dict(read_json(path))
        lead = 'engine/' if plan.get('schema') == 'caiman.runtime-update-plan.v2' else ''
        for rel, value in as_dict(plan.get('after')).items():
            if isinstance(value, str):
                known.setdefault(lead + rel, set()).add(value.lower())
    return known, shipped


def machine_preview(machine, template, root=None):
    """How many of the VIP Machine's kit files differ from template (relative path -> bytes), read-only; with root, the
    ones changed by hand (patched: they match no copy Caiman put there or shipped; Caiman 0.3.41, FLAGS P123)."""
    differ = []
    for rel, data in sorted(template.items()):
        if is_junk(rel):
            continue
        target = machine / rel
        try:
            same = target.is_file() and target.stat().st_size == len(data) and target.read_bytes() == data
        except OSError:
            same = False
        if not same:
            differ.append(rel)
    out = {'files_differ': len(differ), 'examples': differ[:5], 'routines_on': routines_on(machine)}
    if root is not None and differ:
        new = {rel: hashlib.sha256(data).hexdigest() for rel, data in template.items()}
        patched = [rel for rel in machine_patched(root, machine, new) if rel in differ]
        if patched:
            out['patched'] = patched
    return out


def machine_patched(root, machine, new=None):
    """Caiman 0.3.41 (FLAGS P123): the VIP Machine's files changed by hand, sorted: each one that matches no version
    Caiman put there or shipped (machine_known) while there is evidence of a version it had: what Caiman put there, or
    what a kit shipped other than the one being installed (new: path -> its SHA-256), which never counts. [] when it
    can't be read."""
    try:
        placed, shipped = machine_known(root, machine)
        out = []
        for rel in sorted(set(placed) | set(shipped)):
            path = machine / rel
            if is_junk(rel) or not path.is_file() or path.is_symlink():
                continue
            digest = sha256_file(path)
            if digest in placed.get(rel, set()) | shipped.get(rel, set()):
                continue
            if placed.get(rel) or shipped.get(rel, set()) - {(new or {}).get(rel)}:
                out.append(rel)
        return out
    except OSError:
        return []


def folder_template(folder):
    """relative path -> bytes for the files of a machine template folder on disk."""
    files = {}
    try:
        fst = os.lstat(str(folder))
    except OSError:
        return files
    if not stat.S_ISLNK(fst.st_mode) and stat.S_ISDIR(fst.st_mode):
        stack = [('', str(folder))]
        while stack:
            rel_dir, cur = stack.pop()
            try:
                with os.scandir(cur) as it:
                    entries = list(it)
            except OSError:
                continue
            for entry in entries:
                rel = f'{rel_dir}/{entry.name}' if rel_dir else entry.name
                if entry.is_symlink() or is_junk(rel):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    stack.append((rel, entry.path))
                elif entry.is_file(follow_symlinks=False):
                    try:
                        with open(entry.path, 'rb') as fh:
                            files[rel] = fh.read()
                    except OSError:
                        continue
    return files


def machine_command(root):
    return 'python3 "{}" update --project-root "{}"'.format(_refresh_script(root, 'RUNTIME_UPDATE.py'), root)


def vip_machine_step(root, kit, dry_run):
    """After a VIP install, bring the business's VIP Machine up to the kit with RUNTIME_UPDATE.py update."""
    if kit.tier != 'vip':
        return None
    machine = root / MACHINE_DIR
    if machine.is_symlink():
        return None
    command = machine_command(root)
    if not (machine / 'engine' / 'vip_machine.py').is_file():
        if (machine / '.caiman-runtime-updates').is_dir() or (machine / 'config/brand.json').is_file():
            return {'status': 'needs_attention', 'command': command, 'member_summary': [],
                    'prerequisite': 'The existing VIP Machine is missing engine/vip_machine.py. '
                                    'Check its runtime backup before retrying the install.'}
        return None
    if dry_run:
        prefix = MACHINE_TEMPLATE + '/'
        template = {rel[len(prefix):]: data for rel, data in kit.files.items() if rel.startswith(prefix)}
        preview = machine_preview(machine, template, root)
        preview.update(status='planned', command=command)
        return preview
    version = parse_version(kit.core_version or kit.version or '')
    script = _refresh_script(root, 'RUNTIME_UPDATE.py')
    if version is None or version < (0, 3, 0) or not script.is_file():
        return None                       # kits before 0.3.0 update their machine with their own steps
    detail = ''
    data = None
    try:
        timeout = _step_timeout()
        proc = subprocess.run(_refresh_command(script) + ['update', '--project-root', str(root)],
                              capture_output=True, text=True, timeout=timeout, cwd=str(root),
                              env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1',
                                       _CAIMAN_INSTALL_RUNTIME_SECONDS=_child_budget(timeout)))
        out = (proc.stdout or '').strip()
        try:
            data = json.loads(out) if out else None
        except ValueError:
            data = None
        detail = ((proc.stderr or '').strip() or out)[-400:]
    except (OSError, subprocess.SubprocessError) as error:
        detail = str(error)
    if not isinstance(data, dict):
        return {'status': 'needs_attention', 'command': command, 'member_summary': [],
                'error': "The VIP Machine update didn't finish ({}).".format(detail or 'no result'),
                'next_step': 'Run the command below before any other VIP Machine work.'}
    runtime_status = data.get('status')
    status = {'UPDATED': 'updated', 'UP_TO_DATE': 'current', 'NO_MACHINE': 'none'}.get(runtime_status, 'needs_attention')
    return dict(data, status=status, runtime_status=runtime_status, command=command)


# ---------------------------------------------------------------- retired skills in approved routines (t1dhz6)

def _rel_path(root, path):
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except (OSError, ValueError):
        return str(path)


def _detect_folder_tier(root, machine=None):
    """Caiman 0.5.3 (t1dhz6): detect whether a business folder is 'vip' or 'gls-plus' so retired-skill
    replacements never recommend or write .claude/skills/vip-machine in a GLS+ folder."""
    root = Path(root).resolve()
    info = installed_kit(root)
    tier = norm_tier((info or {}).get('tier'))
    if tier:
        return tier
    for fname, keys in (('RELEASE_MANIFEST.json', ('kit', 'tier')),
                        ('ENTITLEMENTS.json', ('plan_tier', 'tier', 'plan'))):
        data = as_dict(read_json(root / fname))
        for k in keys:
            t = norm_tier(data.get(k))
            if t:
                return t
    has_vip = (
        machine is not None
        or (root / 'GUIDED_SETUP.py').is_file()
        or (root / '.claude' / 'skills' / 'vip-machine').is_dir()
        or (root / MACHINE_DIR).is_dir()
        or (root / 'VIP Machine').is_dir()
    )
    has_gls = (
        (root / 'GLS_GUIDED_SETUP.py').is_file()
        or (root / 'Manual Operating Framework').is_dir()
    )
    if has_gls and not has_vip:
        return 'gls-plus'
    if has_vip:
        return 'vip'
    return None


def _retired_skill_replacement(old_slug, tier=None):
    if tier == 'gls-plus' and old_slug in GLS_ONLY_RETIRED_OVERRIDES:
        return GLS_ONLY_RETIRED_OVERRIDES[old_slug]
    return RETIRED_SKILL_REPLACEMENTS[old_slug]


def _find_retired_skills_in_text(text, path_only=False):
    """Return [(retired_slug, matched_text)] for any retired V4 skill referenced in text."""
    if not isinstance(text, str) or not text.strip():
        return []
    found = {}
    for match in _RETIRED_SKILL_PATH_RE.finditer(text):
        tail = match.group(1).replace('\\', '/').rstrip('.,;:')
        slug = tail.split('/', 1)[0].lower()
        if slug in RETIRED_SKILL_REPLACEMENTS and slug not in found:
            found[slug] = match.group(0).strip().lstrip('("\'`')
    if path_only:
        return [(slug, found[slug]) for slug in sorted(found)]
    for match in _RETIRED_SKILL_PHRASE_RE.finditer(text):
        slug = (match.group(1) or match.group(2) or '').lower()
        if slug in RETIRED_SKILL_REPLACEMENTS and slug not in found:
            found[slug] = match.group(0).strip()
    for match in _RETIRED_BARE_SLUGS_RE.finditer(text):
        slug = match.group(1).lower()
        if slug in RETIRED_SKILL_REPLACEMENTS and slug not in found:
            found[slug] = match.group(1)
    return [(slug, found[slug]) for slug in sorted(found)]


def _resolve_routine_prompt(root, machine, raw_path):
    """Resolve a routine's prompt_file inside root (or machine), returning Path or None."""
    if not isinstance(raw_path, str) or not raw_path.strip():
        return None
    text = raw_path.strip()
    text = text.replace('{{CLIENT_PROJECT_ROOT}}', str(root))
    if machine is not None:
        text = text.replace('{{MACHINE_ROOT}}', str(machine))
    if '{{' in text or '}}' in text:
        return None
    normalized = text.replace('\\', '/')
    root_resolved = Path(root).resolve()
    candidates = []
    candidate = Path(normalized)
    if candidate.is_absolute():
        candidates.append(candidate)
    else:
        candidates.append(root_resolved / normalized)
        if machine is not None:
            candidates.append(Path(machine).resolve() / normalized)
    for path in candidates:
        try:
            resolved = path.resolve()
            resolved.relative_to(root_resolved)
        except (OSError, ValueError):
            continue
        if resolved.is_file() and not resolved.is_symlink():
            try:
                if resolved.stat().st_size <= MAX_ROUTINE_BYTES:
                    return resolved
            except OSError:
                continue
    return None


def _retired_ref_entry(routine_id, routine_name, source_rel, file_rel, where, old_slug, matched, tier=None):
    repl = _retired_skill_replacement(old_slug, tier=tier)
    repl_path = ('.claude/skills/' + repl) if repl not in PLUGIN_OWN_SKILLS else ('plugin skill ' + repl)
    repl_display = repl_path if repl not in PLUGIN_OWN_SKILLS else ('the {} plugin skill'.format(repl))
    return {
        'code': 'retired_skill_in_routine',
        'routine': routine_id,
        'routine_name': routine_name,
        'source_file': source_rel,
        'file': file_rel,
        'where': where,
        'retired_skill': old_slug,
        'retired_path': '.claude/skills/' + old_slug,
        'replacement_skill': repl,
        'replacement_path': repl_path,
        'matched': matched,
        'message': (
            'Routine "{}" ({}, {}) references retired skill "{}" (.claude/skills/{}); '
            'update it to {} (V5 skill "{}").'
        ).format(routine_name, file_rel, where, old_slug, old_slug, repl_display, repl),
    }


def audit_routine_skills(root, machine=None):
    """Caiman 0.5.3 (t1dhz6): scan SCHEDULE_PLAN.json, outputs/schedule/*.json, and custom prompt_files
    referenced by approved/active routines for any retired V4 .claude/skills/* references. Read-only."""
    root = Path(root).resolve()
    if machine is None and (root / MACHINE_DIR).is_dir() and not (root / MACHINE_DIR).is_symlink():
        machine = root / MACHINE_DIR
    tier = _detect_folder_tier(root, machine=machine)
    places = []
    seen_paths = set()

    def _add_place(path):
        try:
            key = str(path.resolve())
        except OSError:
            key = str(path)
        if key not in seen_paths and path.is_file():
            seen_paths.add(key)
            places.append(path)

    _add_place(root / 'SCHEDULE_PLAN.json')
    schedule_dirs = [root / 'outputs' / 'schedule']
    if machine is not None:
        schedule_dirs.append(Path(machine) / 'outputs' / 'schedule')
    for folder in schedule_dirs:
        if folder.is_dir() and not folder.is_symlink():
            for path in sorted(folder.glob('*.json')):
                _add_place(path)

    findings = []
    seen_keys = set()

    def _record(routine_id, routine_name, source_rel, file_rel, where, old_slug, matched):
        dedup = (routine_id, file_rel, where, old_slug)
        if dedup in seen_keys:
            return
        seen_keys.add(dedup)
        findings.append(_retired_ref_entry(routine_id, routine_name, source_rel, file_rel, where, old_slug, matched, tier=tier))

    def _scan_text(routine_id, routine_name, source_rel, file_rel, where, text, path_only=False):
        for old_slug, matched in _find_retired_skills_in_text(text, path_only=path_only):
            _record(routine_id, routine_name, source_rel, file_rel, where, old_slug, matched)

    def _scan_skill_field(routine_id, routine_name, source_rel, where, value):
        items = [value] if isinstance(value, str) else (list(value) if isinstance(value, list) else [])
        for entry in items:
            if not isinstance(entry, str):
                continue
            clean = entry.strip().replace('\\', '/')
            low = clean.lower()
            if low in RETIRED_SKILL_REPLACEMENTS:
                _record(routine_id, routine_name, source_rel, source_rel, where, low, clean)
            else:
                _scan_text(routine_id, routine_name, source_rel, source_rel, where, entry)

    for path in places:
        plan = read_json(path)
        if not isinstance(plan, dict):
            continue
        source_rel = _rel_path(root, path)
        in_schedule_dir = path.parent.name == 'schedule' and path.parent.parent.name == 'outputs'
        approved = plan.get('member_approved') is True or plan.get('client_approved') is True
        installed = plan.get('installed') is True
        if isinstance(plan.get('routines'), list):
            items = [item for item in plan['routines'] if isinstance(item, dict)]
        elif in_schedule_dir and any(k in plan for k in ('prompt_file', 'scheduled_task', 'runs', 'prompt', 'skill', 'skills')):
            items = [plan]
        else:
            continue
        for item in items:
            st = item.get('scheduled_task') if isinstance(item.get('scheduled_task'), dict) else {}
            has_task = (
                item.get('installed') is True
                or any(item.get(key) for key in TASK_ID_KEYS)
                or any(st.get(key) for key in ('id',) + TASK_ID_KEYS)
            )
            enabled = item.get('enabled')
            if enabled is False and not has_task:
                continue
            active = (
                enabled is True
                or has_task
                or (enabled is None and (approved or installed or in_schedule_dir))
            )
            if not active:
                continue
            routine_id = str(item.get('id') or item.get('machine_task') or path.stem)
            routine_name = str(item.get('name') or ROUTINE_LABELS.get(routine_id) or routine_id)
            for field in ('prompt_file', 'runs', 'prompt', 'command', 'what_it_does'):
                if isinstance(item.get(field), str):
                    _scan_text(routine_id, routine_name, source_rel, source_rel, field, item[field],
                               path_only=(field == 'prompt_file'))
            for field in ('skill', 'skills', 'retained_skill_name', 'skill_name'):
                if field in item:
                    _scan_skill_field(routine_id, routine_name, source_rel, field, item.get(field))
            for field in ('runs', 'prompt', 'command', 'prompt_file', 'name'):
                if isinstance(st.get(field), str):
                    _scan_text(routine_id, routine_name, source_rel, source_rel, 'scheduled_task.' + field, st[field],
                               path_only=(field == 'prompt_file'))
            for field in ('skill', 'skills', 'retained_skill_name', 'skill_name'):
                if field in st:
                    _scan_skill_field(routine_id, routine_name, source_rel, 'scheduled_task.' + field, st.get(field))
            for raw_prompt in (item.get('prompt_file'), st.get('prompt_file')):
                resolved = _resolve_routine_prompt(root, machine, raw_prompt)
                if resolved is None:
                    continue
                try:
                    prompt_text = resolved.read_text(encoding='utf-8', errors='replace')
                except OSError:
                    continue
                prompt_rel = _rel_path(root, resolved)
                _scan_text(routine_id, routine_name, source_rel, prompt_rel, 'prompt_file_content', prompt_text)
    return findings


def retired_routine_lines(refs):
    """Plain-English warning lines for retired skill references in approved routines."""
    if not refs:
        return []
    lines = [ref['message'] for ref in refs]
    lines.append(
        'Your schedule files were left as they are (nothing was changed or deleted). Update those routines with '
        'your assistant, or run kit_sync.py remap-routines --folder "<business folder>" after you agree.'
    )
    return lines


def _remap_text_skills(text, slugs, tier=None, path_only=False):
    """Safely remap unambiguous V4 kit skill references to V5 kit skills inside text; leaves plugin-only
    replacements (caiman/kit-sync) unchanged so no nonexistent .claude/skills/<plugin> path is written.
    When path_only=True (for prompt_file/path-like JSON fields), ONLY rewrites .claude/skills/<old_slug> and
    .agents/skills/<old_slug> prefixes so local file paths like outputs/schedule/weekly-amazon-audit.md stay intact."""
    updated = text
    changed = []
    for old_slug in sorted(slugs, key=len, reverse=True):
        if old_slug not in RETIRED_SKILL_REPLACEMENTS:
            continue
        repl = _retired_skill_replacement(old_slug, tier=tier)
        if not repl or repl in PLUGIN_OWN_SKILLS:
            continue
        # 1. Always replace .claude/skills/<old_slug> (and .agents/skills/<old_slug>)
        path_pat = re.compile(
            r'((?:\.claude|\.agents)[/\\]skills[/\\])' + re.escape(old_slug) + r'(?=(?:[/\\]|$|\s|["\'`),;:]))',
            re.I,
        )
        new_text, count = path_pat.subn(r'\g<1>' + repl, updated)
        if count:
            updated = new_text
            changed.append((old_slug, repl))
        if path_only:
            continue
        # 2. For non-generic slugs (never bare 'schedule' or ambiguous 'skills/schedule'), safely remap skills/<slug> and bare/phrase forms
        if old_slug not in RETIRED_SKILL_PATH_ONLY:
            rel_pat = re.compile(
                r'((?:^|[\s"\'`(])skills[/\\])' + re.escape(old_slug) + r'(?=(?:[/\\]|$|\s|["\'`),;:]))',
                re.I,
            )
            new_text, count = rel_pat.subn(r'\g<1>' + repl, updated)
            if count:
                updated = new_text
                if (old_slug, repl) not in changed:
                    changed.append((old_slug, repl))
            bare_pat = re.compile(r'(?<![A-Za-z0-9_-])' + re.escape(old_slug) + r'(?![A-Za-z0-9_-])', re.I)
            new_text, count = bare_pat.subn(repl, updated)
            if count:
                updated = new_text
                if (old_slug, repl) not in changed:
                    changed.append((old_slug, repl))
    return updated, changed


def remap_retired_routines(folder, dry_run=False):
    """Explicit opt-in remap of retired V4 skills in approved member routine files (only after member agrees).
    Backs up every changed file to _previous-kit/<date>/ before writing UTF-8."""
    root = Path(folder).expanduser()
    if not root.is_dir():
        raise KitSyncError("I can't find the business folder {}. Check the path.".format(root))
    root = root.resolve()
    tier = _detect_folder_tier(root)
    refs = audit_routine_skills(root)
    if not refs:
        return {'folder': str(root), 'status': 'current', 'remapped': [], 'manual_review': [],
                'retired_routine_refs': [], 'previous_kit_folder': None,
                'message': 'No approved routines reference retired V4 skills. Nothing was changed.'}
    by_file = {}
    refs_by_file = {}
    manual = []
    manual_seen = set()

    def _add_manual(ref):
        key = (ref.get('routine'), ref.get('file'), ref.get('where'), ref.get('retired_skill'))
        if key not in manual_seen:
            manual_seen.add(key)
            manual.append(ref)

    for ref in refs:
        if ref['replacement_skill'] in PLUGIN_OWN_SKILLS:
            _add_manual(ref)
        else:
            by_file.setdefault(ref['file'], set()).add(ref['retired_skill'])
            refs_by_file.setdefault(ref['file'], []).append(ref)
    previous = PreviousKit(root, dry_run)
    remapped = []
    for rel, slugs in sorted(by_file.items()):
        target = root / rel
        if not target.is_file() or target.is_symlink():
            for ref in refs_by_file.get(rel, ()):
                _add_manual(ref)
            continue
        raw = target.read_text(encoding='utf-8', errors='replace')
        if target.suffix.lower() == '.json':
            try:
                doc = json.loads(raw)
            except ValueError:
                for ref in refs_by_file.get(rel, ()):
                    _add_manual(ref)
                continue
            changes_here = []

            def _walk(node, key=None):
                k_low = str(key).lower() if key is not None else ''
                if k_low in _ROUTINE_NON_SKILL_KEYS:
                    return node
                if isinstance(node, str):
                    if k_low in _ROUTINE_EXPLICIT_SKILL_KEYS:
                        low = node.strip().lower()
                        if low in slugs:
                            repl = _retired_skill_replacement(low, tier=tier)
                            if repl not in PLUGIN_OWN_SKILLS:
                                changes_here.append((low, repl))
                                return repl
                        new_s, ch = _remap_text_skills(node, slugs, tier=tier, path_only=False)
                        changes_here.extend(ch)
                        return new_s
                    if k_low in _ROUTINE_PATH_KEYS:
                        new_s, ch = _remap_text_skills(node, slugs, tier=tier, path_only=True)
                        changes_here.extend(ch)
                        return new_s
                    new_s, ch = _remap_text_skills(node, slugs, tier=tier, path_only=False)
                    changes_here.extend(ch)
                    return new_s
                if isinstance(node, list):
                    return [_walk(x, key=key) for x in node]
                if isinstance(node, dict):
                    return {k: _walk(v, key=k) for k, v in node.items()}
                return node

            new_doc = _walk(doc)
            if not changes_here or new_doc == doc:
                for ref in refs_by_file.get(rel, ()):
                    _add_manual(ref)
                continue
            new_bytes = (json.dumps(new_doc, indent=2, ensure_ascii=False) + '\n').encode('utf-8')
            dedup_changes = sorted(set(changes_here))
            changed_slugs = {a for a, _b in dedup_changes}
            for ref in refs_by_file.get(rel, ()):
                if ref['retired_skill'] not in changed_slugs:
                    _add_manual(ref)
        else:
            new_text, dedup_changes = _remap_text_skills(raw, slugs, tier=tier, path_only=False)
            if not dedup_changes or new_text == raw:
                for ref in refs_by_file.get(rel, ()):
                    _add_manual(ref)
                continue
            new_bytes = new_text.encode('utf-8')
            remaining_slugs = {slug for slug, _m in _find_retired_skills_in_text(new_text)}
            for ref in refs_by_file.get(rel, ()):
                if ref['retired_skill'] in remaining_slugs:
                    _add_manual(ref)
        if dry_run:
            previous.move(rel, KIND_ROUTINE_REMAP)
        else:
            replace_member_file(root, rel, new_bytes, previous, KIND_ROUTINE_REMAP)
        remapped.append({'file': rel, 'changes': [{'from': a, 'to': b} for a, b in dedup_changes],
                         'saved_at': previous.moved[-1]['moved_to'] if previous.moved else None})
    remaining_refs = audit_routine_skills(root) if not dry_run else refs
    if not dry_run:
        for ref in remaining_refs:
            _add_manual(ref)
    lines = []
    if remapped:
        verb = 'Would update' if dry_run else 'Updated'
        lines.append('{} {} routine file(s) (originals kept in {}/):'.format(
            verb, len(remapped), previous.relative or PREVIOUS_DIR))
        for item in remapped:
            pairs = ', '.join('{} -> {}'.format(c['from'], c['to']) for c in item['changes'])
            lines.append('- {}: {}'.format(item['file'], pairs))
    if manual:
        lines.append('Needs manual update (plugin skill replacement or ambiguous reference left untouched):')
        for ref in manual:
            lines.append('- ' + ref['message'])
    if not lines:
        lines.append('No automatic routine remaps applied.')
    if dry_run:
        status = 'planned' if remapped else ('manual_review' if manual else 'current')
    else:
        if remapped and not manual:
            status = 'remapped'
        elif remapped and manual:
            status = 'partial'
        elif manual:
            status = 'manual_review'
        else:
            status = 'current'
    return {'folder': str(root), 'status': status,
            'remapped': remapped, 'manual_review': manual,
            'retired_routine_refs': remaining_refs,
            'previous_kit_folder': previous.relative, 'message': '\n'.join(lines)}


# ---------------------------------------------------------------- the summary

def _personal_line(item, dry_run, blocked_skills=()):
    path, saved, why = item['path'], item['saved_at'] or PREVIOUS_DIR + '/', item['why']
    verb = 'would be saved' if dry_run else 'is saved'
    if why == KIND_EDITED and path.startswith(KIT_SKILLS + '/') and path.count('/') >= 3:
        name = path.split('/')[2]
        return ('You had changed {} in the {} skill; your version {} at {}. To keep a change for good, put it in '
                "CLIENT_RULES.md, outside Caiman's rules block, where updates leave it.".format(path, name, verb, saved))
    if why == KIND_EDITED:
        return 'You had changed {}; your version {} at {}.'.format(path, verb, saved)
    if why == KIND_RETIRED_EDITED:
        return 'You had changed {}, which the kit no longer includes; your version {} at {}.'.format(path, verb, saved)
    if why == KIND_SKILL_CHANGED:
        name = path.rsplit('/', 1)[-1]
        placed = ("The kit's current {} skill is installed in its place.".format(name) if name not in blocked_skills
                  else "The kit's {} skill isn't fully in its place yet (see Skills above).".format(name))
        return ("{} differs from every copy of the {} skill Caiman shipped, so it may have your changes; it {} at {}. "
                "{} To keep a change for good, put it in CLIENT_RULES.md, outside Caiman's rules block, where updates "
                'leave it.'.format(
                    path, name, verb, saved, placed))
    if why == KIND_RETIRED_ADDED:
        where = 'the folder it was in' if '/' in path else 'a file by that name'
        return ("{} isn't a file Caiman installed, and the kit no longer includes {}; it {} at "
                '{}.'.format(path, where, verb, saved))
    if why == KIND_TIER_STATE:
        return ("{} held the first-week progress for the other membership, which this kit's guide can't read; it {} "
                'at {}. The new guide starts its own.'.format(path, verb, saved))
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


def patched_lines(machine):
    """Caiman 0.3.41 (FLAGS P123): each VIP Machine file changed by hand, named before an install replaces it."""
    return ['VIP Machine/{} has a change made by hand (it matches no version Caiman put there). The install replaces it with '
            "the new kit's version, which carries that release's fixes to it, and keeps your copy in the VIP Machine's update "
            'backup; the summary after it names the fixes.'.format(rel) for rel in (machine or {}).get('patched') or []]


def _machine_lines(machine, dry_run):
    if not machine or machine.get('status') == 'none':
        return []
    if dry_run or machine.get('status') == 'planned':
        lines = []
        if machine.get('files_differ'):
            lines.append('- VIP Machine: {} of its code, guide and template files differ from this kit. The install '
                         'would update them with the kit\'s RUNTIME_UPDATE.py, keeping each replaced file in a '
                         'backup.'.format(machine['files_differ']))
        lines += ['- ' + line for line in patched_lines(machine)]
        if machine.get('routines_on'):
            lines.append('- Routines switched on in the VIP Machine settings: {}. The install keeps a routine on only '
                         'when a schedule you approved shows it, and switches the others off.'.format(
                             names_in_words(machine['routines_on'])))
        return lines
    if machine.get('status') == 'needs_attention':
        return ['- VIP Machine: not updated yet. {}'.format(machine.get('error') or 'The update did not finish.')]
    return ['- VIP Machine: ' + line for line in machine.get('member_summary') or []]


# What an earlier install left in the business folder (Caiman 0.3.38: a member's session unpacked the kit into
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
    dashboard = result.get('dashboard_refresh') or {}
    if dashboard.get('status') == 'built':
        lines.append('- Updated the saved dashboard at ' + dashboard['path'])
    if dashboard.get('next_step'):
        lines.append('- ' + dashboard['next_step'])
        if dashboard.get('resume_command'):
            lines.append(dashboard['resume_command'])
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
    added_in_retired = [item for item in result.get('your_files') or [] if item['why'] == KIND_RETIRED_ADDED]
    shown_items = [item for item in result.get('your_files') or []
                   if not (item['why'] == KIND_UNRECORDED and len(unrecorded) > 8)
                   and not (item['why'] == KIND_RETIRED_ADDED and len(added_in_retired) > 8)]
    for item in shown_items:
        lines.append('- ' + _personal_line(item, dry_run, (result.get('skills_blocked') or {}).get('skills') or ()))
    if len(added_in_retired) > 8:
        lines.append("- {} files that Caiman didn't install were inside kit parts the kit no longer includes: {}. "
                     'They {} in {}/.'.format(len(added_in_retired), listing([item['path'] for item in added_in_retired]),
                                              'would be saved' if dry_run else 'are saved', where))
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
    lines += _machine_lines(result.get('vip_machine'), dry_run)
    retired_refs = result.get('retired_routine_refs') or []
    if retired_refs:
        existing_lines = set(lines)
        for line in retired_routine_lines(retired_refs):
            if ('- VIP Machine: ' + line) not in existing_lines and ('- ' + line) not in existing_lines:
                lines.append('- Warning (retired skill in routine): ' + line)
    if result.get('claude_md', 'unchanged') != 'unchanged':
        saved = next((item['moved_to'] for item in result.get('moved') or [] if item['kind'] == CLAUDE_MOVED), None)
        lines.append('- CLAUDE.md: {}.{}'.format(result['claude_md'], ' The previous version {} kept at {}.'.format(
            'would be' if dry_run else 'is', saved) if saved else ''))
    if result.get('client_rules'):
        lines += ['- ' + line for line in _rules_lines(result['client_rules'], dry_run)]
    if result.get('skipped_member_paths'):
        lines.append("- Left alone (these belong to the member, not the kit): " + listing(result['skipped_member_paths'], 10))
    if result.get('members_own_kept'):
        # Caiman 0.3.51: the member's brand saved in the brand-kit skill's own BRAND.md
        lines.append("- Left as it is: {} holds the member's own brand, so the kit's blank template {} put over it. The "
                     "brand-kit skill reads BRAND.md in the business folder: save a copy of it there, where no change to "
                     "the skill's folder can reach it.".format(listing(result['members_own_kept'], 3),
                                                              "wouldn't be" if dry_run else "wasn't"))
    for item in result.get('members_own_aside') or []:
        # Caiman 0.3.51 (the second look): an earlier install put the blank template over the member's brand
        # (the one more check: said only while the business folder has no version of its own, so nothing is written over)
        lines.append("- The member's own brand is in {}: an earlier install put the kit's blank template over it and kept "
                     "theirs there. The business folder has no {} of its own, so save that copy there as {}, where the "
                     "brand-kit skill reads it, and the skill doesn't ask for the brand again.".format(
                         item['copy'], item.get('save_as') or 'BRAND.md', item.get('save_as') or 'BRAND.md'))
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
        machine = result.get('vip_machine') or {}
        if machine.get('status') == 'needs_attention':
            lines.append('Next: update the VIP Machine before any other VIP Machine work: ' + machine['command'])
        elif blocked and blocked['skills']:
            lines.append("Next: give the member the skills step above, then carry on with the member's request "
                         "(CLIENT_START.py) or run Caiman V2 (`python3 -m caiman_v2 run --brand-dir . --out-dir outputs/v2`).")
        else:
            lines.append("Next: carry on with the member's request (CLIENT_START.py) or run Caiman V2 "
                         "(`python3 -m caiman_v2 run --brand-dir . --out-dir outputs/v2`).")
        dc_topup = result.get('daily_check_reads_needed')
        if isinstance(dc_topup, dict) and isinstance(dc_topup.get('count'), int) and dc_topup['count'] > 0:
            n_reads = dc_topup['count']
            lines.append(
                "Today's Daily Check ({}) needs {} more {} on this kit: run DAILY_CHECK.py plan --project-root \".\" --max-seconds 60.".format(
                    dc_topup['date'], n_reads, 'read' if n_reads == 1 else 'reads'
                )
            )
    return '\n'.join(lines)


def _rules_lines(rules, dry_run):
    """The summary lines for CLIENT_RULES.md: what happened to Caiman's rules block, what it replaced and what stays the
    member's."""
    kept = (' The previous version {} kept at {}.'.format('would be' if dry_run else 'is', rules['saved_at'])
            if rules.get('saved_at') else '')
    stay = 'would stay' if dry_run else 'stay'
    copied = [line for line in rules.get('moved_lines') or [] if not line.lstrip().startswith('#')]
    headings = [line.lstrip('# ').strip() for line in rules.get('moved_lines') or [] if line.lstrip().startswith('#')]
    if rules['how'] == 'updated':
        lines = ["CLIENT_RULES.md: Caiman's rules block {} updated to this kit; your own lines outside it {} as they "
                 'were.{}'.format('would be' if dry_run else 'is', stay, kept)]
    elif copied:
        count = len(copied)
        lines = ["CLIENT_RULES.md: Caiman's rules {} in one marked block that each kit update keeps current. {} an "
                 "earlier kit had copied into the file {} replaced by Caiman's current rules in the block ({}); your own "
                 'rules and answers {} as they were and still win where they disagree.{}'.format(
                     'would be' if dry_run else 'are now', plural(count, 'line'),
                     'would be' if dry_run else ('is' if count == 1 else 'are'),
                     names_in_words(rules.get('moved_names') or []), stay, kept)]
    else:
        lines = ["CLIENT_RULES.md: {} Caiman's rules block, which each kit update keeps current{}; your own rules and "
                 'answers {} as they were and still win where they disagree.{}'.format(
                     'would add' if dry_run else 'added',
                     ", in place of the empty {} an earlier kit wrote ({})".format(
                         'heading' if len(headings) == 1 else 'headings', names_in_words(headings)) if headings else '',
                     stay, kept)]
    kept = rules.get('kept_under_template_headings') or []
    if kept:
        lines.append('In CLIENT_RULES.md, {} under the headings an earlier kit wrote {} from every copy Caiman shipped, so '
                     '{} as your own rules, outside the block, and win where they disagree: {}. Claude can take out any '
                     'that were only Caiman\'s old wording, with your OK.'.format(
                         plural(len(kept), 'line'), 'differs' if len(kept) == 1 else 'differ',
                         ('it would stay' if len(kept) == 1 else 'they would stay') if dry_run else
                         ('it stays' if len(kept) == 1 else 'they stay'), names_in_words(kept)))
    carried = rules.get('kept_from_block') or []
    if carried:
        count = len(carried)
        lines.append("{} you had written inside Caiman's rules block in CLIENT_RULES.md {} kept as your rules, below the "
                     'block, under "{}" ({}); {} where {} with Caiman\'s. The file as it was {} at {}.'.format(
                         plural(count, 'line'), 'would be' if dry_run else ('is' if count == 1 else 'are'),
                         MEMBER_RULES_HEADING.lstrip('# '),
                         names_in_words(rules.get('kept_from_block_names') or [rule_label(line) for line in carried]),
                         'it wins' if count == 1 else 'they win', 'it disagrees' if count == 1 else 'they disagree',
                         'would be saved' if dry_run else 'is saved', rules.get('saved_at') or PREVIOUS_DIR + '/'))
    elif rules.get('block_changed_by_member'):
        lines.append("You had changed text inside Caiman's rules block in CLIENT_RULES.md, which kit updates replace; "
                     'your version {} at {}. A rule of your own belongs outside the block, where updates leave '
                     'it.'.format('would be saved' if dry_run else 'is saved', rules.get('saved_at') or PREVIOUS_DIR + '/'))
    return lines


def _blocked_line(blocked, dry_run):
    """The summary line for kit skills the app didn't let this program install in .claude/skills/."""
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
            prior = placed.union(SHIPPED_EARLIER_FILES.get(rel, ())) - current
            if prior or has_backups:
                digest = sha256_file(path)
                if digest in prior:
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
    current = installed_kit(root)
    want_tier = tier or (plugin or {}).get('tier')
    want_version = (plugin or {}).get('version')
    names = set((plugin or {}).get('skills') or []) | set(PLUGIN_OWN_SKILLS)
    listed = as_dict(read_json(root / 'ENTITLEMENTS.json')).get('skills')
    listed = sorted(name for name in listed if isinstance(name, str)) if isinstance(listed, list) else []
    names |= set(listed)
    have = parse_version(current.get('core_version') or '')
    kit_has_skills = bool(have and have >= (0, 3, 1))
    skills_access = claude_skills_access(root)
    copies = find_skill_copies(root, names, (plugin or {}).get('root'), listed if kit_has_skills else ())
    retired = [rel for rel in RETIRED_TOP if exists(root / rel)]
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
    machine = None
    machine_folder = root / MACHINE_DIR
    if current['present'] and current['tier'] == 'vip' and (machine_folder / 'engine' / 'vip_machine.py').is_file():
        if verdict == 'current':
            machine = machine_preview(machine_folder, folder_template(root / MACHINE_TEMPLATE), root)
            if machine['files_differ']:
                verdict = 'vip-machine-older'
                advice = ('The kit is current, but the VIP Machine is older than the kit ({} of its files differ). Run '
                          'the kit-sync install again: it updates the VIP Machine, keeping each replaced file in a '
                          'backup.'.format(machine['files_differ']))
        else:
            machine = {'files_differ': None, 'routines_on': routines_on(machine_folder)}
            patched = machine_patched(root, machine_folder)      # Caiman 0.3.41 (FLAGS P123)
            if patched:
                machine['patched'] = patched
    if verdict == 'current' and earlier_kit_text_left(root, recorded):
        verdict = 'claude-md-older'
        advice = ("The kit is current, but CLAUDE.md still has an earlier Caiman kit's instructions below the Caiman "
                  "section, and they contradict the current kit. Run the kit-sync install again: it replaces them and "
                  "keeps the member's own notes.")
    if verdict == 'current' and rules_block_due(root):
        verdict = 'rules-older'
        advice = ("The kit is current, but CLIENT_RULES.md doesn't have this kit's block of Caiman's rules yet (or has "
                  'another version of it). Run the kit-sync install again: it puts the block in, in place of the rules an '
                  "earlier kit copied into the file, and keeps the member's own lines as they are.")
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
    leftovers = sorted(set(earlier_kit_leftovers(root, kit_paths))
                       | set(manifest_kit_leftovers(root, kit_paths, include_current=False))) if kit_paths else []
    if verdict == 'current' and (copies['move'] or retired or leftovers):
        advice += ' Running the install again tidies up the old copies listed below.'
    retired_refs = audit_routine_skills(root)
    if retired_refs:
        advice += ' Approved routines still reference retired V4 skills (see warnings below).'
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
        lines.append('Unchanged files from the July to September 2026 kits that the current kit no longer has (the '
                     'install moves them to {}): {}'.format(PREVIOUS_DIR, listing(leftovers)))
    for item in copies['kept']:
        lines.append(_kept_line(item, 'status'))
    if skills_access != 'ok' and verdict in ('missing', 'older', 'other-tier'):
        lines.append("This app doesn't let me {} .claude/ in the business folder, so an install leaves the kit's "
                     'skills for the member to add by hand ({}).'.format(
                         'look inside' if skills_access == 'hidden' else 'change', SKILLS_BY_HAND))
    if (not kit_has_skills and skills_access != 'hidden' and (root / KIT_SKILLS).is_dir()
            and not (root / KIT_SKILLS).is_symlink()):
        for child in sorted((root / KIT_SKILLS).iterdir(), key=lambda p: p.name):
            if child.name in SHIPPED_SKILL_TREES and child.is_dir() and not child.is_symlink():
                if copy_state(child, {child.name}) != 'unchanged':
                    lines.append('{}/{} differs from every copy Caiman shipped, so it may have your changes. The '
                                 "install saves it in {}/ and puts the kit's version in its place.".format(
                                     KIT_SKILLS, child.name, PREVIOUS_DIR))
    if retired:
        lines.append('Retired kit parts still here (the install moves them to {}): {}'.format(
            PREVIOUS_DIR, ', '.join(retired)))
    if machine:
        if machine.get('files_differ') is None and verdict in ('older', 'other-tier'):
            lines.append('VIP Machine: the install also updates it to the new kit, keeping each replaced file in a backup.')
        lines += patched_lines(machine)
        if machine.get('routines_on'):
            lines.append('Routines switched on in the VIP Machine settings: {}. The install keeps a routine on only when '
                         'a schedule the member approved shows it, and switches the others off.'.format(
                             names_in_words(machine['routines_on'])))
    for line in retired_routine_lines(retired_refs):
        lines.append('Warning (retired skill in routine): ' + line)
    return portable_values({'folder': str(root), 'status': verdict, 'installed': current, 'plugin_tier': want_tier,
            'refresh_pending': current.get('refresh_pending'),
            'prerequisite': current.get('prerequisite'),
            'plugin_version': want_version, 'missing_skills': missing_skills, 'older_skills': older_skills,
            'locked_skills': locked,
            'old_skill_copies': [item['path'] for item in copies['move']],
            'skill_copies_kept': copies['kept'], 'retired_parts': retired, 'earlier_kit_files': leftovers,
            'retired_routine_refs': retired_refs,
            'vip_machine': machine,
            'skills_folder_access': skills_access, 'message': '\n'.join(lines)})


def skills_not_as_shipped(root, names, shipped=None, sizes=None):
    """Kit skills with a file in .claude/skills/ that isn't the installed kit's version (RELEASE_MANIFEST.json's
    checksums). Files the member added to a skill folder don't count, nor does the member's own copy of a blank
    template the kit ships (members_own_copy: their brand in the brand-kit skill's BRAND.md, Caiman 0.3.51)."""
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
            if members_own_copy(root, rel, shipped) is not None:
                continue                              # Caiman 0.3.51: the member's own copy of a blank template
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
                               "own, put it in CLIENT_RULES.md, outside Caiman's rules block, where updates leave "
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
    source.add_argument('--url', help='A Caiman kit download link (use --sha256 with it when you have one).')
    install_cmd.add_argument('--sha256', help='Checksum to check the zip or download against, when you have one.')
    install_cmd.add_argument('--switch-tier', action='store_true',
                             help='Replace the other tier\'s kit in this folder (only after the member agrees).')
    install_cmd.add_argument('--dry-run', action='store_true', help='Show what would change without changing anything.')
    _add_common(install_cmd)

    recover = commands.add_parser('recover-fact-store', help='Rebuild a damaged local V6 fact store from saved reports.')
    recover.add_argument('--folder', required=True, help='The local business folder.')
    recover.add_argument('--offline', action='store_true', required=True,
                         help='Confirm all database users are closed and folder sync is paused.')
    recover.add_argument('--json', action='store_true')

    refresh = commands.add_parser('refresh-only', help='Run after-update steps from a mounted kit without installing it.')
    refresh.add_argument('--project-root', dest='folder', required=True, help='The hosted business folder.')
    refresh.add_argument('--max-seconds', type=float, default=60., help='Time budget. Repeat to resume.')
    refresh.add_argument('--tier', help='Require the mounted kit to be vip or gls-plus.')
    refresh.add_argument('--json', action='store_true', help='Print the result as JSON.')

    download = commands.add_parser('download', help='Download the kit zip from the Caiman server without installing it.')
    group = download.add_mutually_exclusive_group(required=True)
    group.add_argument('--descriptor', help="The saved result of the Caiman connector's get_kit_download tool.")
    group.add_argument('--url', help='A Caiman kit download link.')
    download.add_argument('--sha256', help='Checksum to check the download against, when you have one.')
    download.add_argument('--out', '--staging', dest='out', help='Folder to save the zip in (default: a temporary folder).')
    _add_common(download)

    aside = commands.add_parser('move-aside', help="Move an old skill copy the member doesn't want into _previous-kit/ "
                                                   '(only after the member agrees).')
    aside.add_argument('--folder', '--root', '--project-root', dest='folder', required=True, help='The business folder.')
    aside.add_argument('--path', action='append', required=True,
                       help='The copy to move, for example ".claude/skills/advertising-agent". Repeat for more.')
    aside.add_argument('--dry-run', action='store_true', help='Show what would move without moving anything.')
    _add_common(aside)

    remap = commands.add_parser('remap-routines',
                                help='Safely remap retired V4 skill references in approved member routines to V5 '
                                     'skills (backs up originals to _previous-kit/; only after the member agrees).')
    remap.add_argument('--folder', '--root', '--project-root', dest='folder', required=True, help='The business folder.')
    remap.add_argument('--dry-run', action='store_true', help='Show what would change without changing anything.')
    _add_common(remap)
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
               'recover-fact-store': 'Fact store recovery stopped: ',
               'refresh-only': 'Kit refresh stopped: ',
               'move-aside': 'Nothing was moved: '}.get(args.command, 'Kit install stopped: ')
    try:
        if args.command == 'recover-fact-store':
            _emit(recover_fact_store(args.folder), as_json)
            return 0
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
        if args.command == 'move-aside':
            _emit(move_aside(args.folder, args.path, args.dry_run), as_json)
            return 0
        if args.command == 'remap-routines':
            _emit(remap_retired_routines(args.folder, args.dry_run), as_json)
            return 0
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
        if args.command == 'recover-fact-store':
            message = ('Offline rebuild stopped. Keep the original folder and any recovery copies intact. '
                       'The filesystem may prevent replacement while the database is locked. '
                       'Do not unlock or replace the file by hand. {}'.format(error.strerror or error))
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
    raise SystemExit(main())
