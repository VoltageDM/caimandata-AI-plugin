# Multi-Brand Workspace

Each brand keeps its own business folder, kit, files, and Amazon account. The **workspace** folder holds those brand folders and orchestrates runs across them via `scripts/workspace.py` (`python3 scripts/workspace.py --help` lists every subcommand and flag; on Windows use `py -3`).

## 1. Hard Rules — Never Mix Brands

- **Strict brand isolation:** Run each brand strictly inside its own folder with its own `connector_brand_slug`, Ads profile, and seller ID. Never pass one brand's IDs, files, or numbers into another brand's call, proposal, or summary.
- **Fault isolation:** One brand failing or needing an answer never stops the other brands — record `failed` or `needs-answer` with the exact reason and continue.
- **Per-brand approvals (`caiman` skill, section 1):** Every Go line prefixes `[Brand]`. Explicit `go` approves ONLY the numbered lines named. Scheduled runs are strictly read-only.
- **No workspace-root kit:** Never install a Caiman kit into the workspace root folder itself.

## 2. Recognizing & Initializing a Workspace

- A folder is a workspace when it contains `CAIMAN WORKSPACE.json` or has no kit of its own and holds 2+ business folders within 3 levels (`find` caps traversal at 3,000 folders so it refuses home/Dropbox roots).
- First time (or after adding/renaming brand folders): run `workspace.py init --workspace "<folder>"`. It writes `CAIMAN WORKSPACE.json`, updates the workspace block in `CLAUDE.md`, and creates `START HERE - all brands.md`.
- **Session start:** Call `list_brands` once, then run `python3 scripts/setup_check.py --project-root "<workspace>" --connector ok --connector-brands "<slugs>" --check-download` with the returned comma-separated slugs. If the connector failed or is unavailable, follow `setup-check.md` for that state. Always execute workspace commands from the workspace folder (`cd` there first) using the relative paths emitted by `workspace.py`.
- **Two folders for one brand:** Exclude from runs until the member picks the live folder.
- **Shared seller account / Ads profile:** Standard setup is one folder per seller account (each brand as a product family). If split into separate folders, run SQP sequentially and save each VIP brand's scope (`vip_machine.py brand-scope-check` + `change-settings --brand-scope`) before trusting weekly results.

## 3. Core Commands & Request Routing

| Request | Command | Notes |
|---|---|---|
| Daily checks / Monday suite | `workspace.py run start suite` | Runs Caiman V2 Daily Check (`FACT_ETL.py sync` + `caiman_v2 run`) across all brands; on Mondays also pulls fresh weekly SQP/Ads/Returns via `WEEKLY_REFRESH.py` and surfaces V2 `weekly_growth_review` (14d change outcomes + lifecycle graduation signals). Works on a single brand folder too. |
| Named multi-brand workflow | `workspace.py run start <workflow> [--brands a,b]` | Prefetches slow Ads/SQP reports (`<=4` concurrent/brand) before iterating brands. |
| One named brand | Work directly in `<brand folder>` | Follow normal single-brand `caiman` skill flow. |
| Ambiguous single-brand ask | Ask once: *"Which brand, or all of them?"* | Skip asking if intent is clearly all brands. |
| What's next across brands | `workspace.py plan [--max-seconds 100]` | Rebuilds `WORKSPACE PLAN.md` from each brand's Caiman V2 `decision_package.json` (`weekly_growth_review` + `ads_decisions`). |
| Portfolio snapshot | `workspace.py summary` | Writes read-only `WORKSPACE SUMMARY.html` / `.md` (labels whole-account vs brand-scoped figures). |
| All-brands Caiman Dashboard | `workspace.py dashboard [--built]` | Merges per-brand `Caiman Dashboard.html` (never sums mixed currencies). Attach the built HTML file directly — never publish as a Claude artifact. |
| Update all brand kits | `workspace.py update-plan` -> `workspace.py update --zip ...` | Updates each brand with its own tier's kit zip (`kit-sync`). |
| Scheduled all-brands tasks | `workspace.py routine list` / `routine prompt <workflow>` | One read-only scheduled task per routine across all brands; requires member `go` on timing/zone/notifications + per-brand VIP `SCHEDULE_PLAN.json`. |

## 4. Run Flow, Lanes & Session Locking

1. **Start & prefetch:** `run start <workflow>` creates `workspace-runs/<date> <workflow>.json` and returns `prefetch` reads. Request up to 4 reports/brand using each brand's own slug and record IDs via `run reports <brand> --add "<read>=<id>"` (never save download links). On every `get_report_status` or `get_ads_report_status` poll include `brand_slug`, `report_id`, `download_link: true` and `brief: true`. Follow the kit’s separate recovery instructions for a stalled Seller Central download.
2. **Execute one brand at a time:** Follow `task.rules` in that brand's folder, reading its local `.claude/skills/<name>/SKILL.md` directly. Follow `OUTCOME WORKFLOWS.md` sections 2–3 for daily and weekly tasks. Resume any pending IDs in that brand's weekly plan. A verified VIP close includes the Growth Review. On Caiman V2 kits, read ready changes ONLY from `outputs/v2/decision_package.json` (`ads_decisions` / `search_term_decisions` with a non-empty `copy_command`), pass ID-only Go items `{"ref": "<sha8>:<decision_id>", "package_sha256": "<sha64>"}` in `task.handoff_file` (recommended; `package_sha256` is required when passing `decision_id` without `ref`, and optional when `ref` pins `<sha8>:<decision_id>`; omit `change` — `workspace.py` renders every Go line canonically from the signed package), and keep monitor-only/advisory items out of `go`.
3. **Close brand & advance:** Save concise brand summary (`task.summary_file`) and structured handoff (`task.handoff_file`), record via `run done`, then fetch the next brand via `run next --run "<run>" --session "<session>"`.
   - **Session lock:** A brand in progress belongs to its active session (`<30m` interactive, `<3h` scheduled/lane). Do not double-work an active brand; use `--take-over` only if the other session stopped, or `--leave` to hand back.
   - **Parallel lanes:** A lead can assign specific brands to separate lanes via `run next --run "<run>" --session "<lane>" --brand <brand>`.
   - **Parallel remote-shell marker guard:** When multiple lanes share a remote shell connection (e.g., `device_bash`), stamp every command with a unique brand/lane marker (e.g., `echo "===LANE:<brand>:<lane>==="`) and discard/re-read any output that does not carry its own marker; verify each brand's `outputs/v2/decision_package.json` (`brand.slug`, `package_sha256`, freshness) in its own business folder before presenting the Go list.
4. **Finish:** `run finish --run "<run>" --session "<session>"` writes the combined run note, rebuilds `WORKSPACE PLAN.md` and `WORK IN FLIGHT.md`, and rolls up all pending changes into one numbered `operator-output` brief (`### Bottom Line` 1-screen rollup table, unified `[Brand]` 2-line `### Your Go` cards, `### Decisions`, 1-line `Fresh review:` footer).

## 5. Workspace Rules, Work in Flight & Report Puller

- **`WORKSPACE RULES.md`:** Standing multi-brand rules managed via `CLIENT_RULES.py set --workspace` (brand-specific `CLIENT_RULES.md` wins over workspace rules; newer lines win). Set a custom startup page only via topic `"Read first"`.
- **`WORK IN FLIGHT.md`:** Rebuilt view of open runs, waiting Go lines, and `DUE` items — refresh at session end via `workspace.py handoff --workspace "<folder>"`.
- **Report puller (`puller --on/--off`):** Saved in `CAIMAN OPERATOR.json`. When ON, `PULL_REPORTS.py` prefetches due reports ahead of sessions and all read-only work finishes automatically without pausing to offer next steps; `Next` holds only items waiting on a date, a person, or explicit `go`.
