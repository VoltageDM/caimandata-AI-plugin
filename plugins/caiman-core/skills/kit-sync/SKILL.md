---
name: kit-sync
description: "Installs or updates a member's Caiman kit (scripts, guides, and .claude/skills/) in their business folder while keeping all member work safe in _previous-kit/YYYY-MM-DD/. (Caiman 1.0.4)"
---

# Caiman Kit Sync

Install, repair, or upgrade a Caiman VIP or GLS+ folder via `scripts/kit_sync.py` (versions in `../caiman/references/kits.json` and `get_kit_download`). Member files never delete — replaced or retired kit files move to `_previous-kit/<date>/`.

## 1. Discover & Check Status First

If the current folder does not directly contain `CLIENT_RULES.md` or `RELEASE_MANIFEST.json`, inspect 1–3 directory levels under `.`, `$HOME/mnt/`, and `/sessions/*/mnt/` before reporting that no folder is attached:
```bash
python3 ../caiman/scripts/workspace.py find --workspace "<folder>"
python3 ../caiman/scripts/setup_check.py --project-root "<folder>" --connector ok|failed|not-connected --connector-brands "<slugs>" --no-write
```
- **Single brand found (1–3 levels down):** target that resolved `<business folder>` directly.
- **Multi-brand parent workspace (`CAIMAN WORKSPACE.json` or `>= 2` brand folders):** exempt from single-brand `CLIENT_RULES.md`-at-root stop; run workspace updates per brand.

```bash
python3 scripts/kit_sync.py status --folder "<business folder>"
```

## 2. Install or Upgrade

Before fetching a kit, use this session's download check. If untested, run `../caiman/scripts/setup_check.py` as above with `--check-download` where the kit runs. On a proxy refusal, follow [the download instructions](../caiman/references/setup-check.md). A local zip installs without network access. Report downloads still need a successful recheck in a new task.

- **Single folder:** fetch the kit via `get_kit_download` and run:
  ```bash
  python3 scripts/kit_sync.py install --folder "<business folder>" --zip "<downloaded kit.zip>" --max-seconds 60
  ```
  When `get_kit_download` supplies a SHA-256, include `--sha256 "<server checksum>"`. If verification fails, get a fresh download.
- **Multi-brand workspace** · Run `python3 ../caiman/scripts/workspace.py update-plan --workspace "<folder>"`, then `python3 ../caiman/scripts/workspace.py update --workspace "<folder>" --zip "<downloaded kit.zip>" --max-seconds 60`. Repeat `--zip` for each membership needed. Keep brands isolated.
- **Unfinished install** · A partial exit 1 or `refresh_pending` means the upgrade still has work to do. Check each affected brand for a prerequisite, complete it, then follow `resume_command` or repeat the same install. Check status again. Use recommendations only after the refresh finishes.
- **Upgrades:** `kit_sync.py` runs `RUNTIME_UPDATE.py` on VIP (preserving settings/schedules) and archives unchanged retired skills/guides to `_previous-kit/<date>/` while naming any member-edited files. After the Go list refresh, it rebuilds the existing local dashboard from saved data. Follow `dashboard_refresh.next_step` and `dashboard_refresh.resume_command` before using an unfinished page.

### Damaged local fact store

Only for `database_needs_attention`, offer a rebuild of the derived V6 database from saved reports. Get the member's approval first. Close Caiman and all other database users, pause sync, and work on the local computer with enough space for both a backup and a rebuild. Never run this through a connected-folder mount, on a hosted folder or as an automatic retry.

```bash
python3 scripts/kit_sync.py recover-fact-store --folder "<business folder>" --offline
```

On `rebuilt`, tell the member where the original files were saved and repeat the interrupted install. If the command stops, preserve the database, reports, journals and backup folders for review. Never remove a lock, delete a journal, or swap databases by hand.

## 3. Move Aside Unmanaged Copies (With Member Approval)

If `status` finds duplicate copies in `.claude/skills/` or `.agents/skills/`, ask first, then run:
```bash
python3 scripts/kit_sync.py move-aside --folder "<business folder>" --path ".claude/skills/<name>"
```

## 4. Guardrails

- Never tell members to manually upload `.skill` files in Claude settings — skills travel with the kit via `kit-sync`.
- Never delete files permanently; move replaced copies to `_previous-kit/<date>/`.
