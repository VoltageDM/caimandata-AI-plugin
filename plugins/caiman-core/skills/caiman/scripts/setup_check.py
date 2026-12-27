#!/usr/bin/env python3
"""Caiman's setup check: is this business folder ready to work, and what is the one next step if it isn't?

    python3 setup_check.py --project-root "<business folder>" --connector ok|failed|not-connected \\
        --connector-brands-json '<list_brands answer>' | --connector-brands "<slug>,<slug>" \\
        [--connector-error "<text>"] [--live-kit <release>] [--check-download] [--no-write] [--max-seconds 60]
    python3 setup_check.py --project-root "<business folder>" --link <brand_slug> --ads-profiles-json '<list_ads_profiles answer>'
    python3 setup_check.py --project-root "<business folder>" --flags-only

Call the connector's list_brands first and pass its answer. --live-kit is the release get_kit_download names. A folder that
holds several brands' folders is checked brand by brand. --link saves which Amazon account a new folder works on, in
.caiman/account.json. The answer is JSON; CAIMAN STATUS.md says the same for the member. Only --check-download uses the
network. Each kit carries this file as SETUP_CHECK.py."""
import argparse
import datetime as dt
import errno
import hashlib
import json
import os
import platform
import re
import sqlite3
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
PLUGIN = HERE.parent.parent.parent
IN_PLUGIN = (PLUGIN / '.claude-plugin' / 'plugin.json').is_file()
STATUS_FILE = 'CAIMAN STATUS.md'
OK, ATTENTION, PROBLEM = 'ok', 'attention', 'problem'
TIERS = {'vip': 'Caiman VIP', 'gls-plus': 'Caiman GLS+'}
SITE = 'tools.caimandata.ai'
DEPTH, MOST_FOLDERS = 3, 3000       # how far below the given folder the brands' folders are looked for
SKIP = re.compile(r'^(\.|__|_previous-kit|_archive|_retired|_?to_delete|node_modules$|workspace-runs$)|backup', re.I)
RELEASE = re.compile(r'\b(\d{4}-\d{2}-\d{2})-(vip|gls-plus)-v(\d+)\b')
SETTINGS = ('In Claude, open Settings, then Capabilities, then Create and edit files. Turn on "Use the internet while making files". '
            'Under Allowed websites, Manage, add ' + SITE + '. (Older versions call this Code execution and file creation, Allow '
            'network egress. On Team or Enterprise your organization owner does it.) Then start a new task with this folder and '
            'say "Check my Caiman setup".')
SIGN_IN = ('Three short steps in the Claude desktop app. 1. Settings: check the email is the one you use for Claude on the web. 2. '
           'Customize, then Connectors, then Caiman: click Connect and sign in with your caimandata.ai login, or switch it on. 3. '
           'Start a new task with your business folder and say "Check my Caiman setup".')
PLUGIN_UPDATE = ('On claude.ai or in the Claude app: Plugins, Add, Manage marketplaces, caimandata-AI-plugin, Check for updates. Then '
                 'start a new task.')


def json_of(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, UnicodeDecodeError):
        return None


def record(value):
    return value if isinstance(value, dict) else {}


def words(value, limit=300):
    text = ' '.join(str(value or '').split())
    return text if len(text) <= limit else text[:limit - 3] + '...'


def check(name, label, status, line, next_step='', member_next='', **details):
    return {'id': name, 'label': label, 'status': status, 'member_line': line, 'next_step': next_step or 'Nothing to do.',
            'member_next': member_next, 'details': details}


def given_path(value):
    return Path(os.path.abspath(os.path.expanduser(re.sub(r'^\$(HOME|\{HOME\})(?=/|$)', '~', value.strip()))))


def shown_path(value):
    """A Cowork session's own mount path means nothing in the next session, so it is said from $HOME."""
    return re.sub(r'/sessions/[^/\s]+/mnt/', '$HOME/mnt/', str(value))


# ---------------------------------------------------------------- the folder and its account

def tier_of(root):
    named = str(record(json_of(root / 'ENTITLEMENTS.json')).get('plan_tier') or record(json_of(root / 'RELEASE_MANIFEST.json')).get('kit') or '')
    named = named.lower().replace('_', '-').replace('+', '-plus')
    return named if named in TIERS else None


def account_of(root):
    """The store this folder works on: .caiman/account.json, else where an earlier kit kept its connector slug."""
    held = record(json_of(root / '.caiman' / 'account.json'))
    if held.get('brand_slug'):
        return held
    for place, keys in (('VIP Machine/state/connector_binding.json', ('connector_slug',)), ('VIP Machine/config/brand.json', ('brand', 'slug')),
                        ('.caiman/setup-inputs/brand.json', ('brand', 'slug'))):
        value = json_of(root / place)
        for key in keys:
            value = record(value).get(key)
        if isinstance(value, str) and value.strip():
            return {'brand_slug': value.strip(), 'brand_name': None}
    return {}


def is_business(folder):
    return (folder / '.caiman').is_dir() or (folder / 'CLIENT_RULES.md').is_file() or (folder / 'RELEASE_MANIFEST.json').is_file()


def business_folders(root):
    """The brands' folders under a folder that isn't one itself, up to three levels down."""
    if not root.is_dir() or (root / 'RELEASE_MANIFEST.json').is_file() or (root / 'ENTITLEMENTS.json').is_file():
        return []
    found, seen, todo = [], 0, [(root, 1)]
    while todo:
        folder, depth = todo.pop(0)
        try:
            children = sorted((Path(entry.path) for entry in os.scandir(str(folder)) if entry.is_dir(follow_symlinks=False)), key=lambda p: p.name.lower())
        except OSError:
            continue
        for child in children:
            seen += 1
            if seen > MOST_FOLDERS:
                return found
            if SKIP.search(child.name):
                continue
            if is_business(child):
                found.append(child)
            elif depth < DEPTH:
                todo.append((child, depth + 1))
    return found


def brand_name(folder):
    named = record(account_of(folder)).get('brand_name') or record(record(json_of(folder / 'VIP Machine' / 'config' / 'brand.json')).get('brand')).get('name')
    return named or (folder.parent.name if folder.name.lower() in ('caiman-business', 'business') else folder.name)


def left_out(root, folders):
    """(kept, left out): CAIMAN WORKSPACE.json's leave_out list, or a "Brands left out:" line in WORKSPACE RULES.md."""
    named = ' '.join(str(item) for item in record(json_of(root / 'CAIMAN WORKSPACE.json')).get('leave_out') or [])
    try:
        rules = (root / 'WORKSPACE RULES.md').read_text(encoding='utf-8', errors='replace')
    except OSError:
        rules = ''
    for line in re.findall(r'Brands left out:\**(.*)', rules, re.I):
        named += ' ' + re.split(r'\b(?:but )?(?:keep|include)\b', line, maxsplit=1, flags=re.I)[0]
    plain = re.sub(r'[^a-z0-9]+', '', named.lower())

    def out(folder):
        parts = [brand_name(folder)] + list(folder.relative_to(root).parts)
        keys = [re.sub(r'[^a-z0-9]+', '', re.sub(r'^voltage-', '', part.lower())) for part in parts]
        return any(len(key) > 3 and key not in ('caimanbusiness', 'business') and key in plain for key in keys)
    return [folder for folder in folders if not out(folder)], [folder for folder in folders if out(folder)]


def link(root, slug, answer, name=None):
    """Save which account this folder works on, from list_ads_profiles' answer for that store."""
    value = given_json(answer)
    rows = value if isinstance(value, list) else record(value).get('items') or record(value).get('profiles') or [value]
    profiles = [record(row.get('profile')) or row for row in rows if isinstance(row, dict)]
    profiles = [row for row in profiles if row.get('profile_id')]
    own = [row for row in profiles if row.get('matches_brand_seller_account') is True] or (profiles if len(profiles) == 1 else [])
    if not own:
        return {'status': 'needs_choice', 'why': "No Ads profile in this answer is marked as this store's. Ask the member which one it is.",
                'profiles': [{key: row.get(key) for key in ('profile_id', 'account_name', 'country_code', 'seller_id')} for row in profiles[:12]]}
    row, path = own[0], root / '.caiman' / 'account.json'
    before = record(json_of(path))
    if before.get('seller_id') and row.get('seller_id') and before['seller_id'] != row['seller_id']:
        return {'status': 'refused', 'why': 'This folder already works on seller {}; the profile is for seller {}. One folder, one seller account.'.format(
            before['seller_id'], row['seller_id'])}
    body = {'schema': 'caiman.account.v1', 'brand_slug': slug, 'brand_name': before.get('brand_name') or name or row.get('account_name'),
            'seller_id': row.get('seller_id') or row.get('account_id'), 'ads_profile_id': str(row['profile_id']),
            'marketplace_id': row.get('marketplace_id'), 'currency': row.get('currency_code'), 'time_zone': row.get('timezone'),
            'names': sorted({slug} | {before.get('brand_slug') or slug} | set(before.get('names') or [])),
            'from': 'list_ads_profiles', 'saved_on': dt.date.today().isoformat()}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(body, indent=2, ensure_ascii=False, sort_keys=True) + '\n', encoding='utf-8')
    return {'status': 'linked', 'account': body, 'file': '.caiman/account.json'}


# ---------------------------------------------------------------- the checks

def check_folder(root, no_write):
    if not root.is_dir():
        return check('business_folder', 'Business folder', PROBLEM, "Claude can't find your business folder at {}.".format(shown_path(root)),
                     "Ask the member which folder it is; don't guess. For a new business, make one with their OK.",
                     'Tell Claude which folder is your business folder.')
    if not no_write:
        try:
            with open(str(root / STATUS_FILE), 'ab'):       # written in full at the end; nothing here needs a delete
                pass
        except OSError as error:
            return check('business_folder', 'Business folder', PROBLEM, "Claude can't save files in your business folder.",
                         'Writing failed ({}). Ask for access to the folder again.'.format(words(error)),
                         'Give Claude access to save files in your folder when the app asks.')
    return check('business_folder', 'Business folder', OK, 'Claude can open and save in your business folder.')


def check_kit(root, tier, plugin, lives, seconds, connected=True):
    """kit-sync's own status, then the release members get now."""
    program = PLUGIN / 'skills' / 'kit-sync' / 'scripts' / 'kit_sync.py' if IN_PLUGIN else HERE / 'Install tools' / 'install_kit.py'
    manifest = record(json_of(root / 'RELEASE_MANIFEST.json'))
    number, core, state, said = manifest.get('kit_number') or manifest.get('version'), manifest.get('core_version'), None, ''
    number = int(re.sub(r'\D', '', str(number))) if re.search(r'\d', str(number or '')) else None
    try:
        with open(str(root / 'RELEASE_MANIFEST.json'), 'rb') as handle:
            handle.read(1)
    except OSError as error:
        if error.errno == errno.EDEADLK:
            return check('kit', 'Kit', PROBLEM, "Your kit's files are online-only in a cloud folder, so Claude can't read them here.",
                         "Don't reinstall the kit: the folder has to be available offline first (errno 35).",
                         'Make your business folder available offline (in Dropbox, right-click it and choose Make available offline), let it '
                         'finish, then ask Claude to check again.', kit_status='online_only', tier=tier)
    if program.is_file():
        try:
            run = subprocess.run([sys.executable, '-B', str(program), 'status', '--folder', str(root), '--json'], cwd=str(root),
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=max(5, seconds))
            answer = record(json.loads(run.stdout.decode('utf-8', 'replace')))
            state, said = answer.get('status'), words(answer.get('message'))
            if answer.get('refresh_pending') or record(answer.get('installed')).get('refresh_pending'):
                state = 'refresh_pending'
        except (OSError, ValueError, subprocess.TimeoutExpired) as error:
            said = 'kit-sync status: ' + words(type(error).__name__)
    if state is None:
        state = 'missing' if not manifest else 'current' if core and core == plugin else 'older' if core and plugin else 'unknown'
    facts = {'tier': tier, 'kit_version': number, 'kit_core_version': core, 'plugin_version': plugin, 'kit_status': state, 'kit_sync': said}
    name = '{} kit{}'.format(TIERS.get(tier, 'Caiman'), ' ({})'.format(number) if number else '')
    live = lives.get(tier) or (next(iter(lives.values())) if not tier and len(lives) == 1 else None)
    if live and number is not None and live[1] > number and state != 'missing':
        facts['kit_status'] = 'update_due'
        facts['live_kit'] = live[0]
        return check('kit', 'Kit', ATTENTION, 'A newer kit is out ({}; this folder has {}). Claude updates it and keeps everything you made.'.format(live[1], number),
                     'Update it now with kit-sync, before other work. In a scheduled run only say it is due.', 'Claude updates the kit now.', **facts)
    if live:
        facts['live_kit'] = live[0]
    if state == 'missing':
        return check('kit', 'Kit', PROBLEM if connected else ATTENTION, "There's no Caiman kit in this folder yet.", 'Install it with kit-sync.',
                     'Claude installs the kit{}. It never touches your own files.'.format('' if connected else " once it's connected to Caiman"), **facts)
    if state == 'current':
        return check('kit', 'Kit', OK, 'Your {} is up to date.'.format(name), **facts)
    if state == 'newer':
        return check('kit', 'Kit', ATTENTION, 'Your {} is newer than the Caiman plugin in Claude. Work can go on.'.format(name),
                     'Tell the member to update the plugin.', PLUGIN_UPDATE, **facts)
    if state == 'other-tier':
        return check('kit', 'Kit', ATTENTION, "This folder has the {}, which isn't your membership's.".format(name),
                     "With the member's OK, install the right one with kit-sync --switch-tier.", 'Tell Claude to switch the kit. Your files stay.', **facts)
    if state in ('old-files', 'rules-older', 'claude-md-older'):
        return check('kit', 'Kit', ATTENTION, 'Files from an earlier Caiman kit are still in your folder. Claude puts them aside and keeps everything you made.',
                     'Run kit-sync tidy ({}): python3 "{}" tidy --folder "{}". It needs no download.'.format(state, shown_path(program), shown_path(root)),
                     'Claude tidies the folder now.', **facts)
    return check('kit', 'Kit', ATTENTION, 'Your {} needs an update. Claude does it and keeps everything you made.'.format(name),
                 'Run kit-sync install ({}).'.format(state if state != 'unknown' else 'its version could not be compared: ' + said),
                 'Claude updates the kit now.', **facts)


def check_plugin(tier, plugin, lives):
    """A live kit past the one this plugin goes with means a newer plugin is out."""
    if not IN_PLUGIN or not lives.get(tier):
        return None
    goes_with = record(record(json_of(HERE.parent / 'references' / 'kits.json')).get('kits')).get(tier)
    if not isinstance(goes_with, int) or lives[tier][1] <= goes_with:
        return None
    return check('plugin', 'Caiman plugin', ATTENTION, 'A newer Caiman plugin is out (you have {}).'.format(plugin), 'Tell the member once.', PLUGIN_UPDATE, plugin_status='behind')


def check_connector(args, root, tier, account):
    label = 'Caiman connector'
    if args.connector == 'not-connected':
        return check('connector', label, PROBLEM, "Claude isn't connected to Caiman in this task, so it can't read your Amazon account.",
                     "Search your tools for list_brands first: the app may load them only when asked. If they aren't there, ask for these steps one at a "
                     'time and nothing else: no kit zip, no network setting, no Terminal, no reinstall.', SIGN_IN)
    if args.connector == 'failed':
        return check('connector', label, PROBLEM, "The Caiman connector didn't answer just now.",
                     'list_brands failed: {}. Try it again shortly.'.format(words(args.connector_error) or 'no error text'), 'Claude tries again and tells you if anything needs you.')
    brands = args.brands
    slugs = [brand['slug'] for brand in brands]
    if not slugs:
        return check('connector', label, PROBLEM, 'The Caiman connector works, but no Amazon account is connected to it yet.',
                     'The member connects it in their Caiman account; then call list_brands again.',
                     'Connect {} in your Caiman account.'.format('Seller Central and Amazon Ads' if tier != 'gls-plus' else 'Amazon Ads'), brands=[])
    slug = account.get('brand_slug')
    if not slug:
        return check('connector', label, ATTENTION, "The Caiman connector works. This folder isn't linked to a store yet.",
                     'Pick the store{}, call list_ads_profiles for it, then run this check with --link <slug> --ads-profiles-json <the answer>.'.format(
                         ' (' + slugs[0] + ')' if len(slugs) == 1 else ' with the member: ' + ', '.join(slugs[:20])),
                     '' if len(slugs) == 1 else 'Tell Claude which store this folder is for.', brands=slugs)
    brand = next((item for item in brands if item['slug'] == slug), None)
    if brand is None:
        own = re.sub(r'\W+', '', brand_name(root).lower())
        same = [item['slug'] for item in brands if own and re.sub(r'\W+', '', str(item.get('name') or '').lower()) == own]
        return check('connector', label, PROBLEM, "The Caiman connector works, but it doesn't show this folder's store.",
                     "This folder works on '{}'; list_brands shows {}. {}Don't pull another store's data into it.".format(
                         slug, ', '.join(slugs[:20]), "'{}' has the same name: call list_ads_profiles for it and run --link; it is refused if the seller "
                         'account differs. '.format(same[0]) if len(same) == 1 else ''),
                     'Claude finds out what changed, for example a store that was connected again.', brands=slugs, saved_slug=slug)
    if brand.get('reconnect') and tier != 'gls-plus':          # GLS+ has no Seller Central connection to renew
        place = brand.get('reconnect_url') or 'caimandata.ai, Get Caiman, step 2'
        return check('reconnect', 'Seller Central', PROBLEM, 'Seller Central needs to be reconnected for this store.',
                     'Ask for the click in this reply. It clears once list_brands shows it done.',
                     'Click Reconnect Seller Central on the row of this store ({}). Don\'t use Add another store: that makes a second one.'.format(place), brand_slug=slug)
    off = [name for key, name in (('sp_api_authorized', 'Seller Central'), ('ads_authorized', 'Amazon Ads'))
           if brand.get(key) is False and (tier != 'gls-plus' or key == 'ads_authorized')]
    if off:
        return check('connector', label, PROBLEM if 'Seller Central' in off or tier == 'gls-plus' else ATTENTION,
                     "{} {} connected for this store yet.".format(' and '.join(off), "isn't" if len(off) == 1 else "aren't"),
                     'Only the member can connect it; Amazon takes about a day. Carry on with what the other connection and the saved files allow.',
                     'Connect {} in your Caiman account. It works about a day later.'.format(' and '.join(off)), brand_slug=slug, not_connected=off)
    return check('connector', label, OK, 'The Caiman connector works and shows this store.', brand_slug=slug)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_named):
        return None


def test_download(seconds):
    """(ok | blocked | down | unknown, what was said): one request to the site's front page, no link, no data."""
    try:
        with urllib.request.build_opener(NoRedirect).open('https://' + SITE + '/', timeout=max(3, min(8, seconds))) as answer:
            code = answer.status
    except urllib.error.HTTPError as error:
        code = error.code
    except Exception as error:      # a refused CONNECT comes back in several shapes
        return ('blocked', 'the proxy refused the connection (403)') if '403' in str(error) else ('unknown', type(error).__name__)
    return ('down', 'HTTP {}'.format(code)) if code >= 500 else ('ok', '')


def check_download(state, said):
    if state in (None, 'ok'):
        return None
    if state == 'blocked':
        return check('download_site', 'Downloads', PROBLEM, "Claude can't download from Caiman's site here, so kits and new reports wait. Amazon itself is connected separately.",
                     'Give the member this one step first and keep working from saved files. {}'.format(said), SETTINGS)
    return check('download_site', 'Downloads', ATTENTION, "Caiman's download site didn't answer just now. Nothing on your side needs changing.",
                 'Try again later in this session ({}). Never ask for a network setting over this.'.format(said), '')


def check_data(root, zone_note=''):
    """What the folder holds: how far its numbers go and when Caiman V2 last ran."""
    package, store, through = record(json_of(root / 'outputs' / 'v2' / 'decision_package.json')), root / '.caiman' / 'v6' / 'fact_store.sqlite', {}
    if store.is_file():
        try:
            conn = sqlite3.connect(store.resolve().as_uri() + '?mode=ro', uri=True, timeout=3.0)
            try:
                for name, sql in (('ads', 'SELECT MAX(day) FROM ads_campaign_daily'), ('orders', 'SELECT MAX(order_date_pacific) FROM daily_orders_lines'),
                                  ('traffic', "SELECT MAX(day) FROM daily_sales_traffic WHERE child_asin = '__ACCOUNT__' AND sessions > 0")):
                    through[name] = conn.execute(sql).fetchone()[0]
            finally:
                conn.close()
        except sqlite3.Error as error:
            through = {'error': words(error)}
    if not package:
        started = any(through.get(name) for name in ('ads', 'orders', 'traffic'))
        return check('deep_seed', 'Your numbers', ATTENTION, 'The first setup (Deep Seed) {}.'.format("isn't finished" if started else "hasn't been done yet"),
                     'Do Deep Seed (caiman_v2/CLAUDE_V2_PLAYBOOK.md).', 'Say "Run Deep Seed" and Claude gathers your history and builds your first dashboard.', data_through=through)
    days = sorted(day for day in (through.get('ads'), through.get('orders'), through.get('traffic')) if day)
    line = 'Your dashboard was built {}{}.'.format(plain_day(package.get('generated_at')), ', with numbers through {}'.format(plain_day(days[0])) if days else '')
    return check('deep_seed', 'Your numbers', OK, line, data_through=through, package_built_at=package.get('generated_at'), as_of=package.get('as_of_date'))


def check_old_skills(root, plugin):
    """Copies of the kit's skills Claude can load from outside this folder: old instructions beside the current ones."""
    names = {path.parent.name for path in (root / '.claude' / 'skills').glob('*/SKILL.md')} | {'vip-machine'}
    home, found = Path(os.environ.get('CLAUDE_CONFIG_DIR') or Path.home() / '.claude') / 'skills', []
    for folder in [home, Path('/mnt/skills/user'), Path('/mnt/skills/private'), Path('/mnt/skills/organization')] + sorted((home / 'synced').glob('*')):
        for path in sorted(folder.glob('*/SKILL.md')) if folder.is_dir() else ():
            if path.parent.name in names:
                try:
                    said = re.search(r'\(Caiman (\d+)\.(\d+)\.(\d+)\)', path.read_text(encoding='utf-8', errors='replace')[:4000])
                except OSError:
                    continue
                now = re.match(r'(\d+)\.(\d+)\.(\d+)', plugin or '')
                if not (said and now and tuple(map(int, said.groups())) >= tuple(map(int, now.groups()))):
                    found.append(path.parent.name)
    if not found:
        return None
    return check('old_skills', 'Old skill copies', ATTENTION, 'Claude also loads old copies of Caiman skills from your account: {}.'.format(', '.join(sorted(set(found)))),
                 "Use this folder's .claude/skills/<name>/SKILL.md, not those. Say once how to delete them.",
                 'In Claude: Customize, Skills, open each of these, Delete. The current ones come with your kit.')


# ---------------------------------------------------------------- flags the member said to send, and the kit report

def hidden(text, limit):
    """A flag's words made safe to leave the folder: links cut to their site, the home folder to ~; tokens, emails and order numbers hidden."""
    text = re.sub(r'(?i)\b(https?://)(?:[^\s/@]+@)?([^\s/?#]+)\S*', r'\1\2/...', ' '.join(str(text or '').split()))
    text = re.sub(r'(?i)(?<![\w@/.:-])((?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,})(?::\d+)?[/?#]\S*', r'\1/...', text)
    text = re.sub(r'(?i)(?:[a-z]:)?[\\/](?:users|home)[\\/][^\\/\s"\']+', '~', text)
    text = re.sub(r'(?i)\b(bearer|basic)\s+[^\s",;()\[\]]+', r'\1 [hidden]', text)
    text = re.sub(r'(?i)([\w-]*(?:token|authorization|api[_-]?key|access[_-]?key|private[_-]?key|secret|password|passwd|credential|signature)[\w-]*)(\s*[:=]\s*)("?)[^\s",;&()\[\]]+',
                  r'\1\2\3[hidden]', text)
    text = re.sub(r'\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b', '[email hidden]', text)
    text = re.sub(r'\b\d{3}-\d{7}-\d{7}\b', '[order ID hidden]', text)
    text = re.sub(r'[A-Za-z0-9+_=-]{40,}', '[hidden]', text)
    return text if len(text) <= limit else text[:limit - 3].rstrip() + '...'


def flags_to_send(root, plugin, tier, kit, folder_id, store, status):
    """outputs/flags.md's lines ending [to send] as report_flags calls, problems and rules before ideas, the newest first.

    A line reads: - 2026-10-27 (problem) Short title: what happened (where: <script or guide>) (on: Caiman 1.1.0, kit 121) [to send]"""
    path, flags = root / 'outputs' / 'flags.md', []
    try:
        lines = path.read_text(encoding='utf-8', errors='replace').splitlines() if path.is_file() else []
    except OSError:
        lines = []
    system = {'Darwin': 'macOS ' + (platform.mac_ver()[0] or '')}.get(platform.system(), platform.system() + ' ' + platform.release())
    for number, line in enumerate(lines, 1):
        hit = re.match(r'^\s*[-*+]\s+(\S.*?)\s*\[to send\]\s*$', line, re.I)
        if not hit:
            continue
        text = hit.group(1)
        day, kind = re.search(r'\b(\d{4}-\d{2}-\d{2})\b', text[:40]), re.search(r'\((rule|problem|idea)\)', text[:60], re.I)
        where, on = re.search(r'\(where:\s*((?:[^()]|\([^()]*\))*?)\s*\)', text, re.I), re.search(r'\(on:([^()]*)\)', text, re.I)
        version = re.search(r'(\d+\.\d+\.\d+)', on.group(1)) if on else None
        raised = re.search(r'\bkit\s*v?(\d{1,3})\b(?![-/.]\d)', on.group(1), re.I) if on else None
        rest = re.sub(r'\((?:on|where):(?:[^()]|\([^()]*\))*\)', ' ', text, flags=re.I)
        rest = re.sub(r'^\s*(?:\d{4}-\d{2}-\d{2}|\((?:rule|problem|idea)\)|[\s,.;:])+', '', rest, flags=re.I)
        body = {'kind': kind.group(1).lower() if kind else 'rule', 'summary': hidden(re.sub(r'\*\*|`', '', rest.split(': ')[0]) or rest, 200),
                'details': hidden(re.sub(r'\(on:[^()]*\)', '', text, flags=re.I), 4000), 'where': hidden(where.group(1), 200) if where else None,
                'flagged_on': day.group(1) if day else None, 'plugin_version': version.group(1) if version else None if on else plugin,
                'kit_version': int(raised.group(1)) if raised else None if on else kit, 'kit_tier': tier, 'folder_id': folder_id, 'store_id': store,
                'context': 'setup check ' + status, 'runtime': words('{}; Python {}'.format(system.strip(), platform.python_version()), 64),
                'client_ref': hashlib.sha256('\n'.join((folder_id or '', text)).encode('utf-8')).hexdigest()[:32]}
        flags.append((body['kind'] == 'idea', -int((body['flagged_on'] or '0').replace('-', '')), number, {key: value for key, value in body.items() if value is not None}))
    flags.sort(key=lambda item: item[:3])
    return [{'file': 'outputs/flags.md', 'line': item[2], 'flag': item[3]} for item in flags]


def folder_id_of(root):
    found = re.search(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', json.dumps(json_of(root / '.caiman' / 'workspace-id.json') or {}))
    return found.group(0) if found else None


def next_step_kind(checks):
    """The kind of step this folder waits for, in record_kit_state's words."""
    kinds = {'kit': 'kit_update', 'plugin': 'plugin_update', 'reconnect': 'connect_seller_central', 'deep_seed': 'deep_seed'}
    for item in sorted((item for item in checks if item['status'] != OK), key=lambda item: item['status'] != PROBLEM):
        if item['id'] == 'connector' and item['details'].get('not_connected'):
            return 'connect_seller_central' if 'Seller Central' in item['details']['not_connected'] else 'connect_ads'
        return 'plugin_update' if item['details'].get('kit_status') == 'newer' else kinds.get(item['id'], 'other')
    return 'none'


# ---------------------------------------------------------------- the answer

def plain_day(value):
    try:
        text = str(value)
        moment = dt.datetime.fromisoformat(text.replace('Z', '+00:00'))
        moment = moment.astimezone() if len(text) > 10 and moment.tzinfo else moment
        return '{} {}, {}'.format(moment.strftime('%b'), moment.day, moment.year)
    except ValueError:
        return str(value)


def headline(checks):
    wrong = [item for item in checks if item['status'] == PROBLEM] or [item for item in checks if item['status'] == ATTENTION]
    return ' '.join(item['member_line'] for item in wrong[:2]) if wrong else "Everything's working."


def overall(checks):
    states = {item['status'] for item in checks}
    return PROBLEM if PROBLEM in states else ATTENTION if ATTENTION in states else OK


def status_page(title, line, rows):
    now = dt.datetime.now().astimezone()
    marks = {OK: 'OK', ATTENTION: 'To do', PROBLEM: 'Needs you'}
    out = ['# ' + title, '', '**{}**'.format(line), '', 'Checked {}, {} {}.'.format(plain_day(now.isoformat()), now.strftime('%I:%M %p').lstrip('0'), now.tzname() or ''), '']
    for item in rows:
        out.append('- **{}** ({}): {}{}'.format(item['label'], marks[item['status']], item['member_line'], ' ' + item['member_next'] if item['member_next'] else ''))
    return '\n'.join(out + ['', 'Claude runs this check at the start of a session and updates this page.', ''])


def check_brand(root, args, alone=True):
    plugin, tier, account = args.plugin, tier_of(root), account_of(root) if root.is_dir() else {}
    checks = [check_folder(root, args.no_write)]
    if checks[0]['status'] == OK:
        connected = args.connector != 'not-connected'           # when it isn't, the sign-in comes first and alone
        kit = check_kit(root, tier, plugin, args.lives, args.seconds, connected)
        tier = tier or next(iter(args.lives), None)
        connector = check_connector(args, root, tier, account)
        checks += [kit, check_plugin(tier, plugin, args.lives), connector, check_download(*args.download)] if connected else [connector, kit]
        checks += [check_data(root), check_old_skills(root, plugin) if alone else None]
    else:
        checks.append(check_connector(args, root, tier, account))
    checks = [item for item in checks if item]
    status, line = overall(checks), headline(checks)
    kit = next((item for item in checks if item['id'] == 'kit'), {'details': {}})['details']
    seeded = next((item for item in checks if item['id'] == 'deep_seed'), None)
    folder_id = folder_id_of(root)
    entry = {'kit_tier': tier, 'kit_version': kit.get('kit_version'), 'live_kit_release': kit.get('live_kit'),
             'kit_status': str(kit.get('kit_status') or 'missing').replace(' ', '-'), 'setup_status': status, 'folder_id': folder_id,
             'deep_seed': None if seeded is None else 'done' if seeded['status'] == OK else 'not_finished', 'store_id': account.get('brand_slug'), 'next_step': next_step_kind(checks)}
    if checks[0]['status'] == OK and not args.no_write:
        try:
            (root / STATUS_FILE).write_text(status_page('Caiman status', line, checks), encoding='utf-8')
        except OSError:
            pass
    return {'name': brand_name(root), 'project_root': shown_path(root), 'status': status, 'headline': line, 'tier': tier, 'kit_version': kit.get('kit_version'),
            'brand_slug': account.get('brand_slug'), 'checks': checks,
            '_kit': {key: value for key, value in entry.items() if value is not None or key in ('kit_tier', 'kit_version', 'live_kit_release')},
            '_flags': flags_to_send(root, plugin, tier, kit.get('kit_version'), folder_id, account.get('brand_slug'), status) if root.is_dir() else []}


def finish(answer, brands, plugin):
    """The two reports only Claude can make: this folder's kit state, and the flags the member said go to."""
    answer['kit_report'] = {'tool': 'record_kit_state', 'arguments': {'plugin_version': plugin, 'folders': [brand.pop('_kit') for brand in brands][:50]},
                            'then': 'Call it once if the connector lists it. It carries version numbers only.'}
    flags = [dict(item, folder=brand['project_root']) for brand in brands for item in brand.pop('_flags')][:20]
    if flags:
        answer['flag_reports'] = {'tool': 'report_flags', 'arguments': {'flags': [item.pop('flag') for item in flags]}, 'lines': flags,
                                  'then': 'The member already said go. Make this one call, then change each sent line\'s [to send] to [sent <today>]. '
                                          'A flag refused daily_cap stays [to send] for tomorrow; one refused for what it holds gets [not sent: <why>].'}
    return answer


def given_json(value):
    text = (value or '').strip()
    if text.startswith('@'):
        text = given_path(text[1:]).read_text(encoding='utf-8-sig')
    starts = [at for at in (text.find('['), text.find('{')) if at >= 0]
    return json.JSONDecoder().raw_decode(text[min(starts):])[0] if starts else json.loads(text)


def listed_brands(args):
    """list_brands' answer as [{slug, name, sp_api_authorized, ads_authorized, reconnect, reconnect_url}]."""
    rows = []
    if args.connector_brands_json:
        value = given_json(args.connector_brands_json)
        rows = value if isinstance(value, list) else record(value).get('items') or record(value).get('brands') or []
    out = [{'slug': row.get('slug') or row.get('brand_slug'), 'name': row.get('display_name') or row.get('name'), 'sp_api_authorized': row.get('sp_api_authorized'),
            'ads_authorized': row.get('ads_authorized'), 'reconnect': row.get('seller_reconnect_needed') is True,
            'reconnect_url': row.get('reconnect_url') if re.match(r'https://([a-z0-9-]+\.)*caimandata\.ai(/|$)', str(row.get('reconnect_url') or '')) else None}
           for row in rows if isinstance(row, dict) and (row.get('slug') or row.get('brand_slug'))]
    have = {row['slug'] for row in out}
    return out + [{'slug': slug, 'name': None} for slug in re.split(r'[\s,]+', args.connector_brands or '') if slug and slug not in have]


def parse(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False)
    parser.add_argument('--project-root', '--folder', dest='project_root', required=True)
    parser.add_argument('--connector', choices=('ok', 'failed', 'not-connected'))
    for name in ('--connector-brands', '--connector-brands-json', '--connector-error', '--plugin-version', '--download-error', '--link', '--ads-profiles-json'):
        parser.add_argument(name)
    parser.add_argument('--live-kit', action='append', default=[])
    parser.add_argument('--download-site', choices=('ok', 'blocked', 'down'))
    parser.add_argument('--max-seconds', type=float, default=60)
    for name in ('--check-download', '--no-write', '--flags-only'):
        parser.add_argument(name, action='store_true')
    args, _older = parser.parse_known_args(argv)
    if not args.connector and not args.flags_only and not args.link:
        parser.error('--connector is needed: ok, failed, or not-connected when no Caiman tools are listed.')
    if args.connector == 'ok' and args.connector_brands is None and args.connector_brands_json is None:
        parser.error('--connector ok needs --connector-brands-json (list_brands\' answer) or --connector-brands "<slugs>".')
    try:
        args.brands = listed_brands(args)
    except (OSError, ValueError) as error:
        parser.error("--connector-brands-json can't be read: {}".format(error))
    args.plugin = args.plugin_version or (record(json_of(PLUGIN / '.claude-plugin' / 'plugin.json')).get('version') if IN_PLUGIN else None)
    args.lives = {hit.group(2): (hit.group(0), int(hit.group(3))) for text in args.live_kit for hit in [RELEASE.search(text)] if hit}
    args.seconds = args.max_seconds if args.max_seconds > 0 else 60
    args.download = (args.download_site, words(args.download_error))
    return args


def main(argv=None):
    args = parse(argv)
    root = given_path(args.project_root)
    if args.link:
        try:
            answer = link(root, args.link.strip(), args.ads_profiles_json, next((row['name'] for row in args.brands if row['slug'] == args.link.strip()), None))
        except (OSError, ValueError) as error:
            answer = {'status': 'error', 'why': "--ads-profiles-json can't be read: {}".format(words(error))}
        print(json.dumps(answer, indent=2, ensure_ascii=False))
        return 0 if answer['status'] == 'linked' else 2
    folders, away = left_out(root, business_folders(root))
    if args.flags_only:
        brands = [{'project_root': shown_path(folder), '_kit': {}, '_flags': flags_to_send(
            folder, args.plugin, tier_of(folder), record(json_of(folder / 'RELEASE_MANIFEST.json')).get('kit_number'), folder_id_of(folder),
            account_of(folder).get('brand_slug'), 'not run')} for folder in folders or [root]]
        print(json.dumps({'flag_reports': finish({}, brands, args.plugin).get('flag_reports')}, indent=2, ensure_ascii=False))
        return 0
    if args.check_download:
        args.download = test_download(args.seconds)
    if len(folders) < 2 and not (root / 'CAIMAN WORKSPACE.json').is_file():
        answer = check_brand(folders[0] if folders else root, args)
        brands = [answer]
    else:
        args.seconds = max(5, args.seconds / max(1, len(folders)))
        brands = [check_brand(folder, args, alone=False) for folder in folders]
        waiting = [brand for brand in brands if brand['status'] != OK]
        shared = check_old_skills(folders[0], args.plugin) if folders else None
        alike = {}
        for brand in waiting:
            alike.setdefault(brand['headline'], []).append(brand['name'])
        line = "Everything's working for all {} brands.".format(len(brands)) if not waiting else '{} of {} brands need something. {}'.format(
            len(waiting), len(brands), ' '.join('{}: {}'.format(', '.join(names), said) for said, names in alike.items()))
        answer = {'status': overall(brands + ([shared] if shared else [])), 'headline': line, 'workspace': shown_path(root), 'brands': brands,
                  'left_out': [brand_name(folder) for folder in away], 'checks': [shared] if shared else []}
        if not args.no_write and brands:
            rows = [{'label': brand['name'], 'status': brand['status'], 'member_line': brand['headline'], 'member_next': ''} for brand in brands] + ([shared] if shared else [])
            try:
                (root / STATUS_FILE).write_text(status_page('Caiman status: all brands', line, rows), encoding='utf-8')
            except OSError:
                pass
    answer = finish(answer, brands, args.plugin)
    kit = next((brand.get('kit_version') for brand in brands if brand.get('kit_version')), None)
    answer.update(schema='caiman.setup-check.v2', plugin_version=args.plugin, flag_line_part='(on: Caiman {}, kit {})'.format(args.plugin or '?', kit or '?'),
                  what_wins='What this folder says wins over anything remembered from another chat. Versions, rules and status are read from the folder.',
                  next_step=next((item['next_step'] for wanted in ((PROBLEM, None), (ATTENTION, 'kit'), (ATTENTION, 'connector')) for brand in brands
                                  for item in brand['checks'] if item['status'] == wanted[0] and wanted[1] in (None, item['id'])),
                                 "Open with the headline. Then run the folder's CLIENT_START.py with the member's request."))
    print(json.dumps(answer, indent=2, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')          # on Windows it would stop at the first arrow
    sys.exit(main())
