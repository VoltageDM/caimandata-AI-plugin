#!/usr/bin/env python3
"""Caiman's setup check: is everything ready to work in this business folder?

  python3 setup_check.py --project-root "<business folder>" \\
      --connector ok|failed|not-connected --connector-brands "<slug,slug,...>" \\
      [--connector-brands-json '<brands as JSON>'] [--connector-error "<text>"] [--no-write] \\
      [--plugin-version <version>] [--live-kit <release> | --live-kit @<saved get_kit_download result>] \\
      [--check-download | --download-site ok|blocked|down [--download-error "<text>"]]
  python3 setup_check.py --project-root "<business folder>" --flags-only [--plugin-version <version>]

Before it runs, Claude calls the Caiman connector's list_brands and passes what it got: ok and the brand
slugs it returned ("" when it returned none), failed and the error text, or not-connected when no Caiman
connector tools are listed and the session's tool search finds none (Caiman 0.3.48: the app can load a connector's
tools only when a chat needs them). With ok, --connector-brands-json can carry the brands list_brands returned, each
with its slug, display_name and marketplace_id (a JSON list, list_brands' own answer, or @ and a file that
holds it); it can stand in for --connector-brands. With the names, a folder saved under an older account name
of a listed brand is reported as attention rather than as a problem. With its sp_api_authorized and
ads_authorized, a connection this business's membership needs that is off (Seller Central or Amazon Ads on VIP,
Amazon Ads on GLS+) is reported with the click only the member can make.

With --live-kit (the release the connector's get_kit_download gives for this folder's membership, for example
2026-10-14-vip-v56), the kit check also compares the folder's kit with the one members get now, so a newer kit is
found even when the plugin is older than it. The answer's kit_report is the call for the connector's
record_kit_state tool (the plugin and kit versions only), for Claude to make when the connector lists that tool. Its
arguments_with_folder_ids is the same call with each folder's ID (the one kit-sync keeps in .caiman/workspace-id.json),
whether Deep Seed is done and the connector brand slug the folder works on (Caiman 0.3.33, for the Caiman portal's setup
checks): Claude sends it instead only once the tool lists folder_id, since the tool refuses fields it doesn't list.
Its arguments_with_next_step (Caiman 0.3.38) adds each folder's next_step, the kind of step it waits for (reports_due,
kit_update, plugin_update, deep_seed, vip_machine_setup, connect_ads, connect_seller_central, other, or none), so the portal can say which
step rather than "needs a step"; Claude sends it only once the tool's folders entries list next_step as well.

The answer's flag_reports (Caiman 0.3.36) is there when the business folder's outputs/flags.md has lines the member said
yes to sending to the Caiman team that haven't gone yet (they end with [to send]): one call per line for the connector's
report_flag tool, carrying the line itself (links, tokens, emails and order IDs taken out), its date, kind and where
part, and the folder's versions, ID, store, setup check result and runtime. Its batches (Caiman 0.3.42) are the same flags
as report_flags calls, up to 20 a call: Claude makes those when the connector lists report_flags, else the report_flag
calls one by one, and marks each line sent. --flags-only gives just those calls, from the folder's saved
files and without the checks, for the moment the member says yes. Caiman 0.3.43 (C7): each flag line carries the
versions it was raised on, "(on: Caiman 0.3.43, kit 80)" before its ending; the answer's flag_versions gives Claude the
part to write (line_part), the sender passes a line's versions as the flag's, and says in its details when they differ
from the sending session's ("raised on ...; sent from ...").

With --check-download, test https://tools.caimandata.ai/ once where the kit runs, without a signed link or any
business data. With --download-site, use a test result supplied by the caller instead. A proxy refusal is a problem
line with the member's next step. The Kit and VIP Machine lines say what waits for it. The site
down (Caiman 0.3.42: --download-site down, or a server's 5xx answer passed as blocked) is an attention line that says
it's Caiman's side and nothing on the member's side changes, with the same lines on what waits. With --connector
not-connected (Caiman 0.3.48: no Caiman connector tools are listed) the connection is the member's one ask: its line
leads the headline and carries the three steps, the Kit line says the kit installs or updates once Claude is connected,
and a refused download site test has no line (the connector line's details keep it as download_site_held); with the
site down the missing tools are taken for the same outage and nothing is asked. A VIP Machine
set up but with no scorecard yet says so, with the day its setup finished: until the weekly review builds the scorecard it
tracks no proposals or changes.

It checks, in this order, and reports each one as ok, attention (works, but something is due) or problem
(blocks work): commands and Python, the business folder, the kit, skills named like the kit's that load from outside
the business folder (attention only, and only when this computer shows some: an account's synced skills, Claude
Code's personal skills folder, the account folders a cloud session mounts), the connector, Deep Seed and, on VIP,
the VIP Machine, with its star-ratings reading when the VIP Machine records ratings.

It prints JSON for Claude, and saves CAIMAN STATUS.md in the business folder in plain words for the member
and, when the folder has a .caiman folder, the same result for the kit's scripts in .caiman/setup-check.json
(the checks' statuses and this business's Amazon connections; NEXT_STEP.py asks the member for a connection
that's off). Neither with --no-write. The status shows the computer's local time; on a computer whose clock is
set to UTC (the Claude app's Linux workspace, a cloud task) it shows the member's or the Amazon account's time
zone when the folder records one, else says UTC. Only --check-download makes a network request. It exits
0, or 2 when the arguments are wrong. A copy of this file run away from the plugin (for example on the
member's computer) can't read the plugin's version: pass it with --plugin-version.

A workspace (a folder without a kit of its own that holds two or more business folders, up to three levels down,
or one with CAIMAN WORKSPACE.json): each brand is checked in its own business folder as above, each saving its own
CAIMAN STATUS.md, and the answer has one headline for all of them, the brands with their checks under "brands", and a
short CAIMAN STATUS.md in the workspace folder.

Standard-library Python 3.8+ in one file. It also starts on older Python 3, so it can say that Python is
too old for the kit.
"""
import argparse
import datetime as dt
import errno
import hashlib
import http.client
import json
import os
import platform
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

try:
    import zoneinfo as _zoneinfo                    # Python 3.9 and later; without zone data the status shows UTC
except ImportError:
    _zoneinfo = None

sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent              # <plugin>/skills/caiman/scripts, or a business folder
# Caiman 0.3.40 (FLAGS F30a): each kit carries this file as SETUP_CHECK.py in the business folder, for a task in the
# cloud that runs commands on the member's computer, where the plugin isn't. Run from there nothing is looked for next
# to it: the plugin's version comes from --plugin-version, kit-sync's status from the kit's own Install
# tools/install_kit.py (the same program as kit_sync.py), and the plugin's own skills are the two named here.
IN_PLUGIN = (HERE.name == 'scripts' and HERE.parent.name == 'caiman' and HERE.parent.parent.name == 'skills'
             and (HERE.parent.parent.parent / '.claude-plugin' / 'plugin.json').is_file())
PLUGIN_OWN_SKILLS = ('caiman', 'kit-sync')
KIT_INSTALLER = Path('Install tools') / 'install_kit.py'
MIN_PYTHON = (3, 8)
STATUS_FILE = 'CAIMAN STATUS.md'
MACHINE_DIR = 'VIP Machine'
# An older kit set the VIP Machine up inside its template folder; MACHINE_ROOT_GUARD.py still accepts it there.
NESTED_MACHINE_DIR = 'Operating Framework/VIP Machine'


MACHINE_FILES = ('engine/vip_machine.py', 'config/brand.json', 'state/workspace.json')

# Cowork / Linux device-bridge sessions mount attached folders under /sessions/<id>/mnt/<name>/...;
# never emit ephemeral /sessions/<id>/... paths in JSON or CAIMAN STATUS.md (rewrite to $HOME/mnt/<name>/...).
SESSION_MOUNT = re.compile(r'/sessions/[^/]+/mnt/([^/]+)((?:/[^\s"\']*)?)')


def portable_path(path):
    """Replace ephemeral /sessions/<id>/mnt/<name>/... paths with $HOME/mnt/<name>/..."""
    text = str(path)
    if '/sessions/' not in text:
        return text
    return SESSION_MOUNT.sub(lambda m: '$HOME/mnt/' + m.group(1) + m.group(2), text)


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


def home_expanded(value):
    """Expand a leading $HOME or ${HOME} to the active user home directory."""
    if not isinstance(value, str):
        return value
    match = re.match(r'^\$(?:HOME|\{HOME\})(?=/|$)', value)
    return os.path.expanduser('~') + value[match.end():] if match else value


def machine_folder(root):
    """(folder, name) of the business's VIP Machine: the usual place, else the older nested one when it is set up.

    A usual-place folder with no engine, settings or state (only reports skills saved before setup) doesn't count."""
    usual = root / MACHINE_DIR
    nested = root / NESTED_MACHINE_DIR
    usual_is_machine = usual.is_dir() and any((usual / name).exists() for name in MACHINE_FILES)
    if not usual_is_machine and (nested / 'config' / 'brand.json').is_file() and (nested / 'state' / 'workspace.json').is_file():
        return nested, NESTED_MACHINE_DIR
    return usual, MACHINE_DIR
RATINGS_SOURCE = 'product_ratings_current'
REVIEWS_SOURCE = 'reviews_by_asin_current'
OPTIONAL_RATING_SOURCES = (RATINGS_SOURCE, REVIEWS_SOURCE)
RATINGS_COMMAND = 'record-ratings'
RATINGS_MAX_DAYS = 30
_RATING_OPT_OUT_RE = re.compile(
    r'(?:star\s+ratings?|product\s+ratings?|product_ratings_current|reviews?_by_asin(?:_current)?|'
    r'review\s+(?:counts?|snapshots?|ratings?|stars?)|customer\s+reviews?|\bratings?\b).{0,60}'
    r'(?:skip|opt[- ]?out|don\'t\s+(?:pull|collect|check|refresh|track)|do\s+not\s+(?:pull|collect|check|refresh|track)|'
    r'disable|optional|ignore|not\s+needed|not\s+required|\boff\b|\bnone\b)'
    r'|(?:skip|opt[- ]?out|don\'t\s+(?:pull|collect|check|refresh|track)|do\s+not\s+(?:pull|collect|check|refresh|track)|'
    r'disable|ignore|no)\s+(?:star\s+ratings?|product\s+ratings?|product_ratings_current|reviews?_by_asin(?:_current)?|'
    r'ratings?\s+check|review\s+(?:counts?|snapshots?|ratings?|stars?))',
    re.I,
)
_RATING_OPT_OUT_NEG = re.compile(r'\b(?:do\s+not|don\'t|never)\s+(?:skip|ignore|opt[- ]?out|disable)\b', re.I)


def ratings_opted_out(root):
    """Caiman 0.4.1 (FLAGS F219): True when CLIENT_RULES.md explicitly opts out of star ratings / review snapshots."""
    try:
        path = Path(root) / 'CLIENT_RULES.md'
        if path.is_file() and not path.is_symlink() and path.stat().st_size <= 2 * 1024 * 1024:
            text = path.read_text(encoding='utf-8', errors='replace')
            text = re.sub(r'<!--\s*caiman:start\s*-->.*?<!--\s*caiman:end\s*-->', '', text, flags=re.S | re.I)
            text = re.sub(r'<!--\s*CAIMAN\s+RULES\s+START.*?-->.*?<!--\s*CAIMAN\s+RULES\s+END\s*-->', '', text, flags=re.S | re.I)
            for line in text.splitlines():
                s = line.strip()
                if not s or s.startswith('#'):
                    continue
                if _RATING_OPT_OUT_RE.search(s) and not _RATING_OPT_OUT_NEG.search(s):
                    return True
    except OSError:
        pass
    return False
KIT_SYNC_SECONDS = 60
PREFLIGHT_SECONDS = 90
PREFLIGHT_MAX_SECONDS = 300     # Caiman 0.3.44 (FLAGS P202): plus a minute per GB in the VIP Machine's feeders/inbox, to this
GB = 1024 ** 3
SETUP_CHECK_MAX_SECONDS_ENV = 'CAIMAN_SETUP_CHECK_MAX_SECONDS'
_DEADLINE = None                # Caiman 0.5.1 (FLAGS P395 / ebasng): active monotonic deadline when --max-seconds is set


def _time_left(cap=None):
    """Seconds remaining under --max-seconds (or cap when smaller), else cap (None if unbounded)."""
    if _DEADLINE is None:
        return cap
    rem = _DEADLINE - time.monotonic()
    return rem if cap is None else min(cap, rem)


def _budget_expired(margin=0.0):
    return _DEADLINE is not None and (time.monotonic() + margin) >= _DEADLINE


def folder_bytes(folder, limit=200000, max_seconds=5.0):
    """The bytes under a folder (file sizes from the directory listing, no file read), 0 when it isn't there; stops
    counting after `limit` files or `max_seconds` (bounded by --max-seconds) so a huge slow/synced folder can't
    hold the check up (Caiman 0.5.1, ebasng). Never raises."""
    total, count = 0, 0
    cap = _time_left(max_seconds)
    if cap is not None and cap <= 0:
        return 0
    stop_at = (time.monotonic() + cap) if cap is not None else None
    stack = [str(folder)]
    try:
        while stack:
            if stop_at is not None and time.monotonic() >= stop_at:
                return total
            cur = stack.pop()
            try:
                with os.scandir(cur) as it:
                    entries = list(it)
            except OSError:
                continue
            for entry in entries:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(entry.path)
                    else:
                        total += entry.stat(follow_symlinks=True).st_size
                        count += 1
                        if count >= limit or (stop_at is not None and (count & 255) == 0 and time.monotonic() >= stop_at):
                            return total
                except OSError:
                    continue
    except OSError:
        pass
    return total
MAX_REVIEW_FOLDERS = 20000
TIER_NAMES = {'vip': 'Caiman VIP', 'gls-plus': 'Caiman GLS+'}
OK, ATTENTION, PROBLEM = 'ok', 'attention', 'problem'
# Caiman 0.3.58 (FLAGS F158): the first thing this check says, in every folder and every workspace. On Nov 24 a session's
# own project memory named a Caiman release two versions old and a rule its owner had since changed, and the session
# worked by them.
FOLDER_WINS = ('What this folder says wins over anything Claude remembers from another chat or account. A version, a rule '
               'or a status is read from the folder (this check, CLIENT_RULES.md, CAIMAN STATUS.md, the plan), never said '
               "from memory. Rules and status are saved to the folder, not to Claude's own memory. When a remembered note "
               'disagrees with the folder, say so once and work from the folder.')
# Caiman 0.3.59 (FLAGS F193; the owner, Nov 27, 2026: "the initial output was not based on the skill at all, which is the
# worst sin to make ever. You gotta at least look at our SOPs and use them. If you want to try something else, that's
# fine, but I need to have a reason as why"). Every session runs this check; one of ours then skipped the routing, so no
# kit skill was ever named to it (a session in the cloud lists none of them). The check now says the routing step, with
# its command, beside folder_wins at the top of every answer.
ROUTE_FIRST = ("Before any work on a request, and before your first output on it, route it: run the business folder's "
               "CLIENT_START.py with the member's request in their own words (route_first.command). Its answer opens with "
               "open_first: the kit skills that cover the request, each by its file in the folder's .claude/skills/ (a "
               "session in the cloud lists none of the kit's skills, so they are opened from the folder), and the earlier "
               'work the folder holds for it. Open the skill for the part you are about to do, then say in your first '
               'lines which workflow and skills you used and what earlier work you read. Earlier work in the folder is '
               'history, never the plan: hold it up against the skill before you propose or send it. Going another way '
               "than the skill is fine, with the reason said up front. Never say a tool or the account can't do something "
               'from memory or an old note: check it first. A new piece of work while an earlier request is still open '
               'takes --new-request, so its own skills are named alone (open_first.carried says when an earlier request '
               'is carried). With no request from the member (a greeting, "what\'s next?"), run Caiman V2 (`python3 FACT_ETL.py sync --project-root . --if-stale --max-seconds 60` && `python3 -m caiman_v2 run --brand-dir . --out-dir outputs/v2`) and read `outputs/v2/decision_package.json` instead.')


SKILL_USE_LOG = 'outputs/skill-use.jsonl'
SKILL_USE_DAYS = 14
SKILL_USE_SAME = 4 * 3600       # a check within four hours of a session's last line is the same session (the check is
                                # run again after a kit update, and again when the skill is used later in one session)
SKILL_USE_REACH = 12 * 3600     # a routed request counts for the session whose last line is this recent, else for itself


def skill_use(folder, now=None, write=True, plugin=None):
    """Caiman 0.3.59 (FLAGS F197): whether the sessions in this business folder started their work from its skills.
    Appends this session's line to outputs/skill-use.jsonl (event "session"; CLIENT_START.py adds "routed" for every
    request it routes) and reads the last SKILL_USE_DAYS days: {"days", "sessions", "routed", "last_session": {"at",
    "routed"}, "say"}. A session counts as routed when a request was routed after its check, before the next session's
    and within SKILL_USE_REACH of its last line; a request routed with no check before it is a session of its own. say
    is set when no request was routed after the check before this one. It counts routing, not whether the skill was
    then opened or followed: that takes a session's own record, and is the evaluation still to build. None for a folder with no kit, or one that
    can't be read. Never raises."""
    try:
        folder = home_expanded(folder) if isinstance(folder, str) else folder
        path = Path(folder) / SKILL_USE_LOG
        if path.is_symlink() or path.parent.is_symlink() or not (Path(folder) / 'CLIENT_START.py').is_file():
            return None
        now = now or dt.datetime.now(dt.timezone.utc)
        events = []
        if path.is_file() and path.stat().st_size <= 8 * 1024 * 1024:
            for text in path.read_text(encoding='utf-8', errors='replace').splitlines():
                try:
                    line = json.loads(text)
                    at = dt.datetime.strptime(line['at'], '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=dt.timezone.utc)
                except (ValueError, KeyError, TypeError):
                    continue
                if line.get('event') in ('session', 'routed') and now - at <= dt.timedelta(days=SKILL_USE_DAYS) and at <= now:
                    events.append((at, line['event']))
        events.sort()
        sessions = []           # [[its first check, routed?]]
        for at, event in events:
            if event == 'session':
                if sessions and (at - sessions[-1][2]).total_seconds() <= SKILL_USE_SAME:
                    sessions[-1][2] = at
                else:
                    sessions.append([at, False, at])
            elif sessions and (at - sessions[-1][2]).total_seconds() <= SKILL_USE_REACH:
                sessions[-1][1] = True
                sessions[-1][2] = at
            else:
                # a request routed with no check before it (a workspace run over many brands, a scheduled run): a
                # session of its own that routed, never credited to an older session that didn't
                sessions.append([at, True, at])
        ongoing = bool(sessions) and (now - sessions[-1][2]).total_seconds() <= SKILL_USE_SAME
        before = sessions[:-1] if ongoing else sessions      # the sessions before this one
        if write:
            try:
                path.parent.mkdir(exist_ok=True)
                with path.open('a', encoding='utf-8') as handle:
                    handle.write(json.dumps({'schema': 'caiman.skill-use.v1', 'at': now.strftime('%Y-%m-%dT%H:%M:%SZ'),
                                             'event': 'session', 'plugin': plugin}, sort_keys=True) + '\n')
            except OSError:
                pass
        out = {'days': SKILL_USE_DAYS, 'sessions': len(before), 'routed': sum(1 for one in before if one[1])}
        if before:
            last = before[-1]
            out['last_session'] = {'at': last[0].strftime('%Y-%m-%dT%H:%M:%SZ'), 'routed': last[1]}
            if not last[1]:
                out['say'] = ('After the check before this one in this folder ({} UTC), no request was routed. If that '
                              'session did work here (and not only answered a question), it had no skill named for it. '
                              'Route this session\'s request before any work on it (route_first).').format(
                                  '{} {}, {}'.format(last[0].strftime('%b'), last[0].day, last[0].strftime('%H:%M')))
        return out
    except Exception:
        return None


def route_first(result):
    """The routing step for the answer (Caiman 0.3.59, FLAGS F193): {"say", "command"}, the command with the business
    folder's own CLIENT_START.py when the folder has one (a workspace, or a folder with no kit yet: the line to fill in
    for each business folder, once its kit is there). Never raises."""
    try:
        folder = result.get('business_folder') if isinstance(result, dict) else None
        if isinstance(folder, str) and folder and (Path(folder) / 'CLIENT_START.py').is_file():
            command = ('python3 "{0}/CLIENT_START.py" --project-root "{0}" --goal "<the member\'s request, in their own '
                       'words>" [--new-request]').format(folder)
        else:
            command = ('python3 "<business folder>/CLIENT_START.py" --project-root "<business folder>" --goal "<the '
                       'member\'s request, in their own words>" [--new-request] (for each business folder the request '
                       'is about, once its kit is installed)')
        return {'say': ROUTE_FIRST, 'command': command}
    except Exception:
        return {'say': ROUTE_FIRST}


# Caiman 0.3.58 (FLAGS F158, the files; the owner, Nov 24: "rules and things we're working on, like being forgotten
# somehow, and work getting lost"): a workspace's two named homes, both the member's and never replaced by a kit update.
# The owner's rules for every brand (set with a kit's CLIENT_RULES.py set --workspace), and the one page of work in
# flight, which workspace.py writes when a run finishes or a session hands off. This check says both at the start, in
# the workspace's folder and in every brand's folder under it, and a page the owner names there as "Read first".
WORKSPACE_RULES_FILE = 'WORKSPACE RULES.md'
WORK_IN_FLIGHT_FILE = 'WORK IN FLIGHT.md'
WORKSPACE_UP = 3                                    # this folder, or one of this many folders above it
WORKSPACE_RULES_SHOWN = 40
FLIGHT_SCHEMA = 'caiman.work-in-flight.v1'
FLIGHT_META = re.compile(r'<!--\s*' + re.escape(FLIGHT_SCHEMA) + r'\s+(\{.*?\})\s*-->', re.S)
READ_FIRST_TOPIC = 'read first'
MARKS = {OK: '\u2705', ATTENTION: '\u26a0\ufe0f', PROBLEM: '\u274c'}
MONTHS = ('January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October',
          'November', 'December')
WEEKDAYS = ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')
KIT_UPDATE_NEXT = ('Claude updates the kit. Kit files it replaces are saved in the _previous-kit folder, and your '
                   'own files stay as they are.')
CHECKED_THING = {'Commands and Python': 'commands and Python', 'Business folder': 'the business folder',
                 'Kit': 'the kit', 'Caiman connector': 'the Caiman connector', 'Deep Seed': 'Deep Seed',
                 'VIP Machine': 'the VIP Machine', 'Star ratings': 'the star ratings',
                 'Old skill copies': 'the old skill copies', "Caiman's download site": "Caiman's download site",
                 'Weekly close receipt': "the weekly close's installer receipt"}


# ---------------------------------------------------------------- small helpers

def read_json(path):
    """Parsed JSON from a file, or None when it is missing or unreadable."""
    try:
        with open(str(path), 'r', encoding='utf-8-sig') as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def as_dict(value):
    return value if isinstance(value, dict) else {}


def text_value(value):
    """The text without surrounding spaces when it isn't empty, else None."""
    return value.strip() if isinstance(value, str) and value.strip() else None


def norm_tier(value):
    """'vip' or 'gls-plus' from the spellings kits use, else None."""
    if not isinstance(value, str):
        return None
    key = re.sub(r'[\s_]+', '-', value.strip().lower())
    return {'vip': 'vip', 'gls-plus': 'gls-plus', 'glsplus': 'gls-plus', 'gls+': 'gls-plus'}.get(key)


def parse_version(value):
    if isinstance(value, str):
        match = re.fullmatch(r'\s*v?(\d+)\.(\d+)(?:\.(\d+))?\s*', value)
        if match:
            return tuple(int(part or 0) for part in match.groups())
    return None


def parse_time(value):
    """A UTC datetime from an ISO 8601 timestamp such as 2026-10-10T15:00:00Z, else None."""
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r'\s*(\d{4})-(\d\d)-(\d\d)(?:[Tt ](\d\d):(\d\d)(?::(\d\d)(?:\.\d+)?)?)?\s*'
                         r'(Z|z|[+-]\d\d:?\d\d)?\s*', value)
    if not match:
        return None
    year, month, day, hour, minute, second, zone = match.groups()
    try:
        moment = dt.datetime(int(year), int(month), int(day), int(hour or 0), int(minute or 0), int(second or 0))
    except ValueError:
        return None
    offset = dt.timedelta(0)
    if zone and zone not in ('Z', 'z'):
        digits = zone[1:].replace(':', '')
        offset = dt.timedelta(hours=int(digits[:2]), minutes=int(digits[2:]))
        if zone[0] == '-':
            offset = -offset
    return (moment - offset).replace(tzinfo=dt.timezone.utc)


def in_zone(moment, zone=None):
    """moment in the time zone the status shows (shown_zone's 'zone'), else in the computer's own."""
    found = zone_at(moment, zone) if zone else None
    if found is None:
        return moment.astimezone()
    minutes, name = found
    return moment.astimezone(dt.timezone(dt.timedelta(minutes=minutes), name or utc_words(minutes)))


def plain_date(moment, zone=None):
    """'October 9, 2026', in the computer's local time (or the zone given)."""
    local = in_zone(moment, zone)
    return '{} {}, {}'.format(MONTHS[local.month - 1], local.day, local.year)


def plain_time(moment, zone=None):
    """'Saturday, October 10, 2026 at 11:45 AM', in the computer's local time (or the zone given)."""
    local = in_zone(moment, zone)
    return '{}, {} {}, {} at {}:{:02d} {}'.format(WEEKDAYS[local.weekday()], MONTHS[local.month - 1], local.day, local.year,
                                                 local.hour % 12 or 12, local.minute, 'AM' if local.hour < 12 else 'PM')


def utc_words(minutes):
    """'UTC', 'UTC-6' or 'UTC+5:30' for an offset from UTC in minutes."""
    sign, size = ('+' if minutes >= 0 else '-'), abs(minutes)
    return 'UTC' if not size else 'UTC{}{}{}'.format(sign, size // 60, ':{:02d}'.format(size % 60) if size % 60 else '')


def zone_label(moment):
    """'MDT, UTC-6', or 'UTC'."""
    offset = moment.utcoffset() or dt.timedelta(0)
    utc = utc_words(int(offset.total_seconds() // 60))
    name = moment.tzname()
    return utc if not name or name == utc or name.upper() in ('UTC', 'GMT') else '{}, {}'.format(name, utc)


def days_ago(moment, now, zone=None):
    """'today', 'yesterday' or 'N days ago', by the computer's calendar (or the zone given)."""
    days = max(0, (in_zone(now, zone).date() - in_zone(moment, zone).date()).days)
    return 'today' if days == 0 else ('yesterday' if days == 1 else '{} days ago'.format(days))


# ---------------------------------------------------------------- the time zone CAIMAN STATUS.md shows

# A computer whose clock is set to UTC (the Claude app's Linux workspace, a cloud task) doesn't show the member's time. The
# status file then shows its times in a zone the business folder records (Caiman 0.3.24; before, it said "the computer's
# local time: UTC"): the member's own (a "Time zone" line in CLIENT_RULES.md, or the zone of the routines they approved in
# SCHEDULE_PLAN.json), else the Amazon account's (the saved Ads profile read, else the zone Amazon uses for the
# marketplace's Ads profiles, as the kit counts the account's days, else a zone saved in the VIP Machine's settings or the
# history intake). Otherwise it says UTC, and doesn't call that the member's local time.

# The zone of each marketplace's Ads profiles, as Amazon documents it (the same table as the kit's change_results.py).
MARKET_ZONES = {
    'US': 'America/Los_Angeles', 'CA': 'America/Los_Angeles', 'MX': 'America/Los_Angeles', 'BR': 'America/Sao_Paulo',
    'UK': 'Europe/London', 'DE': 'Europe/Paris', 'FR': 'Europe/Paris', 'IT': 'Europe/Paris', 'ES': 'Europe/Paris',
    'NL': 'Europe/Amsterdam', 'BE': 'Europe/Brussels', 'SE': 'Europe/Stockholm', 'PL': 'Europe/Warsaw', 'TR': 'Europe/Istanbul',
    'AE': 'Asia/Dubai', 'SA': 'Asia/Riyadh', 'EG': 'Africa/Cairo', 'IN': 'Asia/Kolkata', 'JP': 'Asia/Tokyo',
    'SG': 'Asia/Singapore', 'AU': 'Australia/Sydney', 'IE': 'Europe/Dublin', 'ZA': 'Africa/Johannesburg'}
ZONE_WORDS = {'America/Los_Angeles': 'Pacific time', 'US/Pacific': 'Pacific time', 'America/Denver': 'Mountain time',
              'America/Boise': 'Mountain time', 'US/Mountain': 'Mountain time', 'America/Phoenix': 'Arizona time',
              'US/Arizona': 'Arizona time', 'America/Chicago': 'Central time', 'US/Central': 'Central time',
              'America/New_York': 'Eastern time', 'America/Detroit': 'Eastern time', 'America/Toronto': 'Eastern time',
              'US/Eastern': 'Eastern time', 'America/Anchorage': 'Alaska time', 'Pacific/Honolulu': 'Hawaii time',
              'Europe/London': 'UK time', 'Europe/Dublin': 'Irish time'}
ZONE_NAME = re.compile(r'\b(?:[A-Z][A-Za-z]+/[A-Za-z_]+(?:/[A-Za-z_]+)?|UTC)\b')


def zone_at(moment, zone):
    """(offset from UTC in minutes, abbreviation or None) of a time zone at a moment, or None when this Python has no zone
    data for it (Python 3.8, or Windows without the tzdata package): the status then says UTC, plainly."""
    if not isinstance(zone, str) or not re.fullmatch(r'[A-Za-z]+(?:/[A-Za-z_+-]+){0,2}', zone):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=dt.timezone.utc)
    if _zoneinfo is not None:
        try:
            local = moment.astimezone(_zoneinfo.ZoneInfo(zone))
            name = local.tzname()
            return int(local.utcoffset().total_seconds() // 60), (name if name and name[0].isalpha() else None)
        except Exception:                           # no zone data for it on this computer
            pass
    return None


def utc_clock(now):
    """True when the computer's own clock is set to UTC: its zone's name is UTC or GMT at no offset, in a zone with no
    summer time (Caiman 0.3.25: a computer in London in winter shows GMT at no offset too, and that is the member's own
    time)."""
    return (not now.utcoffset() and (now.tzname() or 'UTC').upper() in ('UTC', 'GMT', 'UCT', 'Z', 'ZULU', 'UNIVERSAL')
            and not time.daylight)


def shown_zone(root, now):
    """{'zone', 'whose' ('member' or 'account'), 'from'} for the times this folder's status shows when the computer's clock
    is UTC, or None when the folder records no zone this computer can show."""
    def usable(value):                              # a zone this computer can show, other than UTC itself
        value = text_value(value)
        return value if value and value.upper() not in ('UTC', 'ETC/UTC', 'GMT', 'ETC/GMT', 'UCT', 'UNIVERSAL', 'ZULU') \
            and zone_at(now, value) is not None else None

    rules = root / 'CLIENT_RULES.md'
    try:
        text = rules.read_text(encoding='utf-8-sig', errors='replace') if rules.is_file() and \
            rules.stat().st_size <= 4 * 1024 * 1024 else ''
    except OSError:
        text = ''
    for label, rest in re.findall(r'^\s*[-*]\s+\*\*([^*\n]*time ?zone[^*\n]*)\*\*:?\s*([^\n]*)', text, re.I | re.M):
        for name in ZONE_NAME.findall(rest):
            if usable(name):
                account = re.search(r'account|amazon|marketplace|report|ads', label, re.I)
                return {'zone': name, 'whose': 'account' if account else 'member', 'from': 'CLIENT_RULES.md'}
    plan = as_dict(read_json(root / 'SCHEDULE_PLAN.json'))
    if plan.get('member_approved') is True and usable(plan.get('timezone')):
        return {'zone': plan['timezone'].strip(), 'whose': 'member', 'from': 'SCHEDULE_PLAN.json'}
    reads, places = [], []
    folder = root / '.caiman' / 'setup-inputs'
    try:
        files = sorted((p for p in folder.glob('*.json') if p.is_file() and not p.is_symlink()),
                       key=lambda p: (p.stat().st_mtime, p.name), reverse=True)[:50] if folder.is_dir() else []
    except OSError:
        files = []
    for path in files:
        value = as_dict(read_json(path))
        result = as_dict(value.get('result'))
        for read in (value, result, as_dict(value.get('profile')), as_dict(result.get('profile'))):
            if read.get('profile_id') or read.get('currency_code') or read.get('country_code'):
                if usable(read.get('timezone')):
                    return {'zone': read['timezone'].strip(), 'whose': 'account',
                            'from': '.caiman/setup-inputs/' + path.name}
                reads.append((market_code(read.get('country_code')) or market_code(read.get('marketplace_id')),
                              '.caiman/setup-inputs/' + path.name))
        places.append((as_dict(value.get('marketplace')), '.caiman/setup-inputs/' + path.name))
    machine, machine_name = machine_folder(root)
    places.append((as_dict(as_dict(read_json(machine / 'config' / 'brand.json')).get('marketplace')),
                   machine_name + '/config/brand.json'))
    markets = reads + [(market_code(place.get('country_code')) or market_code(place.get('id')), where) for place, where in places]
    markets.append((market_code(as_dict(as_dict(read_json(root / 'GLS_PLUS_CONFIG.json')).get('identity')).get('marketplace')),
                    'GLS_PLUS_CONFIG.json'))
    markets += [(market_code(identity.get('marketplace')) or market_code(identity.get('marketplace_id')), where)
                for identity, where in saved_identities(root)]
    for code, where in markets:
        if code in MARKET_ZONES and usable(MARKET_ZONES[code]):
            return {'zone': MARKET_ZONES[code], 'whose': 'account', 'from': where}
    saved = [(place.get('timezone'), where) for place, where in places]
    saved.append((as_dict(read_json(root / 'HISTORY_INTAKE.json')).get('timezone'), 'HISTORY_INTAKE.json'))
    for value, where in saved:
        if usable(value):
            return {'zone': value.strip(), 'whose': 'account', 'from': where}
    return None


def checked_words(now, shown):
    """'Checked on ... (...).' for CAIMAN STATUS.md: in the computer's own time, or when its clock is UTC in the zone the
    folder records (shown), else plainly in UTC."""
    if shown:
        local = in_zone(now, shown['zone'])
        name = zone_name(shown['zone'])
        whose = 'your time zone' if shown['whose'] == 'member' else "your Amazon account's time zone"
        return 'Checked on {} ({}, {}: {}).'.format(plain_time(now, shown['zone']), whose, name, zone_label(local))
    if utc_clock(now):
        return 'Checked on {} UTC.'.format(plain_time(now.astimezone(dt.timezone.utc), 'UTC'))
    return "Checked on {} (the computer's local time: {}).".format(plain_time(now), zone_label(now))


def workspace_zone(folders, now):
    """The zone a workspace's own pages show when the computer's clock is UTC (Caiman 0.3.58, FLAGS P372): the one most
    of its brands have saved (shown_zone for each); when as many have one as another, a member's own zone before an
    Amazon account's, then the first in the workspace's order. {'zone', 'whose', 'from', 'brands': how many have it,
    'of': how many brands} or None when no brand has one saved. Until 0.3.58 the all-brands status fell to UTC when one
    brand differed: 15 of 16 brands had their owner's zone saved on Nov 24 and the page said "6:26 PM UTC" at 11:26 am."""
    found = []
    for folder in folders:
        try:
            found.append(shown_zone(Path(folder), now))
        except Exception:                           # one brand's files never stop the others
            found.append(None)
    saved = [zone for zone in found if zone]
    if not saved:
        return None
    counts = {}
    for zone in saved:
        counts[zone['zone']] = counts.get(zone['zone'], 0) + 1
    order = [zone['zone'] for zone in saved]
    members = {zone['zone'] for zone in saved if zone['whose'] == 'member'}
    name = sorted(counts, key=lambda zone: (-counts[zone], zone not in members, order.index(zone)))[0]
    first = next(zone for zone in saved if zone['zone'] == name and (zone['whose'] == 'member' or name not in members))
    return {'zone': name, 'whose': first['whose'], 'from': first['from'], 'brands': counts[name], 'of': len(found)}


def zone_name(zone):
    """'Mountain time' for America/Denver; '<City> time' for a zone with no everyday name here."""
    return ZONE_WORDS.get(zone) or '{} time'.format(zone.rsplit('/', 1)[-1].replace('_', ' '))


def workspace_checked_words(now, found):
    """'Checked on ... (...).' for the all-brands CAIMAN STATUS.md: as a brand's own page says it when every brand has
    the zone found (or none has one), else in the zone most of them have, with how many (workspace_zone)."""
    if not found or found['brands'] == found['of']:
        return checked_words(now, found)
    local = in_zone(now, found['zone'])
    return 'Checked on {} ({}: {}, the time zone {} of your {} brands have saved).'.format(
        plain_time(now, found['zone']), zone_name(found['zone']), zone_label(local), found['brands'], found['of'])


def one_line(text, limit=300):
    text = ' '.join(str(text or '').split())
    return text if len(text) <= limit else text[:limit - 3] + '...'


def redact(text, limit=400):
    """Error text with each link cut to its host and token-like values hidden."""
    text = ' '.join(str(text or '').split())
    text = re.sub(r'(?i)\b(https?://)(?:[^\s/@]+@)?([^\s/?#]+)\S*', r'\1\2/...', text)
    text = re.sub(r'(?i)\b(bearer|basic)\s+[^\s",;()\[\]]+', r'\1 [hidden]', text)
    text = re.sub(r'(?i)\b(access[_-]?token|refresh[_-]?token|token|authorization|api[_-]?key|secret|password|'
                  r'signature)(\s*[:=]\s*)("?)(?!bearer\b|basic\b)[^\s",;&()\[\]]+', r'\1\2\3[hidden]', text)
    text = re.sub(r'[A-Za-z0-9+/_=-]{40,}', '[hidden]', text)
    return one_line(text, limit)


def plural(count, one, many):
    return one if count == 1 else many


def run_program(command, cwd, seconds, extra_env=None):
    """(exit code, stdout, stderr, None), or (None, '', '', why) when it couldn't start or didn't finish in time.

    Children run with -B and PYTHONDONTWRITEBYTECODE, so they leave no __pycache__ in the member's folder."""
    env = dict(os.environ)
    if extra_env:
        env.update(extra_env)
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    env['PYTHONIOENCODING'] = 'utf-8'
    try:
        done = subprocess.run(command, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=seconds)
    except subprocess.TimeoutExpired:
        return None, '', '', 'it did not finish within {} seconds'.format(seconds)
    except OSError as error:
        return None, '', '', 'it could not start ({})'.format(error)
    return done.returncode, done.stdout.decode('utf-8', 'replace'), done.stderr.decode('utf-8', 'replace'), None


def json_from(text):
    """The JSON object a program printed, or None."""
    text = (text or '').strip()
    if not text:
        return None
    try:
        value = json.loads(text)
    except ValueError:
        start = text.find('{')
        if start <= 0:
            return None
        try:
            value = json.loads(text[start:])
        except ValueError:
            return None
    return value if isinstance(value, dict) else None


def python_command():
    return sys.executable or 'python3'


def make_check(check_id, label, status, member_line, next_step=None, member_next='', short='', details=None):
    return {'id': check_id, 'label': label, 'status': status, 'member_line': member_line,
            'member_next': member_next if status != OK else '',
            'next_step': next_step or 'Nothing to do.', 'short': short, 'details': details or {}}


def guarded(check_id, label, function, *arguments):
    """Run one check. If the check itself fails, say so instead of stopping the others."""
    try:
        return function(*arguments)
    except Exception as error:                      # one broken check must not hide the rest
        return make_check(
            check_id, label, ATTENTION, "Claude couldn't finish checking this.",
            next_step='setup_check.py stopped in this check ({}: {}). Check it by hand from the files (the setup '
                      'check guide, "Every session") and say that this part was checked by hand.'.format(
                          type(error).__name__, one_line(error, 200)),
            member_next='Claude checks this by hand and tells you what it finds.',
            short="Claude couldn't finish checking {}".format(CHECKED_THING.get(label, label)),
            details={'error': '{}: {}'.format(type(error).__name__, one_line(error, 300))})


# ---------------------------------------------------------------- facts from the plugin and the folder

def plugin_version(explicit):
    """(version, where) of the Caiman plugin this file belongs to, or (None, None)."""
    if explicit:
        return explicit.strip(), '--plugin-version'
    candidates = [HERE.parent.parent.parent] if IN_PLUGIN else []
    if os.environ.get('CLAUDE_PLUGIN_ROOT'):
        candidates.append(Path(os.environ['CLAUDE_PLUGIN_ROOT']))
    for root in candidates:
        manifest = as_dict(read_json(root / '.claude-plugin' / 'plugin.json'))
        version = text_value(manifest.get('version'))
        if version and manifest.get('name') == 'caiman-core':
            return version, str(root / '.claude-plugin' / 'plugin.json')
    return None, None


def find_kit_sync():
    """kit-sync's program: the plugin's kit_sync.py next to this script, or, for the kit's SETUP_CHECK.py, the kit's own
    Install tools/install_kit.py (the same file)."""
    path = (HERE.parent.parent / 'kit-sync' / 'scripts' / 'kit_sync.py') if IN_PLUGIN else HERE / KIT_INSTALLER
    return path if path.is_file() else None


def kit_sync_where():
    return ('kit_sync.py is not next to this script (../../kit-sync/scripts/kit_sync.py)' if IN_PLUGIN else
            "the kit's Install tools/install_kit.py is not in the folder this SETUP_CHECK.py is in")


def folder_tier(root):
    """The membership the folder's kit is for: plan_tier in ENTITLEMENTS.json, else the kit's manifest."""
    tier = norm_tier(as_dict(read_json(root / 'ENTITLEMENTS.json')).get('plan_tier'))
    if tier:
        return tier
    manifest = as_dict(read_json(root / 'RELEASE_MANIFEST.json'))
    return norm_tier(manifest.get('kit')) or norm_tier(manifest.get('tier'))


def inside(root, relative):
    """root/relative when relative is a plain path inside the folder, else None."""
    if not isinstance(relative, str) or not relative.strip():
        return None
    parts = [part for part in relative.replace('\\', '/').split('/') if part not in ('', '.')]
    if not parts or relative.startswith(('/', '\\')) or '..' in parts or any(':' in part for part in parts):
        return None
    return root.joinpath(*parts)


def saved_identities(root):
    """(identity, where) for each account record the kit's scripts saved, the active one first."""
    found = []
    pointer = as_dict(read_json(root / '.caiman' / 'active-source-index.json'))
    if pointer:
        if isinstance(pointer.get('identity'), dict):
            found.append((pointer['identity'], '.caiman/active-source-index.json'))
        target = inside(root, pointer.get('path'))
        if target is not None:
            found.append((as_dict(as_dict(read_json(target)).get('identity')), pointer.get('path')))
        if text_value(pointer.get('account_id')):
            found.append(({'account_id': pointer['account_id']}, '.caiman/active-source-index.json'))
    found.append((as_dict(as_dict(read_json(root / 'SOURCE_CAPTURES.json')).get('identity')), 'SOURCE_CAPTURES.json'))
    summary = as_dict(as_dict(read_json(root / 'FIRST_WEEK_STATE.json')).get('support_summary'))
    inputs = inside(root, as_dict(summary.get('operating_inputs')).get('path'))
    if inputs is not None:
        found.append((as_dict(as_dict(read_json(inputs)).get('identity')),
                      as_dict(summary.get('operating_inputs')).get('path')))
    return [(identity, where) for identity, where in found if identity]


def slug_shaped(value):
    """True for an ID shaped like a list_brands slug (lowercase letters, digits and hyphens, not all digits)."""
    return bool(re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', value or '')) and not value.isdigit()


def saved_account(root, tier):
    """(slug, brand name, where) of the Amazon account this business folder is set up for.

    VIP: brand.slug in the VIP Machine's settings. Both tiers: the account the kit saved with the source list
    (source_brand_slug, else account_id, which is the list_brands slug)."""
    name = None
    if tier != 'gls-plus':
        machine, machine_name = machine_folder(root)
        brand = as_dict(as_dict(read_json(machine / 'config' / 'brand.json')).get('brand'))
        slug = text_value(brand.get('slug'))
        if slug:
            return slug, text_value(brand.get('name')), machine_name + '/config/brand.json'
    if tier != 'vip':
        identity = as_dict(as_dict(read_json(root / 'GLS_PLUS_CONFIG.json')).get('identity'))
        name = text_value(identity.get('brand_name'))
        if name and name.startswith('REPLACE_'):
            name = None
    identities = saved_identities(root)
    for identity, where in identities:
        slug = text_value(identity.get('source_brand_slug')) or text_value(identity.get('account_id'))
        if slug:
            labels = [text_value(item.get('account_label')) for item, _ in identities]
            return slug, name or next((label for label in labels if label), None), where
    return None, name, None


# ---------------------------------------------------------------- 1. commands and Python

def check_python():
    shown = '{}.{}.{}'.format(*sys.version_info[:3])
    details = {'version': shown, 'executable': sys.executable, 'system': platform.system()}
    if tuple(sys.version_info[:2]) < MIN_PYTHON:
        return make_check(
            'python', 'Commands and Python', PROBLEM,
            "Claude can run commands, but Python {} is too old for Caiman's tools (they need Python 3.8 or "
            "newer).".format(shown),
            next_step='Install Python 3.8 or newer (on Windows, the caiman skill\'s "Which Python command"; '
                      'elsewhere python.org), then run the setup check again with it. Until then the kit\'s '
                      'scripts can\'t run: say so, and don\'t do their work by hand.',
            member_next="Claude installs a newer Python, or asks you to install it from python.org if it can't.",
            short="Python is too old for Caiman's tools", details=details)
    return make_check('python', 'Commands and Python', OK,
                      'Claude can run commands, and Python {} works.'.format(shown), details=details)


# ---------------------------------------------------------------- 2. the business folder

def check_folder(root, no_write):
    details = {'path': str(root)}
    if not root.exists():
        return make_check(
            'business_folder', 'Business folder', PROBLEM, "Claude can't find your business folder at {}.".format(root),
            next_step="The folder doesn't exist. Ask the member where their business folder is (setup check "
                      'guide, section 1); don\'t search the home folder or guess. For a new business, create it '
                      'with their OK on its name and place. Then run the setup check again.',
            member_next='Tell Claude where your business folder is, or let Claude create one for a new business.',
            short="Claude can't find your business folder", details=details)
    if not root.is_dir():
        return make_check(
            'business_folder', 'Business folder', PROBLEM,
            '{} is a file, not a folder, so it can\'t be your business folder.'.format(root),
            next_step='--project-root names a file. Ask the member which folder is the business folder (setup '
                      'check guide, section 1), then run the setup check again.',
            member_next='Tell Claude which folder is your business folder.',
            short="the business folder Claude was given isn't a folder", details=details)
    if no_write:
        details['write_test'] = 'skipped (--no-write)'
        return make_check('business_folder', 'Business folder', OK, 'Claude can open your business folder.',
                          details=details)
    details['write_test'] = 'passed: ' + STATUS_FILE
    return make_check('business_folder', 'Business folder', OK,
                      'Claude can open your business folder and save files in it.', details=details)


def write_status(root, text):
    """(True, None, None) when CAIMAN STATUS.md was saved; else (False, why, kind), kind 'busy', 'in-the-way' or
    'refused'. The save is the test that Claude can write in the business folder."""
    target = root / STATUS_FILE
    try:
        text = portable_path(text)
        if target.is_symlink() or (target.exists() and not target.is_file()):
            return False, 'something that is not a normal file is already named {}'.format(STATUS_FILE), 'in-the-way'
        with open(str(target), 'wb') as handle:
            handle.write(text.encode('utf-8'))
        return True, None, None
    except OSError as error:
        why = '{} ({})'.format(error.strerror or error, type(error).__name__)
        return False, why, 'busy' if getattr(error, 'winerror', None) in (32, 33) else 'refused'


def folder_write_failed(folder_check, why, kind):
    details = dict(folder_check['details'], write_test='failed: ' + why)
    if kind == 'busy':
        return make_check(
            'business_folder', 'Business folder', ATTENTION,
            "Claude couldn't update {} because another program has it open.".format(STATUS_FILE),
            next_step='{} is open in another program, so it was not updated ({}). Ask the member to close it; the '
                      'next setup check updates it. Other files can still be saved.'.format(STATUS_FILE, why),
            member_next='Close {} if you have it open; Claude updates it next time.'.format(STATUS_FILE),
            short="the status file couldn't be updated", details=details)
    if kind == 'in-the-way':
        return make_check(
            'business_folder', 'Business folder', ATTENTION,
            'Something that isn\'t a normal file is named {} in your business folder, so this summary couldn\'t be '
            'saved there.'.format(STATUS_FILE),
            next_step='{} in the business folder is a folder or a link, so the setup check did not write through '
                      'it. Ask the member before moving it.'.format(STATUS_FILE),
            member_next='Claude asks you what to do with the item named {}.'.format(STATUS_FILE),
            short="the status file couldn't be saved", details=details)
    return make_check(
        'business_folder', 'Business folder', PROBLEM,
        "Claude can't save files in your business folder, so Caiman can't keep its records there.",
        next_step='Saving {} failed: {}. The app may have given read-only access, or the folder\'s permissions keep '
                  'Claude out: ask for folder access again (setup check guide, section 1). Kit installs, Deep Seed and '
                  'the VIP Machine all need to save files here.'.format(STATUS_FILE, why),
        member_next="Claude asks the Claude app for access to save files in your folder; you approve it.",
        short="Claude can't save files in your business folder", details=details)


# ---------------------------------------------------------------- 3. the kit

def compare_versions(core, plugin):
    have, need = parse_version(core or ''), parse_version(plugin or '')
    if have is None:
        return 'older'                              # kits from before 0.3.1 have no core_version
    if need is None:
        return 'plugin-version-unknown'
    return 'older' if have < need else ('newer' if have > need else 'current')


def kit_name(tier, number):
    return '{} kit'.format(TIER_NAMES.get(tier, 'Caiman')) + (' (version {})'.format(number) if number else '')


def kit_result(verdict, tier, number, plugin, details, leftovers=None, locked=None):
    """The kit check for a kit-sync status (or the same verdict worked out from the files)."""
    name = kit_name(tier, number)
    details = dict(details, kit_verdict=verdict)    # Caiman 0.3.38: the folder's next step for the portal reads it
    said = 'kit-sync status: {}'.format(verdict) if details.get('source') == 'kit-sync status' else (
        'From the files ({}): {}'.format(details.get('source'), verdict))
    if verdict == 'refresh_pending':
        prerequisite = text_value(details.get('prerequisite'))
        return make_check(
            'kit', 'Kit', ATTENTION,
            'The {} files are installed. The refresh still needs to finish before using recommendations.'.format(name),
            next_step=(prerequisite or 'Check the pending step in kit-sync status. Follow its instructions and '
                      'repeat the same install.') + ' On a scheduled run, report the unfinished refresh and leave '
                      'recommendations open.',
            member_next=prerequisite or 'Finish the pending kit update before using recommendations.',
            short='kit refresh pending', details=details)
    if verdict == 'current' and not leftovers:
        return make_check('kit', 'Kit', OK, 'Your {} is up to date.'.format(name), details=details)
    if verdict == 'current':
        return make_check(
            'kit', 'Kit', ATTENTION,
            'Your {} is up to date, but files from earlier kits are still in the folder. Claude tidies them up with a '
            'kit update (nothing is deleted).'.format(name),
            next_step='{} with leftovers from earlier kits ({}). Run the kit-sync install again (get_kit_download, '
                      'then install): it moves them to _previous-kit/.'.format(said, ', '.join(sorted(leftovers))),
            member_next=KIT_UPDATE_NEXT, short='old kit files need tidying up', details=details)
    if verdict == 'missing':
        return make_check(
            'kit', 'Kit', PROBLEM,
            "There's no Caiman kit in this folder yet, so Caiman's guides and tools aren't here.",
            next_step='{}. Install the kit with kit-sync (the caiman skill, section 3); for a new business, Deep Seed '
                      'starts with it.'.format(said),
            member_next='Claude installs the kit. It never touches your own files.',
            short="there's no Caiman kit in this folder yet", details=details)
    if verdict == 'newer':
        return make_check(
            'kit', 'Kit', ATTENTION,
            'Your {} is newer than the Caiman plugin in the Claude app. Everything works; the plugin needs an '
            'update.'.format(name),
            next_step='{} (kit {}, plugin {}). The kit can stay; tell the member to update the Caiman plugin ({}) '
                      'and start a new task. If it still reports an older version after updating on claude.ai, '
                      'quit and reopen Claude, remove and re-add the Caiman marketplace '
                      '(VoltageDM/caimandata-AI-plugin), or in Claude Code CLI run: claude plugin marketplace '
                      'update caimandata, then claude plugin install caiman-core@caimandata (see TROUBLESHOOTING.md).'.format(
                          said, details.get('kit_core_version'), plugin, PLUGIN_UPDATE_WHERE),
            member_next='Update the Caiman plugin on claude.ai (or in the Claude app): open Plugins > Add > '
                        'Manage marketplaces > caimandata-AI-plugin > Check for updates (the plugin page itself has '
                        'no Update button, and updating on claude.ai also refreshes the Claude Desktop app / Code '
                        'tab), then start a new task.',
            short='the Caiman plugin needs an update', details=details)
    if verdict == 'other-tier':
        return make_check(
            'kit', 'Kit', ATTENTION, "This folder has the {}, which isn't the one for your membership.".format(name),
            next_step="{}. Switching keeps the member's files; with their OK, run the kit-sync install with "
                      "--switch-tier (kit-sync's guide, \"Switching tiers\").".format(said),
            member_next='Claude switches the kit once you say so. Your files stay as they are.',
            short='the kit is for the other membership', details=details)
    if verdict == 'skills-blocked':
        return make_check(
            'kit', 'Kit', ATTENTION,
            "The Claude app doesn't let Claude look inside the skills folder in your business folder, so it can't "
            "check your kit's skills.",
            next_step="{}. Check that Claude lists the kit's skills (for example vip-machine on VIP); if it doesn't, "
                      "the setup check guide, section 4, has the one step the member does by hand.".format(said),
            member_next="If Caiman's skills don't show up, Claude walks you through copying them in (one step by "
                        "hand).",
            short="Claude can't check the kit's skills", details=details)
    if verdict == 'skills-locked':
        return make_check(
            'kit', 'Kit', ATTENTION,
            'Some skill folders in your business folder are open in another program or locked, so Claude can\'t '
            'check them.',
            next_step="{} ({}). kit-sync's guide, \"If a skill folder is locked\": the member closes the program "
                      "or fixes the permissions, then run status again.".format(said, ', '.join(locked or []) or
                                                                               'see details'),
            member_next="Close the program that has them open (or fix the folder's permissions); Claude then checks "
                        "again.",
            short='some skill folders are locked', details=details)
    if verdict == 'plugin-version-unknown':
        return make_check(
            'kit', 'Kit', ATTENTION,
            "Your {} is installed, but this check couldn't tell whether it's the latest.".format(name),
            next_step="Couldn't compare the kit (core_version {}) with the plugin: neither kit-sync nor the plugin's "
                      ".claude-plugin/plugin.json was reachable from where setup_check.py ran (the business folder's own "
                      "SETUP_CHECK.py, or a copy, can't see the plugin). Read the version in the Caiman plugin's "
                      ".claude-plugin/plugin.json with your file tools and run it again with --plugin-version "
                      "<that version>, or compare core_version by hand.".format(
                          details.get('kit_core_version')),
            member_next='Claude checks the kit version another way.',
            short="the kit's version couldn't be checked", details=details)
    lines = {
        'older': 'Your {} needs an update. Claude does it for you and keeps everything you made.'.format(name),
        'skills-missing': "Some of your kit's skills are missing. Claude puts them back with a kit update.",
        'skills-older': "Some of your kit's skills aren't the kit's version. Claude updates them and saves the old "
                        "copies.",
        'vip-machine-older': "Your VIP Machine's program is older than your kit. Claude updates it; your VIP Machine "
                             "records and settings stay as they are.",
        'claude-md-older': "Your CLAUDE.md still has an earlier kit's instructions. Claude replaces them with a kit "
                           "update and keeps your own notes.",
        'rules-older': "Your CLIENT_RULES.md doesn't have this kit's block of Caiman's rules yet. Claude adds it with a "
                       "kit update and keeps your own rules as they are.",
    }
    how = {
        'vip-machine-older': 'Run the kit-sync install again (or RUNTIME_UPDATE.py update from the business folder).',
    }.get(verdict, 'Update it with kit-sync (get_kit_download, then install), as the caiman skill, section 3, says.')
    return make_check(
        'kit', 'Kit', ATTENTION,
        lines.get(verdict, 'Your kit needs attention. Claude takes care of it with a kit update.'),
        next_step='{}{}. {} Then run the setup check again.'.format(
            said, '' if verdict in lines else " (a status this check doesn't know; read kit-sync's message)", how),
        member_next=KIT_UPDATE_NEXT, short='the kit needs an update', details=details)


def kit_from_status(data, tier, plugin):
    verdict = text_value(data.get('status')) or 'unknown'
    installed = as_dict(data.get('installed'))
    if verdict in ('current', 'newer') and (data.get('refresh_pending') or installed.get('refresh_pending')):
        verdict = 'refresh_pending'
    tier = tier or norm_tier(installed.get('tier'))
    number = text_value(installed.get('version'))
    core = text_value(installed.get('core_version'))
    plugin = text_value(data.get('plugin_version')) or plugin
    details = {'source': 'kit-sync status', 'kit_sync_status': verdict, 'tier': tier, 'kit_version': number,
               'kit_core_version': core, 'plugin_version': plugin, 'kit_sync_message': data.get('message')}
    if verdict == 'refresh_pending':
        details['prerequisite'] = text_value(data.get('prerequisite')) or text_value(installed.get('prerequisite'))
    if verdict == 'current' and not text_value(data.get('plugin_version')):
        verdict = compare_versions(core, plugin)    # kit-sync couldn't see the plugin, so it didn't compare
        details['compared_by'] = 'setup_check.py'
    leftovers = []
    for key, one, many in (('earlier_kit_files', 'file from the July to September 2026 kits',
                            'files from the July to September 2026 kits'),
                           ('old_skill_copies', 'unchanged skill copy from earlier kits',
                            'unchanged skill copies from earlier kits'),
                           ('retired_parts', 'retired kit part', 'retired kit parts')):
        if data.get(key):
            count = len(data[key]) if isinstance(data[key], list) else 1
            leftovers.append('{} {}'.format(count, plural(count, one, many)))
            details[key] = data[key]
    for key in ('missing_skills', 'older_skills', 'locked_skills'):
        if data.get(key):
            details[key] = data[key]
    return kit_result(verdict, tier, number, plugin, details, leftovers, data.get('locked_skills'))


def kit_from_files(root, tier, plugin, why):
    """The fallback: compare core_version in RELEASE_MANIFEST.json with the plugin's version."""
    details = {'source': 'RELEASE_MANIFEST.json', 'tier': tier, 'plugin_version': plugin,
               'kit_sync': "kit-sync status didn't run: {}".format(why)}
    manifest_path = root / 'RELEASE_MANIFEST.json'
    manifest = read_json(manifest_path)
    if not isinstance(manifest, dict):
        versions = root / '.caiman' / 'kit-versions'
        try:
            side = versions.is_dir() and any(
                (child / 'RELEASE_MANIFEST.json').is_file() or (child / 'CLIENT_START.py').is_file()
                for child in versions.iterdir() if child.is_dir())
        except OSError:
            side = False
        if side:
            details['source'] = 'a kit an older installer put in .caiman/kit-versions/'
            return kit_result('older', tier, None, plugin, details)
        if manifest_path.exists():
            cloud_only = False
            try:
                with open(str(manifest_path), 'rb') as handle:
                    handle.read(1)
            except OSError as error:
                cloud_only = online_only(error)
            if cloud_only:
                # the review of 0.3.54: an online-only version file isn't a bad copy, and a kit-sync install can't help
                # until the folder is on this computer; the Kit files line beside this one has the fix
                return make_check(
                    'kit', 'Kit', ATTENTION, "Claude couldn't read your kit's version file, so it can't tell which kit "
                                             "you have.",
                    next_step="RELEASE_MANIFEST.json is there but is online-only in a cloud folder (errno 35), so it can't be "
                              "read here. The Kit files line has the fix: the business folder made available offline. Don't "
                              "run a kit-sync install for this; check again once the folder has downloaded.",
                    member_next='Make your business folder available offline (the Kit files line says how), then ask Claude '
                                'to check again.',
                    short="the kit's version file is online-only",
                    details=dict(details, kit_verdict='manifest-online-only'))
            return make_check(
                'kit', 'Kit', ATTENTION, "Claude couldn't read your kit's version file, so it can't tell which kit "
                                         "you have.",
                next_step="RELEASE_MANIFEST.json is there but can't be read as JSON. Run kit-sync status; the kit-sync "
                          "install puts a good copy back.",
                member_next=KIT_UPDATE_NEXT, short="the kit's version file can't be read",
                details=dict(details, kit_verdict='manifest-unreadable'))
        return kit_result('missing', tier, None, plugin, details)
    tier = tier or norm_tier(manifest.get('kit')) or norm_tier(manifest.get('tier'))
    number = text_value(manifest.get('version'))
    core = text_value(manifest.get('core_version')) or text_value(as_dict(manifest.get('plugin')).get('version'))
    details.update(tier=tier, kit_version=number, kit_core_version=core)
    verdict = compare_versions(core, plugin)
    marker = as_dict(read_json(root / '.caiman' / 'active-guidance.json')) if verdict in ('current', 'newer') else {}
    if marker.get('refresh_pending'):
        verdict = details['kit_status'] = 'refresh_pending'
        details['prerequisite'] = text_value(marker.get('refresh_prerequisite'))
    return kit_result(verdict, tier, number, plugin, details)


def check_kit(root, tier, plugin):
    program = find_kit_sync()
    why = kit_sync_where()
    if program is not None:
        code, out, err, failed = run_program(
            [python_command(), '-B', str(program), 'status', '--folder', str(root), '--json'], root, KIT_SYNC_SECONDS)
        data = json_from(out)
        if failed:
            why = 'kit_sync.py status: ' + failed
        elif data is None or not text_value(data.get('status')):
            why = 'kit_sync.py status answered in a way this check can\'t read (exit {}): {}'.format(
                code, one_line(err or out, 300))
        elif data.get('status') in ('error', 'needs-confirmation'):
            why = 'kit_sync.py status stopped: {}'.format(one_line(data.get('message'), 300))
        else:
            if data.get('status') in ('current', 'newer', 'refresh_pending') and not data.get('prerequisite'):
                marker = as_dict(read_json(root / '.caiman' / 'active-guidance.json'))
                if marker.get('refresh_pending'):
                    data['refresh_pending'] = True
                    data['prerequisite'] = marker.get('refresh_prerequisite')
            return kit_from_status(data, tier, plugin)
    result = kit_from_files(root, tier, plugin, why)
    if program is not None and result['status'] == OK:
        # kit-sync is here but didn't answer: the versions match, but its fuller check (skills, VIP Machine,
        # CLAUDE.md) didn't run, so this isn't an all-clear.
        return make_check(
            'kit', 'Kit', ATTENTION,
            "Your {} looks up to date, but Claude couldn't run the full kit check.".format(
                kit_name(result['details'].get('tier'), result['details'].get('kit_version'))),
            next_step="kit-sync status didn't run ({}). The kit's core_version matches the plugin, but its skills, "
                      "VIP Machine and CLAUDE.md weren't checked. Run it yourself: python3 \"{}\" status --folder "
                      "\"<business folder>\", and act on its status (the caiman skill, section 3).".format(
                          why, program),
            member_next='Claude runs the kit check again and tells you if anything needs updating.',
            short="the full kit check didn't run", details=dict(result['details'], kit_verdict='not-checked'))
    result['next_step'] += " (kit-sync status didn't run, so this compares versions only: {})".format(why)
    return result


# Caiman 0.3.54 (FLAGS P303, a member's flag of Nov 17, 2026): a business folder in Dropbox set to online-only. 881 of the
# kit's 1,409 files couldn't be read from the Cowork shell (errno 35, "Resource deadlock avoided": a cloud-only file read
# by a process that can't download it), so the weekly refresh, the dashboard and the rest failed one by one, and a
# scheduled run lost about an hour. WEEKLY_REFRESH.py says so for the saved files it reads (FLAGS P75); the kit's own
# files were never checked. The setup check reads the first byte of each file the kit's RELEASE_MANIFEST.json lists.
ONLINE_ONLY_SHOWN = 5


def online_only(error):
    """Whether an OSError is a cloud-only file this process can't download (Dropbox's online-only files: EDEADLK)."""
    return isinstance(error, OSError) and (error.errno == errno.EDEADLK or 'deadlock avoided' in str(error).lower())


def check_kit_readable(root):
    """Caiman 0.3.54 (FLAGS P303): a problem line when files the kit's RELEASE_MANIFEST.json lists can't be read here
    because they are online-only in a cloud folder; None when each one reads (or there is no manifest to go by).

    The review of 0.3.54: (1) when RELEASE_MANIFEST.json itself was online-only there was no list to go by and no line,
    and the Kit line beside it said the version file "can't be read as JSON" with a kit-sync fix that can't help: the
    manifest that can't be read for that reason is this line now. (2) The line named one cloud service whatever the
    folder was in: it says a cloud folder, with that service's steps as the example."""
    fix = ('ask the member to make the business folder available offline (in Dropbox: right-click the folder, Make '
           'available offline; iCloud Drive, OneDrive and Google Drive have the same choice under their own name), wait for '
           'it to download, and run the check again. Staging each file through the device tools downloads it too, but '
           'slowly: a whole kit took about an hour.')
    member_next = ('Make your business folder available offline (in Dropbox: right-click it, then Make available offline; '
                   'iCloud Drive, OneDrive and Google Drive have the same choice), let it finish downloading, then ask '
                   'Claude to check again.')
    manifest = root / 'RELEASE_MANIFEST.json'
    try:
        if manifest.is_file():
            with open(str(manifest), 'rb') as handle:
                handle.read(1)
    except OSError as error:
        if online_only(error):
            return make_check(
                'kit_files', 'Kit files', PROBLEM,
                "Your kit's files are online-only in a cloud folder, so Claude can't read them here.",
                next_step=("RELEASE_MANIFEST.json itself couldn't be read: it is online-only in a cloud folder (errno 35, "
                           "resource deadlock avoided), so the kit's version and its other files can't be checked, and the "
                           "kit's scripts fail as they open their files. A kit-sync install is not the fix: " + fix[0].upper() + fix[1:]),
                member_next=member_next, short='kit files are online-only in a cloud folder',
                details={'online_only': None, 'of': None, 'first': ['RELEASE_MANIFEST.json'], 'manifest': True})
        return None
    files = as_dict(as_dict(read_json(manifest)).get('files'))
    stuck, total = [], 0
    for rel in sorted(files):
        path = root / rel
        try:
            if not path.is_file():
                continue
            total += 1
            with open(str(path), 'rb') as handle:
                handle.read(1)
        except OSError as error:
            if online_only(error):
                stuck.append(rel)
    if not stuck:
        return None
    return make_check(
        'kit_files', 'Kit files', PROBLEM,
        "{} of your kit's {} files are online-only in a cloud folder, so Claude can't read them here.".format(len(stuck), total),
        next_step=("{} of the {} files RELEASE_MANIFEST.json lists couldn't be read: they are online-only in a cloud folder "
                   "(errno 35, resource deadlock avoided), {}{}. The kit's scripts fail as they open them, so {}").format(
                       len(stuck), total, ', '.join(stuck[:ONLINE_ONLY_SHOWN]),
                       ' and {} more'.format(len(stuck) - ONLINE_ONLY_SHOWN) if len(stuck) > ONLINE_ONLY_SHOWN else '', fix),
        member_next=member_next,
        short='kit files are online-only in a cloud folder', details={'online_only': len(stuck), 'of': total,
                                                                      'first': stuck[:ONLINE_ONLY_SHOWN]})


RELEASE_NAME = re.compile(r'\b(\d{4}-\d{2}-\d{2})-(vip|gls-plus)-v(\d+)\b')


def live_kit_from(text):
    """{'release', 'tier', 'number'} from --live-kit: a release name, or @ and a file (or JSON) holding
    get_kit_download's result. Only the release name is read from it; the download link is never kept."""
    raw = (text or '').strip()
    if raw.startswith('@'):
        try:
            with open(os.path.expanduser(raw[1:].strip()), 'r', encoding='utf-8-sig') as handle:
                raw = handle.read(2 * 1024 * 1024)
        except OSError:
            return None
    match = RELEASE_NAME.search(raw)
    if not match:
        return None
    return {'release': match.group(0), 'tier': match.group(2), 'number': int(match.group(3))}


def kit_number(value):
    if isinstance(value, int) and not isinstance(value, bool):   # Caiman 0.3.43: kits.json holds numbers
        return value if value >= 0 else None
    match = re.fullmatch(r'v?(\d+)', text_value(value) or '')
    return int(match.group(1)) if match else None


PLUGIN_KITS_FILE = 'kits.json'                     # Caiman 0.3.43 (FLAGS P198): the plugin's references/kits.json
# Caiman 0.3.54 (FLAGS P305, a member's flag): the Claude app's menus change, so the steps say where to look and what the
# buttons were called when this release was made (Claude's help pages, read Nov 18, 2026), never one fixed path.
PLUGIN_UPDATE_WHERE = (
    'on claude.ai (or in the Claude app), open Plugins > Add > Manage marketplaces > caimandata-AI-plugin > '
    'Check for updates — the Caiman plugin page itself has no Update button, and updating the claude.ai copy also '
    'refreshes the Claude Desktop app / Code tab (turning Sync automatically on keeps it current). If the menus '
    'look different, Claude\'s help page "Use plugins in Claude" (support.claude.com) has the current steps'
)
PLUGIN_BEHIND_STEPS = (
    'Tell the member to update the Caiman plugin (' + PLUGIN_UPDATE_WHERE + ') and start a new task. '
    'If the Claude Desktop app or Code tab still reports an older version after updating on claude.ai, quit and '
    'reopen Claude, or in Claude Code CLI run: claude plugin marketplace update caimandata, then claude plugin '
    'install caiman-core@caimandata (and turn marketplace auto-update on via /plugin > Marketplaces > caimandata). '
    'Fallback marketplace refresh steps are in the kit\'s TROUBLESHOOTING.md.')
PLUGIN_BEHIND_MEMBER = (
    'A newer Caiman plugin is out. On claude.ai (or in the Claude app), open Plugins > Add > Manage marketplaces > '
    'caimandata-AI-plugin > Check for updates (the plugin page itself has no Update button, and updating on claude.ai '
    'also refreshes the Claude Desktop app / Code tab), then start a new task.')


def plugin_kit_number(tier, plugin, details):
    """Caiman 0.3.43 (FLAGS P198): the kit number this plugin goes with for the membership, or None: in the plugin, from
    its references/kits.json (only when that file names this plugin's version); in the kit's own copy (SETUP_CHECK.py),
    the folder's kit number when the kit's core_version is this plugin's version."""
    if not tier or not plugin:
        return None
    if IN_PLUGIN:
        data = as_dict(read_json(HERE.parent / 'references' / PLUGIN_KITS_FILE))
        if data.get('schema') == 'caiman.plugin-kits.v1' and text_value(data.get('plugin')) == plugin:
            return kit_number(as_dict(data.get('kits')).get(tier))
        return None
    core = text_value((details or {}).get('kit_core_version'))
    if core and core == plugin and (details or {}).get('tier') == tier:
        return kit_number((details or {}).get('kit_version'))
    return None


def with_plugin_behind(kit, live, tier, plugin):
    """Caiman 0.3.43 (FLAGS P198): when the kit members get now is past the kit this plugin goes with, a newer plugin is
    out: details.plugin_status "behind" (with plugin_kit, the number this plugin goes with), attention at least, and the
    steps that update the plugin in the Claude app and in the desktop app's Code tab."""
    details = kit['details']
    expected = plugin_kit_number(tier, plugin, details)
    if expected is None or live is None or live['number'] <= expected:
        if expected is not None and live is not None:
            details['plugin_status'] = 'current'
            details['plugin_kit'] = expected
        return kit
    details['plugin_status'] = 'behind'
    details['plugin_kit'] = expected
    if details.get('kit_verdict') == 'newer':
        return kit                                  # the kit line already says the plugin needs an update (R4)
    words = ('The Caiman plugin here ({}) is behind the newest: the kit members get now ({}) goes with a newer plugin '
             'than the kit this one ships with (kit {}). ').format(plugin, live['release'], expected)
    line = ' A newer Caiman plugin is out too; the plugin needs an update.'
    kit['status'] = ATTENTION if kit['status'] == OK else kit['status']
    kit['member_line'] = (kit.get('member_line') or '').rstrip() + line
    kit['next_step'] = ((kit.get('next_step') or '').rstrip() + ' ' + words + PLUGIN_BEHIND_STEPS).strip()
    # The kit's own member_next stays first and whole: the download-site rewrite matches on it (startswith)
    kit['member_next'] = ((kit.get('member_next') or '').rstrip() + ' ' + PLUGIN_BEHIND_MEMBER).strip()
    short = (kit.get('short') or '').rstrip()
    # One item in the headline (it joins the shorts with "; "): "a newer kit and a newer Caiman plugin are out"
    kit['short'] = ('a newer kit and a newer Caiman plugin are out' if short == 'a newer kit is out'
                    else (short + ' and ' if short else '') + 'a newer Caiman plugin is out')
    return kit


def with_live_kit(kit, lives, unreadable, tier, connector, plugin=None):
    """The kit check, compared with the kit members get now (the release given for this folder's membership). A
    newer kit on the server is a kit update due now, even when the folder's kit matches this plugin. Caiman 0.3.43
    (FLAGS P198): a live kit past the kit this plugin goes with also says the plugin is behind (with_plugin_behind)."""
    details = kit['details']
    folder_tier = tier or details.get('tier')
    live = lives.get(folder_tier) if folder_tier else (next(iter(lives.values())) if len(lives) == 1 else None)
    if live is None:
        if kit['status'] != PROBLEM and (lives or unreadable or connector == 'ok'):
            details['live_kit'] = 'not checked'
            if unreadable:
                details['live_kit_note'] = "--live-kit couldn't be read ({}); a release looks like 2026-10-14-vip-v56".format(
                    ', '.join(unreadable))
            elif lives:
                details['live_kit_note'] = 'no release was given for this membership'
            kit['next_step'] = (kit.get('next_step') or '') + (
                " The kit wasn't compared with the one members get now. Next session, pass --live-kit with the release "
                "get_kit_download names for this folder's membership; if that tool isn't listed or fails, carry on "
                'without it.')
        return kit
    details['live_kit'] = live['release']
    have = kit_number(details.get('kit_version'))
    if kit['status'] == PROBLEM or have is None or have >= live['number']:
        return with_plugin_behind(kit, live, folder_tier or live['tier'], plugin)
    name = kit_name(folder_tier or live['tier'], None)
    details['kit_status'] = 'update_due'
    return with_plugin_behind(make_check(
        'kit', 'Kit', ATTENTION,
        'A newer {} is out (version {}; this folder has version {}). Claude updates it now and keeps everything you '
        'made.'.format(name, live['number'], have),
        next_step=('The kit members get now is {} and this folder has kit {}. Update it now, before anything else in '
                  'this session (Deep Seed and the member\'s request included): call get_kit_download for a fresh link '
                  'and run the kit-sync install (the caiman skill, section 3). If kit-sync says the new kit goes with a '
                  'newer Caiman plugin, it still installs; tell the member to update the plugin (' + PLUGIN_UPDATE_WHERE + ') '
                  'and start a new task; if it still reports an older version, walk them through '
                  'the kit\'s TROUBLESHOOTING.md. Then run the setup check again. In a '
                  'scheduled or routine run, don\'t '
                  'update: say in the run\'s summary that a newer kit is due; the next session with the member updates '
                  'it.').format(live['release'], have),   # Caiman 0.3.58 (the release review): format the whole sentence
        member_next=KIT_UPDATE_NEXT, short='a newer kit is out', details=details), live, folder_tier or live['tier'], plugin)


def kit_report(kit, plugin, status):
    """What record_kit_state receives: versions and statuses only, nothing about the business."""
    details = as_dict((kit or {}).get('details'))
    live = details.get('live_kit')
    state = details.get('kit_status') or {OK: 'current'}.get((kit or {}).get('status')) or (
        text_value(details.get('kit_sync_status')) or ('missing' if (kit or {}).get('status') == PROBLEM else 'attention'))
    return {'kit_tier': details.get('tier'), 'kit_version': kit_number(details.get('kit_version')),
            'live_kit_release': live if isinstance(live, str) and RELEASE_NAME.fullmatch(live) else None,
            'kit_status': state, 'setup_status': status}


WORKSPACE_ID_FILE = '.caiman/workspace-id.json'
FOLDER_ID_KEYS = ('folder_id', 'deep_seed', 'store_id')
NEXT_STEP_KEY = 'next_step'                         # Caiman 0.3.38, sent once the tool lists it
EXTRA_KEYS = FOLDER_ID_KEYS + (NEXT_STEP_KEY,)
# The kinds of step a folder can wait for, most pressing first (a problem always comes before an attention item).
NEXT_STEP_REASONS = ('kit_update', 'plugin_update', 'connect_seller_central', 'connect_ads', 'deep_seed',
                     'vip_machine_setup', 'other', 'reports_due')
# The kit check's verdicts that a kit update (kit-sync's install) puts right: kit_update. A kit newer than the plugin is a
# plugin update; the other kit lines (the other membership's kit, a skills folder Claude can't read or that is locked, a
# version that couldn't be compared, a check that broke) are other.
KIT_UPDATE_VERDICTS = ('current', 'refresh_pending', 'missing', 'older', 'skills-missing', 'skills-older', 'vip-machine-older',
                       'claude-md-older', 'rules-older', 'manifest-unreadable')


def folder_id(root):
    """The folder's stable ID: the one kit-sync made when it installed the kit (.caiman/workspace-id.json, kept by every
    update). Never made here: a folder without a kit has none yet, and a damaged or unreadable file gives None."""
    try:
        data = as_dict(read_json(Path(root) / WORKSPACE_ID_FILE))
        if data.get('schema') != 'caiman.workspace-id.v1':
            return None
        return str(uuid.UUID(str(data.get('id'))))
    except Exception:                               # a file that can't be read is an unknown ID, never a stopped check
        return None


def deep_seed_state(checks):
    """'done' when the Deep Seed check is ok and its last step on VIP (the VIP Machine) isn't open, the same test as the
    Deep Seed line's "done apart from its last step"; 'not_finished' when Deep Seed or that last step is still to do; None
    when the check didn't run or broke (unknown, never "not finished")."""
    deep = next((item for item in checks if item.get('id') == 'deep_seed'), None)
    details = as_dict((deep or {}).get('details'))
    if not deep or deep.get('status') not in (OK, ATTENTION) or details.get('error'):
        return None                                 # not run, or the check broke (guarded() answers attention + error)
    if deep['status'] == ATTENTION:
        return 'not_finished'
    # deep_seed_last_step's own test, so this always agrees with the Deep Seed line in CAIMAN STATUS.md.
    open_step = 'business_view' in details and any(
        item.get('id') == 'vip_machine' and item.get('status') != OK and LAST_STEP in (item.get('member_line') or '')
        for item in checks)
    return 'not_finished' if open_step else 'done'


def store_slug(checks):
    """The connector brand slug this folder works on, as the connector check matched it: the slug a VIP Machine is linked
    to, else the folder's own saved slug, and only when list_brands returned it and the check is ok. None otherwise (no
    account chosen yet, a files-only view, an older account name still to confirm, or another brand's slug)."""
    connector = next((item for item in checks if item.get('id') == 'connector'), None) or {}
    details = as_dict(connector.get('details'))
    if details.get('connector') != 'ok':
        return None
    returned = [value for value in (details.get('brands_returned') or []) if isinstance(value, str)]
    # with_connections records the slug it matched (it runs only after a match), also when a connection the
    # membership needs is off and the check says attention or problem: the store is known, its connection isn't on.
    listed = text_value(as_dict(details.get('connections')).get('brand_slug'))
    if listed and listed in returned:
        return listed
    if connector.get('status') != OK:
        return None
    for candidate in (details.get('connector_slug'), details.get('saved_slug')):
        value = text_value(candidate)
        if value and value in returned:
            return value
    return None


def check_reason(item):
    """The kind of step one open check line waits for (Caiman 0.3.38)."""
    kind, details = item.get('id'), as_dict(item.get('details'))
    if kind == 'kit':
        verdict = details.get('kit_verdict')
        if details.get('kit_status') == 'update_due' and not details.get('error'):
            return 'kit_update'                     # a newer kit is out (--live-kit)
        if details.get('error') or verdict not in KIT_UPDATE_VERDICTS + ('newer',):
            return 'other'
        return 'plugin_update' if verdict == 'newer' else 'kit_update'
    if kind == 'connector':
        off = details.get('not_connected') or []
        if 'Seller Central' in off:
            return 'connect_seller_central'
        return 'connect_ads' if 'Amazon Ads' in off else 'other'
    if kind == 'reauth':                            # Caiman 0.3.45: the member reconnects Seller Central
        return 'connect_seller_central'
    if kind == 'deep_seed':
        return 'deep_seed'
    if kind == 'vip_machine':
        if LAST_STEP in (item.get('member_line') or ''):
            return 'vip_machine_setup'
        return 'reports_due' if details.get('preflight_status') == 'refresh-required' else 'other'
    if kind == 'ratings':
        return 'reports_due'                        # read again at the weekly review, like the reports
    return 'other'


def next_step_reason(checks):
    """What the folder waits for, in one word for the Caiman portal (Caiman 0.3.38): none when every line is ok, else the
    most pressing open line's kind: a problem before an attention item, then NEXT_STEP_REASONS' order. reports_due is
    last: the weekly review refreshes them on its own, so a folder whose only items are reports due is set up."""
    open_items = [item for item in checks if item.get('status') in (PROBLEM, ATTENTION)
                  and item.get('id') != 'runs']         # runs go to the portal in their own field (Caiman 0.3.42)
    if not open_items:
        return 'none'
    rank = min((0 if item['status'] == PROBLEM else 1, NEXT_STEP_REASONS.index(check_reason(item)))
               for item in open_items)
    return NEXT_STEP_REASONS[rank[1]]


# ---------------------------------------------------------------- runs and schedules (Caiman 0.3.42, R2)

RUNS_KEY = 'runs'                                   # Caiman 0.3.42, sent once the tool lists it
ALL_KEYS = EXTRA_KEYS + (RUNS_KEY,)
SKILL_USE_KEY = 'skill_use'                         # Caiman 0.3.59 (FLAGS F197, ask 92), sent once the tool lists it
WORKSPACE_KEYS = ALL_KEYS + (SKILL_USE_KEY,)        # Caiman 0.3.62 (FLAGS P451): what a workspace's merge carries a brand
WATCHDOG_SECONDS = 15


def kit_guide(root):
    """The folder the kit's scripts are in: the guide .caiman/active-guidance.json names, when it is inside the business
    folder, else the business folder itself."""
    pointer = as_dict(read_json(Path(root) / '.caiman' / 'active-guidance.json'))
    relative = pointer.get('guidance_relative')
    if isinstance(relative, str) and relative and relative != '.':
        target = (Path(root) / relative).resolve()
        if target == Path(root).resolve() or Path(root).resolve() in target.parents:
            return target
    return Path(root)


def watchdog(root, no_write=False):
    """What the kit's WATCHDOG.py says (Caiman 0.3.42): runs that stalled, routines that were missed, runs that failed and
    the runs summary for the portal. None when the kit has no watchdog yet or it couldn't run."""
    program = kit_guide(root) / 'WATCHDOG.py'
    if not program.is_file():
        return None
    command = [python_command(), '-B', str(program), '--project-root', str(root)] + (['--no-save'] if no_write else [])
    code, out, err, failed = run_program(command, root, WATCHDOG_SECONDS)
    found = json_from(out) if not failed and code == 0 else None
    return found if isinstance(found, dict) and found.get('schema') == 'caiman.watchdog.v1' else None


def runs_check(watch):
    """The Runs and schedules line: attention when a run stalled, a routine was missed or a run failed; ok when approved
    routines are watched and on time; None (no line) when nothing is scheduled and nothing went wrong."""
    if not watch:
        return None
    problems = watch.get('problems') or []
    details = {'problems': problems[:10], 'runs': watch.get('runs') or [], 'open_events': watch.get('open_events'),
               'routines_watched': watch.get('routines_watched') or []}
    if problems:
        kinds = sorted({problem.get('kind') for problem in problems})
        return make_check('runs', 'Runs and schedules', ATTENTION, watch.get('member_line') or 'A run needs a look.',
                          next_step=watch.get('next_step') or 'Read WATCHDOG.py\'s problems and deal with each.',
                          member_next='Claude checks why and tells you what only you can fix.',
                          short='{} {}'.format(len(problems), 'run needs a look' if len(problems) == 1 else
                                               'runs need a look ({})'.format(', '.join(kinds))),
                          details=details)
    two = watch.get('two_at_once') or []
    if two:                                         # Caiman 0.3.42 (H2): two sessions on one folder, both still going
        details['two_at_once'] = two[:10]
        return make_check('runs', 'Runs and schedules', ATTENTION, watch.get('member_line') or
                          'Two sessions are working this folder at once.',
                          next_step=watch.get('next_step') or 'Carry on only with work that doesn\'t overlap the other run.',
                          member_next='Finish or close the other session\'s work first, or tell Claude it can go on.',
                          short='two sessions on this folder at once', details=details)
    if not details['routines_watched']:
        return None
    observed = [item.get('routine') for item in watch.get('observed') or [] if isinstance(item, dict)]
    if observed:                                    # Caiman 0.3.42 (H3): a routine in observe mode is reported, never missed
        details['observed'] = observed
    return make_check('runs', 'Runs and schedules', OK, watch.get('member_line') or 'Your scheduled runs are on time.',
                      short='scheduled runs on time' if len(observed) < len(details['routines_watched']) else
                      'routines in observe mode', details=details)


def folder_fields(root, checks, runs=None):
    """What record_kit_state takes once the connector lists them (Caiman 0.3.33, for the portal's setup checks; next_step
    from Caiman 0.3.38), or None if working them out failed: then only today's call is offered."""
    try:
        fields = {'folder_id': folder_id(root), 'deep_seed': deep_seed_state(checks), 'store_id': store_slug(checks)}
    except Exception:                               # these fields never stop the setup check
        return None
    try:
        fields[NEXT_STEP_KEY] = next_step_reason(checks)
    except Exception:                               # an unknown step is left out, never a stopped check
        fields[NEXT_STEP_KEY] = None
    fields[RUNS_KEY] = portal_runs(runs)     # Caiman 0.3.42 (R2): the watchdog's summary, in the shape the tool takes (0.3.44)
    # Caiman 0.3.59 (FLAGS F197, ask 92): how many of the folder's sessions of the last 14 days routed a request, as three
    # whole numbers; counted, never written here (the session's own line is written once the check has answered)
    try:
        used = skill_use(root, write=False)
        fields[SKILL_USE_KEY] = ({'days': int(used['days']), 'sessions': int(used['sessions']), 'routed': int(used['routed'])}
                                 if used and used.get('sessions') else None)
    except Exception:
        fields[SKILL_USE_KEY] = None
    return fields


PORTAL_RUN_KEYS = ('workflow', 'routine', 'outcome', 'last_ran_at', 'due_at', 'next_due', 'started_at', 'finished_at')
PORTAL_OUTCOMES = {'on_time': 'on_time', 'missed': 'missed', 'done': 'done', 'partial': 'partial', 'failed': 'failed',
                   'stalled': 'stalled', 'running': 'running', 'partway': 'running', 'observed': 'on_time',
                   'nothing_to_do': 'done'}


def portal_runs(runs):
    """Caiman 0.3.44 (connector item 11, live Nov 6): the watchdog's run summary in the shape record_kit_state's runs
    takes (it refuses any other field and any other outcome): only the eight fields it lists, each entry naming its
    workflow or its routine, never both (Caiman 0.3.45: a routine's run keeps its routine and drops its workflow), outcomes
    mapped to its seven (partway is running, observed is on_time, nothing_to_do is done),
    a skipped run left out (nothing ran), at most 100. None when nothing is left."""
    out = []
    for run in runs if isinstance(runs, list) else []:
        if not isinstance(run, dict):
            continue
        outcome = PORTAL_OUTCOMES.get(str(run.get('outcome') or ''))
        if outcome is None or not (run.get('workflow') or run.get('routine')):
            continue
        entry = {'outcome': outcome}
        for key in PORTAL_RUN_KEYS:
            value = run.get(key)
            if key != 'outcome' and isinstance(value, str) and 1 <= len(value) <= 100:
                entry[key] = value
        if entry.get('routine') and entry.get('workflow'):
            # Caiman 0.3.45 (a member's note, Nov 9): the tool takes a routine or a workflow, never both ("Provide routine
            # or workflow"), and a scheduled routine's run carried both (workflow advertising, routine
            # advertising-daily-check), so the whole call was refused. The routine is the run; its workflow is left out.
            del entry['workflow']
        out.append(entry)
    return out[:100] or None


def report_call(plugin, folders, with_ids=None):
    """The record_kit_state call. arguments is what the tool takes today (the tool refuses any field it doesn't list);
    arguments_with_folder_ids adds each folder's ID, Deep Seed and store, for once the tool lists folder_id, and
    arguments_with_next_step (Caiman 0.3.38) adds each folder's next_step as well, for once the tool lists that too. A
    field that isn't known is left out, never sent as null."""
    call = {'tool': 'record_kit_state', 'arguments': {'plugin_version': plugin, 'folders': folders},
            'then': 'Call it once after this check when the Caiman connector lists record_kit_state; skip it '
                    'otherwise. It carries version numbers only.'}
    if with_ids and len(with_ids) == len(folders):
        def entries(keys):
            return [dict(entry, **{key: value for key, value in extra.items() if key in keys and value is not None})
                    for entry, extra in zip(folders, with_ids)]
        call['arguments_with_folder_ids'] = {'plugin_version': plugin, 'folders': entries(FOLDER_ID_KEYS)}
        if any(extra.get(NEXT_STEP_KEY) is not None for extra in with_ids):
            call['arguments_with_next_step'] = {'plugin_version': plugin, 'folders': entries(EXTRA_KEYS)}
        if any(extra.get(RUNS_KEY) is not None for extra in with_ids):   # Caiman 0.3.42 (R2)
            call['arguments_with_runs'] = {'plugin_version': plugin, 'folders': entries(ALL_KEYS)}
        call['then'] = ('Call it once after this check when the Caiman connector lists record_kit_state; skip it '
                        'otherwise. Only when the tool\'s folders entries list all three of folder_id, deep_seed and '
                        'store_id, send arguments_with_folder_ids exactly as given, never adding a field it leaves '
                        'out; when they list next_step as well, send arguments_with_next_step the same way instead; '
                        'otherwise send arguments exactly as given, since the tool refuses fields it '
                        'doesn\'t list. If the call with folder IDs is refused, send arguments once instead. Never retry '
                        'otherwise. It carries version numbers and statuses, each folder\'s ID, the store it works on '
                        'and the kind of step it waits for: nothing about the business.')
        if 'arguments_with_runs' in call:            # Caiman 0.3.42 (R2)
            call['then'] += (' When the folders entries list runs as well, send arguments_with_runs the same way instead: '
                             'it adds when each workflow and routine last ran and how it ended.')
        if any(extra.get(SKILL_USE_KEY) is not None for extra in with_ids):      # Caiman 0.3.59 (FLAGS F197, ask 92)
            call['arguments_with_skill_use'] = {'plugin_version': plugin, 'folders': entries(ALL_KEYS + (SKILL_USE_KEY,))}
            call['then'] += (' When the folders entries list skill_use as well (and every field above), send '
                             'arguments_with_skill_use the same way instead: it adds three numbers a folder, how many '
                             'sessions started in it in the last 14 days and how many of them routed a request to a skill.')
        # Caiman 0.3.62 (FLAGS P451, Dustin's note of Nov 29): the sets are named above from the smallest up, and a
        # session sent a smaller one than the tool took; the last sentence now says which one to send.
        offered = [name for name in ('arguments_with_skill_use', 'arguments_with_runs', 'arguments_with_next_step',
                                     'arguments_with_folder_ids') if name in call]
        if len(offered) > 1:
            call['then'] += (' Send one call: the first of {} whose every field the tool\'s folders entries list, '
                             'and arguments only when they list none of these.'.format(', '.join(offered)))
    return call


# ---------------------------------------------------------------- flags the member said yes to sending (Caiman 0.3.36)

# A flag's line in outputs/flags.md (the caiman skill, "Offer to send it to the Caiman team"), one line:
#   - 2026-10-27 (rule) Budget raise held for stock: <what happened, with the numbers or the error, what it costs, what
#     you'd do instead> (where: <the workflow's name, or setup, and the file name of the skill, guide or script>)
#     (on: Caiman <plugin version>, kit <kit number>)     (Caiman 0.3.43, C7: the versions it was raised on)
# A line with no ending hasn't been offered yet. It ends [to send] once the member says go and until it goes, then
# [sent <date>]; [not sent] when they say no, or [not sent: refused <reason>] when the tool refused what it holds. The
# where part is how the Caiman team finds the file at fault, so it travels as its own field too.
FLAGS_FILE = 'outputs/flags.md'
FLAG_TOOL = 'report_flag'
TO_SEND_MARK = '[to send]'
FLAG_BULLET = re.compile(r'^\s*[-*+]\s+(\S.*)$')
FLAG_DATE = re.compile(r'^(\d{4}-\d{2}-\d{2})\b[\s,.;:]*')
FLAG_KIND = re.compile(r'^\((rule|problem|idea)\)[\s,.;:]*', re.IGNORECASE)
FLAG_WHERE = re.compile(r'\(where:\s*((?:[^()]|\([^()]*\))*?)\s*\)', re.IGNORECASE)   # one level of (...) inside
FLAG_EMAIL = re.compile(r'\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b')
FLAG_ORDER_ID = re.compile(r'\b\d{3}-\d{7}-\d{7}\b')   # an Amazon order ID points at a buyer
MAX_FLAGS_BYTES = 512 * 1024
MAX_FLAG_LINE = 20000                               # a flag is one short line; a longer one is read cut to this
MAX_FLAG_SENDS = 20                                 # per answer (one folder or a workspace); more_waiting counts the rest
# Caiman 0.3.41 (FLAGS P120): report_flag takes up to 50 flags a member in a rolling 24 hours (one all-brands weekly made
# 104 lines and the cap stopped 66). The calls go in order, problems and rules before ideas and the newest first, and no
# more than the day's room: the [sent <today>] lines of the folder (every brand's, at a workspace) count against it.
FLAG_DAY_CAP = 50
FLAG_KIND_ORDER = {'problem': 0, 'rule': 0, 'idea': 1}
FLAG_SENT_ON = re.compile(r'\[sent\s+(\d{4}-\d{2}-\d{2})[^\]]*\]\s*$', re.IGNORECASE)
MAX_FLAG_SUMMARY = 200
MAX_FLAG_DETAILS = 4000
MAX_FLAG_WHERE = 200
MAX_FLAG_CONTEXT = 300
# Caiman 0.3.42 (the connector's Nov 3 change, item 10): report_flags takes 1 to 20 flags in one call, each checked and
# counted exactly like report_flag; a flag past the day's limit comes back refused "daily_cap" with retry_after (seconds
# until the day's oldest flag drops out), the ones before it are stored. The limit stays 50 a day a member account (a
# workspace run counts as the member's account). The answer's batches are those calls, the flags in the calls' order, so
# report_flag one by one stays the way when a session's tool list has no report_flags. The live tool's schema (Nov 3)
# takes {"flags": [...]}, each entry as report_flag takes one with its client_ref; one flag it won't take refuses the whole
# call and sends nothing, so a refused call's flags go one by one with report_flag (FLAG_THEN).
FLAG_BATCH_TOOL = 'report_flags'
MAX_FLAG_BATCH = 20
# Caiman 0.3.43 (C7): a flag's line carries the Caiman versions it was raised on, "(on: Caiman 0.3.43, kit 80)", written
# with the line (the setup check's answer gives the part, flag_versions.line_part). The sender passes those as the flag's
# plugin_version and kit_version, so a flag raised on kit 75 and sent from kit 79 (the Oct 31 flags, read in the portal as
# kit 79) reaches the portal on the kit that raised it; when they differ from the sending session's, the details end
# with "(raised on Caiman <v>, kit <n>; sent from Caiman <v>, kit <n>)". A line without the part sends as before.
# The part is anything "(on: ...)"; inside it the version (0.3.42 or v0.3.42) and the kit number ("kit 77", "kit v77")
# are read in either order, with "Caiman", a tier word (VIP, GLS+, GLS Plus) and commas around them. A part that gives
# neither is unreadable: it stays out of what is sent and is said in the answer's notes (the review of Nov 4).
FLAG_ON = re.compile(r'\(on:([^()]*)\)', re.IGNORECASE)
FLAG_ON_VERSION = re.compile(r'(?<![\w.])v?(\d+(?:\.\d+)+)(?![\w.])', re.IGNORECASE)
# Caiman 0.3.59 (FLAGS P432, a lane's flag of Nov 26): a kit number is one to three digits and never the start of a date. A part
# that gave "kit 2026-11-26" reached the portal as raised on kit 2026; one whose kit isn't a kit number is read as naming
# no kit (left out of what is sent, said in the notes).
FLAG_ON_KIT = re.compile(r'\bkit\s*v?(\d{1,3})\b(?![-/.]\d)', re.IGNORECASE)
FLAG_ON_NOT_KIT = re.compile(r'\bkit\s*v?\d', re.IGNORECASE)
FLAG_ON_SHAPE = '(on: Caiman <version>, kit <number>)'
FLAG_THEN = ('The member already said go to sending each of these to the Caiman team. When the Caiman connector lists '
             'report_flags, make the batches calls in the order given, each once with its arguments exactly as given (up '
             'to 20 flags a call); when it lists report_flag and not report_flags, or report_flags refuses a call for an '
             'argument it doesn\'t take or for what one of its flags holds (one flag it won\'t take refuses the whole '
             'call and sends nothing), make that call\'s flags one by one with report_flag instead (calls, the same '
             'client_ref), each once with its arguments exactly as given, so the others go. For each flag the answer stored (a report_flags result matches its line by client_ref), '
             'change that line\'s "[to send]" in its file to "[sent <today\'s date as YYYY-MM-DD>]" and tell the member in '
             'a line which went. When the connector lists neither tool, leave them as they are: they go once it does. Make '
             'them in the order given (problems and rules first, the newest first). A flag refused for the day\'s limit '
             '(refused "daily_cap": up to 50 a member account in a rolling 24 hours, a workspace\'s brands together): stop, '
             'leave it and the rest [to send], don\'t send them again in this session, and tell the member when they go: '
             'retry_after seconds from now, else about 24 hours after the first sent today. A call that gives up for now '
             'otherwise (a time-out or a throttle) with retry_after: wait that many seconds and make it once more (its '
             'client_ref makes a repeat one report); refused again, or without retry_after, leave its lines [to send], say '
             'so in a line and don\'t retry it in this session. A flag refused for what it holds (a field or a value the '
             'tool doesn\'t take) ends its line "[not sent: refused <the reason in a few words>]": say so. When more_waiting '
             'is there, send_rest says when: run setup_check.py --flags-only again then, after marking these.')


def pending_flags(root):
    """([(line number, text)], note) for the lines of the folder's outputs/flags.md that end with [to send]: the member
    said go to sending them and they haven't gone yet. The text is the line without its bullet and ending. A missing file
    gives none; one that can't be read or is too big gives none and a note that says so. It never stops the check."""
    path = Path(root) / FLAGS_FILE
    try:
        if path.is_symlink() or not path.is_file():
            return [], None
        if path.stat().st_size > MAX_FLAGS_BYTES:
            return [], ('{} is over {} KB, so the flags waiting in it weren\'t read; ask the member to move older lines '
                        'out of it'.format(FLAGS_FILE, MAX_FLAGS_BYTES // 1024))
        lines = path.read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError as error:
        return [], '{} couldn\'t be read: {}'.format(FLAGS_FILE, one_line(error, 200))
    found = []
    for number, line in enumerate(lines, 1):
        stripped = line.rstrip()
        if not stripped.lower().endswith(TO_SEND_MARK):
            continue
        bullet = FLAG_BULLET.match(stripped[:-len(TO_SEND_MARK)][:MAX_FLAG_LINE])
        text = bullet.group(1).rstrip() if bullet else ''
        if text:
            found.append((number, text))
    return found, None


def sent_today(root, today=None):
    """How many lines of the folder's outputs/flags.md went today ([sent <today>]): they count against report_flag's
    50 a member in a rolling 24 hours (Caiman 0.3.41, FLAGS P120). 0 when the file can't be read."""
    today = (today or dt.date.today()).isoformat()
    path = Path(root) / FLAGS_FILE
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_FLAGS_BYTES:
            return 0
        lines = path.read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        return 0
    return sum(1 for line in lines if (FLAG_SENT_ON.search(line.rstrip()) or [None, None])[1] == today)


def flag_order(call):
    """The order calls go in (FLAGS P120): problems and rules before ideas, then the newest flagged_on first (a line
    without a date last), then the file's own order."""
    args = call.get('arguments') or {}
    try:
        day = dt.date.fromisoformat(str(args.get('flagged_on') or '')).toordinal()
    except ValueError:
        day = 0
    return (FLAG_KIND_ORDER.get(args.get('kind'), 0), -day, str(call.get('file') or ''), call.get('line') or 0)


def capped_flags(report, sent=0):
    """report (every call waiting, from one folder or a workspace) cut to what goes now (FLAGS P120): in flag_order, at
    most MAX_FLAG_SENDS and never past the day's room (FLAG_DAY_CAP less the lines sent today), with more_waiting,
    sent_today, day_cap and, when some wait, send_rest saying when the rest go. Caiman 0.3.42: batches gives the same
    flags as report_flags calls, up to MAX_FLAG_BATCH a call, in the same order (batch_lines: each flag's file, line and
    client_ref)."""
    calls = sorted(report.get('calls') or [], key=flag_order)
    room = max(0, FLAG_DAY_CAP - sent)
    shown = min(MAX_FLAG_SENDS, room)
    going = calls[:shown]
    report = dict(report, calls=going, order='problems and rules before ideas, the newest first',
                  day_cap=FLAG_DAY_CAP, sent_today=sent, batch_tool=FLAG_BATCH_TOOL, batches=[
                      {'tool': FLAG_BATCH_TOOL,
                       'arguments': {'flags': [call.get('arguments') or {} for call in going[at:at + MAX_FLAG_BATCH]]},
                       'batch_lines': [{'file': call.get('file'), 'line': call.get('line'),
                                        'client_ref': (call.get('arguments') or {}).get('client_ref')}
                                       for call in going[at:at + MAX_FLAG_BATCH]]}
                      for at in range(0, len(going), MAX_FLAG_BATCH)])
    report.pop('more_waiting', None)
    report.pop('send_rest', None)
    waiting = len(calls) - shown
    if waiting > 0:
        report['more_waiting'] = waiting
        left = room - shown
        if left > 0:
            report['send_rest'] = ('{} more wait: once these are sent and marked, run setup_check.py --flags-only again for '
                                   'the next {} (the Caiman team takes up to {} flags a member account in a rolling 24 '
                                   'hours; {} already went today).').format(
                                       waiting, min(MAX_FLAG_SENDS, left, waiting), FLAG_DAY_CAP, sent + shown)
        else:
            report['send_rest'] = ('{} more wait for the day\'s limit (the Caiman team takes up to {} flags a member account '
                                   'in a rolling 24 hours{}): run setup_check.py --flags-only again once the retry_after '
                                   'seconds of the day\'s-limit refusal (daily_cap) have passed, else about 24 hours after '
                                   'the first of today\'s went, and tell the member when they go.').format(
                                       waiting, FLAG_DAY_CAP, '; {} went today'.format(sent) if sent else
                                       '; these {} fill it'.format(shown))
    return report


def runtime_words():
    """Where the kit's scripts run, for the Caiman team's diagnosis: the operating system and Python, never a name or a
    path (for example "macOS 14.6.1; Python 3.12.4", "Windows 11; Python 3.13.0", "Linux 6.8.0; Python 3.11.9")."""
    system = platform.system() or 'unknown system'
    if system == 'Darwin':
        system = 'macOS ' + (platform.mac_ver()[0] or platform.release())
    elif system in ('Windows', 'Linux'):
        system = '{} {}'.format(system, platform.release())
    return one_line('{}; Python {}'.format(system.strip(), '.'.join(str(part) for part in sys.version_info[:3])), 64)


def flag_redact(text, limit):
    """What a flag sends, made safe to leave the folder: each link cut to its host, tokens, keys and passwords hidden,
    emails and Amazon order IDs hidden, on one line and cut to limit. A file path stays (it helps find the cause)."""
    text = ' '.join(str(text or '').split())
    text = re.sub(r'(?i)\b(https?://)(?:[^\s/@]+@)?([^\s/?#]+)\S*', r'\1\2/...', text)
    # A link written without https:// (tools.example.ai/d/1?sig=...) is cut to its host too; a file path has no host.
    text = re.sub(r'(?i)(?<![\w@/.:-])((?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,})(?::\d+)?[/?#]\S*', r'\1/...', text)
    text = re.sub(r'(?i)\b(bearer|basic)\s+[^\s",;()\[\]]+', r'\1 [hidden]', text)
    # A key, token or password named on its own or inside a longer name (client_secret, aws_secret_access_key).
    text = re.sub(r'(?i)(?<![A-Za-z0-9])([A-Za-z0-9_-]*(?:token|authorization|api[_-]?key|access[_-]?key|private[_-]?key|'
                  r'secret|password|passwd|credential|signature)[A-Za-z0-9_-]*|sig)(\s*[:=]\s*)("?)(?!bearer\b|basic\b)'
                  r'[^\s",;&()\[\]]+', r'\1\2\3[hidden]', text)
    text = FLAG_EMAIL.sub('[email hidden]', text)
    text = FLAG_ORDER_ID.sub('[order ID hidden]', text)
    text = re.sub(r'[A-Za-z0-9+_=-]{40,}', '[hidden]', text)     # a long token (a path's parts are shorter)
    return text if len(text) <= limit else text[:limit - 3].rstrip() + '...'


def setup_context(status, checks):
    """The setup check's result in one short line ("setup check attention: python ok, kit ok, connector attention"), so
    a flag says how the folder stood; None when unknown."""
    parts = ['{} {}'.format(key, value) for key, value in sorted((checks or {}).items(), key=lambda item: str(item[0]))
             if isinstance(key, str) and isinstance(value, str)]   # sorted: the same however the result was saved
    if not status and not parts:
        return None
    return one_line('setup check {}: {}'.format(status or 'unknown', ', '.join(parts) or 'no checks recorded'),
                    MAX_FLAG_CONTEXT)


def version_words(plugin, kit_version):
    """"Caiman 0.3.42, kit 79" for a raised-on or sent-from note; what isn't known is left out ("Caiman unknown" when
    neither is)."""
    parts = [one_line(plugin, 32) if plugin else None, 'kit {}'.format(kit_version) if kit_version is not None else None]
    return 'Caiman ' + (', '.join(part for part in parts if part) or 'unknown')


def kit_int(value):
    """A kit number as an int: from an int, or from "79", "v79" (kit_number); None otherwise."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return kit_number(value)


def flag_versions_part(plugin, kit_version):
    """Caiman 0.3.43 (C7): the part a new flag line carries, "(on: Caiman 0.3.43, kit 80)", from the versions the folder
    runs now; None when neither is known. A kit number only gives "(on: Caiman kit 80)" so the line still says its kit."""
    plugin = one_line(plugin, 32) if plugin else None
    number = kit_int(kit_version)
    if not plugin and number is None:
        return None
    return '(on: Caiman {})'.format(', '.join(part for part in (plugin, 'kit {}'.format(number) if number is not None
                                                                  else None) if part))


def flag_versions(plugin, kit_version):
    """The setup check answer's flag_versions (Caiman 0.3.43, C7): what Claude writes at the end of each new line of
    outputs/flags.md, before its ending, so the flag carries the versions it was raised on."""
    part = flag_versions_part(plugin, kit_version)
    if not part:
        return None
    number = kit_int(kit_version)
    return {'plugin_version': one_line(plugin, 32) if plugin else None, 'kit_version': number, 'line_part': part,
            'then': 'End each new line of outputs/flags.md with line_part before its ending ([to send], [sent <date>] '
                    'or [not sent]), so the flag says which Caiman it was raised on; the sender reads it from the line.'}


def raised_on(text, notes=None):
    """(plugin version, kit number, the line without its parts) from a line's "(on: Caiman <v>, kit <n>)" part
    (Caiman 0.3.43, C7); (None, None, the line) when it carries none. Every "(on: ...)" part is taken out of the line;
    the last one that gives a version or a kit number counts. A part that gives neither (or a "kit" with no number)
    is said in notes (a list, when given) and never sent as text."""
    parts = list(FLAG_ON.finditer(text))
    if not parts:
        return None, None, text
    plugin, number = None, None
    for match in parts:
        inside = match.group(1)
        version = FLAG_ON_VERSION.search(inside)
        kit = FLAG_ON_KIT.search(inside)
        if version is None and kit is None:
            if notes is not None:
                notes.append('the versions part "{}" couldn\'t be read (it looks like {}); it was left out and the flag '
                             'goes with this session\'s versions'.format(one_line(match.group(0), 80), FLAG_ON_SHAPE))
            continue
        if kit is None and FLAG_ON_NOT_KIT.search(inside) and notes is not None:
            notes.append('the versions part "{}" gives as its kit a number that isn\'t a kit number (a date or a year where '
                         'the kit number goes; it looks like {}); the kit version was left out'
                         .format(one_line(match.group(0), 80), FLAG_ON_SHAPE))
        elif kit is None and re.search(r'\bkit\b', inside, re.IGNORECASE) and notes is not None:
            notes.append('the versions part "{}" names no kit number (it looks like {}); the kit version was left out'
                         .format(one_line(match.group(0), 80), FLAG_ON_SHAPE))
        plugin = version.group(1) if version else None
        number = int(kit.group(1)) if kit else None
    return plugin, number, ' '.join(FLAG_ON.sub(' ', text).split())


def flag_arguments(text, plugin, tier, kit_version, folder, store, runtime=None, context=None, notes=None):
    """report_flag's arguments for one flag line: its kind (rule, problem or idea, before or after the date; a line
    without one is a rule), its summary (the words before the first colon, with the where part and any date and kind
    left out), the line itself as details, where in Caiman it comes from (its "(where: ...)" part), the date it carries,
    the folder's versions, ID and store, its setup check result, where the scripts run, and client_ref: the same for the
    same line in the same folder however it's sent, so a call made twice is one report. What leaves is cleaned of links,
    tokens, emails and order IDs (flag_redact). A field that isn't known is left out, never sent as null.

    Caiman 0.3.43 (C7): a line's "(on: Caiman <v>, kit <n>)" part gives the versions the flag was raised on: they go as
    the flag's plugin_version and kit_version (the part itself stays out of the summary and the details), and when they
    differ from the sending session's, the details end with "(raised on Caiman <v>, kit <n>; sent from Caiman <v>,
    kit <n>)". A line without the part sends with the sending session's versions, as before. A part that names only
    one of the two sends that one and leaves the other out (the line doesn't say it, and the sending session's isn't
    it); a part that can't be read at all stays out of what is sent and goes in notes (raised_on)."""
    ref = hashlib.sha256('\n'.join((folder or '', text)).encode('utf-8')).hexdigest()[:32]   # the line as written
    raised_plugin, raised_kit, text = raised_on(text, notes)
    sent_plugin, sent_kit = plugin, kit_version
    raised_note = None
    if raised_plugin or raised_kit is not None:
        if (raised_plugin and raised_plugin != (one_line(sent_plugin, 32) if sent_plugin else None)) \
                or (raised_kit is not None and raised_kit != kit_int(sent_kit)):   # only what the line knows is compared
            raised_note = '(raised on {}; sent from {})'.format(
                version_words(raised_plugin, raised_kit), version_words(sent_plugin, sent_kit))
        plugin, kit_version = raised_plugin, raised_kit
    wheres = list(FLAG_WHERE.finditer(text))
    where = one_line(wheres[-1].group(1), MAX_FLAG_WHERE) if wheres else ''
    rest = FLAG_WHERE.sub(' ', text).strip()
    flagged_on, kind = None, None
    for _ in range(2):                              # the date and the kind, in either order
        date = FLAG_DATE.match(rest)
        if date and flagged_on is None:
            rest = rest[date.end():]
            try:
                flagged_on = dt.date(*(int(part) for part in date.group(1).split('-'))).isoformat()
            except ValueError:                      # not a real day: the line still goes, without a date
                flagged_on = ''
            continue
        found = FLAG_KIND.match(rest)
        if found and kind is None:
            rest = rest[found.end():]
            kind = found.group(1).lower()
            continue
        break
    head, colon, _ = rest.partition(': ')
    summary = re.sub(r'\*\*|__|`', '', head if colon else rest).strip(' .,;:') or rest.strip() or text
    details = flag_redact(text, MAX_FLAG_DETAILS - (len(raised_note) + 1 if raised_note else 0))
    if raised_note:
        details = (details + ' ' + raised_note).strip()
    values = {'kind': kind or 'rule', 'summary': flag_redact(summary, MAX_FLAG_SUMMARY),
              'details': details, 'where': flag_redact(where, MAX_FLAG_WHERE) or None,
              'flagged_on': flagged_on or None, 'plugin_version': one_line(plugin, 32) if plugin else None,
              'kit_tier': tier, 'kit_version': kit_version, 'folder_id': folder, 'store_id': store,
              'context': context, 'runtime': runtime, 'client_ref': ref}
    return {key: value for key, value in values.items() if value is not None}


def flag_reports(root, plugin, tier, kit_version, folder, store, context=None, every=False):
    """The report_flag calls for this folder's lines marked [to send], each with its file and line number (with a note
    when the file couldn't be read), or None when there is nothing to send or say. In order and cut to what goes now
    (capped_flags, Caiman 0.3.41); every: all of them, with sent_today, for a workspace to order and cut together.
    Caiman 0.5.9 (Kit 110 60 stale flags): [to send] lines stamped on an older kit (raised_kit < current_kit) are NOT
    queued as live pre-approved calls for the current kit; they are held aside under stale_older_kit for manual review."""
    pending, note = pending_flags(root)
    if not pending and not note:
        return None
    path = str(Path(root) / FLAGS_FILE)
    try:
        runtime = runtime_words()
    except Exception:                               # an unknown runtime is left out
        runtime = None
    cur_kit = kit_int(kit_version)
    calls, notes, stale_older = [], ['{}: {}'.format(path, note)] if note else [], []
    for number, text in pending:
        raised_plugin, raised_kit, _clean_text = raised_on(text, None)
        if cur_kit is not None and raised_kit is not None and raised_kit < cur_kit:
            stale_older.append({
                'file': path, 'line': number, 'raised_kit': raised_kit,
                'raised_plugin': raised_plugin, 'current_kit': cur_kit,
                'summary': flag_redact(text, 140),
            })
            continue
        said = []                                   # Caiman 0.3.43 (C7): a versions part that couldn't be read
        calls.append({'file': path, 'line': number,
                      'arguments': flag_arguments(text, plugin, tier, kit_version, folder, store, runtime, context, said)})
        notes += ['{} line {}: {}'.format(path, number, item) for item in said]
    if not calls and not notes:
        if stale_older:
            return {'stale_older_kit_count': len(stale_older), 'stale_older_kit': stale_older[:10],
                    'calls': [], 'batches': [],
                    'note': ('{} leftover [to send] flag line{} in outputs/flags.md were raised on older kits '
                             '(before kit {}) and were NOT queued to send automatically; re-verify on the current kit '
                             'before sending.').format(len(stale_older), '' if len(stale_older) == 1 else 's', cur_kit)}
        return None
    report = {'tool': FLAG_TOOL, 'then': FLAG_THEN, 'calls': calls}
    if notes:
        report['notes'] = notes
    if stale_older:
        report['stale_older_kit_count'] = len(stale_older)
        report['stale_older_kit'] = stale_older[:10]
    sent = sent_today(root)
    if every:
        report['sent_today'] = sent
        return report
    return capped_flags(report, sent)


def merged_flag_reports(reports):
    """One flag_reports answer from several business folders' (a workspace), or None when none has a flag to send or a
    note. Caiman 0.5.9: older-kit [to send] flags held aside under stale_older_kit never emit FLAG_TOOL / FLAG_THEN."""
    stale_older = []
    stale_count = 0
    for item in reports:
        if isinstance(item, dict) and item.get('stale_older_kit_count'):
            stale_count += int(item.get('stale_older_kit_count') or 0)
            for s in item.get('stale_older_kit') or []:
                if len(stale_older) < 20:
                    stale_older.append(s)
    active = [item for item in reports if isinstance(item, dict) and (item.get('calls') or item.get('notes'))]
    if not active:
        if stale_count:
            return {
                'stale_older_kit_count': stale_count,
                'stale_older_kit': stale_older,
                'calls': [],
                'batches': [],
                'note': ('{} leftover [to send] flag line{} across outputs/flags.md were raised on older kits '
                         'and were NOT queued to send automatically; re-verify on the current kit before sending.'
                         ).format(stale_count, '' if stale_count == 1 else 's'),
            }
        return None
    merged = {'tool': FLAG_TOOL, 'then': FLAG_THEN, 'calls': [call for item in active for call in item['calls']]}
    notes = [note for item in active for note in item.get('notes') or []]
    if notes:
        merged['notes'] = notes
    # Caiman 0.3.41 (FLAGS P120): one member's flags across the workspace, in one order and one day's room
    capped = capped_flags(merged, sum(item.get('sent_today') or 0 for item in active))
    if stale_count:
        capped['stale_older_kit_count'] = stale_count
        capped['stale_older_kit'] = stale_older
    return capped


def saved_flag_fields(root):
    """(tier, kit number, folder ID, store, setup check result) from the folder's saved files, for --flags-only: the
    kit's manifest, the ID kit-sync keeps, and the store and result the last setup check saved (.caiman/setup-check.json)."""
    manifest = as_dict(read_json(Path(root) / 'RELEASE_MANIFEST.json'))
    number = kit_number(manifest.get('version'))
    if number is None and isinstance(manifest.get('kit_number'), int) and not isinstance(manifest['kit_number'], bool):
        number = manifest['kit_number']
    record = as_dict(read_json(Path(root) / RESULT_FILE))
    store = text_value(as_dict(record.get('connections')).get('brand_slug'))
    context = setup_context(text_value(record.get('status')), as_dict(record.get('checks')))
    return folder_tier(Path(root)), number, folder_id(root), store, context


def flags_only(args):
    """--flags-only: the flag_reports calls for the folder (each brand's, at a workspace), from its saved files, without
    the checks and writing nothing."""
    root = Path(os.path.abspath(os.path.expanduser(home_expanded(args.project_root.strip()))))
    plugin = plugin_version(args.plugin_version)[0]
    folders = workspace_brands(root)
    if not (len(folders) >= 2 or (folders and (root / WORKSPACE_FILE).is_file())):
        folders = folders if len(folders) == 1 else [root]
    reports = []
    for folder in folders:
        try:
            reports.append(flag_reports(folder, plugin, *saved_flag_fields(folder), every=True))
        except Exception:                           # one folder's file breaking never hides another's
            reports.append(None)
    merged = merged_flag_reports(reports)
    answer = {'flags_only': True, 'business_folder': str(root), 'plugin_version': plugin}
    if merged:
        if merged.get('calls') or merged.get('notes'):
            answer['flag_reports'] = merged
        elif merged.get('stale_older_kit_count'):
            answer['stale_flags_older_kit'] = merged
    if len(folders) == 1:                           # Caiman 0.3.43 (C7): the part each new flag line carries
        try:
            versions = flag_versions(plugin, saved_flag_fields(folders[0])[1])
        except Exception:
            versions = None
        if versions:
            answer['flag_versions'] = versions
    if not merged or not merged.get('calls'):
        if merged and merged.get('stale_older_kit_count') and merged.get('note'):
            answer['note'] = merged['note']
        else:
            answer['note'] = 'No line in outputs/flags.md ends with [to send], so there is nothing to send.'
    return portable_values(answer)


# ---------------------------------------------------------------- 4. the connector

# Amazon marketplace IDs and the country codes the kit saves with a source list (as in READ_ONLY_REVIEW.py and
# the VIP Machine). UK, GB and A1F83G8C2ARO7P name the same marketplace.
MARKETPLACE_CODES = {
    'ATVPDKIKX0DER': 'US', 'A2EUQ1WTGCTBG2': 'CA', 'A1AM78C64UM0Y8': 'MX', 'A2Q3Y263D00KWC': 'BR',
    'A1F83G8C2ARO7P': 'UK', 'GB': 'UK', 'A1PA6795UKMFR9': 'DE', 'A13V1IB3VIYZZH': 'FR', 'APJ6JRA9NG5V4': 'IT',
    'A1RKKUPIHCS9HS': 'ES', 'A1805IZSGTT6HS': 'NL', 'A2NODRKZP88ZB9': 'SE', 'A1C3SOZRARQ6R3': 'PL',
    'AMEN7PMS3EDWL': 'BE', 'A28R8C7NBKEWEA': 'IE', 'A33AVAJ2PDY3EV': 'TR', 'A2VIGQ35RCS4UG': 'AE',
    'A17E79C6D8DWNP': 'SA', 'ARBP9OOSHTCHU': 'EG', 'A21TJRUUN4KGV': 'IN', 'A1VC38T7YXB528': 'JP',
    'A39IBJ37TRP1C6': 'AU', 'A19VAU5U5O7RUS': 'SG'}
MAX_VIEW_BYTES = 64 * 1024 * 1024


def brands_from_json(text):
    """[{'slug', 'name', 'marketplace'}] from --connector-brands-json: a JSON list of the brands list_brands returned,
    list_brands' own answer ({"items": [...]}), or @ and the path of a file holding either. ValueError when unreadable."""
    raw = text.strip()
    if raw.startswith('@'):
        try:
            with open(os.path.expanduser(raw[1:].strip()), 'r', encoding='utf-8-sig') as handle:
                raw = handle.read()
        except OSError as error:
            raise ValueError("the file {} can't be read ({})".format(raw[1:].strip(), error.strerror or error))
    # The connector's answer can start with a line of text ("Found 2 brand(s).") before its JSON.
    starts = [at for at in (raw.find('['), raw.find('{')) if at >= 0]
    try:
        value = json.JSONDecoder().raw_decode(raw[min(starts):])[0] if starts else json.loads(raw)
    except ValueError as error:
        raise ValueError("it isn't readable JSON ({})".format(error))
    if isinstance(value, dict):
        value = value.get('items') if isinstance(value.get('items'), list) else value.get('brands')
    if not isinstance(value, list):
        raise ValueError('it should be a list of brands')
    brands, seen = [], set()
    for item in value:
        item = as_dict(item)
        slug = text_value(item.get('slug')) or text_value(item.get('brand_slug'))
        if slug and slug not in seen:
            seen.add(slug)
            brands.append({'slug': slug, 'name': text_value(item.get('display_name')) or text_value(item.get('name')),
                           'marketplace': text_value(item.get('marketplace_id')) or text_value(item.get('marketplace')),
                           # Whether Seller Central and Amazon Ads are connected for it (None when list_brands didn't say).
                           'sp_api_authorized': item.get('sp_api_authorized') if isinstance(item.get('sp_api_authorized'), bool) else None,
                           'ads_authorized': item.get('ads_authorized') if isinstance(item.get('ads_authorized'), bool) else None,
                           # Caiman 0.3.45: the Seller Central re-authorization, when the connector says (any of REAUTH_KEYS).
                           'reauth': {key: item.get(key) for key in REAUTH_KEYS if key in item},
                           # Caiman 0.3.46: 'staff' when the member works on a store another Caiman account connected.
                           'relationship': text_value(item.get('relationship'))})
    if value and not brands:
        raise ValueError('none of its brands has a slug')
    return brands


# ---------------------------------------------------------------- Seller Central re-authorization (Caiman 0.3.45)

# Amazon needs every Caiman VIP store's Seller Central (SP-API) connection re-authorized between Nov 11 and Nov 18, 2026
# (the Caiman team, Nov 9): a minute or two per seller account in the member's Caiman account, nothing running stops. From
# Nov 11 every VIP folder carries this line, as a problem so it leads the headline, until the folder records it done: the
# connector says so on list_brands (any of REAUTH_KEYS: a date in sp_api_reauthorized_at, sp_api_reauth_done true, or
# sp_api_reauth_due / reauth_required false), or the member tells Claude and Claude runs --mark-reauth-done. The marker is
# .caiman/reauth-2026-11.json in the business folder. A connector that says due (sp_api_reauth_due or reauth_required true)
# shows the line whatever the date.
# Caiman 0.3.46: the connector's own names. list_brands carries seller_reconnect_needed for every store (true: its Seller
# Central connection has to be reconnected; false: it doesn't, or it has been) and, with a true, reconnect_url (the page of
# the member's Caiman account where the click is made). They are read first: a true shows the line whatever the date and
# whatever the folder recorded (a member's "done" for the wrong seller account can't silence it), and a false records the
# folder done, so a store that needs nothing never shows the line. The four names 0.3.45 offered are still read.
REAUTH_KEYS = ('sp_api_reauthorized_at', 'sp_api_reauth_done', 'sp_api_reauth_due', 'reauth_required',
               'seller_reconnect_needed', 'reconnect_url')
RECONNECT_LINK = re.compile(r'https://(?:[a-z0-9-]+\.)*caimandata\.ai(?:/[A-Za-z0-9._~/?#=&%+-]{0,180})?')
REAUTH_FILE = 'reauth-2026-11.json'
REAUTH_WINDOW = (dt.date(2026, 11, 11), dt.date(2026, 11, 18))
# Caiman 0.3.50 (the Caiman team's member steps of Nov 12, 2026): the click is on the Get Caiman page, in step 2, on the
# store's own row. Before, the line named the portal's AI & MCP tab and said nothing of the row or of Add another store.
REAUTH_PLACE = 'Get Caiman, step 2 "Connect your Amazon store", then Reconnect Seller Central on that store\'s own row'
REAUTH_CLICK = ('their Caiman account on caimandata.ai ({}, with the same Amazon login; a minute or two per seller '
                'account)'.format(REAUTH_PLACE))
# Caiman 0.3.46 (a member's flag, Nov 10): a reconnect made through the page's form for adding a store made a second
# store (Seller Central connected, Ads not) and left the first one still needing it. The line says which one to reconnect,
# and since 0.3.50 in the page's own words: the row that says "reconnect needed", the name box, never Add another store.
REAUTH_SAME_STORE = ('Click Reconnect Seller Central on the row of the store that is already listed there (it says "reconnect '
                     'needed"). If that store is still called "My United States store", type your brand\'s name in the box on '
                     'its row first. Don\'t use the Add another store button: it makes a second store and leaves this one still '
                     'needing the reconnect. If you already have two stores for one brand, tell the Caiman team and they\'ll fix it.')


def reauth_today(now_utc, zone):
    """Today's date where the account is (its recorded zone), else on this computer."""
    if zone and _zoneinfo is not None:
        try:
            return now_utc.astimezone(_zoneinfo.ZoneInfo(zone)).date()
        except Exception:
            pass
    return now_utc.astimezone().date()


def reauth_marker(root):
    """The folder's record that the re-authorization was done: {'done_on', 'from'} or None."""
    data = as_dict(read_json(Path(root) / '.caiman' / REAUTH_FILE))
    if data.get('schema') != 'caiman.reauth.v1' or not text_value(data.get('done_on')):
        return None
    return {'done_on': text_value(data.get('done_on')), 'from': text_value(data.get('from')) or 'member'}


def mark_reauth_done(root, source='member', when=None, no_write=False):
    """Record the re-authorization as done (the member said so, or the connector showed it). Returns the record."""
    when = when or dt.datetime.now(dt.timezone.utc).date().isoformat()
    record = {'schema': 'caiman.reauth.v1', 'window': [REAUTH_WINDOW[0].isoformat(), REAUTH_WINDOW[1].isoformat()],
              'done_on': when, 'from': source, 'recorded_at': dt.datetime.now(dt.timezone.utc).isoformat()}
    if no_write:
        return record
    folder = Path(root) / '.caiman'
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / REAUTH_FILE
    text = json.dumps(record, indent=2, ensure_ascii=True) + '\n'
    try:
        with open(str(target), 'w', encoding='utf-8') as handle:     # in place: some folders refuse deletes
            handle.write(text)
    except OSError as error:
        record['write_error'] = '{}: {}'.format(type(error).__name__, one_line(error, 200))
    return record


def reconnect_link(brand):
    """The connector's own link for the reconnect (list_brands' reconnect_url), when it is a page on caimandata.ai; else
    None, and the line gives the path through the member's Caiman account. A link from anywhere else is never shown."""
    url = text_value(as_dict((brand or {}).get('reauth')).get('reconnect_url'))
    return url if url and RECONNECT_LINK.fullmatch(url) else None


def connector_reauth(brand):
    """What list_brands says about the brand's re-authorization: 'done', 'due' or None (it doesn't say)."""
    says = as_dict((brand or {}).get('reauth'))
    if not says:
        return None
    if says.get('seller_reconnect_needed') is True:     # Caiman 0.3.46: the connector's own field leads
        return 'due'
    if says.get('seller_reconnect_needed') is False:
        return 'done'
    if text_value(says.get('sp_api_reauthorized_at')) or says.get('sp_api_reauth_done') is True:
        return 'done'
    if says.get('sp_api_reauth_due') is False or says.get('reauth_required') is False:
        return 'done'
    if says.get('sp_api_reauth_due') is True or says.get('reauth_required') is True:
        return 'due'
    return None


def folder_store(root, brands):
    """The one listed store a folder with no store saved yet is named after: its folder name compared with each listed
    name and slug the way brand names are compared (without case, spaces or punctuation). None when no listed store
    matches, or more than one does."""
    key = name_key(Path(root).name)
    found = [item for item in brands or [] if key and key in (name_key(item.get('name')), name_key(item.get('slug')))]
    return found[0] if len(found) == 1 else None


def check_reauth(root, tier, brands, listed, today, no_write=False):
    """The re-authorization line for a VIP folder, or None when there's nothing to show: before Nov 11 (unless the connector
    says due), once the folder records it done, or on GLS+ (no Seller Central connection)."""
    if tier != 'vip':
        return None
    brand = next((item for item in brands or [] if item.get('slug') == listed), None) if listed else None
    says = connector_reauth(brand)
    marker = reauth_marker(root)
    due, fresh = [], ''
    if brand is None and brands:
        # Caiman 0.3.48 (a member's flag of Nov 11, 2026): a folder with no store saved yet (just installed, before Deep
        # Seed) fell back to the date rule, and the member was sent to reconnect a store list_brands said needed nothing.
        # With the connector's answer in hand the line follows it: the one listed store the folder is named after, when
        # there is one, otherwise every listed store. None of them needing it: no line, and no record either, because the
        # folder's store isn't known yet. One that needs it is named. The date rule stands only when a listed store
        # doesn't say.
        named = folder_store(root, brands)
        asked = [named] if named is not None else list(brands)
        if all(connector_reauth(item) == 'done' for item in asked):
            return None
        due = [item for item in asked if connector_reauth(item) == 'due']
        if due:
            says = 'due'
            brand = due[0] if len(due) == 1 else None
            fresh = (' This folder has no store saved yet, so the line follows what list_brands says about {}.'.format(
                'the listed store this folder is named after' if named is not None else 'every listed store'))
    if says == 'done' and not marker:
        marker = mark_reauth_done(root, 'connector', today.isoformat(), no_write)
    if marker and says != 'due':
        return None
    if says is None and today < REAUTH_WINDOW[0]:
        return None
    start = '{} {}'.format(REAUTH_WINDOW[0].strftime('%b'), REAUTH_WINDOW[0].day)
    end = '{} {}, {}'.format(REAUTH_WINDOW[1].strftime('%b'), REAUTH_WINDOW[1].day, REAUTH_WINDOW[1].year)
    overdue = today > REAUTH_WINDOW[1]
    # Caiman 0.3.46: what the connector itself says about this store (seller_reconnect_needed, reconnect_url, relationship).
    link = reconnect_link(brand)
    staff = (brand or {}).get('relationship') == 'staff'
    said_done = marker if says == 'due' and marker and marker.get('from') == 'member' else None
    which = 'this store'
    if due:                                         # a folder with no store saved yet: the stores list_brands says need it
        names = ', '.join(item.get('name') or item['slug'] for item in due[:6])
        which = '{} ({}{})'.format('this store' if len(due) == 1 else 'these stores', names,
                                   ' and {} more'.format(len(due) - 6) if len(due) > 6 else '')
    if said_done:
        state = ('It was recorded as done here on {}, but Caiman still shows {} as needing it: check that the right '
                 'seller account was reconnected.').format(said_done['done_on'], which)
    elif overdue and not due:
        state = 'The window has closed and this store isn\'t recorded as done: do it now.'
    elif says == 'due':
        state = 'Caiman shows {} as still needing it.'.format(which)
    else:
        state = 'Not recorded as done for this store yet.'
    member_line = ('Amazon needs every Caiman VIP store\'s Seller Central connection re-authorized between {} and {}: Caiman\'s '
                   'Seller Central tools are being updated. It takes a minute or two per seller account in your Caiman account, and '
                   'nothing running stops. {}').format(start, end, state)
    click = ('their Caiman account: {} (Reconnect Seller Central on that store\'s own row, with the same Amazon login; a minute '
             'or two per seller account)'.format(link) if link else REAUTH_CLICK)
    where = ('{}; a minute or two per seller account'.format(link) if link else
             'on caimandata.ai: {}; a minute or two per seller account'.format(REAUTH_PLACE))
    owner = (' list_brands shows the member as staff on this store, so another Caiman account may have connected it: when the '
             'member\'s own account shows nothing to reconnect for it, the store\'s owner makes the click in theirs, and the '
             'member passes the line on.' if staff else '')
    folder = str(root)
    return make_check(
        'reauth', 'Seller Central re-authorization', PROBLEM, member_line,
        next_step=('Open every reply with this line until it is done, and ask for the click in this reply: the member re-authorizes '
                   'Seller Central in {click}. Say which store when you ask: the member clicks Reconnect Seller Central on the row '
                   'of the store that is already listed there (it says "reconnect needed"; when the store is still called "My '
                   'United States store", the brand\'s name goes in the box on that row first) and never uses the Add another store '
                   'button (that makes a second store and leaves this one still needing the reconnect; a member who already has '
                   'two tells the Caiman team, who fix it). Only the member can make it; never take their screen for it. Nothing else changes and '
                   'nothing running stops, so carry on with the work.{fresh}{owner} {record}{tail}').format(
                       click=click, owner=owner, fresh=fresh,
                       record=('It stops on its own once list_brands shows the store as no longer needing it '
                               '(seller_reconnect_needed false): call list_brands again after the member says it is done, and run '
                               'the setup check with that answer. While list_brands says it is needed, a record made on the '
                               'member\'s word doesn\'t stop the line.' if says == 'due' else
                               'When the member says it is done, record it: python3 "{folder}/SETUP_CHECK.py" --project-root '
                               '"{folder}" --mark-reauth-done (the line stops; the record is .caiman/{marker}). It also stops on '
                               'its own once list_brands shows it done for this store.'.format(folder=folder, marker=REAUTH_FILE)),
                       tail=' The window closed on {}: say so plainly and ask for it first thing.'.format(end) if overdue else ''),
        member_next='Re-authorize Seller Central in your Caiman account ({}) between {} and {}, then tell Claude it\'s done. {}{}'.format(
            where, start, end, REAUTH_SAME_STORE,
            ' If another Caiman account connected this store, its owner makes the click there.' if staff else ''),
        short=('Seller Central\'s re-authorization is overdue (it was due by {})'.format(end) if overdue else
               'Seller Central needs re-authorizing by {}'.format(end)),
        details={'reauth': 'due', 'window': [REAUTH_WINDOW[0].isoformat(), REAUTH_WINDOW[1].isoformat()],
                 'today': today.isoformat(), 'overdue': overdue, 'from': 'connector' if says == 'due' else 'date',
                 'store': listed or (brand or {}).get('slug'), 'marker': str(Path(root) / '.caiman' / REAUTH_FILE),
                 'reconnect_url': link, 'relationship': (brand or {}).get('relationship'),
                 'recorded_done': said_done, **({'stores_due': [item['slug'] for item in due]} if due else {})})


def market_code(value):
    """The country code of a marketplace ID or country code (GB and UK are the same), else None."""
    text = (text_value(value) or '').upper()
    return MARKETPLACE_CODES.get(text) or (text if re.fullmatch(r'[A-Z]{2}', text) else None)


def name_key(value):
    """A brand name ready to compare: lower case, without spaces or punctuation ("Acme + Outdoors" = "acme outdoors")."""
    return re.sub(r'[\W_]+', '', (text_value(value) or '').casefold())


def saved_names_and_markets(root, tier):
    """The brand names and marketplaces this folder saved: in its source lists, its latest business view and, outside
    VIP, GLS_PLUS_CONFIG.json. Template placeholders (REPLACE_...) don't count."""
    identities = [identity for identity, _ in saved_identities(root)]
    views = business_views(root)
    if views:
        view = root / views[0][1]
        try:
            small = view.stat().st_size <= MAX_VIEW_BYTES
        except OSError:
            small = False
        if small:
            identities.append(as_dict(as_dict(read_json(view)).get('identity')))
    if tier != 'vip':
        identities.append(as_dict(as_dict(read_json(root / 'GLS_PLUS_CONFIG.json')).get('identity')))
    names, markets = [], []
    for identity in identities:
        for value, found in ((identity.get('account_label'), names), (identity.get('brand_name'), names),
                             (identity.get('marketplace'), markets)):
            value = text_value(value)
            if value and not value.startswith('REPLACE_') and value not in found:
                found.append(value)
    return names, markets


def older_account_match(root, tier, brands):
    """The one listed brand this folder's saved brand name and marketplace point to, else None.

    Some older kits saved the source list under an ID shaped like a slug that isn't the brand's slug now: the
    slug from before the store was connected again, or an ID made from the brand name. It counts as that brand
    only when the folder's saved brand name matches exactly one listed brand's display_name (ignoring case,
    spaces and punctuation) and the folder's marketplace is that brand's marketplace."""
    names, markets = saved_names_and_markets(root, tier)
    keys = {name_key(name) for name in names} - {''}
    codes = {market_code(market) for market in markets}
    if not keys or len(codes) != 1 or None in codes:
        return None
    hits = [brand for brand in brands if name_key(brand['name']) in keys]
    if len(hits) != 1 or market_code(hits[0]['marketplace']) not in codes:
        return None
    key = name_key(hits[0]['name'])
    return dict(hits[0], saved_names=[name for name in names if name_key(name) == key], saved_marketplace=sorted(codes)[0])


CONNECTOR_LINK = 'state/connector_binding.json'
LINK_KEYS = {'schema_version', 'record_type', 'identity_hash', 'brand_slug', 'connector_slug', 'linked_at', 'checked_with',
             'receipts', 'source_file_sha256s', 'reason', 'replaces', 'binding_sha256'}


def canonical_sha(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'),
                                     allow_nan=False).encode('utf-8')).hexdigest()


def machine_link(root):
    """(linked slug, None), (None, why it doesn't check out) or (None, None): the connector slug the VIP Machine is linked
    to (vip_machine.py link-connector-slug, Caiman 0.3.17 on). The VIP Machine's engine checks the saved reads inside the
    link too; this checks that it belongs to this machine and that its checksum holds."""
    machine, _name = machine_folder(root)
    path = machine / CONNECTOR_LINK
    if not os.path.lexists(str(path)):
        return None, None
    config = as_dict(read_json(machine / 'config' / 'brand.json'))
    record = read_json(path) if path.is_file() and not path.is_symlink() else None
    try:
        payload = {'brand_slug': config['brand']['slug'], 'seller_id': config['account_identity']['seller_id'],
                   'profile_id': config['account_identity']['profile_id'], 'marketplace_id': config['marketplace']['id']}
    except (KeyError, TypeError):
        return None, "the VIP Machine's settings can't be read"
    if not isinstance(record, dict) or set(record) != LINK_KEYS or record.get('schema_version') != 2 \
            or record.get('record_type') != 'connector_slug_link':
        return None, "it isn't in the form the VIP Machine saves"
    if record.get('identity_hash') != canonical_sha(payload) or record.get('brand_slug') != payload['brand_slug']:
        return None, "it belongs to another VIP Machine's account"
    slug = text_value(record.get('connector_slug'))
    if not slug or not slug_shaped(slug) or slug == payload['brand_slug']:
        return None, "its linked slug isn't a connector slug"
    if canonical_sha({key: record[key] for key in LINK_KEYS - {'binding_sha256'}}) != record.get('binding_sha256'):
        return None, "its checksum doesn't match: the file was changed after it was saved"
    return slug, None


def not_connected(brand, tier):
    """The Amazon connections this membership needs that list_brands shows off for the brand: VIP needs Seller Central and
    Amazon Ads; GLS+ needs Amazon Ads (its Seller Central reports are the member's downloads). Only an explicit false
    counts: a list_brands answer without the flags says nothing about them."""
    needed = (('sp_api_authorized', 'Seller Central'), ('ads_authorized', 'Amazon Ads'))
    return [name for key, name in needed if (tier == 'vip' or key == 'ads_authorized') and as_dict(brand).get(key) is False]


def joined(names):
    return ' and '.join(names)


NOT_CONNECTED_WORDS = r"\b(?:is\s+not|isn['\u2019]t|not\s+yet|was\s+never|never)\s+connected"


def rules_out_of_date(root, listed, brands):
    """Caiman 0.3.56 (FLAGS P360): what CLIENT_RULES.md still says that list_brands (the brand shown as listed) now
    contradicts: [{"line", "what", "says", "now"}], at most 12. what is connector_slug (the store's slug followed by a
    dash and six letters and digits, at least one a digit: the slug a reconnect gave a second copy of the store, kept
    in the rules after the plain one came back; never one list_brands shows too, which is another live store) or
    amazon_ads / seller_central (a line saying it isn't connected while list_brands shows it on). Nothing is changed:
    Claude offers the member the fix."""
    try:
        text = (Path(root) / 'CLIENT_RULES.md').read_text(encoding='utf-8-sig')
    except (OSError, UnicodeError):
        return []
    brand = as_dict(next((item for item in brands if item.get('slug') == listed), None))
    shown = {item.get('slug') for item in brands}
    old = re.compile(r'(?<![A-Za-z0-9-])' + re.escape(listed) + r'-([a-z0-9]{6})(?![A-Za-z0-9-])')
    plain = re.compile(r'(?<![A-Za-z0-9-])' + re.escape(listed) + r'(?![A-Za-z0-9-])')
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        # the release review: a line that names the plain slug too is the note of what changed, not a stale line
        for suffix in sorted(set(old.findall(line))) if not plain.search(line) else ():
            token = listed + '-' + suffix
            if any(char.isdigit() for char in suffix) and token not in shown:
                found.append({'line': number, 'what': 'connector_slug', 'says': token, 'now': listed})
        for key, label, what in (('ads_authorized', 'Amazon Ads', 'amazon_ads'), ('sp_api_authorized', 'Seller Central', 'seller_central')):
            if brand.get(key) is True and re.search(re.escape(label) + r'(?:(?!connected)[^.\n;,]){0,60}?' + NOT_CONNECTED_WORDS, line, re.I):
                found.append({'line': number, 'what': what, 'says': label + ' not connected', 'now': 'list_brands shows it connected'})
    return found[:12]


def with_connections(check, brands, listed, tier, root, name):
    """Caiman 0.3.56 (FLAGS P360): the connector check (connections_check), with what CLIENT_RULES.md still says that
    list_brands contradicts: listed in details.rules_out_of_date and put to Claude as a fix to offer. The status stays."""
    check = connections_check(check, brands, listed, tier, root, name)
    stale = rules_out_of_date(root, listed, brands)
    if stale:
        check['details']['rules_out_of_date'] = stale
        parts = []
        for item in stale:
            parts.append('line {} names the connector brand {} (this business is {} in list_brands now)'.format(
                item['line'], item['says'], item['now']) if item['what'] == 'connector_slug' else
                'line {} says {} (list_brands shows it connected)'.format(item['line'], item['says'].replace(' not ', " isn't ")))
        offer = ('CLIENT_RULES.md is out of date: {}. Offer the member the fix in this reply, as one numbered line: with '
                 'their go, correct just those lines; nothing else in the file changes.'.format('; '.join(parts)))
        check['next_step'] = offer if check['next_step'] == 'Nothing to do.' else check['next_step'] + ' ' + offer
    return check


def connections_check(check, brands, listed, tier, root, name):
    """The connector check for a business whose store list_brands shows (as listed): unchanged when every connection the
    membership needs is on (or list_brands didn't say), else the connection that's off, which only the member can make
    (Caiman 0.3.24: one brand's Amazon Ads was never connected, and the setup check didn't say so). Blocking everything
    the membership reads (VIP: Seller Central; GLS+: Amazon Ads), or a set-up VIP Machine's weekly reports, is a
    problem; Amazon Ads before the VIP Machine is set up is attention: Deep Seed carries on from Seller Central, and the
    VIP Machine, its last step, waits for it."""
    brand = next((item for item in brands if item['slug'] == listed), None)
    if brand is None or (brand.get('sp_api_authorized') is None and brand.get('ads_authorized') is None):
        return check
    details = check['details']
    details['connections'] = {'brand_slug': listed, 'seller_central': brand.get('sp_api_authorized'),
                              'amazon_ads': brand.get('ads_authorized')}
    off = not_connected(brand, tier)
    if not off:
        return check
    details['not_connected'] = off
    machine, _name = machine_folder(root)
    set_up = tier == 'vip' and (machine / 'config' / 'brand.json').is_file()
    shown = name or brand.get('name')
    isnt, one = ("isn't", True) if len(off) == 1 else ("aren't", False)
    if tier != 'vip':                                           # GLS+: Amazon Ads is all the connector reads
        status, blocked = PROBLEM, "so Claude can't read your ads yet"
        meanwhile = ('Meanwhile work from what is saved and the member\'s own Seller Central downloads (Business Reports, FBA '
                     'inventory, Search Query Performance); nothing from Amazon Ads can be read.' if tier == 'gls-plus' else
                     'Meanwhile work from what is saved in the folder; nothing from Amazon Ads can be read.')
    elif len(off) == 2:
        status, blocked = PROBLEM, "so Claude can't read your Amazon account yet"
        meanwhile = 'Meanwhile work only from what is saved in the folder and the files the member gives you.'
    elif off == ['Seller Central']:
        status, blocked = PROBLEM, "so Claude can't read your sales, stock, listings or finances yet"
        meanwhile = 'Meanwhile work from what is saved and from Amazon Ads; nothing from Seller Central can be read.'
    elif set_up:
        status, blocked = PROBLEM, "so Claude can't read your ads, and the VIP Machine's weekly review can't refresh them"
        meanwhile = ("Meanwhile don't refresh the VIP Machine's Ads reports or prepare ad changes; work that needs only Seller "
                     'Central can go on.')
    else:
        status = ATTENTION
        blocked = ("so Claude can't read your ads yet. Deep Seed carries on from Seller Central; the VIP Machine (Deep Seed's "
                   'last step) and the advertising work wait for it')
        meanwhile = ('Meanwhile carry on with Deep Seed from Seller Central (catalog, sales, stock, finances, Search Query '
                     'Performance) and leave the VIP Machine for now: it is set up from the saved Ads account read '
                     '(list_ads_profiles), which needs Amazon Ads connected.')
    flags = ', '.join(key + ' false' for key, label in (('sp_api_authorized', 'Seller Central'), ('ads_authorized', 'Amazon Ads'))
                      if label in off)
    return make_check(
        'connector', 'Caiman connector', status,
        "The Caiman connector shows this business's Amazon store{}, but {} {} connected to it, {}.".format(
            ' ({})'.format(shown) if shown else '', joined(off), isnt, blocked),
        next_step=('list_brands shows {} with {}: {} {} connected for this business. Only the member can connect {}, in their '
                   'Caiman account (the member portal: Tools > AI & MCP > Caiman MCP > Open, then connect {}). Amazon takes '
                   'about a day to switch {} on (connect today, live tomorrow), so ask for it now, in this reply. {} Call '
                   'list_brands again next session; this clears once it shows {} on.{}').format(
                       listed, flags, joined(off), isnt, 'it' if one else 'them', joined(off), 'it' if one else 'them',
                       meanwhile, 'it' if one else 'them',
                       '' if check['next_step'] == 'Nothing to do.' else ' ' + check['next_step']),
        member_next='Connect {} in your Caiman account. Amazon takes about a day to switch {} on (connect today, live '
                    'tomorrow); Claude checks again next session.'.format(joined(off), 'it' if one else 'them'),
        short='{} {} connected{} yet'.format(joined(off), isnt, ' for {}'.format(shown) if shown else ''),
        details=details)


# Caiman 0.3.48 (FLAGS P237; a new member, Nov 11: his Claude wasn't connected to Caiman on his computer, and it told him
# to download the kit zip, to change Claude's network setting under "Code execution and file creation" and to open
# Terminal, when all he needed was one sign-in). While no Caiman connector tools are listed, the connection is the
# member's one item, with its three steps; the kit and a refused download site wait for it (sign_in_first). And the
# tools may only be waiting to be loaded (the app's "Connectors in new chats: Only when a chat needs them"): the line
# tells Claude to search for them before it asks the member for anything.
SIGN_IN_LINE = ("Claude isn't connected to Caiman on this computer yet, so it can't read your Amazon account or get your "
                "kit.")
SIGN_IN_NEXT = ('Three short steps in the Claude desktop app. 1. Open Settings and check the email is the one you use for '
                'Claude on the web. 2. Open Customize, then Connectors, and find Caiman: if it has a Connect button, click '
                "it and sign in with your Caiman login (the one for caimandata.ai); if it's switched off, switch it on. "
                '3. Start a new task with your business folder and say "Check my Caiman setup".')
SIGN_IN_STEP = ("First make sure the tools aren't only waiting to be loaded: the Claude app can load a connector's tools only "
                'when a chat needs them, and then they are missing from your list at the start. If this session has a tool '
                'search, search it for list_brands and load what it finds; when that gives you the Caiman tools, call '
                'list_brands and run this check again with --connector ok, and ask the member for nothing. Otherwise no '
                "Caiman connector tools are listed in this session, so the connection isn't finished on this computer, "
                "whatever the app's settings page shows (setup check guide, section 5). It comes first and alone: ask for "
                'its three steps one at a time and wait for each (the same Claude account as on the web; Customize, '
                'Connectors, Caiman, Connect, signing in with the Caiman account; a new task with the business folder '
                'attached). Until they have been tried, ask the member for nothing else: no kit zip, no network or '
                'Capabilities setting, no Terminal or command, and never removing or reinstalling the plugin. In the new '
                'task, call list_brands and run the setup check again.')
SIGN_IN_DOWN_LINE = ("Claude isn't connected to Caiman in this task, and Caiman's site isn't answering right now, so it is "
                     "most likely the same outage. Nothing on your side needs changing yet.")
SIGN_IN_DOWN_NEXT = ("Nothing to do yet: start a new task in a few minutes. If Caiman's site is back and Claude still isn't "
                     "connected, Claude gives you three short steps.")
SIGN_IN_DOWN_STEP = ("No Caiman connector tools are listed, and the download site test says Caiman's side is down, so this is "
                     "most likely the same outage: don't ask the member to sign in, connect or change anything over it. "
                     'Test the site again later in this session; once it answers, a new task loads the connector\'s tools. '
                     'Only when the site answers and a new task still lists no Caiman tools, ask for the three sign-in '
                     'steps (setup check guide, section 5).')


def sign_in_first(checks, args):
    """While no Caiman connector tools are listed (--connector not-connected), the connection is the one thing the member
    is asked for (Caiman 0.3.48). A refused download site test is taken out of the list and kept in the connector line's
    details (download_site_held): with no connection there is no kit link to download, so the network setting changes
    nothing yet, and the check names it in the task where the connector answers. The Kit line says the kit installs, or
    updates, once Caiman is connected, in place of promising an install that can't run or the kit zip. When the test
    says Caiman's side is down, the missing tools are most likely the same outage, and the line asks for nothing. Runs
    before download_blocked. Returns the held download site check, or None."""
    connector = next((item for item in checks if item.get('id') == 'connector'), None)
    if getattr(args, 'connector', None) != 'not-connected' or connector is None:
        return None
    if (connector.get('details') or {}).get('connector') != 'not-connected':
        return None                                 # the check itself broke: its own line stands
    site = next((item for item in checks if item.get('id') == 'download_site'), None)
    held = None
    if site is not None and (site.get('details') or {}).get('down'):
        connector['member_line'], connector['member_next'] = SIGN_IN_DOWN_LINE, SIGN_IN_DOWN_NEXT
        connector['next_step'] = SIGN_IN_DOWN_STEP
        connector['short'] = "Claude isn't connected to Caiman in this task, most likely with Caiman's site down"
        connector['details'] = dict(connector.get('details') or {}, site_down=True)
    elif site is not None and site.get('status') == PROBLEM:
        held = site
        checks.remove(site)
        found = site.get('details') or {}
        connector['details'] = dict(connector.get('details') or {},
                                    download_site_held={'host': found.get('host'), 'error': found.get('error')})
        connector['next_step'] += (' The download site test was refused here too{}; leave it for now and say nothing of it: '
                                   'with no connection there is no kit link to download, so the network setting changes '
                                   'nothing yet. The check names it in the task where the connector answers, if the site '
                                   'is still refused then.'.format(' ({})'.format(found['error']) if found.get('error') else ''))
    waits = bool((connector.get('details') or {}).get('site_down'))
    if not waits:                                   # it leads the headline and the status file's lines (ordered)
        connector['lead'] = True
        connector['next_step'] += (' Open your reply with this one ask. The kit and Deep Seed follow by themselves once '
                                   "the connection is made, so don't give them to the member as things to do.")
    for item in checks:
        if item.get('id') != 'kit' or not isinstance(item.get('details'), dict):
            continue
        when = ("once Caiman's site is back and Claude is connected" if waits
                else 'as soon as it is connected to Caiman (above)')
        until = ("it waits until Caiman's site answers and a new task lists the connector's tools: don't ask for the kit "
                 'zip over an outage.' if waits else
                 "it waits for the connection: don't ask for the kit zip before the three steps have been tried (setup "
                 'check guide, section 5).')
        if item.get('status') == PROBLEM and item['details'].get('kit_verdict') == 'missing':
            item['member_next'] = 'Claude installs the kit {}. It never touches your own files.'.format(when)
            item['next_step'] = (item.get('next_step') or '') + (
                ' The install gets the kit through the connector (get_kit_download), so ' + until)
            item['details'] = dict(item['details'], waits_for_connection=True)
        elif item.get('status') == ATTENTION and str(item.get('member_next') or '').startswith(KIT_UPDATE_NEXT):
            behind = str(item.get('member_next') or '')[len(KIT_UPDATE_NEXT):].strip()
            line = item['member_line']
            for promise in (' Claude updates it now and keeps everything you made.',
                            ' Claude does it for you and keeps everything you made.'):
                line = line.replace(promise, '')
            item['member_line'] = line.rstrip('.') + '. Claude updates the kit {} and keeps everything you made.'.format(when)
            item['member_next'] = ('Claude updates the kit {}; your own files stay as they are.'.format(when)
                                   + (' ' + behind if behind else ''))
            item['next_step'] = (item.get('next_step') or '') + (
                ' The update gets the kit through the connector (get_kit_download), so ' + until)
            item['details'] = dict(item['details'], waits_for_connection=True)
    return held


def check_connector(args, root, tier):
    label = 'Caiman connector'
    if args.connector == 'not-connected':
        return make_check(
            'connector', label, PROBLEM, SIGN_IN_LINE, next_step=SIGN_IN_STEP, member_next=SIGN_IN_NEXT,
            short="Claude isn't connected to Caiman on this computer yet", details={'connector': 'not-connected'})
    if args.connector == 'failed':
        error = redact(args.connector_error) if text_value(args.connector_error) else '(no error text given)'
        return make_check(
            'connector', label, PROBLEM,
            "The Caiman connector didn't work when Claude checked it, so Claude can't read your Amazon account right "
            "now.",
            next_step='list_brands failed: {}. Explain it in plain words. Setup check guide, section 5: if a store '
                      'connection is off, the member connects it again in their Caiman account; if the connector '
                      'timed out or is down, call list_brands again shortly. Run the setup check again once it '
                      'answers.'.format(error),
            member_next='Claude tells you what went wrong and what fixes it.',
            short="the Caiman connector didn't work", details={'connector': 'failed', 'error': error})
    brands = list(getattr(args, 'connector_brand_list', None) or [])
    slugs = [brand['slug'] for brand in brands]
    slugs += [part for part in re.split(r'[\s,]+', args.connector_brands or '') if part and part not in slugs]
    details = {'connector': 'ok', 'brands_returned': slugs}
    if not slugs:
        what = {'vip': 'your Amazon store (Seller Central and Amazon Ads)',
                'gls-plus': 'your Amazon Ads account'}.get(tier, 'your Amazon account')
        return make_check(
            'connector', label, PROBLEM, 'The Caiman connector works, but no Amazon account is connected to it yet.',
            next_step='list_brands returned no brands. The member connects {} in their Caiman account (setup check '
                      'guide, section 5); then call list_brands and run the setup check again.'.format(
                          'Seller Central and Amazon Ads' if tier == 'vip' else 'Amazon Ads' if tier == 'gls-plus'
                          else 'their Amazon account'),
            member_next='Connect {} in your Caiman account; Claude then checks again.'.format(what),
            short='no Amazon account is connected to the Caiman connector', details=details)
    if root is None:
        return make_check('connector', label, OK, 'The Caiman connector works.',
                          next_step="Not compared with the business folder's account, because the folder wasn't "
                                    "found.", details=details)
    slug, name, where = saved_account(root, tier)
    details.update(saved_slug=slug, saved_in=where)
    if slug is None:
        return make_check(
            'connector', label, OK,
            "The Caiman connector works. This business's Amazon account hasn't been chosen yet; setup does that with "
            "you.",
            next_step='No account is saved in this business folder yet (no VIP Machine brand.slug or saved source '
                      'list). Setup chooses it with the member from the {} list_brands returned.'.format(
                          plural(len(slugs), 'brand', '{} brands'.format(len(slugs)))),
            details=details)
    shown = ' ({})'.format(name) if name else ''
    if slug in slugs:
        return with_connections(make_check('connector', label, OK,
                                           "The Caiman connector works and shows this business's Amazon account{}.".format(shown),
                                           details=details), brands, slug, tier, root, name)
    linked, link_problem = machine_link(root) if where.endswith('config/brand.json') else (None, None)
    if linked:
        # A VIP Machine set up under another name, linked to the connector's slug for the store (Caiman 0.3.17 on).
        details['connector_slug'] = linked
        if linked in slugs:
            return with_connections(make_check(
                'connector', label, OK,
                "The Caiman connector works and shows this business's Amazon account{}, connected as {}.".format(shown, linked),
                next_step='The VIP Machine is set up as {} and linked to the connector slug {} (vip_machine.py '
                          'link-connector-slug), which list_brands shows. Use {} for every connector call for this '
                          'business.'.format(slug, linked, linked),
                details=details), brands, linked, tier, root, name)
        return make_check(
            'connector', label, PROBLEM,
            "The Caiman connector works, but it doesn't show this business's Amazon account{}.".format(shown),
            next_step="The VIP Machine ({}) is linked to the connector slug {}, which list_brands no longer shows ({}). A "
                      "store that was disconnected and connected again gets a new slug. If a listed slug is this store, "
                      "link it again with the member's go: read list_ads_profiles for it, then run vip_machine.py "
                      "link-connector-slug, which checks the Ads profile, seller and marketplace IDs first (the kit's "
                      "TROUBLESHOOTING.md, \"The brand's slug changed\"). Don't pull data for another brand meanwhile, "
                      "and never change the VIP Machine's settings yourself.".format(slug, linked, ', '.join(slugs)),
            member_next='Claude works out what changed (for example a store that was connected again) and tells you '
                        'what to do.',
            short="the Caiman connector doesn't show this business's Amazon account", details=details)
    if link_problem:
        details['connector_link_problem'] = link_problem
        return make_check(
            'connector', label, PROBLEM,
            "The Caiman connector works, but the VIP Machine's link to this business's Amazon account{} needs to be made "
            "again.".format(shown),
            next_step="The VIP Machine's connector link (VIP Machine/{}) doesn't check out ({}), so only its own slug ({}) "
                      "is accepted, and list_brands doesn't show that ({}). Link the connector's slug for this store again "
                      "with fresh reads and the member's go (vip_machine.py link-connector-slug; the kit's "
                      "TROUBLESHOOTING.md, \"The brand's slug changed\"). Never edit the file.".format(
                          CONNECTOR_LINK, link_problem, slug, ', '.join(slugs)),
            member_next="Claude checks the account details with the connector and links it again with your go.",
            short="the Caiman connector doesn't show this business's Amazon account", details=details)
    if not where.endswith('config/brand.json') and slug.startswith('local-'):
        # A files-only view: its local- ID names this folder's work, not an Amazon account.
        return make_check(
            'connector', label, OK,
            "The Caiman connector works. This folder's view was built from files you saved, so no Amazon account is "
            "linked to it yet.",
            next_step="The source list ({}) names a files-only view ('{}'), not an Amazon account. When the member "
                      "wants connected data, choose the brand with them from the list_brands slugs ({}).".format(
                          where, slug, ', '.join(slugs)),
            details=details)
    if not where.endswith('config/brand.json') and not slug_shaped(slug):
        # Only the VIP Machine's brand.slug is always a list_brands slug. Older kits saved the source list under
        # another account ID (an Ads profile ID or a seller ID, for example). A slug-shaped ID that isn't listed is
        # another brand, so it stays a problem below.
        return make_check(
            'connector', label, ATTENTION,
            "The Caiman connector works. This folder's saved reports are filed under an account name the connector "
            "doesn't use; Claude checks which brand this is before pulling new data.",
            next_step="The source list ({}) names the account '{}', which isn't among the list_brands slugs ({}). Older "
                      "kits saved another account ID there, which is fine: keep using it for this folder's files. "
                      "Before pulling data, confirm with the member which brand this folder is if more than one "
                      "brand is listed.".format(where, slug, ', '.join(slugs)),
            member_next='Nothing for you to do unless Claude asks which brand this folder is for.',
            short="this folder's saved reports use an older account name", details=details)
    match = older_account_match(root, tier, brands) if not where.endswith('config/brand.json') and brands else None
    if match:
        # Only a source list: a VIP Machine's brand.slug that isn't listed stays a problem below.
        details['looks_like'] = {'slug': match['slug'], 'display_name': match['name'],
                                 'marketplace_id': match['marketplace']}
        return make_check(
            'connector', label, ATTENTION,
            "The Caiman connector works. This folder's saved reports are filed under an older account name; it looks "
            "like {}. Claude confirms that with you before pulling new data.".format(match['name']),
            next_step="The source list ({}) names the account '{}', which isn't among the list_brands slugs ({}). It's "
                      "saved under an older account name; it looks like {} ({}): this folder's saved brand name ({}) "
                      "and marketplace ({}) match that brand and no other listed one. Claude confirms with the member "
                      "before pulling data: ask whether this folder is {}. Once they say yes, read the connector with "
                      "{} and keep registering this folder's reports under '{}', as its saved files are. If they say "
                      "no, don't pull data for another brand (setup check guide, section 5).".format(
                          where, slug, ', '.join(slugs), match['name'], match['slug'],
                          ', '.join(match['saved_names']), match['saved_marketplace'], match['name'], match['slug'],
                          slug),
            member_next='Claude asks you to confirm this folder is for {} before pulling new data.'.format(match['name']),
            short="this folder's saved reports use an older account name", details=details)
    return make_check(
        'connector', label, PROBLEM,
        "The Caiman connector works, but it doesn't show this business's Amazon account{}.".format(shown),
        next_step="The account saved in this folder ({}, from {}) isn't among the slugs list_brands returned ({}). "
                  "Setup check guide, section 5: a store that was disconnected and connected again can get a new "
                  "slug{}. Don't pull data for another brand meanwhile.".format(
                      slug, where, ', '.join(slugs),
                      '' if tier == 'gls-plus' else
                      ("; and a VIP Machine set up under the business's own name never matches a listed slug. Read the "
                       "kit's TROUBLESHOOTING.md, \"The brand's slug changed\": if list_ads_profiles for a listed slug "
                       "shows the VIP Machine's Ads profile, seller and marketplace IDs, link that slug with the member's "
                       "go (vip_machine.py link-connector-slug, which checks the IDs first). Don't reconnect the store to "
                       "fix it, and never change the VIP Machine's settings yourself"
                       if where.endswith('config/brand.json') else
                       "; on VIP read the kit's TROUBLESHOOTING.md, \"The brand's slug changed\", before the member "
                       "reconnects anything, and never change the VIP Machine's settings yourself")),
        member_next='Claude works out what changed (for example a store that was connected again) and tells you '
                    'what to do.',
        short="the Caiman connector doesn't show this business's Amazon account", details=details)


# ---------------------------------------------------------------- 5. Deep Seed

def business_views(root):
    """(modified time, path relative to the folder) of each operating-view.json under Reviews/, newest first."""
    reviews = root / 'Reviews'
    found, folders = [], 0
    if not reviews.is_dir():
        return found
    for current, subfolders, files in os.walk(str(reviews)):
        folders += 1
        if folders > MAX_REVIEW_FOLDERS or ((folders & 63) == 0 and _budget_expired()):
            break
        if 'operating-view.json' in files:
            path = Path(current) / 'operating-view.json'
            try:
                if path.is_file():
                    found.append((path.stat().st_mtime, path.relative_to(root).as_posix()))
            except OSError:
                continue
    return sorted(found, reverse=True)


def recorded_currency(root):
    """The business's currency as the kit recorded it, or None: what the member gave (NEXT_STEP.py set --currency), else
    the newest saved Ads profile read or setup details in .caiman/setup-inputs/ (NEXT_STEP.py reads them the same way)."""
    saved = as_dict(as_dict(read_json(root / '.caiman' / 'plan' / 'state.json')).get('settings')).get('currency')
    if isinstance(saved, str) and re.fullmatch(r'[A-Z]{3}', saved):
        return saved
    folder = root / '.caiman' / 'setup-inputs'
    try:
        files = sorted((path for path in folder.glob('*.json') if path.is_file() and not path.is_symlink()),
                       key=lambda path: path.stat().st_mtime, reverse=True)[:50] if folder.is_dir() else []
    except OSError:
        files = []
    for path in files:
        value = as_dict(read_json(path))
        result = value['result'] if isinstance(value.get('result'), dict) else value
        for code in (result.get('currency_code'), as_dict(value.get('marketplace')).get('currency')):
            if isinstance(code, str) and re.fullmatch(r'[A-Za-z]{3}', code.strip()):
                return code.strip().upper()
    return None


def read_only_reviews(root):
    """VIP outside US dollars: (saved time, path relative to the folder, currency, has sales by product) of each finished
    read-only review (READ_ONLY_REVIEW.py) under Reviews/, newest first. As in NEXT_STEP.py, such a review stands in for the
    business view: its record (review-receipt.json) names the exact model beside it (dashboard.json) and its currency isn't
    US dollars. None count on GLS+, or when the business is recorded in US dollars or has a VIP Machine set up (it is set
    up only in US dollars)."""
    import hashlib
    reviews = root / 'Reviews'
    if not reviews.is_dir() or folder_tier(root) == 'gls-plus' or recorded_currency(root) == 'USD':
        return []
    for location in (MACHINE_DIR, NESTED_MACHINE_DIR):
        market = as_dict(as_dict(read_json(root / location / 'config' / 'brand.json')).get('marketplace'))
        if text_value(market.get('currency')):
            if market['currency'].strip().upper() == 'USD':
                return []
            break
    found, folders = [], 0
    for current, subfolders, files in os.walk(str(reviews)):
        folders += 1
        if folders > MAX_REVIEW_FOLDERS or ((folders & 63) == 0 and _budget_expired()):
            break
        here = Path(current)
        if 'review-receipt.json' not in files or 'dashboard.json' not in files or len(here.relative_to(reviews).parts) > 5:
            continue
        try:
            if (here / 'review-receipt.json').is_symlink() or (here / 'dashboard.json').is_symlink() \
                    or (here / 'dashboard.json').stat().st_size > 64 * 1024 * 1024:
                continue
            raw = (here / 'dashboard.json').read_bytes()
            model = as_dict(json.loads(raw.decode('utf-8')))
        except (OSError, ValueError):
            continue
        record = as_dict(read_json(here / 'review-receipt.json'))
        window = as_dict(model.get('window'))
        currency = model.get('currency')
        if record.get('schema') != 'caiman.captured-read-only-review.v1' or record.get('mode') != 'READ_ONLY_UNGRADED' \
                or hashlib.sha256(raw).hexdigest() != record.get('model_sha256') or model.get('review_mode') != 'READ_ONLY_UNGRADED' \
                or not isinstance(currency, str) or not re.fullmatch(r'[A-Z]{3}', currency) or currency == 'USD' \
                or parse_time(window.get('start')) is None or parse_time(window.get('end')) is None:
            continue
        rows = model.get('unmapped') if isinstance(model.get('unmapped'), list) else []
        products = any(isinstance(row, dict) and text_value(row.get('asin')) for row in rows)
        saved = parse_time(record.get('rendered_at')) or dt.datetime.fromtimestamp((here / 'dashboard.json').stat().st_mtime,
                                                                                   dt.timezone.utc)
        found.append((saved, (here / 'dashboard.json').relative_to(root).as_posix(), currency, products))
    return sorted(found, reverse=True)


def history_for_view(root):
    """Ask the active kit for current coverage, including changed sources and pending account binding.
    Older kits without a history planner keep their business-view check. Never infer completion from a failed read."""
    guide = kit_guide(root)
    script = guide / 'HISTORY_SEED.py'
    if not script.is_file():
        script = kit_script(root, 'HISTORY_SEED.py')
    if script is None:
        files = as_dict(as_dict(read_json(guide / 'RELEASE_MANIFEST.json')).get('files'))
        summary = as_dict(as_dict(read_json(root / 'FIRST_WEEK_STATE.json')).get('support_summary'))
        if 'HISTORY_SEED.py' not in files and not summary.get('history_seed'):
            return None
        return {'error': 'The history checker is missing from the kit.'}
    tier = folder_tier(script.parent) or folder_tier(root)
    if not tier or script.is_symlink() or root.resolve() not in script.resolve().parents:
        return {'error': 'The kit or its history checker could not be verified.'}
    seconds = _time_left(10)
    if seconds <= 0:
        return {'error': 'No time remained to check the history map.'}
    command = [python_command(), '-B', str(script.resolve()), 'status', '--project-root', str(root.resolve()), '--tier', tier]
    code, out, _, failed = run_program(command, root, seconds, extra_env={'CAIMAN_HISTORY_READ_ONLY': '1'})
    answer = json_from(out) or {}
    if failed or code != 0 or answer.get('schema') != 'caiman.history-seed-status.v1' or type(answer.get('complete')) is not bool:
        return {'error': failed or 'The kit could not verify the saved history map.'}
    return {key: answer[key] for key in ('state', 'complete', 'full_history_complete', 'source_categories_accounted_for',
                                         'source_categories_total', 'stale_categories', 'account_binding_needed') if key in answer}


def check_deep_seed(root, zone=None):
    views = business_views(root)
    if views:
        built = dt.datetime.fromtimestamp(views[0][0], dt.timezone.utc)
        details = {'business_view': views[0][1], 'built_at': built.isoformat(), 'views': len(views)}
        history = history_for_view(root)
        if history is not None:
            details['history'] = history
            if history.get('error'):
                details['error'] = history['error']
                return make_check('deep_seed', 'Deep Seed', ATTENTION,
                                  "Your business view is saved. Claude couldn't verify your Deep Seed history.",
                                  next_step='Check the active kit and run HISTORY_SEED.py status for this folder and tier.',
                                  member_next='Claude checks the saved history map again.',
                                  short="Deep Seed history could not be verified", details=details)
            if not history['complete']:
                return make_check('deep_seed', 'Deep Seed', ATTENTION,
                                  'Your business view is saved. Deep Seed is still open while Claude maps your history.',
                                  next_step='Run HISTORY_SEED.py status for this folder and tier. Follow its next_action, '
                                            'reusing saved reports and pending requests.',
                                  member_next='Claude checks the remaining history and any changed reports.',
                                  short='Deep Seed history is unfinished', details=details)
        return make_check('deep_seed', 'Deep Seed', OK,
                          'Deep Seed is done. Your latest business view is from {}.'.format(plain_date(built, zone)),
                          details=details)
    reviews = read_only_reviews(root)   # VIP outside US dollars: the read-only review stands in for the business view
    ready = [review for review in reviews if review[3]]
    if ready:
        return make_check('deep_seed', 'Deep Seed', OK,
                          'Deep Seed is done. Your business sells in {}, so your plan works from a read-only review of your '
                          'connected reports; the latest is from {}.'.format(ready[0][2], plain_date(ready[0][0], zone)),
                          details={'read_only_review': ready[0][1], 'currency': ready[0][2], 'built_at': ready[0][0].isoformat(),
                                   'reviews': len(reviews)})
    if reviews:
        return make_check(
            'deep_seed', 'Deep Seed', ATTENTION, "Deep Seed hasn't finished: your read-only review doesn't have your sales by "
                                                 "product yet, so your plan can't start.",
            next_step='The read-only review ({}) has no sales by product (the Business Report by child ASIN), so Caiman V2 '
                      "can't rank anything yet. Save the Business Report, sync SQLite (`FACT_ETL.py sync`), and run `python3 -m caiman_v2 run --brand-dir . --out-dir outputs/v2`.".format(
                          reviews[0][1]),
            member_next='Claude finishes Deep Seed with you.', short="Deep Seed hasn't finished",
            details={'read_only_review': reviews[0][1], 'currency': reviews[0][2], 'reviews': len(reviews)})
    return make_check(
        'deep_seed', 'Deep Seed', ATTENTION, "Deep Seed hasn't finished, so your plan and weekly reviews aren't "
                                             "running yet.",
        next_step='No business view yet (no operating-view.json under Reviews/). Finish Deep Seed per INITIAL HISTORY SEED.md, '
                  "sync SQLite (`FACT_ETL.py sync`), and run `python3 -m caiman_v2 run --brand-dir . --out-dir outputs/v2`.",
        member_next='Claude finishes Deep Seed with you.', short="Deep Seed hasn't finished")


def machine_waits_for_connection(checks):
    """VIP (Caiman 0.3.24): while a connection the VIP Machine is set up from is off (the connector check's not_connected),
    its line says the VIP Machine waits for it rather than that Claude sets it up now."""
    connector = next((item for item in checks if item.get('id') == 'connector'), None)
    off = ((connector or {}).get('details') or {}).get('not_connected') or []
    machine = next((item for item in checks if item.get('id') == 'vip_machine' and item.get('status') != OK
                    and LAST_STEP in (item.get('member_line') or '')), None)
    if not off or machine is None:
        return
    words, verb = joined(off), 'is' if len(off) == 1 else 'are'
    machine['member_line'] = machine['member_line'].rstrip('.') + ', and it waits for {} to be connected (above).'.format(words)
    machine['member_next'] = ("Claude sets it up as Deep Seed's last step once {} {} connected, from what Deep Seed saved; "
                              "nothing you've answered is asked again.".format(words, verb))
    machine['next_step'] = ('It waits for {}: the VIP Machine is set up from the saved Ads account read and confirms the accounts '
                            'with fresh reads, and {} {} not connected yet (the connector check). Set it up once list_brands '
                            'shows the connection on. Then: {}'.format(words, words, "isn't" if len(off) == 1 else "aren't",
                                                                        machine['next_step']))
    machine['details'] = dict(machine.get('details') or {}, waits_for=off)


DOWNLOAD_HOST = 'tools.caimandata.ai'
# Caiman 0.3.48 (FLAGS P237): the names the Claude app shows now. A member was sent to "Code execution and file creation",
# which the updated Settings layout calls "Create and edit files"; the older names follow for an app that still has them.
DOWNLOAD_SETTING = ("In Claude, open Settings → Capabilities → Create and edit files. Turn on Use the internet while "
                    "making files. Under Allowed websites → Manage, add {}. Older versions call this Code execution and "
                    "file creation → Allow network egress. On Team or Enterprise, ask your organization owner to allow "
                    "the site. Then start a new task with this folder attached and say “Check my Caiman setup.”").format(
                        DOWNLOAD_HOST)


class NoDownloadRedirects(urllib.request.HTTPRedirectHandler):
    # A redirect already proves this host answered. Never follow it to a login page or another host.
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def probe_download_site():
    """Check only the public host, through this process's normal proxy. Never save proxy URLs or response bodies."""
    timeout = _time_left(5)
    if timeout <= 0:
        return 'unknown', 'No time left for the download check'
    try:
        opener = urllib.request.build_opener(NoDownloadRedirects)
        with opener.open('https://' + DOWNLOAD_HOST + '/', timeout=timeout) as response:
            code = response.status
    except urllib.error.HTTPError as error:
        code = error.code
        error.close()
    except (OSError, http.client.HTTPException, ValueError) as error:
        # urllib wraps a refused HTTPS CONNECT in URLError, sometimes with only an OSError as its reason.
        if re.search(r'tunnel (?:connection )?failed[^\n]*\b403\b|403 from proxy after CONNECT', str(error), re.I):
            return 'blocked', 'Proxy refused CONNECT (403)'
        return 'unknown', 'Connection failed ({})'.format(type(error).__name__)
    if 500 <= code < 600:
        return 'down', 'HTTP {}'.format(code)
    if code in (401, 403, 407, 429):
        # An HTTP response from the site is different from a proxy refusing the tunnel.
        return 'unknown', 'HTTP {}'.format(code)
    return 'ok', None


# Caiman 0.3.42 (a member, Nov 4: "during the 503 it told me to change Claude's network egress setting ... A 503 from the
# server isn't a blocked network"): an answer from the server saying it can't serve right now is Caiman's side down.
SITE_DOWN_RE = re.compile(r'\b5\d\d\b|no available server|service unavailable|bad gateway|gateway time-?out|'
                          r'temporarily unavailable', re.I)
SITE_REFUSED_RE = re.compile(r'\b403\b|forbidden|not allowed|blocked by|egress', re.I)


def site_down(args):
    """True when the download site test found Caiman's site down (--download-site down, or a "blocked" whose text is a
    server answering 5xx, never a 403 refusal)."""
    state = getattr(args, 'download_site', None)
    error = str(getattr(args, 'download_error', None) or '')
    if state == 'down':
        return True
    return state == 'blocked' and bool(SITE_DOWN_RE.search(error)) and not SITE_REFUSED_RE.search(error)


def check_download_site(args):
    """Render the session's result for each folder, independently of connector authorization."""
    state = getattr(args, 'download_site', None)
    if state == 'ok' and getattr(args, 'check_download', False):
        return make_check('download_site', "Caiman's download site", OK,
                          'This workspace can reach {}.'.format(DOWNLOAD_HOST), details={'host': DOWNLOAD_HOST})
    if state == 'unknown':
        return make_check(
            'download_site', "Caiman's download site", ATTENTION,
            "Claude couldn't confirm download access to {} ({}).".format(DOWNLOAD_HOST, args.download_error),
            next_step='Retry the download check where the kit runs. Continue with available files. Only ask for a '
                      'network setting change if the proxy refuses the connection.',
            member_next='Claude will retry the download check. Leave your settings as they are for now.',
            short='download access is unconfirmed', details={'host': DOWNLOAD_HOST, 'error': args.download_error})
    if state not in ('blocked', 'down'):
        return None
    error = redact(args.download_error, 200) if text_value(getattr(args, 'download_error', None)) else None
    if site_down(args):
        return make_check(
            'download_site', "Caiman's download site", ATTENTION,
            "Caiman's download site ({}) isn't answering right now, so kit downloads and report refreshes "
            "wait until it's back. Nothing on your side needs changing.".format(DOWNLOAD_HOST),
            next_step=('The test of {} got an answer from Caiman\'s side saying it can\'t serve right now{}: Caiman is down, '
                       'not Claude\'s network setting, so never ask the member to change a network or egress setting over it. '
                       'When the Caiman connector\'s calls fail too ("Caiman API error. Please try again."), it is the same '
                       'outage: say so in one line, carry on with what the saved files allow, test the site again later in '
                       'this session or the next, and run this check again once it answers.').format(
                           DOWNLOAD_HOST, ' ({})'.format(error) if error else ''),
            member_next="Nothing to do: Claude tries again once Caiman's site is back.",
            short="Caiman's download site isn't answering right now",
            details={'host': DOWNLOAD_HOST, 'error': error, 'down': True})
    return make_check(
        'download_site', "Caiman's download site", PROBLEM,
        "This workspace blocks downloads from {}. Kit downloads and report refreshes need separate access from the "
        "Amazon connector.".format(DOWNLOAD_HOST),
        next_step=('The workspace refused {}{}. Give the member only the download step in member_next first. If already '
                   'allowed in a new task, ask the network administrator to check the proxy. For a local terminal, '
                   'check the computer’s network policy. Keep working from saved files. An unopened kit zip from '
                   'Get Caiman → Advanced works for kit-sync --zip only. Recheck in the new task before resuming '
                   'downloads.').format(
                       DOWNLOAD_HOST, ' ({})'.format(error) if error else ''),
        member_next=DOWNLOAD_SETTING,
        short='this workspace blocks downloads from ' + DOWNLOAD_HOST, details={'host': DOWNLOAD_HOST, 'error': error})


def download_blocked(checks):
    """While Caiman's download site is blocked, the Kit and VIP Machine lines say what waits for it instead of promising an
    update or a refresh that can't run (Caiman 0.3.32: a member's kit stayed old and their VIP Machine never built a scorecard
    from Oct 19 to 22 while each session's status said Claude would update and refresh them)."""
    site = next((item for item in checks if item.get('id') == 'download_site'), None)
    if site is None or (site.get('status') != PROBLEM and not (site.get('details') or {}).get('down')):
        return
    word = 'down' if (site.get('details') or {}).get('down') else 'blocked'
    back = "once Caiman's download site is back" if word == 'down' else 'once the download site is allowed'
    if word == 'blocked' and all(item['status'] == OK for item in checks
                                 if item['id'] in ('python', 'business_folder', 'connector')):
        site['lead'] = True
    for item in checks:
        details = item.get('details') or {}
        if item['id'] == 'kit' and not details.get('waits_for_connection'):
            missing = details.get('kit_verdict') == 'missing'
            if not missing and not item['member_next'].startswith(KIT_UPDATE_NEXT):
                continue
            action = 'installs' if missing else 'updates'
            item['member_line'] = (item['member_line'].replace(' Claude updates it now and keeps everything you made.', '')
                                   .replace(' Claude does it for you and keeps everything you made.', ''))
            item['member_next'] = 'Claude {} the kit {}. Your files stay as they are.'.format(action, back)
            if details.get('plugin_status') == 'behind':
                item['member_next'] += ' ' + PLUGIN_BEHIND_MEMBER
            item['next_step'] = ('Wait for download access before running kit-sync online. An existing local kit zip '
                                 'can be installed with kit-sync --zip. Then run the setup check again.')
            item['details'] = dict(details, download_blocked=True)
        if item['id'] == 'deep_seed' and item['status'] == ATTENTION:
            item['member_next'] = 'Claude can use saved files now and resume Deep Seed downloads {}.'.format(back)
            item['next_step'] = ('Use available files for Deep Seed. Leave missing downloads open and recheck access '
                                 'in the workspace before resuming them.')
        if item.get('id') == 'vip_machine' and (item.get('details') or {}).get('preflight_status') == 'refresh-required':
            waits = "The weekly review can't refresh them while Caiman's download site is {}.".format(word)
            line = item['member_line']
            count = (item.get('details') or {}).get('refresh_count')
            if REFRESHES_FIRST not in line and isinstance(count, int):
                # Caiman 0.3.57: the week's close can't run either, so its day isn't promised and the line leads again
                line = refresh_member_line(count)
                (item.get('details') or {}).pop('headline', None)
            item['member_line'] = (line.replace(REFRESHES_FIRST, waits, 1) if REFRESHES_FIRST in line
                                   else line.rstrip('.') + '. ' + waits)
            item['member_next'] = ("Claude refreshes the VIP Machine's reports at the start of the weekly review {}.".format(
                back))
            item['next_step'] = 'Resume the weekly refresh {}. Keep the outstanding reports marked as due.'.format(back)
            item['details'] = dict(item.get('details') or {}, download_blocked=True)


def first_scorecard(machine_check, machine, zone=None):
    """A set-up VIP Machine that has never built a scorecard can't record proposals or changes (Caiman 0.3.32: a
    member's three had none from their setup on Oct 14 and 15 to Oct 22, while the status said only that reports were due):
    its line says so, with the day setup finished, so nobody reads the machine as tracking changes."""
    if machine_check.get('status') == OK or (machine / 'scorecard' / 'single_brand.json').is_file():
        return machine_check
    state = as_dict(read_json(machine / 'state' / 'workspace.json'))
    finished = parse_time(state.get('bootstrap_completed_at'))
    if state.get('bootstrap') is not False or finished is None:
        return machine_check
    machine_check['member_line'] = (machine_check['member_line'].rstrip('.') + '. It hasn\'t built its first scorecard since '
                                    'setup finished on {}, so it doesn\'t track proposals or changes yet: until the weekly '
                                    'review builds it, every change goes in the member log.'.format(plain_date(finished, zone)))
    machine_check['details'] = dict(machine_check.get('details') or {}, first_scorecard=False,
                                    bootstrap_completed_at=state.get('bootstrap_completed_at'))
    return machine_check


def deep_seed_last_step(checks):
    """VIP (Caiman 0.3.23): with a business view saved while the VIP Machine, Deep Seed's last part, is still open, the
    Deep Seed line says so rather than calling Deep Seed done just above the VIP Machine's line. Its status stays OK: the
    VIP Machine's own line carries the attention."""
    deep = next((item for item in checks if item.get('id') == 'deep_seed'), None)
    if not deep or deep.get('status') != OK or 'business_view' not in (deep.get('details') or {}):
        return
    if any(item.get('id') == 'vip_machine' and item.get('status') != OK and LAST_STEP in (item.get('member_line') or '')
           for item in checks):
        deep['member_line'] = deep['member_line'].replace(
            'Deep Seed is done. ', 'Deep Seed is done apart from its last step, the VIP Machine (below). ', 1)


# ---------------------------------------------------------------- 6. the VIP Machine

LAST_STEP = "Deep Seed's last step"

def ratings_source_known(machine, readings):
    """True when this VIP Machine records star ratings (its settings, its program or a saved reading names them)."""
    if readings:
        return True
    config = as_dict(read_json(machine / 'config' / 'brand.json'))
    for item in as_dict(config.get('lineage')).get('required_sources') or []:
        if as_dict(item).get('source_key') in OPTIONAL_RATING_SOURCES:
            return True
    for folder, pattern in (('engine', '*.py'), ('engine', '*.json'), ('config', '*.json')):
        for path in sorted((machine / folder).glob(pattern)):
            try:
                text = path.read_text(encoding='utf-8', errors='replace')
            except OSError:
                continue
            if any(src in text for src in OPTIONAL_RATING_SOURCES) or RATINGS_COMMAND in text:
                return True
    return False


OLDEST_TIME = dt.datetime.min.replace(tzinfo=dt.timezone.utc)


def ratings_readings(machine):
    """(collected_at, manifest id) of each finalized star-ratings reading, newest first: the VIP Machine's order for a
    source's saved bundles (Caiman 0.3.28, vip_machine._manifest_order): when the read finished, then when the bundle
    was finalized, then the manifest ID, the later first each time."""
    readings = []
    for path in sorted((machine / 'feeders' / 'manifests').glob('*.json')):
        manifest = as_dict(read_json(path))
        if manifest.get('source_key') != RATINGS_SOURCE or manifest.get('status') != 'finalized':
            continue
        collected = parse_time(as_dict(manifest.get('lineage')).get('collected_at'))
        if collected is not None:
            finalized = parse_time(manifest.get('finalized_at')) or OLDEST_TIME
            readings.append((collected, finalized, text_value(manifest.get('manifest_id')) or path.stem))
    return [(collected, manifest_id) for collected, _finalized, manifest_id in sorted(readings, reverse=True)]


REFRESH_MEMBER_NEXT = 'Claude refreshes them at the start of the weekly review.'
REFRESHES_FIRST = 'The weekly review refreshes them first (WEEKLY_REFRESH.py).'


OPERATOR_FILE = 'CAIMAN OPERATOR.json'


def report_puller_for(root):
    """Caiman 0.3.57 (FLAGS F148; ours, Nov 23: a kit update ended on "Say next and I pull the missing reports for all 14
    brands tonight"), under the report puller's name since 0.3.58 (FLAGS F157: one feature with one switch, included in
    the membership; no "operator mode" for a member to learn). The report puller's switch for this folder: CAIMAN
    OPERATOR.json, written by workspace.py puller (or 0.3.57's operator), in this folder or up to three folders above
    it, with what it means for the handoff: {'on': True, 'switched_on_by', 'file', 'words'}; None when it is off."""
    try:
        here = Path(root).resolve()
    except OSError:
        return None
    for folder in [here] + list(here.parents)[:3]:
        data = as_dict(read_json(folder / OPERATOR_FILE))
        name = text_value(data.get('operator'))
        if data.get('schema') == 'caiman.operator.v1':
            if not name:
                return None
            by = '' if name == 'the owner' else ' (switched on by {})'.format(name)
            return {'on': True, 'switched_on_by': name, 'file': str(folder / OPERATOR_FILE), 'words': (
                'The report puller is on for this folder{}: work that needs no go (a read, a pull, a review) is done now, '
                'before the handoff, never offered with "Say next". The handoff\'s Next holds only what waits on a date, '
                'a person or a go, each saying what it waits on. Every account change still waits for its go.').format(by)}
    return None


def refresh_member_line(count, week=None, today=None, puller=False):
    """The VIP Machine line when reports are due (Caiman 0.3.28): the weekly review refreshes them first; it never waits
    for them. Caiman 0.3.57 (FLAGS F149; ours, Nov 23: the same line opened every session in 15 of 16 folders and named no
    owner and no time): with the folder's week (week_close), it names the week's close that refreshes them and its day."""
    head = "{} of the VIP Machine's reports {} due for a refresh".format(count, plural(count, 'is', 'are'))
    if not isinstance(week, dict) or not week.get('due_on') or not isinstance(week.get('week'), dict):
        return '{}. {}'.format(head, REFRESHES_FIRST)
    due = parse_day(week['due_on'])
    span = '{} to {}'.format(short_day(week['week'].get('start')), short_day(week['week'].get('end')))
    if week.get('status') == 'closed':
        return ('{}: the week of {} is closed, so the next week\'s close refreshes them (its weekly review, on the Monday '
                'its four weeks settle).'.format(head, span))
    if due is None or today is None or today <= due:
        return ("{} for the week of {}: the week's close refreshes them on Monday, {} (the VIP weekly review; in a "
                "workspace, that day's daily suite){}.".format(head, span, short_day(week['due_on']), (
                    ', and the report puller is collecting them before then' if puller else '')))
    return ("{} for the week of {}, whose close was due Monday, {} and is still open: the daily suite (or the VIP weekly "
            "review) carries it on until it's closed.".format(head, span, short_day(week['due_on'])))


def short_day(value):
    """Nov 23 from 2026-11-23 (the text as given when it isn't a date)."""
    day = parse_day(value)
    return '{} {}'.format(('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')[day.month - 1],
                          day.day) if day else str(value)


def parse_day(value):
    try:
        return dt.date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


_WEEK_CLOSE = {}


def week_close(root):
    """The folder's VIP week as its kit's WEEKLY_REFRESH.py weekly_close_due reads it (Caiman 0.3.57: a look that loads no
    engine and writes nothing), or None (a kit before it, GLS+, or it can't be told). Never raises."""
    script = kit_script(root, 'WEEKLY_REFRESH.py')
    if script is None:
        return None
    try:
        key = str(script.resolve())
        if key not in _WEEK_CLOSE:
            import importlib.util
            spec = importlib.util.spec_from_file_location('_setup_check_week_{}'.format(len(_WEEK_CLOSE)), key)
            module = importlib.util.module_from_spec(spec)
            quiet = sys.dont_write_bytecode
            sys.dont_write_bytecode = True
            try:
                spec.loader.exec_module(module)
            finally:
                sys.dont_write_bytecode = quiet
            _WEEK_CLOSE[key] = getattr(module, 'weekly_close_due', None)
        today = dt.date.today()        # the member's day, as the Daily Check asks it (the release review: UTC named next week
        noon = dt.datetime(today.year, today.month, today.day, 12, tzinfo=dt.timezone.utc)   # from Friday evening on)
        found = _WEEK_CLOSE[key](root, noon) if _WEEK_CLOSE[key] else None
    except Exception:
        return None
    return found if isinstance(found, dict) else None


def refresh_words(root, count, today=None):
    """(member_line, short, in_headline) for the VIP Machine's reports due (Caiman 0.3.57, FLAGS F149). The line leaves the
    headline, which opens every session, while the week's close isn't past its day: it says which run refreshes them and
    when. A close past its day is said in the headline."""
    week = week_close(root)
    today = today or dt.date.today()
    # the report puller (PULL_REPORTS.py, Caiman 0.3.57) is said only where it has run: a member is never sent to set it up
    puller = (Path(root) / '.caiman' / 'pull-reports' / 'state.json').is_file()
    line = refresh_member_line(count, week, today, puller)
    due = parse_day((week or {}).get('due_on'))
    overdue = bool(week and week.get('status') != 'closed' and due and today > due)
    if overdue:
        short = "the VIP week of {} to {} wasn't closed on Monday, {} ({} {} to refresh)".format(
            short_day(week['week'].get('start')), short_day(week['week'].get('end')), short_day(week['due_on']),
            count, plural(count, 'report', 'reports'))
    else:
        short = '{} VIP Machine {} due for a refresh'.format(count, plural(count, 'report is', 'reports are'))
    return line, short, overdue or week is None


def kit_script(root, name):
    """A kit script of this business folder: in the guide folder CAIMAN_CURRENT.md names (a kit kept beside the
    business's files), else in the business folder itself; None when neither has it."""
    root = Path(root)
    candidates = [root / name]
    try:
        text = (root / 'CAIMAN_CURRENT.md').read_text(encoding='utf-8')[:262144]
    except (OSError, UnicodeDecodeError):
        text = ''
    match = re.search(r'^\s*Guide folder:\s*`?([^`\n(]+?)`?\s*(?:\(|$)', text, re.M)
    if match:
        named = match.group(1).strip()
        parts = [part for part in named.replace('\\', '/').split('/') if part not in ('', '.')]
        if parts and '..' not in parts and not named.startswith(('/', '\\')) and ':' not in named:
            candidates.insert(0, root.joinpath(*parts) / name)
    return next((path for path in candidates if path.is_file()), None)


def refresh_next_step(root, keys):
    """What Claude does about reports that are due: WEEKLY_REFRESH.py plan in the business folder, its reads, then its
    finish command. A refresh is part of the weekly review, a scheduled one too, never a stop (Caiman 0.3.28)."""
    script = kit_script(root, 'WEEKLY_REFRESH.py')
    command = ('python3 "{}" plan --project-root "{}"'.format(script, root) if script is not None else
               "the kit's WEEKLY_REFRESH.py plan (this folder doesn't have it yet: update the kit with kit-sync)")
    return ('weekly-preflight (pre-refresh): refresh-required for {}. This is no stop, in a scheduled run too: the weekly '
            'review refreshes them first with {}, makes the connector reads it lists (the slow Amazon reports first) and '
            'saves each answer where it says, then runs its finish command until it answers ready (the VIP Machine\'s '
            'templates/vip-weekly-loop.md). Proposals wait until weekly-preflight --phase post-refresh says '
            'ready.'.format(', '.join(keys) or 'its sources', command))


def preflight(root, machine):
    """(check, preflight result or None) from the VIP Machine's read-only weekly-preflight."""
    label = 'VIP Machine'
    engine = machine / 'engine' / 'vip_machine.py'
    command = [python_command(), '-B', str(engine), 'weekly-preflight', '--root', str(machine), '--phase',
               'pre-refresh']
    by_hand = 'python3 "{}/engine/vip_machine.py" weekly-preflight --root "{}" --phase pre-refresh'.format(
        machine.relative_to(root).as_posix(), machine.relative_to(root).as_posix())
    if not engine.is_file():
        return make_check(
            'vip_machine', label, PROBLEM, 'The VIP Machine folder is incomplete, so it can\'t run.',
            next_step='VIP Machine/engine/vip_machine.py is missing. Run MACHINE_ROOT_GUARD.py --project-root '
                      '"<business folder>" and follow its next step (the kit\'s CLAUDE.md, "The VIP Machine", and '
                      'TROUBLESHOOTING.md). Don\'t copy files over the VIP Machine by hand.',
            member_next='Claude looks into it and tells you what it finds.',
            short='the VIP Machine folder is incomplete'), None
    # Caiman 0.3.44 (FLAGS P202) & Caiman 0.5.1 (FLAGS P395 / ebasng): cap inbox walk and preflight timeout to
    # the remaining --max-seconds budget so slow/OneDrive mounts emit clean partial progress instead of timing out.
    if _budget_expired(margin=2.0):
        return make_check(
            'vip_machine', label, ATTENTION,
            "The VIP Machine's check was skipped because --max-seconds was reached.",
            next_step='setup_check --max-seconds budget reached before weekly-preflight. Run it with a higher --max-seconds or run: ' + by_hand,
            member_next="Claude runs the VIP Machine's check on its own with more time.",
            short="the VIP Machine's check was deferred (--max-seconds)",
            details={'time_limited': True}), None
    inbox_bytes = folder_bytes(machine / 'feeders' / 'inbox')
    seconds = min(PREFLIGHT_SECONDS + 60 * int((inbox_bytes + GB - 1) // GB), PREFLIGHT_MAX_SECONDS)
    rem = _time_left(float(seconds))
    if rem is not None:
        if rem <= 8.0:
            return make_check(
                'vip_machine', label, ATTENTION,
                "The VIP Machine's check was skipped because --max-seconds was reached.",
                next_step='setup_check --max-seconds budget reached before weekly-preflight ({:.0f}s left). Run it with a higher --max-seconds or run: {}'.format(rem, by_hand),
                member_next="Claude runs the VIP Machine's check on its own with more time.",
                short="the VIP Machine's check was deferred (--max-seconds)",
                details={'time_limited': True, 'inbox_bytes': inbox_bytes, 'seconds_left': round(rem, 1)}), None
        seconds = max(12, int(rem))
    code, out, err, failed = run_program(command, root, seconds)
    if failed:
        size = ('its feeders/inbox holds {:.1f} GB of past report files, which is why it needs longer; '.format(inbox_bytes / GB)
                if inbox_bytes >= GB else '')
        return make_check(
            'vip_machine', label, ATTENTION, "The VIP Machine's check didn't finish, so its data wasn't checked.",
            next_step='weekly-preflight: {} ({}a slow or synced folder can need longer). Run it yourself with a '
                      'longer timeout: {}'.format(failed, size, by_hand),
            member_next="Claude runs the VIP Machine's check again with more time.",
            short="the VIP Machine's check didn't finish" + (' (its inbox is {:.1f} GB)'.format(inbox_bytes / GB) if size else ''),
            details={'error': failed, 'inbox_bytes': inbox_bytes, 'seconds_allowed': seconds}), None
    data = json_from(out)
    status = text_value(as_dict(data).get('status'))
    if data is None or status is None:
        error = as_dict(json_from(err)).get('error') or one_line(err or out, 400) or 'no output'
        return make_check(
            'vip_machine', label, PROBLEM, "The VIP Machine's check couldn't run, so its data wasn't checked.",
            next_step='weekly-preflight stopped (exit {}): {}. Run MACHINE_ROOT_GUARD.py --project-root "<business '
                      'folder>" and check-health for detail, then the kit\'s TROUBLESHOOTING.md. Don\'t do the VIP '
                      'Machine\'s checks by hand and present them as its result.'.format(code, one_line(error, 400)),
            member_next='Claude looks into it and tells you what it finds.',
            short="the VIP Machine's check couldn't run",
            details={'exit_code': code, 'error': one_line(error, 600)}), None
    details = {'preflight_status': status, 'checked_at': data.get('checked_at')}
    if status == 'ready':
        return make_check('vip_machine', label, OK, "The VIP Machine's data is current.", details=details), data
    if status == 'refresh-required':
        keys = [key for key in data.get('refresh_source_keys') or [] if isinstance(key, str)]
        details.update(refresh_source_keys=keys, refresh_required=data.get('refresh_required') or [])
        count = len(keys) or len(data.get('refresh_required') or []) or 1
        line, short, in_headline = refresh_words(root, count)   # Caiman 0.3.57 (FLAGS F149)
        details['refresh_count'] = count
        if not in_headline:
            details['headline'] = False
        return make_check(
            'vip_machine', label, ATTENTION, line,
            next_step=refresh_next_step(root, keys),
            member_next=REFRESH_MEMBER_NEXT,
            short=short,
            details=details), data
    blockers = [one_line(item, 300) for item in data.get('hard_blockers') or []]
    details['hard_blockers'] = blockers
    accounts = blockers and all('account' in item.lower() and 'confirm' in item.lower() for item in blockers)
    if status in ('hard-blocked', 'blocked-after-refresh'):
        return make_check(
            'vip_machine', label, PROBLEM,
            "The VIP Machine's connected Amazon accounts aren't confirmed, so it can't make proposals yet."
            if accounts else
            "The VIP Machine found a problem in its saved records, so it can't make proposals until that's fixed.",
            next_step='weekly-preflight: {}: {}. {}check-health and the kit\'s TROUBLESHOOTING.md have more. Never '
                      "edit or delete the VIP Machine's records to clear a blocker.".format(
                          status, '; '.join(blockers[:3]) + (' (and {} more)'.format(len(blockers) - 3)
                                                              if len(blockers) > 3 else '') or 'no reasons given',
                          'Confirm the accounts with confirm-accounts, as the vip-machine skill says; ' if accounts
                          else 'Fix what the reasons name; '),
            member_next='Claude looks into it and tells you what it finds. Nothing on your Amazon account is affected.',
            short="the VIP Machine's accounts aren't confirmed" if accounts else
            'the VIP Machine found a problem in its records', details=details), data
    return make_check(
        'vip_machine', label, ATTENTION, "The VIP Machine's check gave an answer this check doesn't know.",
        next_step='weekly-preflight returned status "{}". Read its output yourself: {}'.format(status, by_hand),
        member_next='Claude looks into it and tells you what it finds.',
        short="the VIP Machine's check needs a look", details=details), data


def check_vip(root, now, zone=None):
    """The VIP Machine check, and the star-ratings check when this VIP Machine records ratings."""
    label = 'VIP Machine'
    machine, machine_name = machine_folder(root)
    # A folder with no engine, settings or state holds only reports skills saved before setup: not set up yet.
    if not machine.is_dir() or not any((machine / name).exists() for name in MACHINE_FILES):
        foreign = recorded_currency(root)
        if foreign is None:
            reviews = read_only_reviews(root)
            foreign = reviews[0][2] if reviews else None
        if foreign and foreign != 'USD':
            # VIP outside US dollars: NEXT_STEP.py and CLIENT_START.py run every step without the VIP Machine.
            return [make_check(
                'vip_machine', label, OK, "The VIP Machine works in US dollars only for now, so it isn't set up for your "
                                          "business in {}; your plan runs without it.".format(foreign),
                next_step='This business sells in {}. Don\'t set up the VIP Machine (it works in US dollars only for now); '
                          'Caiman V2 (`python3 -m caiman_v2 run --brand-dir . --out-dir outputs/v2`) runs every step without the VIP Machine.'.format(foreign),
                details={'outside_us_dollars': foreign})]
        return [make_check(
            'vip_machine', label, ATTENTION, "The VIP Machine isn't set up yet; that's Deep Seed's last step.",
            next_step='No VIP Machine in the business folder yet (a "VIP Machine" folder holding only reports saved '
                      'before setup doesn\'t count; setting up keeps them). Setting it up is Deep Seed\'s last part: run '
                      'MACHINE_ROOT_GUARD.py --project-root "<business folder>" (the kit\'s CLAUDE.md, "The VIP Machine"); '
                      'it finds a VIP Machine set up somewhere else if there is one, or says how to set it up. Set it up from '
                      'what Deep Seed saved (its answers, the saved Ads account read and its reports), asking nothing again '
                      '(the VIP Machine\'s templates/vip-deep-seed.md). The plan puts this before the first workflow.',
            member_next="Claude sets it up as Deep Seed's last step, from what Deep Seed saved; nothing you've answered is "
                        "asked again.", short="the VIP Machine isn't set up yet (Deep Seed's last step)")]
    state_path = machine / 'state' / 'workspace.json'
    if not (machine / 'config' / 'brand.json').is_file() or not state_path.is_file():
        return [make_check(
            'vip_machine', label, ATTENTION, "The VIP Machine's setup isn't finished; that's Deep Seed's last step.",
            next_step='The VIP Machine folder is there but not set up yet (no config/brand.json or '
                      'state/workspace.json). Run MACHINE_ROOT_GUARD.py --project-root "<business folder>" and follow '
                      'its next step: vip_machine.py init with the details Deep Seed saved (its answers and the saved Ads '
                      'account read; the VIP Machine\'s templates/vip-deep-seed.md).',
            member_next="Claude finishes it as Deep Seed's last step, from what Deep Seed saved.",
            short="the VIP Machine's setup isn't finished (Deep Seed's last step)", details={'initialized': False})]
    if as_dict(read_json(state_path)).get('bootstrap') is True:
        return [make_check(
            'vip_machine', label, ATTENTION, "The VIP Machine's first reports aren't all in yet; that's Deep Seed's last step.",
            next_step="VIP Machine/state/workspace.json says bootstrap: true. Finish Deep Seed as the VIP Machine's "
                      'templates/vip-deep-seed.md says: confirm the accounts, make each configured source from the reports '
                      'Deep Seed saved (pull only what they don\'t cover or what is out of date), then complete-bootstrap.',
            member_next="Claude finishes it as Deep Seed's last step, from the reports Deep Seed saved.",
            short="the VIP Machine's first reports aren't all in yet (Deep Seed's last step)", details={'bootstrap': True})]
    machine_check, data = preflight(root, machine)
    machine_check = first_scorecard(machine_check, machine, zone)
    readings = ratings_readings(machine)
    # When the VIP Machine lists ratings among its sources, weekly-preflight reports the newest reading too.
    engine_view = as_dict(as_dict(as_dict(data).get('checks')).get('sources')).get(RATINGS_SOURCE)
    if isinstance(engine_view, dict):
        collected = parse_time(engine_view.get('collected_at'))
        if collected is not None and all(collected != when for when, _ in readings):
            readings = sorted(readings + [(collected, text_value(engine_view.get('manifest_id')) or
                                           'weekly-preflight')], reverse=True)
    # Caiman 0.4.1 (FLAGS F219): strip optional star-rating / review sources from VIP Machine refresh attention BEFORE
    # the early return so older machines with reviews_by_asin_current never stay flagged as needing attention.
    opted_out = ratings_opted_out(root)
    due_keys = [key for key in as_dict(data).get('refresh_source_keys') or [] if isinstance(key, str)]
    rating_due = [key for key in due_keys if key in OPTIONAL_RATING_SOURCES]
    engine_due = RATINGS_SOURCE in due_keys
    if rating_due and machine_check['status'] == ATTENTION and machine_check['details'].get('refresh_source_keys'):
        others = [key for key in due_keys if key not in OPTIONAL_RATING_SOURCES]
        machine_check['details']['refresh_source_keys'] = others
        if isinstance(machine_check['details'].get('refresh_required'), list):
            machine_check['details']['refresh_required'] = [
                msg for msg in machine_check['details']['refresh_required']
                if not any(src in str(msg) for src in OPTIONAL_RATING_SOURCES)]
        if others:
            count = len(others)
            machine_check['member_line'], machine_check['short'], in_headline = refresh_words(root, count)
            machine_check['details']['refresh_count'] = count
            if not in_headline:
                machine_check['details']['headline'] = False
            else:
                machine_check['details'].pop('headline', None)
            machine_check['next_step'] = machine_check['next_step'].replace(', '.join(due_keys), ', '.join(others))
        else:
            ok_msg = ("The VIP Machine's reports are current." if opted_out
                      else "The VIP Machine's reports are current, apart from star ratings.")
            machine_check = make_check(
                'vip_machine', label, OK, ok_msg,
                details=dict(machine_check['details'],
                             note='star ratings skipped by CLIENT_RULES.md' if opted_out else 'only the star ratings are due'))
    if not isinstance(engine_view, dict) and not ratings_source_known(machine, readings):
        machine_check['details']['ratings'] = 'not checked: this VIP Machine has no {} source'.format(RATINGS_SOURCE)
        return [machine_check]
    details = {'source_key': RATINGS_SOURCE, 'readings': len(readings)}
    newest = readings[0][0] if readings else None
    if newest is not None:
        age = (now - newest).total_seconds() / 86400.0
        details.update(newest_collected_at=newest.isoformat().replace('+00:00', 'Z'), newest_manifest=readings[0][1],
                       age_days=round(max(age, 0.0), 1), due_in_vip_machine=engine_due)
    if opted_out:
        return [machine_check, make_check('ratings', 'Star ratings', OK,
                                          'Star ratings and review snapshots are skipped by CLIENT_RULES.md.',
                                          details=dict(details, opted_out=True))]
    if newest is not None and age <= RATINGS_MAX_DAYS and not engine_due:
        return [machine_check, make_check('ratings', 'Star ratings', OK,
                                          'Star ratings were last recorded {}.'.format(days_ago(newest, now, zone)),
                                          details=details)]
    stale = newest is None or age > RATINGS_MAX_DAYS
    return [machine_check, make_check(
        'ratings', 'Star ratings', ATTENTION,
        "Star ratings haven't been recorded in the last 30 days." if stale else
        'Star ratings were last recorded {} and are due again.'.format(days_ago(newest, now, zone)),
        next_step=('Use a product page only if it is accessible. If Amazon pages are blocked or unavailable, '
                   'skip the browser and ask the member for the star rating and rating count for each ASIN. '
                   'Save the numbers with python3 "{1}/engine/vip_machine.py" {0} --root "{1}" --input ratings.json. Give a JSON list with '
                   'asin, rating, rating_count, read_at (UTC) and read_from set to "member" for supplied numbers '
                   'or "product_page" for a page you read. Leave page_url out for member answers. '
                   'Other work can continue while ratings are missing.').format(RATINGS_COMMAND, machine_name),
        member_next='If Amazon pages are unavailable, share the star rating and rating count for each ASIN.',
        short="star ratings haven't been recorded in the last 30 days" if stale else 'star ratings are due again',
        details=details)]


# ---------------------------------------------------------------- the weekly close's installer receipt

# Caiman 0.3.52 (FLAGS P288, a member's flag of Nov 16, 2026). A VIP Machine whose first weeks were brought over by the
# early installer keeps state/legacy_run_receipt_boundary.json, and its weekly record (FINISH_LOCAL_WEEK.py step record,
# vip_machine.py write-run-receipt) is saved only while that installer's receipt is where it left it: receipts/
# <time>-apply.json in a folder named .caiman-<name>-repair-v1 or -v7, in the business folder or a folder above it. The
# folder looks like an old installer copy; a member's tidy removed it and the close failed five days later with nothing
# said before. This check says so the same day, and leaves a note in the folder so a tidy keeps it.
LEGACY_BOUNDARY = 'state/legacy_run_receipt_boundary.json'
REPAIR_FOLDER = re.compile(r'\.caiman-[A-Za-z0-9][A-Za-z0-9_-]{0,63}-repair-v(?:1|7)')
KEEP_NOTE = 'KEEP THIS FOLDER.txt'
KEEP_WORDS = ('Keep this folder.\n\nIt holds the receipt of the installer that set up this business\'s VIP Machine (receipts/).\n'
              'The VIP Machine checks that receipt each time it saves a weekly record, so the weekly review\'s close\n'
              'stops if this folder is moved, renamed or deleted. It is small and nothing else reads it.\n\n'
              '(Written by Caiman\'s setup check.)\n')


def installer_receipts(machine):
    """(the receipts that name this VIP Machine's legacy boundary, the repair folders seen): each receipt a
    receipts/<time>-apply.json in a .caiman-<name>-repair-v1 or -v7 folder of the business folder or a folder above it,
    whose installer_migrations holds a legacy_run_receipt_boundary record for this VIP Machine. Only what the engine
    looks for is looked at here; the engine still checks every hash itself."""
    found, folders = [], []
    machine = machine.resolve()
    for project in machine.parents:
        try:
            names = sorted(item for item in project.glob('.caiman-*-repair-v*') if REPAIR_FOLDER.fullmatch(item.name))
        except OSError:
            continue
        for namespace in names:
            if namespace.is_symlink() or not namespace.is_dir():
                continue
            folders.append(namespace)
            wanted = machine.relative_to(project).as_posix() + '/' + LEGACY_BOUNDARY
            try:
                receipts = sorted((namespace / 'receipts').glob('*-apply.json'))
            except OSError:
                continue
            for receipt in receipts:
                records = as_dict(read_json(receipt)).get('installer_migrations')
                if isinstance(records, list) and any(isinstance(item, dict) and item.get('kind') == 'legacy_run_receipt_boundary'
                                                     and item.get('path') == wanted for item in records):
                    found.append(receipt)
    return found, folders


def check_close_receipt(root, no_write=False):
    """None for a VIP Machine with no legacy boundary (every one set up since the early installer) or whose installer
    receipt is in place; then a note is left in the receipt's folder when it is inside the business folder (unless
    no_write, and never over a file there; a folder above the business folder is never written in). A
    check that needs attention when the receipt is missing: the weekly close can't save its record until it is back."""
    machine, _name = machine_folder(root)
    if not (machine / LEGACY_BOUNDARY).is_file():
        return None
    found, folders = installer_receipts(machine)
    if found:
        if not no_write:
            for folder in sorted({receipt.parent.parent for receipt in found}):
                note = folder / KEEP_NOTE
                try:
                    # only inside the business folder: this check writes nowhere else (the review of 0.3.52)
                    folder.resolve().relative_to(Path(root).resolve())
                    if not note.exists() and not note.is_symlink():
                        note.write_text(KEEP_WORDS, encoding='utf-8')
                except (OSError, ValueError):
                    pass
        return None
    seen = ('; {} there now {} no receipt for this VIP Machine'.format(
        ', '.join(folder.name for folder in folders[:3]), 'holds' if len(folders) == 1 else 'hold') if folders else '')
    return make_check(
        'close_receipt', 'Weekly close receipt', ATTENTION,
        "A folder the weekly review's close needs is missing, so this week's record can't be saved until it's back.",
        next_step='This VIP Machine\'s first weeks were brought over by the early installer (VIP Machine/' + LEGACY_BOUNDARY
                  + '), and the installer\'s receipt is gone: receipts/<time>-apply.json in a folder named '
                  '.caiman-<name>-repair-v1 or .caiman-<name>-repair-v7, in the business folder or a folder above it' + seen
                  + '. It looks like an old installer copy, so a tidy may have removed it. Ask the member to put that folder '
                  'back where it was from the recycle bin (OneDrive, Dropbox and Google Drive keep deleted files for a '
                  'while) or a backup, then run this check again. Until then legacy weekly record closure is paused '
                  '("legacy run migration requires exactly one completed installer anchor"); Caiman V2 daily and weekly reviews '
                  'still work cleanly. If it can\'t be found, send it to the Caiman team as a flag (report_flag, '
                  'with the member\'s go): don\'t edit the VIP Machine\'s state files to get past it.',
        member_next="Claude tells you which folder to put back from your recycle bin or a backup; it's a small folder "
                    "whose name starts with .caiman- and ends with -repair-v1 or -repair-v7.",
        short="a folder the weekly close needs is missing",
        details={'legacy_boundary': True, 'repair_folders': [folder.name for folder in folders[:8]]})


# ---------------------------------------------------------------- skills named like the kit's, loaded from elsewhere

# Where a session's Claude can load skills from outside the business folder, as far as this computer shows them:
# Claude Code's personal skills folder (with the account's skills synced under synced/<id>/ and their manifest.json,
# as cloud sessions have them), and the account's and organization's skill folders a cloud session mounts. Anthropic's
# own skills (public/, examples/, a manifest source starting "anthropic") aren't Caiman's. CAIMAN_SKILL_PLACES (folders
# separated like PATH, each an account's skills folder or personal=<folder>; empty means none) replaces these, for tests.
MOUNTED_SKILLS = Path('/mnt/skills')
ANTHROPIC_SKILL_FOLDERS = ('public', 'examples')
# Names Anthropic's own skills share with Caiman's: such a copy counts only with proof it is Caiman's.
SHARED_SKILL_NAMES = ('canvas-design', 'skill-creator')
VERSION_SUFFIX = re.compile(r'\(Caiman (\d+\.\d+\.\d+)\)\s*$')
MAX_OUTSIDE_SKILLS = 500
REMOVE_ACCOUNT_SKILL = 'in Claude, Customize > Skills > the skill > Delete'


def skill_places():
    """[(folder, kind)] to look in: 'personal' (Claude Code's skills folder) or 'account' (the account's skills)."""
    given = os.environ.get('CAIMAN_SKILL_PLACES')
    if given is not None:                            # "<folder>" or "personal=<folder>"
        places = []
        for part in (item.strip() for item in given.split(os.pathsep)):
            kind, _, folder = part.partition('=') if part.startswith(('personal=', 'account=')) else ('account', '', part)
            if folder:
                places.append((Path(folder), kind))
        return places
    config = os.environ.get('CLAUDE_CONFIG_DIR')
    places = [((Path(config) if config else Path(os.path.expanduser('~')) / '.claude') / 'skills', 'personal')]
    places += [(MOUNTED_SKILLS / name, 'account') for name in ('user', 'private', 'organization')]
    return places


def skill_description(skill_md):
    """The description in a SKILL.md's frontmatter (one line, joined), or ''."""
    try:
        with open(str(skill_md), 'r', encoding='utf-8-sig', errors='replace') as handle:
            head = handle.read(16384).replace('\r\n', '\n')
    except OSError:
        return ''
    if not head.startswith('---\n'):
        return ''
    block = head[4:].split('\n---', 1)[0]
    found = re.search(r'^description:[ \t]*(.*(?:\n[ \t]+.*)*)', block, re.M)
    if not found:
        return ''
    value = ' '.join(part.strip() for part in found.group(1).split('\n')).strip()
    if value[:1] in '|>':
        value = value[1:].lstrip('+-').strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in '"\'':
        value = value[1:-1]
    return value


def synced_manifest(folder):
    """name -> {source, updatedAt} from a synced skills folder's manifest.json, or {}."""
    data = as_dict(read_json(folder / 'manifest.json'))
    found = {}
    for item in data.get('skills') or []:
        if isinstance(item, dict) and text_value(item.get('name')):
            found[item['name'].strip()] = item
    return found


def kit_skill_names(root):
    """The skills of the folder's kit (ENTITLEMENTS.json, else RELEASE_MANIFEST.json) and this plugin's own."""
    names = set()
    for name in ('ENTITLEMENTS.json', 'RELEASE_MANIFEST.json'):
        listed = as_dict(read_json(root / name)).get('skills')
        if isinstance(listed, list):
            names.update(item.strip() for item in listed if isinstance(item, str) and item.strip())
            break
    names.update(plugin_skill_names())
    return names


def plugin_skill_names():
    """The skills this plugin carries itself (caiman, kit-sync): their copies are the plugin's, not the business folder's.
    The kit's SETUP_CHECK.py isn't in the plugin, so it names them."""
    if not IN_PLUGIN:
        return set(PLUGIN_OWN_SKILLS)
    try:
        return {path.name for path in HERE.parent.parent.iterdir() if (path / 'SKILL.md').is_file()}
    except OSError:
        return set(PLUGIN_OWN_SKILLS)


def plugin_roots():
    """The real folders this plugin runs from: its own skills are never outside copies."""
    roots = ([HERE.parent.parent.parent] if IN_PLUGIN else []) + ([Path(os.environ['CLAUDE_PLUGIN_ROOT'])]
                                                                 if os.environ.get('CLAUDE_PLUGIN_ROOT') else [])
    found = []
    for root in roots:
        try:
            found.append(Path(os.path.realpath(str(root))))
        except OSError:
            continue
    return found


def version_tuple(text):
    try:
        return tuple(int(part) for part in str(text).strip().split('.'))
    except (TypeError, ValueError):
        return None


def outside_skill_copies(root, names, plugin_given=None):
    """(copies, places seen): each skill named like one of names that this computer shows Claude can load from outside
    the business folder, with the date its account's manifest shows. The plugin's own folders aren't looked in, and a
    copy whose description ends with this plugin's Caiman version (or a later one) isn't old. Nothing here changes
    anything."""
    copies, seen_places, seen = [], [], set()
    try:
        inside_root = Path(os.path.realpath(str(root)))
    except OSError:
        inside_root = root
    anthropic = [Path(os.path.realpath(str(MOUNTED_SKILLS / name))) for name in ANTHROPIC_SKILL_FOLDERS]
    plugin = plugin_roots()
    running = version_tuple(plugin_version(plugin_given)[0])

    def under(path, folder):
        return path == folder or folder in path.parents

    def look(folder, kind, manifest):
        try:
            children = sorted((child for child in folder.iterdir()), key=lambda p: p.name)[:MAX_OUTSIDE_SKILLS]
        except OSError:
            return
        for child in children:
            if child.name == 'synced' and kind == 'personal':
                try:
                    buckets = sorted(p for p in child.iterdir() if p.is_dir())
                except OSError:
                    buckets = []
                for bucket in buckets:
                    look(bucket, 'account', synced_manifest(bucket))
                continue
            skill_md = child / 'SKILL.md'
            try:
                if not skill_md.is_file():
                    continue
                real = Path(os.path.realpath(str(child)))
            except OSError:
                continue
            if real in seen or under(real, inside_root) or any(under(real, folder) for folder in anthropic + plugin):
                continue
            entry = manifest.get(child.name) or {}
            if str(entry.get('source') or '').lower().startswith('anthropic'):
                continue
            name = child.name if child.name in names else None
            if name is None:
                continue
            description = skill_description(skill_md)
            version = VERSION_SUFFIX.search(description)
            if version and running and (version_tuple(version.group(1)) or ()) >= running:
                continue                            # this plugin's version or a later one: not an old copy
            if name in SHARED_SKILL_NAMES and not entry and not version and \
                    description != VERSION_SUFFIX.sub('', skill_description(root / '.claude' / 'skills' / name /
                                                                            'SKILL.md')).strip():
                continue                            # Anthropic's skill of that name, as far as this can tell
            seen.add(real)
            when = text_value(entry.get('updatedAt'))
            copies.append({'name': name, 'where': kind, 'path': str(child),
                           'date': when[:10] if when and re.match(r'\d{4}-\d\d-\d\d', when) else None,
                           'caiman_version': version.group(1) if version else None})

    for folder, kind in skill_places():
        try:
            if not folder.is_dir() or any(under(Path(os.path.realpath(str(folder))), item) for item in plugin):
                continue
        except OSError:
            continue
        seen_places.append(str(folder))
        look(folder, kind, synced_manifest(folder))
    return sorted(copies, key=lambda item: (item['name'], item['where'])), seen_places


def plain_day(value):
    try:
        day = dt.date(*(int(part) for part in value.split('-')))
    except (TypeError, ValueError):
        return None
    return '{} {}, {}'.format(MONTHS[day.month - 1][:3], day.day, day.year)


def check_outside_skills(root, names=None, plugin=None):
    """The old skill copies check, or None when this computer shows none (or shows no place to look). Never a
    problem: the business folder's copies are used meanwhile. plugin: --plugin-version, for the kit's copy."""
    copies, places = outside_skill_copies(root, kit_skill_names(root) if names is None else names, plugin)
    record = {'places_seen': places, 'copies': [{key: item[key] for key in ('name', 'where', 'date', 'caiman_version')}
                                                for item in copies]}
    if not copies:
        return None, record
    shown = []
    for item in copies:
        dated = plain_day(item['date']) if item.get('date') else None
        shown.append('{}{}'.format(item['name'], ' ({})'.format(
            'Caiman ' + item['caiman_version'] if item.get('caiman_version') else 'from ' + dated) if (
                item.get('caiman_version') or dated) else ''))
    account = [item for item in copies if item['where'] == 'account']
    personal = [item for item in copies if item['where'] == 'personal']
    steps = []
    if account:
        steps.append('Remove the old {} from your Claude account: {}, once for each ({}).'.format(
            plural(len(account), 'copy', 'copies'), REMOVE_ACCOUNT_SKILL,
            ', '.join(dict.fromkeys(item['name'] for item in account))))
    if personal:
        steps.append('Delete or move out of the way the old {} in your computer\'s Claude skills folder: {}.'.format(
            plural(len(personal), 'copy', 'copies'), ', '.join(item['path'] for item in personal)))
    count = len(copies)
    own = [name for name in dict.fromkeys(item['name'] for item in copies) if name in plugin_skill_names()]
    return make_check(
        'old_skills', 'Old skill copies', ATTENTION,
        "{} {} named like your kit's skills {} from outside your business folder: {}. Claude uses the copies in your "
        "business folder{}, which every update keeps current; the outside {} won't update.".format(
            count, plural(count, 'skill', 'skills'), plural(count, 'loads', 'load'), ', '.join(shown),
            ' and the Caiman plugin' if own else '', plural(count, 'copy', 'copies')),
        next_step=("Use the business folder's .claude/skills/<name>/SKILL.md for each of these{}, even though a skill with "
                   'the same name is listed: the listed one is an older copy. Tell the member once, in this reply, that '
                   "they should remove them and how (this check's member_next); don't stop or wait for it. Kit and "
                   "plugin skills reach members only through the business folder and the plugin, so nothing needs "
                   'uploading.').format(' (for {}, the Caiman plugin\'s own skill)'.format(' and '.join(own)) if own else ''),
        member_next=' '.join(steps), short='{} old skill {} to remove'.format(count, plural(count, 'copy', 'copies')),
        details={'copies': copies, 'places_seen': places}), record


# ---------------------------------------------------------------- the result

def ordered(checks):
    rank = {PROBLEM: 0, ATTENTION: 1, OK: 2}
    # stable: check order within each status, after the one line that leads (Caiman 0.3.48: the connection, sign_in_first)
    return sorted(checks, key=lambda item: (rank[item['status']], 0 if item.get('lead') else 1))


def headline(checks):
    # Caiman 0.3.57 (FLAGS F149): a line whose run and day are named (the VIP Machine's reports due for the week's close)
    # stays in the status file and out of the line that opens every session
    flagged = [item for item in ordered(checks) if item['status'] != OK
               and (item.get('details') or {}).get('headline') is not False]
    if not flagged:
        return "Everything's working."
    if flagged[0]['id'] == 'download_site' and flagged[0].get('lead'):
        return flagged[0]['member_line']
    return '{} {} attention: {}.'.format(len(flagged), plural(len(flagged), 'thing needs', 'things need'),
                                         '; '.join(item['short'] or item['member_line'].rstrip('.')
                                                   for item in flagged))


def overall(checks):
    statuses = {
        item['status']
        for item in checks
        if not (item['status'] == ATTENTION and (item.get('details') or {}).get('headline') is False)
    }
    return PROBLEM if PROBLEM in statuses else (ATTENTION if ATTENTION in statuses else OK)


def workspace_brand_line(brand):
    """(mark, words) for one brand on the all-brands status, both from the same line of the brand's own page (Caiman
    0.3.58, FLAGS P372). A brand whose only open line is one its headline leaves out (details.headline False: the VIP
    Machine's reports due on a named day) has a status that isn't ok and a headline that says "Everything's working.":
    until 0.3.58 the page took the mark from the first and the words from the second, so six brands read a warning mark
    beside "Everything's working" on Nov 24. Such a brand now shows that line's own mark and words."""
    status, words = brand.get('status'), (brand.get('headline') or '').strip()
    if status != OK and not brand.get('error') and words == "Everything's working.":
        line = next((item for item in ordered(brand.get('checks') or []) if item.get('status') != OK), None)
        if line is None:
            return MARKS[OK], words
        return MARKS.get(line['status'], ''), line.get('member_line') or line.get('short') or words
    return MARKS.get(status, ''), words


WHERE_WORDS = {
    # Caiman 0.3.40 (FLAGS F30): which setup Claude runs in, as the session says with --where.
    'cloud': ('Claude runs in the cloud, linked to this computer through the Claude desktop app. Keep the app open '
              'while Caiman works: your business folder is on this computer, so work that reads or saves it waits '
              'while the app is closed.'),
    'computer': ('Claude runs on this computer (Claude Code or a local session). Keep the computer awake while '
                 'Caiman works and while its routines are due.'),
}


def status_text(checks, now, shown=None, where=None):
    hl = headline(checks)
    if hl == "Everything's working." and any(item.get('status') != OK for item in checks):
        hl = "Everything's working (routine scheduled reports due below)."
    lines = ['# Caiman status', '', '**{}**'.format(hl), '', checked_words(now, shown), '']
    if where in WHERE_WORDS:
        lines += ['**Where Claude runs:** ' + WHERE_WORDS[where], '']
    for item in ordered(checks):
        lines.append('- {} **{}:** {}'.format(MARKS[item['status']], item['label'], item['member_line']))
    lines += ['', '## What happens next', '']
    steps = []
    for item in ordered(checks):
        if item['status'] != OK and item['member_next'] and item['member_next'] not in steps:
            steps.append(item['member_next'])
    lines += ['- ' + step for step in steps] if steps else ['Nothing to do. Claude carries on with your plan.']
    lines += ['', 'Claude runs this check at the start of every session and updates this file.', '']
    return '\n'.join(lines)


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                     allow_abbrev=False)
    parser.add_argument('--project-root', '--folder', '--root', dest='project_root', required=True,
                        help='The business folder.')
    parser.add_argument('--connector', choices=('ok', 'failed', 'not-connected'),
                        help='What the Caiman connector\'s list_brands gave: ok, failed, or not-connected when no '
                             'Caiman connector tools are listed. Needed for the check (not with --flags-only).')
    parser.add_argument('--flags-only', action='store_true',
                        help='Only the report_flag calls for the lines of outputs/flags.md marked [to send], from the '
                             "folder's saved files: no checks, nothing written.")
    parser.add_argument('--mark-reauth-done', action='store_true',
                        help="Record that the member re-authorized Seller Central in their Caiman account (Nov 11 to 18, "
                             '2026): writes .caiman/{} and the setup check\'s line stops. No checks.'.format(REAUTH_FILE))
    parser.add_argument('--connector-brands', help='With ok: the brand slugs list_brands returned, separated by '
                                                   'commas ("" when it returned none).')
    parser.add_argument('--connector-brands-json', help='With ok: the brands list_brands returned, as JSON (each with '
                                                        'its slug, display_name and marketplace_id), or @ and a file '
                                                        'that holds it.')
    parser.add_argument('--connector-error', help='With failed: the error text.')
    parser.add_argument('--no-write', action='store_true',
                        help="Don't save CAIMAN STATUS.md (and skip the write test).")
    parser.add_argument('--plugin-version', help="The Caiman plugin's version, for a copy of this file run away "
                                                 'from the plugin.')
    parser.add_argument('--live-kit', action='append', help="The kit members get now: the release the Caiman "
                                                             "connector's get_kit_download gave for a membership (for "
                                                             'example 2026-10-14-vip-v56), or @ and the file holding its '
                                                             'whole result. Give it once per membership in a workspace.')
    download = parser.add_mutually_exclusive_group()
    download.add_argument('--check-download', action='store_true',
                          help='Test the public download site once from this workspace before setup or refresh.')
    download.add_argument('--download-site', choices=('ok', 'blocked', 'down'),
                        help="What the test of Caiman's download site (tools.caimandata.ai), where the kit's scripts run, "
                             'found: ok (an answer from the server, even 404), blocked (the network refused it, for example '
                             '"CONNECT tunnel failed, response 403") or down (Caiman 0.3.42: the server answered 500 to 599, '
                             'for example 503 "No available server": Caiman\'s side, never a network setting). Left out: not '
                             'tested this session.')
    parser.add_argument('--download-error', help='With blocked: the refusal\'s text.')
    parser.add_argument('--where', nargs='?', const='',
                        help='Where this session runs (Caiman 0.3.40): cloud (a task in the cloud linked to the '
                             "member's computer through the desktop app) or computer (Claude Code or a local session "
                             'on it). CAIMAN STATUS.md says it in plain words. Left out: no line.')
    parser.add_argument('--max-seconds', type=float, default=None,
                        help='Caiman 0.5.1 (FLAGS P395 / ebasng): bound slow directory scans and VIP preflight to '
                             'this many seconds and return partial-progress JSON cleanly instead of timing out.')
    # Caiman 0.3.40: the instructions may pass a flag this copy is too old to know (a kit's SETUP_CHECK.py behind
    # the plugin): it still checks, and says so, rather than stopping.
    args, unknown = parser.parse_known_args(argv)
    args.unknown_flags = [item for item in unknown if item.startswith('-')] or unknown
    if args.where is not None and args.where not in WHERE_WORDS:   # a value from later instructions: named, not fatal
        args.unknown_flags.append(('--where ' + args.where) if args.where else '--where with no value')
        args.where = None
    if not args.project_root.strip():
        parser.error('--project-root must name the business folder.')
    if args.connector is None and not args.flags_only and not args.mark_reauth_done:
        parser.error('--connector is needed: ok, failed, or not-connected when no Caiman connector tools are listed.')
    if args.connector == 'ok' and args.connector_brands is None and args.connector_brands_json is None:
        parser.error('--connector ok needs --connector-brands with the brand slugs list_brands returned ("" when it '
                     'returned none), or --connector-brands-json with the brands it returned.')
    args.connector_brand_list = []
    if args.connector_brands_json is not None:
        try:
            args.connector_brand_list = brands_from_json(args.connector_brands_json)
        except ValueError as error:
            parser.error("--connector-brands-json can't be used: {}. Pass the brands list_brands returned, for example "
                         '[{{"slug": "acme-outdoors", "display_name": "Acme Outdoors", "marketplace_id": '
                         '"ATVPDKIKX0DER"}}], or [] when it returned none.'.format(error))
    if args.plugin_version is not None and parse_version(args.plugin_version) is None:
        parser.error('--plugin-version must be a version such as 0.3.13.')
    args.live_kits, args.live_kit_unreadable = {}, []
    for value in args.live_kit or []:
        found = live_kit_from(value)
        if found is None:
            args.live_kit_unreadable.append(one_line(value, 80))
        else:
            args.live_kits[found['tier']] = found
    return args


def run(args):
    global _DEADLINE
    prev_deadline = _DEADLINE
    started = time.monotonic()
    budget = getattr(args, 'max_seconds', None)
    if budget is None and not getattr(args, 'in_workspace', False):
        env_raw = os.environ.get(SETUP_CHECK_MAX_SECONDS_ENV, '').strip()
        if env_raw:
            try:
                budget = float(env_raw)
            except ValueError:
                budget = None
    if prev_deadline is None and budget is not None and budget > 0:
        _DEADLINE = started + float(budget)
    try:
        if getattr(args, 'check_download', False) and not getattr(args, 'in_workspace', False):
            # Resolve once before workspace discovery. Child folders share the result, never a cached past session.
            args = argparse.Namespace(**vars(args))
            args.download_site, args.download_error = probe_download_site()
        return _run_inner(args, started)
    finally:
        _DEADLINE = prev_deadline


def _run_inner(args, started):
    now = dt.datetime.now().astimezone()
    now_utc = now.astimezone(dt.timezone.utc)
    root = Path(os.path.abspath(os.path.expanduser(home_expanded(args.project_root.strip()))))
    in_ws = getattr(args, 'in_workspace', False)
    brands = [] if in_ws else workspace_brands(root)
    if len(brands) >= 2 or (brands and (root / WORKSPACE_FILE).is_file()):
        return portable_values(run_workspace(args, root, brands, now))
    if len(brands) == 1 and not (root / WORKSPACE_FILE).is_file():
        sub = argparse.Namespace(**vars(args))
        sub.project_root = str(brands[0])
        resolved = _run_inner(sub, started)
        resolved['discovered_from'] = portable_path(root)
        return portable_values(resolved)
    plugin, plugin_from = plugin_version(args.plugin_version)
    checks = [guarded('python', 'Commands and Python', check_python)]
    if getattr(args, 'unknown_flags', None):
        flags = ', '.join(one_line(flag, 60) for flag in args.unknown_flags[:5])
        checks.append(make_check(
            'setup_check_copy', 'Setup check', ATTENTION,
            "Claude's setup check was run with something it doesn't know." if IN_PLUGIN else
            "Claude's setup check is older than the instructions it was run with.",
            next_step=("This setup check doesn't know {} (it ignored {}). It is the plugin's own, so check the "
                       "command against the setup check guide (a placeholder left in, or a typo) and run it again."
                       if IN_PLUGIN else
                       "This setup check (the business folder's SETUP_CHECK.py) doesn't know {} (it ignored {}): "
                       "either the command has a typo or a placeholder left in, or the kit is older than the caiman "
                       "skill you're following. Check the command; if it's right, update the kit with kit-sync (the "
                       "caiman skill, section 3), then run the setup check again.").format(
                           flags, 'it' if len(args.unknown_flags) == 1 else 'them'),
            member_next='Claude checks the command and runs the check again.', short='an older setup check',
            details={'unknown_flags': [one_line(flag, 60) for flag in args.unknown_flags[:10]],
                     'this_file': str(Path(__file__).resolve())}))
    folder = guarded('business_folder', 'Business folder', check_folder, root, args.no_write)
    if folder['status'] == OK and not brands and not in_ws:
        deeper = workspaces_further_down(root)
        if deeper:
            folder = brands_further_down(root, deeper)
    checks.append(folder)
    found = folder['status'] == OK
    tier = None
    shown = None
    if found and utc_clock(now):
        try:                                        # the zone the folder records, for the times the status shows
            shown = shown_zone(root, now)
        except Exception:                           # then they are shown in UTC, and say so
            shown = None
    zone = shown['zone'] if shown else None
    if found:
        tier = folder_tier(root)
        kit = guarded('kit', 'Kit', check_kit, root, tier, plugin)
        if kit['id'] == 'kit' and isinstance(kit.get('details'), dict):
            kit = with_live_kit(kit, args.live_kits, args.live_kit_unreadable, tier, args.connector, plugin)
        checks.append(kit)
        tier = tier or kit['details'].get('tier')
        readable = guarded('kit_files', 'Kit files', check_kit_readable, root)    # Caiman 0.3.54 (FLAGS P303)
        if readable:
            checks.append(readable)
    outside_record = getattr(args, 'outside_skills_record', None)
    if found and not getattr(args, 'skip_outside_skills', False):
        try:
            outside, outside_record = check_outside_skills(root, plugin=args.plugin_version)
        except Exception as error:                  # this check never stops the others
            outside, outside_record = None, {'error': '{}: {}'.format(type(error).__name__, one_line(error, 200))}
        if outside:
            checks.append(outside)
    checks.append(guarded('connector', 'Caiman connector', check_connector, args, root if found else None, tier))
    if found and tier == 'vip':                     # Caiman 0.3.45: the Nov 11 to 18 Seller Central re-authorization
        try:
            reauth = check_reauth(root, tier, args.connector_brand_list, store_slug(checks),
                                  reauth_today(now_utc, zone), args.no_write)
        except Exception as error:                  # never stops the check; the line is missing, never wrong
            reauth = make_check('reauth', 'Seller Central re-authorization', ATTENTION,
                                "Claude couldn't check whether Seller Central's re-authorization is done.",
                                next_step='check_reauth stopped ({}: {}). Ask the member whether they re-authorized Seller '
                                          'Central in their Caiman account between Nov 11 and Nov 18, 2026; if they did, '
                                          'run SETUP_CHECK.py --mark-reauth-done.'.format(type(error).__name__,
                                                                                           one_line(error, 200)),
                                member_next='Tell Claude whether you re-authorized Seller Central in your Caiman account.',
                                short="Claude couldn't check Seller Central's re-authorization",
                                details={'error': '{}: {}'.format(type(error).__name__, one_line(error, 300))})
        if reauth:
            checks.append(reauth)
    download = check_download_site(args)
    if download:
        checks.append(download)
    if found:
        checks.append(guarded('deep_seed', 'Deep Seed', check_deep_seed, root, zone))
        if tier == 'vip':
            vip = guarded('vip_machine', 'VIP Machine', check_vip, root, now_utc, zone)
            checks += vip if isinstance(vip, list) else [vip]
            # Caiman 0.3.52 (FLAGS P288): the installer receipt the weekly close needs, said while it can still be put back
            receipt = guarded('close_receipt', 'Weekly close receipt', check_close_receipt, root, args.no_write)
            if receipt:
                checks.append(receipt)
            deep_seed_last_step(checks)
            machine_waits_for_connection(checks)
    runs_seen = None
    if found:                                       # Caiman 0.3.42 (R2): the kit's watchdog
        try:
            watch = watchdog(root, args.no_write)
            runs_seen = (watch or {}).get('runs')
            line = runs_check(watch)
        except Exception:                           # the watchdog never stops the setup check
            line = None
        if line:
            checks.append(line)
    sign_in_first(checks, args)                     # Caiman 0.3.48: the connection first, and alone
    download_blocked(checks)
    status_file, write_error = None, None
    if found and not args.no_write:
        saved, why, kind = write_status(root, status_text(checks, now, shown, getattr(args, 'where', None)))
        if saved:
            status_file = str(root / STATUS_FILE)
        else:
            write_error = why
            checks[checks.index(folder)] = folder_write_failed(folder, why, kind)
    result = {'status': overall(checks), 'headline': headline(checks), 'checked_at': now.isoformat(),
              'business_folder': str(root), 'tier': tier, 'plugin_version': plugin, 'plugin_version_from': plugin_from,
              'checks': [{key: item[key] for key in ('id', 'label', 'status', 'member_line', 'member_next',
                                                      'next_step', 'details')} for item in checks],
              'status_file': status_file}
    due_notes = [
        item.get('short') or item.get('member_line')
        for item in checks
        if item['status'] == ATTENTION and (item.get('details') or {}).get('headline') is False
    ]
    if due_notes and result['status'] == OK:
        result['due'] = '; '.join(str(note).rstrip('.') for note in due_notes if note)
    if getattr(args, 'where', None):
        result['where'] = args.where  # Caiman 0.3.40 (FLAGS F30)
    if _DEADLINE is not None and (_budget_expired() or any(as_dict(c.get('details')).get('time_limited') for c in checks)):
        result['partial'] = True
        result['time_limited'] = True
        result['elapsed_seconds'] = round(time.monotonic() - started, 2)
    puller = report_puller_for(root)   # Caiman 0.3.57 (FLAGS F148); the report puller's switch since 0.3.58 (F157)
    if puller:
        result['report_puller'] = puller
    if found:
        kit_check = next((item for item in checks if item['id'] == 'kit'), None)
        fields = folder_fields(root, checks, runs_seen)
        result['kit_report'] = report_call(plugin, [kit_report(kit_check, plugin, result['status'])],
                                           [fields] if fields is not None else None)
        try:                                        # flags the member said yes to sending (Caiman 0.3.36)
            kit_details = as_dict((kit_check or {}).get('details'))
            flags = flag_reports(root, plugin, kit_details.get('tier') or tier, kit_number(kit_details.get('kit_version')),
                                 (fields or {}).get('folder_id'), (fields or {}).get('store_id'),
                                 setup_context(result['status'], {item['id']: item['status'] for item in checks}),
                                 every=bool(getattr(args, 'in_workspace', False)))   # a workspace cuts them together
        except Exception:                           # sending flags never stops the setup check
            flags = None
        if flags:
            if flags.get('calls') or flags.get('notes'):
                result['flag_reports'] = flags
            elif flags.get('stale_older_kit_count'):
                result['stale_flags_older_kit'] = flags
        try:                                        # Caiman 0.3.43 (C7): the part each new flag line carries
            versions = flag_versions(plugin, kit_number(kit_details.get('kit_version')))
            if versions is None:
                versions = flag_versions(plugin, saved_flag_fields(root)[1])
        except Exception:
            versions = None
        if versions:
            result['flag_versions'] = versions
    if write_error:
        result['status_file_error'] = write_error
    elif args.no_write:
        result['status_file_note'] = 'not written (--no-write)'
    elif not found:
        result['status_file_note'] = 'not written: there is no business folder to save it in'
    else:
        why = save_result(root, checks, now, plugin, result['status'], outside_record)
        if why:
            result['result_file_error'] = '{} was not saved: {}'.format(RESULT_FILE, why)
    return portable_values(result)


RESULT_FILE = '.caiman/setup-check.json'


def save_result(root, checks, now, plugin, status, outside_skills=None):
    """Save what this check found for the kit's scripts, beside CAIMAN STATUS.md (Caiman 0.3.24): when it checked, the
    plugin's version, each check's status and this business's Amazon connections as list_brands showed them
    (NEXT_STEP.py asks the member for a connection that's off), and (0.3.28) the skills named like the kit's that load
    from outside the business folder, with the places it could look in. Only into the folder's existing .caiman folder,
    so a folder without a kit gets none. None when saved or not needed; else why it wasn't saved."""
    folder = root / '.caiman'
    if folder.is_symlink() or not folder.is_dir():
        return None
    connector = next((item for item in checks if item.get('id') == 'connector'), None) or {}
    connections = (connector.get('details') or {}).get('connections')
    record = {'schema': 'caiman.setup-check.v1', 'checked_at': now.isoformat(), 'plugin_version': plugin, 'status': status,
              'checks': {item['id']: item['status'] for item in checks},
              'connections': dict(connections, not_connected=(connector.get('details') or {}).get('not_connected') or [])
              if isinstance(connections, dict) else None,
              'outside_skills': outside_skills}
    target = root / RESULT_FILE
    try:
        if target.is_symlink() or (target.exists() and not target.is_file()):
            return 'something that is not a normal file is in its place'
        with open(str(target), 'w', encoding='utf-8') as handle:
            handle.write(json.dumps(portable_values(record), indent=2, sort_keys=True) + '\n')
    except OSError as error:
        return '{} ({})'.format(error.strerror or error, type(error).__name__)
    return None


# ---------------------------------------------------------------- a workspace: several business folders under one

WORKSPACE_FILE = 'CAIMAN WORKSPACE.json'
WORKSPACE_DEPTH = 3
WORKSPACE_MAX_FOLDERS = 3000
KIT_COPY_NAMES = ('caiman vip - guided kit', 'caiman gls plus - guided kit')


def folder_has_kit(folder):
    """A Caiman kit is in this folder: its release manifest or entitlements, or an older installer's kit pointer."""
    if (folder / '.caiman' / 'active-guidance.json').is_file():
        return True
    if as_dict(read_json(folder / 'ENTITLEMENTS.json')).get('plan_tier'):
        return True
    manifest = as_dict(read_json(folder / 'RELEASE_MANIFEST.json'))
    return any(manifest.get(key) for key in ('kit', 'tier', 'core_version', 'release'))


def is_brand_folder(folder):
    """True when a subfolder 1-3 levels deep is a brand business folder (kit files, CLIENT_RULES.md, or .caiman/)."""
    if (folder / '.caiman').is_dir() or (folder / 'CLIENT_RULES.md').is_file():
        return True
    return folder_has_kit(folder)


def _scandir_subdirs(folder):
    with os.scandir(str(folder)) as it:
        children = [Path(e.path) for e in it if e.is_dir(follow_symlinks=False)]
    children.sort(key=lambda path: path.name.lower())
    return children


def workspace_brands(root):
    """The business folders under root, up to three levels down, found as the caiman skill's workspace.py finds them;
    [] when root is itself a business folder (or isn't a folder), and then the check is the usual one."""
    try:
        if not root.is_dir() or folder_has_kit(root):
            return []
    except OSError:
        return []
    found, seen = [], [0]

    def walk(folder, depth):
        try:
            children = _scandir_subdirs(folder)
        except OSError:
            return
        for child in children:
            seen[0] += 1
            if seen[0] > WORKSPACE_MAX_FOLDERS or ((seen[0] & 63) == 0 and _budget_expired()):
                return
            low = child.name.lower()
            if (child.name.startswith('.') or low in ('__pycache__', '__macosx', 'node_modules', 'workspace-runs', '_to_delete', 'to_delete')
                    or low.startswith(('_previous-kit', '_archive', '_retired', '_to_delete')) or 'backup' in low):
                continue
            if is_brand_folder(child):
                if not (low in KIT_COPY_NAMES and not (child / '.caiman').is_dir()
                        and not (child / 'CLIENT_RULES.md').is_file()):
                    found.append(child)
                continue
            if depth < WORKSPACE_DEPTH:
                walk(child, depth + 1)

    walk(root, 1)
    return found


FURTHER_DEPTH = 6


def workspaces_further_down(root):
    """When root has no kit and no business folder within three levels: the folders further down (to six levels,
    looking at no more than WORKSPACE_MAX_FOLDERS folders) that hold business folders, [(folder, count)], nearest
    first. [] for a business folder, an empty folder or a folder with none further down."""
    try:
        if not root.is_dir() or folder_has_kit(root):
            return []
    except OSError:
        return []
    parents, seen = {}, [0]

    def walk(folder, depth):
        try:
            children = _scandir_subdirs(folder)
        except OSError:
            return
        for child in children:
            seen[0] += 1
            if seen[0] > WORKSPACE_MAX_FOLDERS or ((seen[0] & 63) == 0 and _budget_expired()):
                return
            low = child.name.lower()
            if (child.name.startswith('.') or low in ('__pycache__', '__macosx', 'node_modules', 'workspace-runs', '_to_delete', 'to_delete')
                    or low.startswith(('_previous-kit', '_archive', '_retired', '_to_delete')) or 'backup' in low):
                continue
            if is_brand_folder(child):
                if not (low in KIT_COPY_NAMES and not (child / '.caiman').is_dir()
                        and not (child / 'CLIENT_RULES.md').is_file()):
                    parents[child.parent] = parents.get(child.parent, 0) + 1
                continue
            if depth < FURTHER_DEPTH:
                walk(child, depth + 1)

    walk(root, 1)
    return sorted(parents.items(), key=lambda item: (len(item[0].parts), str(item[0])))


def brands_further_down(root, deeper):
    """The business folder check when the business folders are deeper than a workspace is searched."""
    where, count = deeper[0]
    total = sum(number for folder, number in deeper)
    try:
        shown = where.relative_to(root).as_posix()
    except ValueError:
        shown = str(where)
    return make_check(
        'business_folder', 'Business folder', PROBLEM,
        "This folder isn't a business folder, and your brands' business folders are further down, in {}.".format(shown),
        next_step=("This folder has no kit and no business folder within three levels, but {} business folder{} {} "
                   'further down ({} in {}). Don\'t install a kit here or start Deep Seed: work from the folder that '
                   'holds the brand folders. Ask the member to open {} in the app (or use it as --project-root and as '
                   'workspace.py\'s --workspace), then run the setup check there. Only if the member says this folder '
                   'is for a new business, set it up as usual.').format(
                       total, '' if total == 1 else 's', 'is' if total == 1 else 'are', count, where, where),
        member_next='Open the folder that holds your brand folders ({}) in Claude, and Claude works across them from '
                    'there.'.format(shown),
        short="your brands' business folders are further down, in {}".format(shown),
        details={'path': str(root), 'business_folders_further_down': [
            {'folder': str(folder), 'business_folders': number} for folder, number in deeper]})


def workspace_brand_name(folder):
    """The brand's name as workspace.py names it: the VIP Machine's brand name, else (outside VIP) the brand name in
    GLS_PLUS_CONFIG.json, else the account name the saved source list records, else the folder's name. Caiman 0.3.24: a VIP
    brand whose VIP Machine wasn't set up yet was called by its folder's name (caiman-business)."""
    for path in (folder / MACHINE_DIR / 'config' / 'brand.json', folder / NESTED_MACHINE_DIR / 'config' / 'brand.json'):
        val = text_value(as_dict(as_dict(read_json(path)).get('brand')).get('name'))
        if val and not val.startswith('REPLACE_'):
            return val
    if folder_tier(folder) != 'vip':
        val = text_value(as_dict(as_dict(read_json(folder / 'GLS_PLUS_CONFIG.json')).get('identity')).get('brand_name'))
        if val and not val.startswith('REPLACE_'):
            return val
    pointer = as_dict(read_json(folder / '.caiman' / 'active-source-index.json'))
    val = text_value(as_dict(pointer.get('identity')).get('account_label'))
    if val and not val.startswith('REPLACE_'):
        return val
    target = inside(folder, pointer.get('path'))
    if target is not None:
        val = text_value(as_dict(as_dict(read_json(target)).get('identity')).get('account_label'))
        if val and not val.startswith('REPLACE_'):
            return val
    val = text_value(as_dict(as_dict(read_json(folder / 'SOURCE_CAPTURES.json')).get('identity')).get('account_label'))
    if val and not val.startswith('REPLACE_'):
        return val
    return folder.name


def _workspace_left_out(root, folders, brand_names=None):
    """Caiman 0.4.1 (FLAGS P495): filter out folders named in CAIMAN WORKSPACE.json's `leave_out` list or in a
    "Brands left out:" rule line of WORKSPACE RULES.md so excluded brands never pollute the setup-check headline."""
    root = Path(root)
    explicit = set()
    for ws_name in ('CAIMAN WORKSPACE.json', 'workspace.json'):
        ws_data = as_dict(read_json(root / ws_name))
        for list_key in ('leave_out', 'excluded_brands', 'excluded'):
            if isinstance(ws_data.get(list_key), list):
                for item in ws_data[list_key]:
                    tok = re.sub(r'[^a-z0-9]+', '', str(item or '').lower())
                    if tok:
                        explicit.add(tok)
    rules_lines = []
    rules_path = root / WORKSPACE_RULES_FILE
    if rules_path.is_file():
        try:
            text = rules_path.read_text(encoding='utf-8')
        except OSError:
            text = ''
        in_excluded_section = False
        for line in text.splitlines():
            m = re.match(r'^\s*[-*]\s*(?:\*\*)?Brands\s+left\s+out\s*:(?:\*\*)?\s*(.+)$', line, re.IGNORECASE)
            if m:
                rules_lines.append(m.group(1).strip())
                continue
            hm = re.match(r'^\s*#{1,6}\s+(.+)$', line)
            if hm:
                htitle = hm.group(1).strip()
                in_excluded_section = bool(re.search(r'\b(?:excluded\s+brands?|brands\s+(?:left\s+out|excluded)|left\s+out)\b', htitle, re.IGNORECASE))
                continue
            if in_excluded_section:
                bm = re.match(r'^\s*[-*]\s+(.+)$', line)
                if bm:
                    rules_lines.append(bm.group(1).replace('`', '').strip())
    if not explicit and not rules_lines:
        return list(folders), []
    rule_names = set()
    for line in rules_lines:
        head = re.split(
            r'(?:,\s*|\s*;\s*|\s+)(?:so\s+|but\s+keep\b|keep\b|include\b|stay\s+in\b)|:\s*leave\b'
            r'|\(\s*[A-Za-z][A-Za-z .\'-]{0,30},\s*(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2}\b'
            r'|\(\s*20\d{2}-\d{2}-\d{2}\b',
            line, maxsplit=1, flags=re.IGNORECASE)[0]
        for part in re.split(r'[,;()\n/]+|\s+(?:and|or)\s+', head, flags=re.IGNORECASE):
            cleaned = part.strip(' "\'.-:')
            if not cleaned:
                continue
            cleaned = re.sub(
                r"^(?:leave\s+out|exclude|skip|drop|ignore|we\s+no\s+longer\s+need\s+to\s+worry\s+about|"
                r"don'?t\s+worry\s+about|do\s+not\s+worry\s+about)\s+",
                '', cleaned, flags=re.IGNORECASE).strip(' "\'.-:')
            tok = re.sub(r'[^a-z0-9]+', '', cleaned.lower())
            if tok:
                rule_names.add(tok)
    kept, excluded = [], []
    for folder in folders:
        bname = workspace_brand_name(folder)
        if brand_names is not None:
            brand_names[folder] = bname
        try:
            rel_s = folder.relative_to(root).as_posix()
        except ValueError:
            rel_s = str(folder)
        parts = [p for p in Path(rel_s).parts if p not in ('.', '')]
        top_part = parts[0] if parts else ''
        top_stripped = re.sub(r'^[a-z0-9]+[-_]', '', top_part) if '-' in top_part or '_' in top_part else top_part
        cands = [bname, rel_s, folder.name, top_part, top_stripped]
        norm_cands = [re.sub(r'[^a-z0-9]+', '', str(c or '').lower()) for c in cands if c]
        hit = any(tok in explicit or tok in rule_names for tok in norm_cands if tok)
        if hit:
            label = bname if bname.lower() != 'caiman-business' else (top_part or bname)
            excluded.append(label)
        else:
            kept.append(folder)
    return kept, excluded


def run_workspace(args, root, folders, now):
    """The check for each brand in its own business folder (each saves its own CAIMAN STATUS.md), and one answer
    and one CAIMAN STATUS.md for the workspace folder."""
    started = time.monotonic()
    brand_names = {}
    folders, left_out_names = _workspace_left_out(root, folders, brand_names=brand_names)
    brands, reports, with_ids, flag_lists = [], [], [], []
    # Skills named like the kits' that load from outside the business folders are the session's, not one brand's:
    # checked once here, and recorded in each brand's .caiman/setup-check.json.
    names = set()
    for folder in folders:
        names |= kit_skill_names(folder)
    try:
        outside, outside_record = check_outside_skills(root, names, args.plugin_version)
    except Exception as error:                      # this check never stops the others
        outside, outside_record = None, {'error': '{}: {}'.format(type(error).__name__, one_line(error, 200))}
    brands_unchecked = []
    for folder in folders:
        if brands and _budget_expired(margin=1.0):
            try:
                brands_unchecked.append(folder.relative_to(root).as_posix())
            except ValueError:
                brands_unchecked.append(str(folder))
            continue
        sub = argparse.Namespace(**vars(args))
        sub.project_root = str(folder)
        sub.skip_outside_skills = True
        sub.in_workspace = True             # Caiman 0.3.41 (FLAGS P120): the brands' flags are ordered and cut together
        sub.outside_skills_record = outside_record
        try:
            result = run(sub)
        except Exception as error:                  # one brand's check breaking doesn't stop the others
            result = {'status': PROBLEM, 'headline': "The setup check couldn't finish for this brand.", 'checks': [],
                      'tier': None, 'status_file': None,
                      'error': '{}: {}'.format(type(error).__name__, one_line(error, 400))}
        try:
            shown = folder.relative_to(root).as_posix()
        except ValueError:
            shown = str(folder)
        report = as_dict(result.get('kit_report'))
        entries = as_dict(report.get('arguments')).get('folders') or []
        reports.extend(entries)
        flag_lists.append(result.get('flag_reports') or result.get('stale_flags_older_kit'))
        # Each brand's folder IDs line up with its own entries; a brand without them (it broke) keeps today's fields.
        # Caiman 0.3.62 (FLAGS P451): each brand's fullest entries. Until now the merge took arguments_with_runs, which
        # leaves skill_use out, so a check over several brands never offered arguments_with_skill_use and no workspace
        # sent the counts (a brand with no session in the last 14 days has no skill_use and offers arguments_with_runs).
        own = as_dict(report.get('arguments_with_skill_use') or report.get('arguments_with_runs')
                      or report.get('arguments_with_next_step')
                      or report.get('arguments_with_folder_ids')).get('folders') or []
        with_ids.extend(own if len(own) == len(entries) else
                        [{key: value for key, value in entry.items() if key not in WORKSPACE_KEYS} for entry in entries])
        chk_by_id = {c.get('id'): c for c in (result.get('checks') or []) if isinstance(c, dict) and c.get('id')}
        kit_det = as_dict(as_dict(chk_by_id.get('kit')).get('details'))
        conn_det = as_dict(as_dict(chk_by_id.get('connector')).get('details'))
        brands.append({'name': brand_names.get(folder) or workspace_brand_name(folder), 'folder': shown, 'business_folder': str(folder),
                       'status': result.get('status'), 'headline': result.get('headline'), 'tier': result.get('tier'),
                       'kit': kit_det.get('kit') or result.get('tier'),
                       'kit_version': kit_det.get('kit_version') or kit_det.get('kit_number'),
                       'core_version': kit_det.get('kit_core_version') or kit_det.get('core_version'),
                       'connector': (conn_det.get('brand_slug')
                                     or as_dict(conn_det.get('connections')).get('brand_slug')
                                     or conn_det.get('status')
                                     or as_dict(chk_by_id.get('connector')).get('status')),
                       'status_file': result.get('status_file'), 'checks': result.get('checks') or [],
                       'flag_versions': result.get('flag_versions'),    # Caiman 0.3.43 (C7): each brand's own kit
                       'error': result.get('error')})
    statuses = {brand['status'] for brand in brands} | ({outside['status']} if outside else set())
    status = PROBLEM if PROBLEM in statuses else (ATTENTION if ATTENTION in statuses else OK)
    total_brands = len(brands) + len(brands_unchecked)
    flagged = [brand for brand in brands if brand['status'] != OK and (brand.get('error') or (brand.get('headline') or '')
                                                                       .strip() != "Everything's working.")]
    unchecked_note = ('; {} unchecked (--max-seconds: {})'.format(
        len(brands_unchecked), ', '.join(brands_unchecked[:3])) if brands_unchecked else '')
    if not flagged:
        if brands_unchecked:
            line = 'All {} checked of {} brands are working{}.'.format(len(brands), total_brands, unchecked_note)
        else:
            line = "Everything's working for all {} brands.".format(len(brands)) if not outside else \
                'All {} brands are working; {}.'.format(len(brands), outside['short'])
    else:
        line = '{} of {} brands {}: {}{}.'.format(len(flagged), total_brands, 'needs attention' if len(flagged) == 1
                                                  else 'need attention', '; '.join(
                                                      '{}: {}'.format(brand['name'], (brand['headline'] or '').rstrip('.'))
                                                      for brand in flagged), unchecked_note)
        if outside:
            line += ' Also: {}.'.format(outside['short'])
    rp = report_puller_for(root)
    result = {'status': status, 'headline': line, 'checked_at': now.isoformat(), 'workspace': str(root),
              'workspace_mode': True, 'business_folder': None, 'tier': None, 'brands': brands,
              **({'left_out': left_out_names} if left_out_names else {}),
              **({'report_puller': rp} if rp else {}),
              'checks': [{key: outside[key] for key in ('id', 'label', 'status', 'member_line', 'member_next', 'next_step',
                                                        'details')}] if outside else [],
              'next_step': ('This folder holds {} business folders (a Caiman workspace), so each brand was checked in its '
                            'own folder. Open with the headline ("Setup check: ..."), then deal with each brand\'s items '
                            "in that brand's own folder and account (the caiman skill's workspace guide).").format(
                                len(brands)),
              'status_file': None}
    if getattr(args, 'where', None):
        result['where'] = args.where  # Caiman 0.3.40 (FLAGS F30)
    if brands_unchecked:
        result['partial'] = True
        result['time_limited'] = True
        result['brands_unchecked'] = brands_unchecked
        result['elapsed_seconds'] = round(time.monotonic() - started, 2)
    elif _DEADLINE is not None and _budget_expired():
        result['partial'] = True
        result['time_limited'] = True
        result['elapsed_seconds'] = round(time.monotonic() - started, 2)
    if reports:
        extras = [{key: entry.get(key) for key in WORKSPACE_KEYS} for entry in with_ids]   # 0.3.62: skill_use too
        # A business folder copied to start another brand keeps the first one's ID: an ID that repeats names neither.
        seen = [extra['folder_id'] for extra in extras if extra.get('folder_id')]
        for extra in extras:
            if extra.get('folder_id') and seen.count(extra['folder_id']) > 1:
                extra['folder_id'] = None
        result['kit_report'] = report_call(plugin_version(args.plugin_version)[0], reports, extras)
    flags = merged_flag_reports(flag_lists)         # each brand's own flags, with its own file, ID and store
    if flags:
        if flags.get('calls') or flags.get('notes'):
            result['flag_reports'] = flags
        elif flags.get('stale_older_kit_count'):
            result['stale_flags_older_kit'] = flags
    if args.no_write:
        result['status_file_note'] = 'not written (--no-write)'
        return result
    # Caiman 0.3.58 (FLAGS P372): on a computer whose clock is UTC, the zone most of the brands have saved (until then:
    # only when every brand recorded the same one, else UTC)
    zone = workspace_zone(folders, now) if utc_clock(now) else None
    lines = ['# Caiman status: all brands', '', '**{}**'.format(line), '', workspace_checked_words(now, zone), '']
    if getattr(args, 'where', None) in WHERE_WORDS:
        lines += ['**Where Claude runs:** ' + WHERE_WORDS[args.where], '']
    for brand in brands:
        mark, words = workspace_brand_line(brand)   # the mark and the words from the same line of the brand's page
        lines.append('- {} **{}:** {} (`{}/{}`)'.format(mark, brand['name'], words, brand['folder'], STATUS_FILE))
    if outside:
        lines += ['- {} **{}:** {}'.format(MARKS[outside['status']], outside['label'], outside['member_line']),
                  '', outside['member_next']]
    lines += ['', "Each brand's own CAIMAN STATUS.md, in its business folder, says what happens next for it.",
              'Claude runs this check at the start of every session and updates this file.', '']
    saved, why, kind = write_status(root, '\n'.join(lines))
    if saved:
        result['status_file'] = str(root / STATUS_FILE)
    else:
        result['status_file_error'] = why
    return result


def main(argv=None):
    args = parse_args(argv)
    if args.mark_reauth_done:                       # Caiman 0.3.45
        root = Path(os.path.abspath(os.path.expanduser(home_expanded(args.project_root.strip()))))
        folders = workspace_brands(root) if not (root / 'RELEASE_MANIFEST.json').is_file() else []
        targets = folders if len(folders) >= 2 or (folders and (root / WORKSPACE_FILE).is_file()) else (
            folders if len(folders) == 1 else [root]
        )
        records = []
        for target in targets:
            try:
                record = mark_reauth_done(target, 'member', no_write=args.no_write)
            except Exception as error:
                record = {'write_error': '{}: {}'.format(type(error).__name__, one_line(error, 300))}
            record['business_folder'] = portable_path(target)
            records.append(record)
        failed = [record for record in records if record.get('write_error')]
        result = {'mark_reauth_done': True, 'folders': records,
                  'headline': ('Seller Central re-authorization recorded as done for {} folder{}.'.format(
                      len(records) - len(failed), '' if len(records) - len(failed) == 1 else 's')
                      + (' {} could not be written.'.format(len(failed)) if failed else '')),
                  'next_step': ("The setup check's re-authorization line stops for these folders. Tell the member it's "
                                'recorded.' if not failed else
                                "A record couldn't be written (write_error): say so, and the line shows again next session.")}
        print(json.dumps(portable_values(result), indent=2, ensure_ascii=True))
        return 0
    if args.flags_only:
        try:
            result = flags_only(args)
        except Exception as error:                  # it always answers
            result = {'flags_only': True, 'error': '{}: {}'.format(type(error).__name__, one_line(error, 400)),
                      'next_step': "The flags to send couldn't be read. Say so, leave the lines [to send], and the "
                                   'setup check at the start of the next session finds them again.'}
        print(json.dumps(portable_values(result), indent=2, ensure_ascii=True))
        return 0
    try:
        result = run(args)
    except Exception as error:                      # the check must always answer, even when it breaks
        result = {'status': PROBLEM, 'headline': "The setup check couldn't finish.", 'checks': [],
                  'status_file': None,
                  'error': '{}: {}'.format(type(error).__name__, one_line(error, 400)),
                  'next_step': 'setup_check.py stopped before it finished. Say so in your reply, and check the '
                               'business folder by hand from its files (the setup check guide, "Every session").'}
    # said first (0.3.58): the folder wins, then what the workspace holds for every brand (FLAGS F158)
    side_target = (result.get('business_folder')
                   if isinstance(result, dict) and isinstance(result.get('business_folder'), str)
                   else getattr(args, 'project_root', None))
    side = (workspace_side(os.path.abspath(os.path.expanduser(home_expanded(side_target.strip()))))
            if isinstance(side_target, str) else {})
    # then the routing step (0.3.59, FLAGS F193), after the workspace's own words: the owner's page is still said first
    route = route_first(result)
    try:
        version = plugin_version(getattr(args, 'plugin_version', None))[0]
    except Exception:
        version = None
    used = skill_use(result.get('business_folder'), write=not getattr(args, 'no_write', False),
                     plugin=version if isinstance(version, str) else None) \
        if isinstance(result, dict) and isinstance(result.get('business_folder'), str) else None
    if used:
        route['skill_use'] = used       # Caiman 0.3.59 (FLAGS F197): did the last sessions here start from their skills
    print(json.dumps(portable_values({'folder_wins': FOLDER_WINS, **side, 'route_first': route, **result}), indent=2,
                     ensure_ascii=True))
    return 0


def workspace_home(root):
    """The folder of the workspace this folder is, or is in (Caiman 0.3.58, FLAGS F158): the nearest of the
    WORKSPACE_UP folders above it that holds the workspace's rules file, its work-in-flight page or CAIMAN
    WORKSPACE.json, else the folder itself when it holds one. None when there is none: a business folder on its own has
    neither file. A folder above comes first (the release review): a day run in one business folder leaves its own
    work-in-flight page there, and the brand then stopped being handed the workspace's rules."""
    try:
        here = Path(root).resolve()
    except OSError:
        return None
    for folder in list(here.parents)[:WORKSPACE_UP] + [here]:
        try:
            if any((folder / name).is_file() for name in (WORKSPACE_RULES_FILE, WORK_IN_FLIGHT_FILE, WORKSPACE_FILE)):
                return folder
        except OSError:
            continue
    return None


def workspace_rule_lines(home):
    """[(the rule line, its topic or None)] of the workspace's rules file, in the file's order: every line that says
    something, never a heading, a comment, the file's own opening paragraph, an italic hint or a dated to-do."""
    try:
        text = (home / WORKSPACE_RULES_FILE).read_bytes().decode('utf-8-sig', errors='replace')
    except OSError:
        return []
    out, comment = [], False
    for raw in text.splitlines():
        line = raw.strip()
        if comment:
            comment = '-->' not in line
            continue
        if line.startswith('<!--'):
            comment = '-->' not in line
            continue
        if not line or line.startswith('#') or re.fullmatch(r'\*\(.*\)\*', line) or re.fullmatch(r'\|?\s*:?-{2,}.*', line):
            continue
        if line.startswith("The owner's rules for every brand in this workspace"):
            continue                                # the file's own opening words
        if re.match(r'^(?:[-*+]\s+|\d{1,3}[.)]\s+)?(?:\*\*|__)?\s*(?:DUE|DONE)\b', line):
            continue                                # a to-do with a date, not a rule
        topic = re.match(r'^(?:[-*+]|\d{1,3}[.)])\s+\*\*(.+?)\*\*\s*:?\s*(.*)$', line)
        out.append((line, ' '.join(topic.group(1).rstrip(':').split()) if topic else None))
    return out


def read_first_page(home, lines):
    """A page the owner named to read first: the workspace rule whose topic is "Read first" (CLIENT_RULES.py set
    --workspace --topic "Read first" --rule "<the page>"). {'page' (as the owner wrote it), 'found', 'words'}, or None
    when no page is named. Only a named page: this check never picks up an AGENTS.md or any other file it finds in or
    above the folder (a member's computer holds other people's)."""
    named = next((line for line, topic in reversed(lines) if (topic or '').lower() == READ_FIRST_TOPIC), None)
    if not named:
        return None
    page = re.sub(r'^(?:[-*+]|\d{1,3}[.)])\s+\*\*.+?\*\*\s*:?\s*', '', named, count=1)
    page = re.sub(r'\s*\([^()]{0,80}\)\s*[.;]?\s*$', '', page).strip()        # its own "(who, day)" ending
    quoted = re.search(r'`([^`]+)`', page)
    page = (quoted.group(1) if quoted else page).strip().strip('"\'').rstrip('.').strip()
    if not page:
        return None
    try:
        target = Path(os.path.expanduser(page))
        target = target if target.is_absolute() else home / target
        found = target.is_file()
    except (OSError, ValueError):
        found = False
    if found:
        words = ('The owner named {} as the page to read first (in the workspace\'s rules, {}): read it before anything '
                 'else, then carry on with this check\'s lines.').format(page, WORKSPACE_RULES_FILE)
    else:
        words = ('The owner named {} as the page to read first (in the workspace\'s rules, {}), but it isn\'t there: say '
                 'so in a line, and carry on from this check and the brands\' own files.').format(page, WORKSPACE_RULES_FILE)
    return {'page': page, 'found': found, 'words': words}


def work_in_flight_of(home):
    """The workspace's one page of work in flight, as this check says it at the start: {'file', 'written', 'written_by',
    'open_runs', 'waiting_on_owner', 'due', 'behind', 'words'}; None when the page hasn't been written. behind: a run
    record changed after the page was written, so workspace.py handoff writes it again."""
    path = home / WORK_IN_FLIGHT_FILE
    try:
        text = path.read_bytes().decode('utf-8-sig', errors='replace')
    except OSError:
        return None
    meta = {}
    found = FLIGHT_META.search(text[:4000])
    if found:
        try:
            meta = as_dict(json.loads(found.group(1)))
        except ValueError:
            meta = {}
    count = lambda key: meta.get(key) if isinstance(meta.get(key), int) and not isinstance(meta.get(key), bool) else None  # noqa: E731
    behind = False
    if meta:
        newest, seen = None, 0
        runs_dir = home / 'workspace-runs'
        try:
            with os.scandir(str(runs_dir)) as it:
                run_paths = [Path(e.path) for e in it if e.name.endswith('.json') and e.is_file(follow_symlinks=True)]
        except OSError:
            run_paths = []
        for record in run_paths:
            data = as_dict(read_json(record))
            if data.get('schema') != 'caiman.workspace-run.v1':
                continue
            seen += 1
            stamp = text_value(data.get('updated_at')) or text_value(data.get('started_at'))
            if stamp and (newest is None or stamp > newest):
                newest = stamp
        behind = (seen != (count('runs_seen') if count('runs_seen') is not None else seen)
                  or (newest or '') != (text_value(meta.get('newest_run_update')) or newest or ''))
    parts = []
    for key, one, many in (('open_runs', 'open run', 'open runs'), ('waiting_on_owner', 'thing waits on the owner',
                                                                   'things wait on the owner'),
                           ('due', 'dated to-do', 'dated to-dos')):
        if count(key) is not None:
            parts.append('{} {}'.format(count(key), one if count(key) == 1 else many))
    words = ('{} is the one page of what is in flight across the brands{}: the open runs, what waits on the owner and '
             'the last rules said. Read it before you plan anything here. It is a view, written by workspace.py when a '
             'run finishes or a session hands off: nothing typed into it is kept.').format(
                 WORK_IN_FLIGHT_FILE, ' ({})'.format(', '.join(parts)) if parts else '')
    if behind:
        words += (' A run record changed after it was written, so it is behind: workspace.py handoff --workspace "<the '
                  'workspace\'s folder>" writes it again from the records.')
    out = {'file': WORK_IN_FLIGHT_FILE, 'written': text_value(meta.get('written')), 'written_by': text_value(meta.get('by')),
           'open_runs': count('open_runs'), 'waiting_on_owner': count('waiting_on_owner'), 'due': count('due'),
           'words': words}
    if behind:
        out['behind'] = True
    return out


WORKSPACE_PLAN_FILE, WORKSPACE_PLAN_JSON = 'WORKSPACE PLAN.md', 'WORKSPACE PLAN.json'


def workspace_plan_of(home, now=None):
    """Caiman 0.3.58 (FLAGS P374): the workspace's plan across the brands (workspace.py plan) when it was worked out
    before this week began, the last Monday in the computer's local time: {'file', 'worked_out', 'days_old', 'behind',
    'words'}; None when it is this week's, or there is none. One workspace's plan was 39 days old on a Monday whose work
    isn't done until it is rebuilt, and nothing said so."""
    try:
        saved = read_json(home / WORKSPACE_PLAN_JSON)
        created = parse_time(saved.get('created_at')) if isinstance(saved, dict) else None
        if created is None:
            return None
        now = now or dt.datetime.now().astimezone()
        monday = (now - dt.timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
        if created >= monday:
            return None
        days = max(1, (now.date() - created.astimezone(now.tzinfo).date()).days)
        return {'file': WORKSPACE_PLAN_FILE, 'worked_out': created.astimezone(dt.timezone.utc).replace(microsecond=0)
                .isoformat().replace('+00:00', 'Z'), 'days_old': days, 'behind': True,
                'words': ('{} (in the workspace\'s folder) was worked out on {}, {} day{} ago, before this week began, so '
                          'it isn\'t this week\'s plan: read no next step from it. Rebuild it with workspace.py plan; '
                          'where a command may run only about three minutes add --max-seconds 100, and run the same '
                          'command again until it has asked every brand (it keeps the ones already answered).').format(
                              WORKSPACE_PLAN_FILE, plain_date(created.astimezone(now.tzinfo)), days,
                              '' if days == 1 else 's')}
    except Exception:
        return None


def workspace_side(root):
    """What a workspace adds to the top of this check's answer (Caiman 0.3.58, FLAGS F158), in the order it is said: the
    page the owner named to read first, the owner's rules for every brand, the work in flight, and the plan across the
    brands when it is older than this week (FLAGS P374). {} for a folder that is in no workspace, or whose workspace has
    none of them yet."""
    try:
        home = workspace_home(root)
        if home is None:
            return {}
        lines = workspace_rule_lines(home)
        out = {}
        first = read_first_page(home, lines)
        if first:
            out['read_first'] = first
        rules = [line for line, topic in lines if (topic or '').lower() != READ_FIRST_TOPIC]
        if rules:
            shown = [one_line(line, 400) for line in reversed(rules)][:WORKSPACE_RULES_SHOWN]     # where a file grows: newest first
            out['workspace_rules'] = {
                'file': WORKSPACE_RULES_FILE, 'lines': shown,
                'words': ('The owner\'s rules for every brand in this workspace ({}, in the workspace\'s folder), the '
                          'newest first: they hold in every brand\'s folder, and a brand\'s own rule (its CLIENT_RULES.md) '
                          'beats one of them for that brand. Work by them from the first step. A rule the owner says for '
                          'every brand is saved in that same reply with CLIENT_RULES.py set --workspace, from any '
                          'brand\'s folder.').format(WORKSPACE_RULES_FILE)}
            if len(rules) > len(shown):
                out['workspace_rules']['more'] = '{} more in {}: read the file.'.format(len(rules) - len(shown), WORKSPACE_RULES_FILE)
        flight = work_in_flight_of(home)
        try:
            here = Path(root).resolve()
            own = work_in_flight_of(here) if here != home and (here / WORK_IN_FLIGHT_FILE).is_file() else None
        except OSError:
            own = None
        if flight:
            out['work_in_flight'] = flight
        if own:
            # this folder's own page, from a run of this folder alone: said after the workspace's, never in its place
            out['work_in_flight_here'] = dict(own, words='This business folder has its own page of work in flight too ({}, '
                                              'in this folder), from a run of this folder alone. Read it after the '
                                              'workspace\'s.'.format(WORK_IN_FLIGHT_FILE))
        plan = workspace_plan_of(home)
        if plan:
            out['workspace_plan'] = plan
        return out
    except Exception:                               # the check always answers
        return {}


def roomy_temp_folder(argv=None, need=256 * 1024 * 1024):
    """Caiman 0.3.41 (FLAGS P110): when the default temporary folder has less than `need` bytes free (a cloud session on
    the member's computer whose small temporary volume 12 sessions filled, so a workbook save crashed), temporary files
    go to the business folder's .caiman/tmp, else the system's temporary folder, for this script and every program it
    runs (TMPDIR, TEMP and TMP). Nothing changes when the default has room. Never raises."""
    import os
    import shutil as _shutil
    import sys
    import tempfile as _tempfile
    from pathlib import Path
    try:
        if _shutil.disk_usage(_tempfile.gettempdir()).free >= need:
            return None
    except OSError:
        pass
    argv = list(sys.argv[1:] if argv is None else argv)
    roots = [argv[i + 1] for i, arg in enumerate(argv[:-1]) if arg in ('--project-root', '--workspace', '--root')]
    places = [Path(root).expanduser().resolve() / '.caiman' / 'tmp' for root in roots[:1]]
    places += [Path(os.environ.get('SystemRoot') or 'C:/Windows') / 'Temp' if os.name == 'nt' else Path('/tmp'), Path('/var/tmp')]
    for place in places:
        try:
            probe = place                 # the room is checked first, so no empty .caiman/tmp is left in the folder
            while not probe.exists() and probe.parent != probe:
                probe = probe.parent
            if _shutil.disk_usage(str(probe)).free >= need:
                place.mkdir(parents=True, exist_ok=True)
                for name in ('TMPDIR', 'TEMP', 'TMP'):
                    os.environ[name] = str(place)
                _tempfile.tempdir = str(place)
                return str(place)
        except OSError:
            continue
    return None


if __name__ == '__main__':
    roomy_temp_folder()
    raise SystemExit(main())
