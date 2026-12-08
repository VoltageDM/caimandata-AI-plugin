---
name: kit-sync
description: "Installs or updates a member's Caiman kit (scripts, guides, and .claude/skills/) in their business folder while keeping all member work safe in _previous-kit/YYYY-MM-DD/. (Caiman 0.5.2)"
---

# Caiman Kit Sync

Install, repair, or upgrade a Caiman VIP or GLS+ business folder using `scripts/kit_sync.py` (current release versions live in `../caiman/references/kits.json` and `get_kit_download`). Member files and edits are never deleted — replaced or retired kit files move cleanly into `_previous-kit/<date>/`.

## 1. Check Status First

```bash
python3 scripts/kit_sync.py status --folder "<business folder>"
```

## 2. Install or Upgrade

- **From Caiman server (VIP or GLS+):** fetch the member's kit download via `get_kit_download` and run:
  ```bash
  python3 scripts/kit_sync.py install --folder "<business folder>" --zip "<downloaded kit.zip>"
  ```
- **Multi-brand workspace:** iterate each brand subfolder via `workspace.py update-plan` / `workspace.py update`, never crossing brand boundaries.
- **On VIP upgrades:** `kit_sync.py` automatically runs `RUNTIME_UPDATE.py` to bring the VIP Machine engine up to the kit version while keeping member settings and approved schedules intact.
- **Retired skills & guides:** `kit_sync.py` automatically moves unchanged retired legacy skills/guides into `_previous-kit/<date>/` and names any file the member edited so nothing is lost.

## 3. Move Aside Old Unmanaged Copies (Only With Member Approval)

If `status` reports duplicate unmanaged skill copies in `.claude/skills/` or `.agents/skills/`, ask the member first, then run:
```bash
python3 scripts/kit_sync.py move-aside --folder "<business folder>" --path ".claude/skills/<name>"
```

## 4. Guardrails

- Never tell members to manually upload or save `.skill` files in Claude settings — skills always travel with the kit via `kit-sync`.
- Never delete files permanently; every move goes to `_previous-kit/<date>/`.
