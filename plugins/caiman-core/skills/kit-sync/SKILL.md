---
name: kit-sync
description: "Installs or updates a member's Caiman kit (scripts, guides, and .claude/skills/) in their business folder while keeping all member work safe in _previous-kit/YYYY-MM-DD/. (Caiman 0.5.9)"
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

- **Single folder:** fetch the kit via `get_kit_download` and run:
  ```bash
  python3 scripts/kit_sync.py install --folder "<business folder>" --zip "<downloaded kit.zip>"
  ```
- **Multi-brand workspace:** iterate each brand via `python3 ../caiman/scripts/workspace.py update-plan --workspace "<folder>"` and `python3 ../caiman/scripts/workspace.py update --workspace "<folder>"`, keeping brands isolated.
- **Upgrades:** `kit_sync.py` runs `RUNTIME_UPDATE.py` on VIP (preserving settings/schedules) and archives unchanged retired skills/guides to `_previous-kit/<date>/` while naming any member-edited files.

## 3. Move Aside Unmanaged Copies (With Member Approval)

If `status` finds duplicate copies in `.claude/skills/` or `.agents/skills/`, ask first, then run:
```bash
python3 scripts/kit_sync.py move-aside --folder "<business folder>" --path ".claude/skills/<name>"
```

## 4. Guardrails

- Never tell members to manually upload `.skill` files in Claude settings — skills travel with the kit via `kit-sync`.
- Never delete files permanently; move replaced copies to `_previous-kit/<date>/`.
