---
name: caiman
description: "Start every Caiman session here. Check setup, kit and SQLite Fact Store for single or multi-brand workspaces. Route Deep Seed, Daily Check and Weekly Growth Review. (Caiman 1.0.3)"
---

# Caiman V6 · 1.0.3

## Write guard (F216)

- Require the member’s explicit `go` on the exact named list before any external change, including Amazon, Seller Central, Ads, drafts, paused creates, listings, placements and bulk updates (`create_campaign`, `create_ad_group`, `create_product_ad`, `create_keywords`, `patch_listing`, `update_placement_modifier`, `bulk_update_*`). Keep accounts, data and credentials separate.
- **Wrong-Folder Stop**. Outside hosted R2/cloud, if either `CLIENT_RULES.md` or `RELEASE_MANIFEST.json` is missing, search 1–3 levels under `.`, `$HOME/mnt/` and `/sessions/*/mnt/` with `python3 scripts/workspace.py find --workspace "<folder>"` and the setup check below using `--no-write`. For `CAIMAN WORKSPACE.json` or multiple brands, follow `references/workspace.md`. Use a sole brand’s folder directly. With none, ask the member to open their folder before writing.
- **Vague-Prompt Stop**. “Pause waste” never authorizes writes. Show numbered two-line Go cards with exact campaign/SKU, live 30-day spend/orders/ACoS and before→after state. Wait for explicit `go`.
- Before approval, use `preview_only: false` only for planned `request_report` and `bx_brand_view_sqp` reads. Campaign pause/archive writes (`update_campaign`, `bulk_update_campaigns`, `archive_campaign`) with `preview_only: false` require `member_go: {campaign_ids, words}`: V2 handles reversible pauses via `python3 -m caiman_v2 go ... --ack-review --member-words "<reply>"` (archives are outside V2 and need explicit legacy/manual approval). Apply one brand at a time, confirm with live read-backs, report and log that day. Check `list_applied_changes` before flagging unlogged writes.

## Start

1. Call `list_brands`. If connected, use `get_kit_download` for the installed tier and pass only `--live-kit "<release>"` to the setup check. Compare the business’s `RELEASE_MANIFEST.json` against `references/kits.json` by `core_version`/`plugin` and tier’s `source_tree_sha256`, even for matching kit numbers.
   - On a match, run `python3 SETUP_CHECK.py --project-root "<folder>" --plugin-version 1.0.3 --connector ok|failed|not-connected --connector-brands "<slugs>" --check-download` where kit scripts run. Otherwise, including workspaces, use this skill’s `scripts/setup_check.py` without `--plugin-version` (`references/setup-check.md`). If only downloads fail, lead with `download_site`, use saved files and recheck in a new task.
   - Use `kit-sync` for missing, outdated or `refresh_pending` kits (VIP `118`, GLS+ `112`). Backups go under `_previous-kit/<date>/`. Scheduled runs report pending updates without installing. Hold recommendations until refreshed. Check `TRIAL_WEEK.py` on trials.
2. Run `python3 CLIENT_START.py --project-root "<folder>" --goal "<request>"` once. Load `skills_to_use` from `.claude/skills/<name>/SKILL.md`. For `request_scope.question_only` answer from saved evidence and leave pending work alone.
3. **Daily Check, Monday Weekly Growth Review & Dashboard (Caiman V2 Primary):** Pull stale reads per `OUTCOME WORKFLOWS.md`, sync SQLite (`python3 FACT_ETL.py sync --project-root "<folder>" --if-stale --max-seconds 60`), and run `python3 -m caiman_v2 run --brand-dir "<folder>" --out-dir outputs/v2` (`outputs/v2/decision_package.json` + `outputs/v2/Caiman Dashboard V2.html`). Drive live `go <sha8>:<id>` writes strictly via `python3 -m caiman_v2 go|close|undo` (`caiman_v2/CLAUDE_V2_PLAYBOOK.md`). Query `.caiman/v6/fact_store.sqlite` read-only (`sqlite3 -readonly`); if empty/stale, use raw reports (`CAIMAN_FACT_STORE=0`).
4. Mac `device_bash` ~80s, Cloud `Bash` 3m, Hosted 30m (1 GB). Pass `--max-seconds 60` on heavy scripts (`FACT_ETL.py sync`, `WEEKLY_REFRESH.py`). On partial exit 1, follow `resume_command`.

## Handoff

- Plugin skills are `caiman` and `kit-sync`. The kit provides `operator-output`, `advertising`, `sqp-structure`, `listing-copy`, `image-aplus`, `video-sbv`, `stock-profit`, `pricing-deals`, `returns-ops` and VIP-only `vip-machine`.
- Check `request_coverage`. `OUTPUT_FILES_VERIFIED` confirms files only. Keep `OPEN_ITEMS` visible and lead from `outputs/v2/decision_package.json` (`weekly_growth_review` + `ai_shopping` + `ads_decisions`).
- Follow `operator-output` (≤250 words, two-line Go cards, `missing`/`—` for unknowns). Show script and `err_` failures. Offer to log them to `outputs/flags.md` and `report_flag` on member `go` (`tools.caimandata.ai/account/flags`).
