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
5. For Daily Check and Weekly Review, follow `operator-output` for the brief, Go cards and dashboard. Never publish a Caiman Dashboard as a Claude artifact.

## 2. Pull vs Ask

| Data | Caiman VIP | Caiman GLS+ |
|---|---|---|
| Brand, Ads & Seller account | `list_brands`, `list_ads_profiles`, `diagnose_brand` | Same |
| Catalog & families | `search_listings` (all pages), `get_variation_family` (`list_brand_asins` cross-check only) | Category Listings Report download (when listing work needs copy) |
| Sales & traffic by child ASIN | `get_business_report_by_asin` (`asin_granularity: "CHILD"`, monthly batch up to 2y) | Member download: Business Reports > Detail Page Sales & Traffic by Child Item |
| Amazon Ads | `list_*`, `analytics_*` (60–95d), `export_ads_objects` | Same |
| Search Query Performance | `bx_brand_view_sqp` (monthly history + 13 recent weeks) | Member download: Brand Analytics > SQP |
| Stock, Fees, Returns | `get_fba_inventory` (`details: true`), `get_awd_inventory`, `get_finances`, `get_returns_report`, `get_inventory_ledger` (`Receipts`) | Member downloads (`MANUAL DATA GUIDE.md`) |
| Landed COGS | Follow “Landed costs” in `PROFIT SOURCES.md`. Update the active source, never start a partial cost file. | Register the cost file per `MANUAL DATA GUIDE.md` |
| Lead times, goals, rules | **Ask once** (save in `brand_policy.json` & `CLIENT_RULES.md`) | **Ask once** |

**Save every read once** inside the business folder and register it (`SOURCE PREPARATION.md`). Later workflows reuse `saved_sources` from `CLIENT_START.py` and pull only what is missing or stale.

**VIP finances.** Use Sales & Traffic for ordered sales and units. Never quote unfiltered `get_finances` totals (`pnl`, `pnl_by_asin`, `by_day`, `summary`). Earlier payments can appear again when released. Follow `PROFIT SOURCES.md` for posted transactions, monthly released cash and weekly itemized releases. Keep the exact arguments and every page. Use Ads reports for spend and never add settlement ad charges again.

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
   - Save answers immediately in `brand_policy.json` (`family_objectives`, lead times, targets), `CLIENT_RULES.md` (`CLIENT_RULES.py set`), and `Reports/stock/supplier-terms-<day>.csv` / `build_stock_inputs.py order-rule`.
5. **Pull & register data (`INITIAL HISTORY SEED.md`):** On VIP, collect catalog, child Business Reports, Ads, SQP, stock, finances, returns, and ledger receipts in one pass so the same saved files bootstrap the VIP Machine (`templates/vip-deep-seed.md`). On GLS+, pull Ads while asking once for the 30d child Business Report and FBA Inventory export. Handle queue waits (`30–45m` normal), SQP `QuotaExceeded` (keep `<=4` concurrent), and `retry_after` cleanly without duplicating requests.
6. **VIP Machine bootstrap (VIP):** Initialize from saved values (`null` for unknowns, never invented defaults), run `confirm-accounts`, check brand scope if multi-brand, adapt saved reads, and run `complete-bootstrap`.
7. **Deliver answers & plan:** Build the first business view (`FIRST BUSINESS VIEW.md`), group search intents (`INTENT GROUPS.md`), sync SQLite (`python3 FACT_ETL.py sync --project-root . --max-seconds 60`), and run Caiman V2 (`python3 -m caiman_v2 run --brand-dir . --out-dir outputs/v2`) to build `outputs/v2/Caiman Dashboard V2.html` and the initial weekly plan (`build_stock_inputs.py` on VIP). Prepare `PROJECT CONTEXT.md` last so returning sessions pick up seamlessly.

## 4. Every Returning Session

1. After setup, run `CLIENT_START.py` once with the member's request. For Daily Check, Monday / Weekly Growth Review, and Dashboard runs, follow **Caiman V2** (`OUTCOME WORKFLOWS.md` sections 2–3 & `caiman_v2/CLAUDE_V2_PLAYBOOK.md`): sync fresh data (`python3 FACT_ETL.py sync --project-root . --if-stale --max-seconds 60`) and build `outputs/v2/decision_package.json` + `outputs/v2/Caiman Dashboard V2.html` (`python3 -m caiman_v2 run --brand-dir . --out-dir outputs/v2`). For `request_scope.question_only`, answer directly from saved evidence and leave pending work unchanged.
2. For a requested workflow, follow `OUTCOME WORKFLOWS.md`, verify outputs, and present the `operator-output` brief.
3. **On explicit `go`:** for Caiman V2 `go <sha8>:<decision_id>[,...]` selections, run `python3 -m caiman_v2 go` (get `required_prewrite_reads` + `reads_identity_envelope`, save live reads JSON including `seller_id`/`ads_profile_id`/`brand_slug`, re-run `go --reads`, passing `--ack-review --member-words "<exact reply>"` for reversible campaign pauses so `member_go` is attached — campaign archives are outside V2), execute `mcp_write_calls` in order, then verify and log with `python3 -m caiman_v2 close --batch ... --reads ...` (use `python3 -m caiman_v2 undo --batch ... --reads ...` with fresh live reads if the owner requests rollback).
4. **On strategy / target overrides:** update `brand_policy.json` (`family_objectives` lifecycle mode, `target_tacos_pct`, `target_acos_pct`, `reorder_lead_time_days`) and `CLIENT_RULES.md` (`CLIENT_RULES.py set`), then re-run `python3 -m caiman_v2 run`.
5. **Yearly cash/order plan:** validate `outputs/stock-plan/<day>/plan-inputs.json` with `plan_check.py` first; surface any `ask_member` gaps instead of handing over placeholders (`>3` margin pts).

## 5. Common Problems

| Situation | Action |
|---|---|
| Member asks "what should I do?" | Read `outputs/v2/decision_package.json` (`weekly_growth_review`, `ai_shopping`, `ads_decisions`) and lead with the single top recommendation + numbers. |
| Report still pending at session end | Save report ID in the business folder; never stall unrelated work. |
| Family grouping or search groups look wrong | Edit `outputs/intent-groups.json` / family map in place, log a line in `CLIENT_RULES.md`, rebuild V2 (`python3 -m caiman_v2 run`). |
| Brand opened from another folder/Project | Point to the existing brand folder (1 seller account = 1 folder); never re-seed. |
| VIP health check times out | Re-run with longer `--time-limit` (slow synced drive, not a failure). |
| Script / shell timeout budget | Mac `device_bash` cuts off at `~80s`, Cloud `Bash` at `3m`, Hosted runs at `30m` (`1 GB` RAM) — pass `--max-seconds` (e.g. `60` on Mac, `150` on Cloud) on heavy scripts (`FACT_ETL.py sync`, `WEEKLY_REFRESH.py`, `CLIENT_START.py`) and avoid long `sleep`. |
| No ads running yet | Start with listing quality, then Advertising Structure Review for first campaigns. |
| Launch requested | Follow [launch-cockpit.md](launch-cockpit.md). |

## 6. Coordination & Governance Holds

Daily and weekly handoffs read directly from `outputs/v2/decision_package.json` (`caiman_v2/CLAUDE_V2_PLAYBOOK.md`). Highlight the top move and link `outputs/v2/Caiman Dashboard V2.html` with its risks.

1. **One read-only snapshot first:** Read `outputs/v2/decision_package.json` (rebuilding via `FACT_ETL.py sync` + `python3 -m caiman_v2 run` if stale) to see store pulse, `data_gaps`, lifecycle signals, `rules_audit` (30-day sunset rules), `guarded_items`, and ready `go` cards in one pass.
2. **Lead proactively without waiting for a question:** Give the member the answer in plain language — what is done, the single highest-value next move (why now, who owns it), what is held/waiting (scope, reason, review date), and what would change the plan. Keep unfinished work resumable. If nothing worthwhile remains, say so and name the next check date or trigger (distinguishing automatic checks from member-initiated ones). For new members, offer one natural question in context (*"What would make us change this plan sooner?"*).
3. **Respect permanent governance holds while surfacing competing risks:** Never infer scope/reason from a shorthand like *"organic only"* — confirm it first. Record standing rules with their evidence basis and date in `brand_policy.json` (`advisory_rules`, 30-day sunset unless permanent) and `CLIENT_RULES.md`. Before recommending a stock wait, check age, sellable units, pace, and fees by SKU; if inventory age data is missing or stale, never assume zero fees — keep other work moving and name the smallest report that unblocks it. A request for a preview never approves a change.
4. **Unfamiliar Amazon programs.** Explain unfamiliar terms from verified sources. For ambiguous acronyms like `NSI+`, ask for the exact Amazon notice and marketplace before advising enrollment.
