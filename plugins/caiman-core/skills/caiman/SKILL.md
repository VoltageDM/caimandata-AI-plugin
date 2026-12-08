---
name: caiman
description: "Runs a member's Amazon seller business from their Caiman business folder. Use first in every Caiman session for setup check, kit version check, Deep Seed, Daily Check, Weekly Growth Review, Listing & Creative Pack, Stock & Profit Plan, Advertising, SQP, and Caiman Dashboard across single or multi-brand workspaces. (Caiman 0.5.2)"
---

# Caiman Operating Entry (0.5.2)

Use this skill first in every session inside a Caiman business folder or multi-brand workspace.

## 1. Hard Write Guard (`F216` — Never Violated)

- **Nothing changes in Amazon, Seller Central, Ads, or externally without the member's explicit `go` on the exact named list.**
- **Wrong-Folder Stop / Check:** If running locally outside the brand's Caiman folder (missing `CLIENT_RULES.md` or `RELEASE_MANIFEST.json`, and not a hosted R2/cloud session), warn the member and ask them to open the brand's Caiman folder before writing so rules and change logs stay in sync.
- **Vague-Prompt Stop:** Never expand a general request (*"pause what's wasting money"*, *"turn off bad ads"*) directly into live writes. Always present a numbered 2-line Go list showing every exact campaign/SKU, live 30d spend/orders/ACoS, and before→after state, and wait for explicit `go`.
- **Server-Side `member_go` Lock:** Pausing or archiving campaigns (`update_campaign`, `bulk_update_campaigns`, `archive_campaign`) with `preview_only: false` requires `member_go: {campaign_ids, words}` with the member's verbatim reply (`CHANGE_BATCH.py go --words ...` injects it automatically).
- This includes creating paused or draft objects (`create_campaign`, `create_ad_group`, `create_product_ad`, `create_keywords`, `patch_listing`, `update_placement_modifier`, `bulk_update_*`).
- Never call any mutating tool with `preview_only: false` until the member replies `go` to the exact proposed rows (`CHANGE_BATCH.py`). After `go`, apply, read back fresh exports, report what landed, and log same day. Use `list_applied_changes` before flagging unlogged writes as outside changes.
- Never mix data, files, or credentials across brands — one brand at a time.

## 2. Session Start (Run First)

1. Call `list_brands` first (see `references/setup-check.md`), then run the folder's setup check (`python3 SETUP_CHECK.py --project-root "<folder>" --plugin-version 0.5.2 --connector ok|failed|not-connected --connector-brands "<slugs>"`) or multi-brand check (`python3 workspace.py status --folder "<workspace>"`).
   - If the folder's kit is older than `references/kits.json` (VIP `104`, GLS+ `98`), run `kit-sync` first before continuing — member files are preserved in `_previous-kit/<date>/`.
   - If the user is in a free trial week, check `TRIAL_WEEK.py`.
2. Route the request via `python3 CLIENT_START.py --project-root "<folder>" --goal "<request>"` and open ONLY the owning skill in `.claude/skills/<name>/SKILL.md` (always prefer the business folder's `.claude/skills/` copy over any global copy).

## 3. The 11 Caiman Skills Map

- **Plugin:** `caiman` (this entry & setup) + `kit-sync` (install/upgrade kits)
- **Kit (`.claude/skills/`):**
  1. `operator-output` — `<= 250w` chat briefs, 2-line Go cards (`GO_CARDS.py` / `GO_LINES.py`), Caiman App & Dashboard JSON (`DASHBOARD.py` / `PUBLISH_BRIEF.py`), silent Fresh-Context Review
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

- Follow `operator-output`: chat replies stay **`<= 250` words** (3-bullet bottom line, 2-line Go cards with explicit `$` labels and placement strips, link to the Caiman Dashboard / App).
- Missing data is reported as `missing` / `—`, never `0`.
- If a Caiman kit script errors unexpectedly (or returns an `err_` ID), show the exact file/error, offer to log it to `outputs/flags.md` and send via `report_flag` on the member's `go` (members can track flag status at `tools.caimandata.ai/account/flags`).
