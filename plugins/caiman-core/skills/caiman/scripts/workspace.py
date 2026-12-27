#!/usr/bin/env python3
"""Several brands under one folder, each in its own business folder with its own kit and Amazon account.

    python3 workspace.py find    --workspace "<folder>"                       the brands here: store, membership, kit
    python3 workspace.py status  --workspace "<folder>"                       today, brand by brand, and one page for all of them
    python3 workspace.py next    --workspace "<folder>" --session <name> [--brand <brand>] [--week]
                                                                             the next brand to work, held for this session, with its reads
    python3 workspace.py done    <brand> --workspace "<folder>" --session <name> [--note "..."]
    python3 workspace.py update  --workspace "<folder>" --zip <kit zip> [--zip <the other membership's>] [--max-seconds 60]

A brand's day is done when Caiman V2 built its package today on numbers through yesterday, ads and profit among them; nothing else keeps score, so a run that
stopped is carried on by asking for the next brand again. next holds a brand for the session for 45 minutes. Nothing here contacts
Amazon, and one brand's data never goes into another's. The answer is JSON."""
import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
import zipfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import setup_check as check  # noqa: E402

HOLD = '.caiman/working.json'
HOLD_MINUTES = 45
PAGES_A_DAY = 2          # rewritten a day across all the brands, the ones with the most profit in them
PAGE = 'Caiman All Brands.html'
# Pages earlier versions wrote here and nothing keeps up now.
OLD_PAGES = ('START HERE - all brands.md', 'WORKSPACE PLAN.md', 'WORKSPACE PLAN.json', 'WORK IN FLIGHT.md', 'WORKSPACE SUMMARY.md', 'WORKSPACE SUMMARY.html')
ROOT_NOTE = """<!-- CAIMAN WORKSPACE START: kept by Caiman. Your own notes go outside it. -->
# Caiman workspace

Each brand has its own folder, kit and Amazon account. Work inside the brand's folder; never mix two brands' data.
Use the Caiman plugin's caiman skill: its workspace guide has the steps for all brands at once.
<!-- CAIMAN WORKSPACE END -->"""


def day_of(value):
    try:
        moment = dt.datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return (moment.astimezone() if moment.tzinfo else moment).date()
    except ValueError:
        return None


def held_by(folder):
    """The session working this brand now, or None."""
    hold = check.record(check.json_of(folder / HOLD))
    try:
        age = dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(str(hold.get('at')))
    except (TypeError, ValueError):
        return None
    return hold.get('session') if age < dt.timedelta(minutes=HOLD_MINUTES) else None


def hold(folder, session):
    path = folder / HOLD
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'session': session, 'at': dt.datetime.now(dt.timezone.utc).isoformat()}) + '\n', encoding='utf-8')


def run(argv, folder, seconds):
    """(exit code, the JSON it printed or {}, its last words)."""
    try:
        done = subprocess.run([sys.executable, '-B'] + argv, cwd=str(folder), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=seconds)
    except (OSError, subprocess.TimeoutExpired) as error:
        return 1, {}, type(error).__name__
    text = done.stdout.decode('utf-8', 'replace')
    try:
        return done.returncode, check.record(json.loads(text)), ''
    except ValueError:
        return done.returncode, {}, check.words(done.stderr.decode('utf-8', 'replace') or text, 300)


def brands_of(root, wanted=None):
    folders, away = check.left_out(root, check.business_folders(root) or ([root] if check.is_business(root) else []))
    out = []
    for folder in folders:
        account, manifest = check.account_of(folder), check.record(check.json_of(folder / 'RELEASE_MANIFEST.json'))
        out.append({'name': check.brand_name(folder), 'folder': folder.relative_to(root).as_posix() or '.', 'path': folder, 'tier': check.tier_of(folder),
                    'brand_slug': account.get('brand_slug'), 'seller_id': account.get('seller_id'), 'kit': manifest.get('kit_number') or manifest.get('version')})
    if wanted:
        def key(text):
            return re.sub(r'[^a-z0-9]+', '', str(text or '').lower())
        hit = [brand for brand in out if key(wanted) in (key(brand['name']), key(brand['brand_slug']), key(brand['folder']))] or [
            brand for brand in out if key(wanted) and (key(wanted) in key(brand['folder']) or key(wanted) in key(brand['name']))]
        if len(hit) != 1:
            raise SystemExit(json.dumps({'status': 'error', 'error': "'{}' names {} brands here.".format(wanted, len(hit)), 'brands': [brand['name'] for brand in out]}))
        return hit, away
    return out, away


def today_of(folder):
    """Where this brand's day stands, from Caiman V2's own package."""
    package = check.record(check.json_of(folder / 'outputs' / 'v2' / 'decision_package.json'))
    if not package:
        return {'day': 'not_started', 'why': 'No Caiman V2 package here yet.'}
    through, pulse = check.record(package.get('data_provenance')), check.record(package.get('account_pulse'))
    days = [str(through.get(key))[:10] for key in ('campaign_end_day', 'traffic_end_day') if through.get(key)]
    yesterday = (dt.date.today() - dt.timedelta(days=1)).isoformat()
    built = day_of(package.get('generated_at'))
    done = built == dt.date.today() and bool(days) and max(days) >= yesterday and not (through.get('campaign_end_day') and pulse.get('ad_spend_7d') is None)          # blank: an ad report is still to come
    finished = package.get('finished_work') or []
    moves = [card for card in finished + (package.get('ads_decisions') or []) + (package.get('search_term_decisions') or []) if card.get('copy_command')]
    brand, sha = check.record(package.get('brand')), str(package.get('package_sha256') or '')
    return {'day': 'done' if done else 'to_do', 'built': built.isoformat() if built else None, 'numbers_through': max(days) if days else None,
            'sales_7d': pulse.get('sales_7d'), 'ad_spend_7d': pulse.get('ad_spend_7d'), 'net_7d': check.record(pulse.get('net_profit_dated')).get('net_profit'),
            'ready': len(moves), 'monitor_only': brand.get('ads_execution_mode') == 'monitor_only', 'package_sha256': sha,
            'top_moves': [{'what': check.words(' · '.join(str(card[key]) for key in ('title', 'campaign_name', 'search_term', 'summary_line', 'est_impact_label') if card.get(key)), 260),
                           'go': card['copy_command']} for card in moves[:3]],
            'next_pages': package.get('next_pages') or [], 'pages_done_today': sum(card.get('finished_on') == dt.date.today().isoformat() for card in finished),
            'data_gaps': [check.words(gap, 200) for gap in (pulse.get('data_gaps') or [])[:4]]}


def due_lines(folder):
    """The owner's dated to-dos that have come up: a CLIENT_RULES.md line with DUE <date>."""
    try:
        text = (folder / 'CLIENT_RULES.md').read_text(encoding='utf-8', errors='replace')
    except OSError:
        return []
    return [check.words(line.strip('- '), 240) for line in text.splitlines()
            for hit in [re.search(r'\bDUE (20\d\d-\d\d-\d\d)\b', line)] if hit and hit.group(1) <= dt.date.today().isoformat()]


def tidy_root(root):
    """An earlier version's workspace instructions and pages name steps that are gone: its marked section in CLAUDE.md is replaced
    and its pages move to workspace-runs/earlier pages/. The member's own text and files stay. Returns what changed."""
    path, done = root / 'CLAUDE.md', []
    try:
        text = path.read_text(encoding='utf-8') if path.is_file() else ''
        new = re.sub(r'<!--\s*CAIMAN[\s_-]*WORKSPACE[\s_-]*(?:START|BEGIN)\b.*?<!--\s*CAIMAN[\s_-]*WORKSPACE[\s_-]*END\b.*?-->', lambda _m: ROOT_NOTE, text, flags=re.I | re.S)
        if new != text:
            path.write_text(new, encoding='utf-8')
            done.append('CLAUDE.md')
    except OSError:
        pass
    for name in OLD_PAGES:
        old, kept = root / name, root / 'workspace-runs' / 'earlier pages' / name
        if old.is_file() and not old.is_symlink() and not kept.exists():
            try:
                kept.parent.mkdir(parents=True, exist_ok=True)
                os.replace(str(old), str(kept))
                done.append(name)
            except OSError:
                pass
    return done


def cmd_find(root, args):
    brands, away = brands_of(root)
    stores = {}
    for brand in brands:
        stores.setdefault(brand['brand_slug'], []).append(brand['name'])
    twice = {slug: names for slug, names in stores.items() if slug and len(names) > 1}
    return {'status': 'ok', 'brands': [{key: value for key, value in brand.items() if key != 'path'} for brand in brands],
            'left_out': [check.brand_name(folder) for folder in away],
            **({'one_store_in_two_folders': twice, 'next_step': 'Ask the member which folder is the live one; leave the other alone.'} if twice else {})}


def cmd_status(root, args):
    brands, _away = brands_of(root, args.brand)
    rows = []
    for brand in brands:
        rows.append(dict({key: brand[key] for key in ('name', 'folder', 'tier', 'kit')}, **today_of(brand['path']), working=held_by(brand['path']), due=due_lines(brand['path'])))
    packages = [brand['path'] / 'outputs' / 'v2' / 'decision_package.json' for brand in brands]
    engine = next((brand['path'] for brand in brands if (brand['path'] / 'caiman_v2' / '__main__.py').is_file()), None)
    page = None
    if engine is not None and not args.brand:
        code, _answer, said = run(['-m', 'caiman_v2', 'portfolio', '--out', str(root / PAGE)] + [str(path) for path in packages if path.is_file()], engine, 60)
        page = PAGE if code == 0 else said
    left = [row['name'] for row in rows if row['day'] != 'done']
    pages = sorted((dict(page, brand=row['name'], folder=row['folder']) for row in rows for page in row.pop('next_pages', None) or []), key=lambda page: -float(page.get('worth_week') or 0))
    pages = pages[:max(0, PAGES_A_DAY - sum(row.pop('pages_done_today', None) or 0 for row in rows))]
    tidied = tidy_root(root)
    return {**({'earlier_pages_put_aside': tidied} if tidied else {}), 'status': 'ok', 'date': dt.date.today().isoformat(), 'done': len(rows) - len(left), 'left': left, 'brands': rows, 'page': page, 'pages_to_finish': [] if left else pages,
            'next_step': 'python3 workspace.py next --workspace "{}" --session <a name for this session>'.format(check.shown_path(root)) if left else
                         'Finish these pages, each in its brand\'s folder (python3 -m caiman_v2 work next --brand-dir . --asin <asin>), build that brand again, then run status again.' if pages else
                         'Every brand is done for today. Give one brief across the brands: a row each, then what is ready as one numbered list, the most profit first, with each brand named.'}


def cmd_next(root, args):
    brands, _away = brands_of(root, args.brand)
    rows = [(brand, today_of(brand['path']), held_by(brand['path'])) for brand in brands]
    free = [row for row in rows if (row[1]['day'] != 'done' or args.brand or args.week) and row[2] in (None, args.session)]
    if not free:
        busy = {brand['name']: who for brand, day, who in rows if who and day['day'] != 'done'}
        return {'status': 'all_done' if not busy else 'others_working', 'working': busy, 'next_step': 'python3 workspace.py status --workspace "{}"'.format(check.shown_path(root))}
    brand, day, _who = sorted(free, key=lambda row: row[2] != args.session)[0]
    hold(brand['path'], args.session)
    reads, problem, how = {}, None, ''                 # the week's reads come on top of the day's
    for what in ('daily', 'weekly') if args.week else ('daily',):
        code, listed, said = run(['PULL_REPORTS.py', 'run', '--project-root', '.', '--what', what], brand['path'], 60)
        problem = problem or (listed.get('error') or said if code else None)
        reads.update((read['save_as'], read) for read in listed.get('would_call') or [])
        how = how or listed.get('next_step') or ''          # how to ask, poll and save is said in one place: PULL_REPORTS.py
    return {'status': 'work', 'brand': brand['name'], 'brand_slug': brand['brand_slug'], 'folder': check.shown_path(brand['path']), 'membership': brand['tier'], 'today': day,
            'due': due_lines(brand['path']), 'reads': None if problem else list(reads.values()), **({'reads_problem': problem} if problem else {}),
            'left_after_this': len([row for row in free if row[0] is not brand]),
            'next_step': 'cd into the folder and read its CLIENT_RULES.md.{} When nothing is due: python3 -m caiman_v2 run --brand-dir . --out-dir outputs/v2. Then: workspace.py done "{}" --workspace "{}" --session "{}".'.format(
                (' ' + (how.replace('--what daily', '--what daily and again with --what weekly') if args.week else how)) if how else '', brand['name'], check.shown_path(root), args.session)}


def cmd_done(root, args):
    (brand,), _away = brands_of(root, args.name)
    day, holder = today_of(brand['path']), held_by(brand['path'])
    if holder and holder != args.session:
        return {'status': 'refused', 'why': '{} is working {}.'.format(holder, brand['name'])}
    try:
        (brand['path'] / HOLD).write_text('{}\n', encoding='utf-8')
    except OSError:
        pass
    notes = root / 'workspace-runs' / '{}.md'.format(dt.date.today().isoformat())
    notes.parent.mkdir(exist_ok=True)
    with notes.open('a', encoding='utf-8') as handle:
        handle.write('- {} **{}** ({}): {}\n'.format(dt.datetime.now().strftime('%H:%M'), brand['name'], day['day'].replace('_', ' '), check.words(args.note or 'no note', 1200)))
    return {'status': 'ok' if day['day'] == 'done' else 'not_done', 'brand': brand['name'], 'today': day, 'notes': notes.relative_to(root).as_posix(),
            **({} if day['day'] == 'done' else {'why': "Its package isn't built today on numbers through yesterday, or its ad spend and profit are still blank (today's data_gaps say what is missing); the brand stays on the list."})}


def zip_tier(path):
    try:
        with zipfile.ZipFile(str(path)) as kit:
            name = next(item for item in kit.namelist() if item.rsplit('/', 1)[-1] == 'ENTITLEMENTS.json')
            return str(json.loads(kit.read(name).decode('utf-8-sig')).get('plan_tier') or '').replace('_', '-')
    except (OSError, StopIteration, ValueError, zipfile.BadZipFile):
        return None


def cmd_update(root, args):
    zips = {}
    for given in args.zip:
        path = check.given_path(given)
        tier = zip_tier(path)
        if tier not in check.TIERS:
            return {'status': 'error', 'error': "{} isn't a Caiman kit zip.".format(path.name)}
        zips[tier] = path
    if not zips:
        return {'status': 'error', 'error': 'Give the kit zip with --zip, one for each membership here.'}
    program, end, rows = check.PLUGIN / 'skills' / 'kit-sync' / 'scripts' / 'kit_sync.py', time.monotonic() + max(20, args.max_seconds), []
    for brand in brands_of(root, args.brand)[0]:
        row, kit = {'name': brand['name'], 'folder': brand['folder'], 'kit_before': brand['kit']}, zips.get(brand['tier'])
        left = end - time.monotonic()
        if kit is None:
            row.update(status='skipped', why='No zip for its membership ({}).'.format(brand['tier']))
        elif held_by(brand['path']):
            row.update(status='skipped', why='{} is working in it.'.format(held_by(brand['path'])))
        elif left < 8:
            row.update(status='waiting')
        else:
            code, answer, said = run([str(program), 'install', '--folder', str(brand['path']), '--zip', str(kit), '--max-seconds', str(int(left)), '--json'], brand['path'], left + 60)
            row.update(status='updated' if code == 0 else 'waiting' if answer.get('status') in ('partial', 'refresh_pending') else 'failed',
                       kit=check.record(check.json_of(brand['path'] / 'RELEASE_MANIFEST.json')).get('kit_number'), said=check.words(answer.get('message') or said, 300))
        rows.append(row)
    waiting = [row['name'] for row in rows if row['status'] == 'waiting']
    return {'status': 'partial' if waiting else 'failed' if any(row['status'] == 'failed' for row in rows) else 'ok', 'brands': rows, 'workspace_note': tidy_root(root),
            'next_step': 'Run the same command again: {} still to go.'.format(len(waiting)) if waiting else 'Run the setup check for the workspace.'}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('command', choices=('find', 'status', 'next', 'done', 'update'))
    parser.add_argument('name', nargs='?')
    parser.add_argument('--workspace', default='.')
    parser.add_argument('--session', default='this-session')
    parser.add_argument('--brand')
    parser.add_argument('--note')
    parser.add_argument('--week', action='store_true')
    parser.add_argument('--zip', action='append', default=[])
    parser.add_argument('--max-seconds', type=float, default=60)
    args = parser.parse_args(argv)
    if args.command == 'done' and not args.name:
        parser.error('done needs the brand')
    root = Path(os.path.realpath(str(check.given_path(args.workspace))))
    if not root.is_dir():
        answer = {'status': 'error', 'error': 'No such folder: {}'.format(root)}
    else:
        answer = {'find': cmd_find, 'status': cmd_status, 'next': cmd_next, 'done': cmd_done, 'update': cmd_update}[args.command](root, args)
    print(json.dumps(dict({'schema': 'caiman.workspace.v2'}, **answer), indent=2, ensure_ascii=False))
    return 0 if answer['status'] not in ('error', 'failed', 'refused', 'partial', 'not_done') else 1


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')          # on Windows it would stop at the first arrow
    sys.exit(main())
