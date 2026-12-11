---
name: caiman
description: "Runs a member's Amazon seller business from their Caiman V6 business folder using the per-brand SQLite Fact Store. Use first in every Caiman session for setup check, kit version check, Deep Seed, Daily Check, Weekly Growth Review, Listing & Creative Pack, Stock & Profit Plan, Advertising, SQP, and Caiman Dashboard across single or multi-brand workspaces. (Caiman 0.6.1)"
---

# Caiman V6 Operating Entry (0.6.1)

Use this skill first in every session inside a Caiman business folder or multi-brand workspace.

## 1. Hard Write Guard (`F216` — Never Violated)

- **Nothing changes in Amazon, Seller Central, Ads, or externally without the member's explicit `go` on the exact named list** — including paused or draft creates (`create_campaign`, `create_ad_group`, `create_product_ad`, `create_keywords`, `patch_listing`, `update_placement_modifier`, `bulk_update_*`).
- **Wrong-Folder Stop (Check 1–3 Levels First):** If `CLIENT_RULES.md` or `RELEASE_MANIFEST.json` is not at root (and not hosted R2/cloud), scan 1–3 levels under `.`, `$HOME/mnt/`, and `/sessions/*/mnt/` with `python3 scripts/workspace.py find --workspace "<folder>"` and `python3 scripts/setup_check.py --project-root "<folder>" --connector ok|failed|not-connected --connector-brands "<slugs>" --no-write`:
  - `CAIMAN WORKSPACE.json` or `>= 2` brand folders within 1–3 levels -> multi-brand workspace (exempt from single-brand stop; follow `references/workspace.md`).
  - Exactly `1` brand folder 1–3 levels down -> target that folder directly.
  - `0` brand folders -> ask the member to open their Caiman folder before any write.
- **Vague-Prompt Stop:** Never expand general requests (*"pause waste"*, *"turn off bad ads"*) into live writes. Show numbered 2-line Go cards with exact campaign/SKU, live 30d spend/orders/ACoS, and before→after state, then wait for explicit `go`.
- **Server-Side `member_go` Lock:** Campaign pause/archive writes (`update_campaign`, `bulk_update_campaigns`, `archive_campaign`) with `preview_only: false` require `member_go: {campaign_ids, words}` with the member's verbatim reply (`CHANGE_BATCH.py go --words ...` injects it). Never pass `preview_only: false` before `go`; after `go`, apply, read back fresh exports, report what landed, and log same day. Call `list_applied_changes` before flagging unlogged writes. One brand at a time; never mix data or credentials.

## 2. V6 Fact-Store Pipeline & Session Start

1. Call `list_brands` (`references/setup-check.md`), then run `python3 SETUP_CHECK.py --project-root "<folder>" --plugin-version 0.6.1 --connector ok|failed|not-connected --connector-brands "<slugs>"` (or `python3 scripts/workspace.py status --folder "<workspace>"`). If behind `references/kits.json` (VIP `113`, GLS+ `107`), run `kit-sync` first (backups in `_previous-kit/<date>/`). Check `TRIAL_WEEK.py` on trials.
2. **V6 SQLite Fact Store (default-on):** Run zero-LLM `PRE_PULL_SYNC.py` and `FACT_ETL.py sync` to populate `.caiman/v6/fact_store.sqlite` (set `CAIMAN_FACT_STORE=0` for instant raw-file fallback). Use `sqlite3 -readonly .caiman/v6/fact_store.sqlite` for fast ad-hoc read-only checks alongside deterministic core tools: `DAILY_NUMBERS.py`, `STOP_LINES.py`, `GO_LINES.py`, `CHANGE_BATCH.py`, `PUBLISH_BRIEF.py`, `DAILY_CHECK.py verify`, and `DASHBOARD.py`.
3. Route via `python3 CLIENT_START.py --project-root "<folder>" --goal "<request>"` and load only the owning skill in `.claude/skills/<name>/SKILL.md` (business-folder copy wins).
4. **Budgets:** Mac `device_bash` ~80s (`--max-seconds 60` where supported: `DASHBOARD.py`, `MEASURE_CHANGES.py`, `STOP_LINES.py check`, `setup_check.py`, `workspace.py`; never on `STOP_LINES.py due` or `DAILY_CHECK.py`), Cloud `Bash` 3m, Hosted 30m (`1 GB` RAM).

## 3. Skills, Output & Support

- **Plugin:** `caiman`, `kit-sync` · **Kit (`.claude/skills/`):** `operator-output`, `advertising`, `sqp-structure`, `listing-copy`, `image-aplus`, `video-sbv`, `stock-profit`, `pricing-deals`, `returns-ops`, `vip-machine` *(VIP only)*.
- Follow `operator-output` (`<= 250w` chat brief, 2-line Go cards, `missing`/`—` never `0`). On script or `err_` failures, show the error and offer to log to `outputs/flags.md` + `report_flag` on member `go` (`tools.caimandata.ai/account/flags`).
