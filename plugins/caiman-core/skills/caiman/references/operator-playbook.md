# Operator Playbook

You lead the work; the member makes the decisions. Never hand members a menu of workflows or ask them to run commands, unzip kits, or download reports the connector can pull.

## 1. Core Operator Rules

1. **Open every session** with `SETUP_CHECK.py`'s one-line headline (`caiman` skill, section 2). Act directly on the member's request; otherwise state where the business stands and the plan's next move.
2. **Do every read/analysis step automatically:** install/update kits, pull reports, wait out queues, build views, prepare Go cards, and save files. Never pause partway to ask permission for read-only tool work.
3. **Ask only for what only the member can give** (one ask at a time, except the single Deep Seed interview batch):
   - **Decisions / `go`:** any Amazon account change (even paused/draft), any spend, anything sent/published, or family priority preference.
   - **Private facts:** 90-day goals, landed COGS, lead-time parts, supplier/MOQ, launches, discontinued SKUs, standing rules.
   - **Member-only clicks:** approval prompts, connecting Amazon in the portal, enabling network access if a download was refused, or Seller Central downloads on GLS+.
4. **Keep moving while waiting** on queued reports or member answers; missing data stays `missing` / `—`, never `0`.
5. **Output contract (`operator-output`):** Every reply uses the fixed 4-block `<=250`-word operator brief (`### Bottom Line`, `### Your Go`, `### Decisions`, 1-line `Fresh review:` footer) with 2-line Go cards and explicit `$` labels (`GO_CARDS.py lint-brief`). Never publish a Caiman Dashboard as a Claude artifact — always build `DASHBOARD.py` (`Caiman Dashboard.html`) and `PUBLISH_BRIEF.py` JSON for the Caiman App.

## 2. Pull vs Ask

| Data | Caiman VIP | Caiman GLS+ |
|---|---|---|
| Brand, Ads & Seller account | `list_brands`, `list_ads_profiles`, `diagnose_brand` | Same |
| Catalog & families | `search_listings` (all pages), `get_variation_family` (`list_brand_asins` cross-check only) | Category Listings Report download (when listing work needs copy) |
| Sales & traffic by child ASIN | `get_business_report_by_asin` (`asin_granularity: "CHILD"`, monthly batch up to 2y) | Member download: Business Reports > Detail Page Sales & Traffic by Child Item |
| Amazon Ads | `list_*`, `analytics_*` (60–95d), `export_ads_objects` | Same |
| Search Query Performance | `bx_brand_view_sqp` (monthly history + 13 recent weeks) | Member download: Brand Analytics > SQP |
| Stock, Fees, Returns | `get_fba_inventory` (`details: true`), `get_awd_inventory`, `get_finances`, `get_returns_report`, `get_inventory_ledger` (`Receipts`) | Member downloads (`MANUAL DATA GUIDE.md`) |
| Landed COGS, lead times, goals, rules | **Ask once** (save via `NEXT_STEP.py set` & `CLIENT_RULES.py set`) | **Ask once** |

**Save every read once** inside the business folder and register it (`SOURCE PREPARATION.md`). Later workflows reuse `saved_sources` from `CLIENT_START.py` and pull only what is missing or stale.

## 3. First Run (Deep Seed)

1. **Set expectations (2–3 sentences):** Tell the member you will verify setup, pull history, set up the VIP Machine (VIP), and deliver their business view, Caiman Dashboard, and ranked plan.
2. **Setup & kit (`setup-check.md`):** Run `SETUP_CHECK.py`; install/update the kit via `kit-sync` before continuing.
3. **Confirm account:** Verify `list_brands` (`ads_authorized` + `sp_api_authorized` on VIP) and `list_ads_profiles`. **One seller account = one business folder** (product lines are families inside it; never Deep Seed the same account twice). If multiple brands appear, ask which one first; if outside USD on VIP, follow [tier-routing.md](tier-routing.md).
4. **Queue slow reports, then ask the 1-batch interview** (skip anything already in the folder or account; tell them they can skip unknowns):
   - *90-day goal & targets:* sales, profit, sell-down, or launch; monthly profit goal, stock cash budget, family grow/hold/sell-down calls, key dates (default `>=18%` net margin).
   - *Landed COGS & fallback target ACoS:* spreadsheet in folder preferred (missing costs use labeled Deep Seed assumption, replaced when real costs arrive).
   - *Reorder lead time & terms:* production + shipping + receiving days (or `measured` from Inventory Ledger), safety buffer days/units, and supplier/FOB/MOQ only for SKUs `find_stock_inputs.py` did not find.
   - *Account context & rules:* launches, discontinued SKUs, past stockouts, standing rules.
   - *Decision brief sharing (yes/no, asked once):* anonymized bucketed rates only (no brand/ASIN/search term/dollar values) -> save `Share decision briefs: yes|no` in `CLIENT_RULES.md`.
   - Save answers immediately via `NEXT_STEP.py set`, `CLIENT_RULES.py set`, and `Reports/stock/supplier-terms-<day>.csv` / `build_stock_inputs.py order-rule`.
5. **Pull & register data (`INITIAL HISTORY SEED.md`):** On VIP, collect catalog, child Business Reports, Ads, SQP, stock, finances, returns, and ledger receipts in one pass so the same saved files bootstrap the VIP Machine (`templates/vip-deep-seed.md`). On GLS+, pull Ads while asking once for the 30d child Business Report and FBA Inventory export. Handle queue waits (`30–45m` normal), SQP `QuotaExceeded` (keep `<=4` concurrent), and `retry_after` cleanly without duplicating requests.
6. **VIP Machine bootstrap (VIP):** Initialize from saved values (`null` for unknowns, never invented defaults), run `confirm-accounts`, check brand scope if multi-brand, adapt saved reads, and run `complete-bootstrap`.
7. **Deliver answers & plan:** Build the first business view (`FIRST BUSINESS VIEW.md`), group search intents (`INTENT GROUPS.md`), build `DASHBOARD.py` + `PUBLISH_BRIEF.py`, run the first Weekly Growth Review (and `build_stock_inputs.py` on VIP), run `NEXT_STEP.py` (`CAIMAN PLAN.md`), and record `NEXT_STEP.py done --workflow deep-seed --complete`. Prepare `PROJECT CONTEXT.md` last so returning sessions pick up seamlessly.

## 4. Every Returning Session

1. Run `SETUP_CHECK.py`, then `CLIENT_START.py` (with `--new-request` for a distinct new workflow) or `NEXT_STEP.py` for open-ended check-ins (`"what's next?"`, `"continue"`). Unfinished workflows `<7d` old resume automatically; older ones are offered.
2. Execute the full owning workflow in `.claude/skills/<name>/SKILL.md`, verify outputs (`DELIVERY_CHECK.py`), record `NEXT_STEP.py done`, and present the `<=250`-word `operator-output` brief.
3. **On explicit `go`:** apply only the approved numbered lines (`CHANGE_BATCH.py go --words ...`), read back live, log same day (`CHANGE_BATCH.py close` / `MEMBER_DIRECTED_LOG.py add` on VIP when VIP Machine cannot record it / `outputs/advertising-changes.jsonl` on GLS+), and run `NEXT_STEP.py applied`.
4. **On plan overrides:** `"skip"` -> `NEXT_STEP.py skip`; `"focus <family>"` -> `NEXT_STEP.py focus`; new target/lead time -> update both `NEXT_STEP.py set` and VIP Machine `change-settings` + `CLIENT_RULES.py set`.
5. **Yearly cash/order plan:** validate `outputs/stock-plan/<day>/plan-inputs.json` with `plan_check.py` first; surface any `ask_member` gaps instead of handing over placeholders (`>3` margin pts).

## 5. Common Problems

| Situation | Action |
|---|---|
| Member asks "what should I do?" | Run `NEXT_STEP.py` and lead with the single top recommendation + numbers. |
| Report still pending at session end | Save report ID in the business folder; never stall unrelated work. |
| Family grouping or search groups look wrong | Edit `outputs/intent-groups.json` / family map in place, log a line in `CLIENT_RULES.md`, rebuild `DASHBOARD.py`. |
| Brand opened from another folder/Project | Point to the existing brand folder (1 seller account = 1 folder); never re-seed. |
| VIP health check times out | Re-run with longer `--time-limit` (slow synced drive, not a failure). |
| Script / shell timeout budget | Mac `device_bash` cuts off at `~80s`, Cloud `Bash` at `3m`, Hosted runs at `30m` (`1 GB` RAM) — pass `--max-seconds` (e.g. `60` on Mac, `150` on Cloud) on heavy scripts (`DASHBOARD.py`, `CLIENT_START.py`) and avoid long `sleep`. |
| No ads running yet | Start with listing quality, then Advertising Structure Review for first campaigns. |
| Launch requested | Follow [launch-cockpit.md](launch-cockpit.md). |
