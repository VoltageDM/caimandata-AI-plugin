---
name: caiman
description: "Runs a member's Amazon seller business from their Caiman business folder. Use first in every Caiman session for setup check, kit version check, Deep Seed, Daily Check, Weekly Growth Review, Listing & Creative Pack, Stock & Profit Plan, Advertising, SQP, and Caiman Dashboard across single or multi-brand workspaces. (Caiman 0.5.9)"
---

# Caiman Operating Entry (0.5.9)

Use this skill first in every session inside a Caiman business folder or multi-brand workspace.

## 1. Hard Write Guard (`F216` — Never Violated)

- **Nothing changes in Amazon, Seller Central, Ads, or externally without the member's explicit `go` on the exact named list.**
- **Wrong-Folder Stop (Check 1–3 Levels Before Stopping):** Before triggering Wrong-Folder Stop when `CLIENT_RULES.md` or `RELEASE_MANIFEST.json` is not at the root (and not a hosted R2/cloud session), inspect 1–3 directory levels under `.`, `$HOME/mnt/`, and `/sessions/*/mnt/` via `python3 scripts/workspace.py find --workspace "<folder>"` and `python3 scripts/setup_check.py --project-root "<folder>" --connector ok|failed|not-connected --connector-brands "<slugs>" --no-write`:
  - **Multi-brand parent workspace (exempt):** If `CAIMAN WORKSPACE.json` exists OR `>= 2` brand folders (`CLIENT_RULES.md`, `RELEASE_MANIFEST.json`, or `.caiman/`) exist within 1–3 levels, treat it as a multi-brand parent workspace (exempt from single-brand `CLIENT_RULES.md`-at-root stop) and run the workspace flow (`references/workspace.md`).
  - **Single-brand mounted 1–3 levels deep:** If `1` brand folder (`CLIENT_RULES.md`, `RELEASE_MANIFEST.json`, or `.caiman/`) exists 1–3 levels down under `.`, `$HOME/mnt/`, or `/sessions/*/mnt/`, resolve and target that business folder directly instead of saying no folder is attached.
  - Only if `0` brand folders and no `CAIMAN WORKSPACE.json` exist within 1–3 levels, ask the member to open their Caiman business folder or workspace before writing so rules and change logs stay in sync.
- **Vague-Prompt Stop:** Never expand a general request (*"pause what's wasting money"*, *"turn off bad ads"*) directly into live writes. Present a numbered 2-line Go list showing every exact campaign/SKU, live 30d spend/orders/ACoS, and before→after state, and wait for explicit `go`.
- **Server-Side `member_go` Lock:** Pausing or archiving campaigns (`update_campaign`, `bulk_update_campaigns`, `archive_campaign`) with `preview_only: false` requires `member_go: {campaign_ids, words}` with the member's verbatim reply (`CHANGE_BATCH.py go --words ...` injects it automatically).
- This includes creating paused or draft objects (`create_campaign`, `create_ad_group`, `create_product_ad`, `create_keywords`, `patch_listing`, `update_placement_modifier`, `bulk_update_*`).
- Never pass `preview_only: false` until the member replies `go` to exact `CHANGE_BATCH.py` rows. After `go`, apply, read back fresh exports, report what landed, and log same day. Call `list_applied_changes` before flagging unlogged writes as outside changes.
- One brand at a time; never mix data, files, or credentials across brands.

## 2. Session Start & Execution Budgets

1. Call `list_brands` first (`references/setup-check.md`), then run `python3 SETUP_CHECK.py --project-root "<folder>" --plugin-version 0.5.9 --connector ok|failed|not-connected --connector-brands "<slugs>"` (or `python3 workspace.py status --folder "<workspace>"`).
   - If the folder's kit is behind `references/kits.json` (VIP `111`, GLS+ `105`), run `kit-sync` first (member work backs up to `_previous-kit/<date>/`). Check `TRIAL_WEEK.py` during free trials.
2. Route via `python3 CLIENT_START.py --project-root "<folder>" --goal "<request>"` and load the owning skill in `.claude/skills/<name>/SKILL.md` (business-folder copy beats global copies).
3. **Execution & timeout budgets:** Mac `device_bash` cuts off at `~80s` (pass `--max-seconds 60` on scripts that support it: `DASHBOARD.py`, `MEASURE_CHANGES.py`, `STOP_LINES.py check`, `setup_check.py`, `workspace.py` — never on `STOP_LINES.py due` or `DAILY_CHECK.py`; never long `sleep`), Cloud `Bash` at `3m` (`180s`), Hosted runs at `30m` (`1800s`, `1 GB` RAM). Pace parallel reads within the active window.

## 3. The 11 Caiman Skills Map

- **Plugin:** `caiman` (entry & setup) + `kit-sync` (install/upgrade kits)
- **Kit (`.claude/skills/`):**
  1. `operator-output` — `<= 250w` chat briefs, 2-line Go cards (`GO_CARDS.py`), App/Dashboard JSON (`DASHBOARD.py` / `PUBLISH_BRIEF.py`), deterministic pre-check + Fresh-Context Review
  2. `advertising` — Daily Check, Weekly Ads, Placement Ladder (`PLACEMENT_ENGINE.py`, `bid_calculator.py`), Bulk Bids, LACoS/S&S, SD Remarketing, Brand Shielding, Harvest/Negate, N-Grams, Hourly Bids
  3. `sqp-structure` — SQP CTR/CVR benchmarking (`build_benchmark.py`) & query-to-campaign mapping
  4. `listing-copy` — Title, Highlights, 5 Bullets, Backend, `listing_check.py`, `CDQ_SCORE.py`
  5. `image-aplus` — MAIN tests, Gallery 2–9, A+, Brand Story, Brand Kit (Caiman creative pipeline only)
  6. `video-sbv` — SBV/UGC briefs, pre-flight QA, captions (Caiman video pipeline only)
  7. `stock-profit` — FBA+Inbound+AWD reorder (`compute_reorder.py`), MOQ cashflow, overstock promo math
  8. `pricing-deals` — Elasticity, Buy Box step-climb, 60d deal ref, Coupon vs Cut, MAP guard
  9. `returns-ops` — Returns cash flow (`returns_cash.py`), Virtual Bundles, FBM shipment confirm
  10. `vip-machine` *(VIP only)* — VIP Machine engine, schedules, proposals & `FINISH_LOCAL_WEEK.py`

## 4. Operator Output & Support

- Follow `operator-output` (`<= 250`-word brief, 2-line Go cards, `missing` / `—` for missing data, never `0`).
- If a kit script errors (or returns `err_`), show the file/error and offer to log to `outputs/flags.md` + send via `report_flag` on member `go` (`tools.caimandata.ai/account/flags`).
