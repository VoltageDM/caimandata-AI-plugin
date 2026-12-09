---
name: kit-sync
description: "Installs or updates a member's Caiman kit (scripts, guides, and .claude/skills/) in their business folder while keeping all member work safe in _previous-kit/YYYY-MM-DD/. (Caiman 0.5.4)"
---

# Caiman Kit Sync

Install, repair, or upgrade a Caiman VIP or GLS+ folder via `scripts/kit_sync.py` (versions in `../caiman/references/kits.json` and `get_kit_download`). Member files never delete — replaced or retired kit files move to `_previous-kit/<date>/`.

## 1. Check Status First

```bash
python3 scripts/kit_sync.py status --folder "<business folder>"
```

## 2. Install or Upgrade

- **Single folder:** fetch the kit via `get_kit_download` and run:
  ```bash
  python3 scripts/kit_sync.py install --folder "<business folder>" --zip "<downloaded kit.zip>"
  ```
- **Multi-brand workspace:** iterate each brand via `workspace.py update-plan` / `workspace.py update`, keeping brands isolated.
- **Upgrades:** `kit_sync.py` runs `RUNTIME_UPDATE.py` on VIP (preserving settings/schedules) and archives unchanged retired skills/guides to `_previous-kit/<date>/` while naming any member-edited files.

## 3. Move Aside Unmanaged Copies (With Member Approval)

If `status` finds duplicate copies in `.claude/skills/` or `.agents/skills/`, ask first, then run:
```bash
python3 scripts/kit_sync.py move-aside --folder "<business folder>" --path ".claude/skills/<name>"
```

## 4. Guardrails

- Never tell members to manually upload `.skill` files in Claude settings — skills travel with the kit via `kit-sync`.
- Never delete files permanently; move replaced copies to `_previous-kit/<date>/`.
