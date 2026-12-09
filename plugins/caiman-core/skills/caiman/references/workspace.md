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
- **Session start:** Run `SETUP_CHECK.py` (or `setup_check.py`) with `--project-root "<workspace>"` (one `list_brands` call covers every brand). Always execute workspace commands from the workspace folder (`cd` there first) using the relative paths emitted by `workspace.py`.
- **Two folders for one brand:** Exclude from runs until the member picks the live folder.
- **Shared seller account / Ads profile:** Standard setup is one folder per seller account (each brand as a product family). If split into separate folders, run SQP sequentially and save each VIP brand's scope (`vip_machine.py brand-scope-check` + `change-settings --brand-scope`) before trusting weekly results.

## 3. Core Commands & Request Routing

| Request | Command | Notes |
|---|---|---|
| Daily checks / Monday suite | `workspace.py run start suite` | Runs Daily Check across all brands; on Mondays (and open Tue–Fri items) also closes VIP weeks, Weekly Growth Review, and `MEASURE_CHANGES.py` digest. Works on a single brand folder too. |
| Named multi-brand workflow | `workspace.py run start <workflow> [--brands a,b]` | Prefetches slow Ads/SQP reports (`<=4` concurrent/brand) before iterating brands. |
| One named brand | Work directly in `<brand folder>` | Follow normal single-brand `caiman` skill flow. |
| Ambiguous single-brand ask | Ask once: *"Which brand, or all of them?"* | Skip asking if intent is clearly all brands. |
| What's next across brands | `workspace.py plan [--max-seconds 100]` | Rebuilds `WORKSPACE PLAN.md` from every brand's `NEXT_STEP.py`. |
| Portfolio snapshot | `workspace.py summary` | Writes read-only `WORKSPACE SUMMARY.html` / `.md` (labels whole-account vs brand-scoped figures). |
| All-brands Caiman Dashboard | `workspace.py dashboard [--built]` | Merges per-brand `Caiman Dashboard.html` (never sums mixed currencies). Attach the built HTML file directly — never publish as a Claude artifact. |
| Update all brand kits | `workspace.py update-plan` -> `workspace.py update --zip ...` | Updates each brand with its own tier's kit zip (`kit-sync`). |
| Scheduled all-brands tasks | `workspace.py routine list` / `routine prompt <workflow>` | One read-only scheduled task per routine across all brands; requires member `go` on timing/zone/notifications + per-brand VIP `SCHEDULE_PLAN.json`. |

## 4. Run Flow, Lanes & Session Locking

1. **Start & prefetch:** `run start <workflow>` creates `workspace-runs/<date> <workflow>.json` and returns `prefetch` reads. Request up to 4 reports/brand using each brand's own slug and record IDs via `run reports <brand> --add "<read>=<id>"` (never save download links).
2. **Execute one brand at a time:** Follow `task.rules` in that brand's folder, reading its local `.claude/skills/<name>/SKILL.md` directly. Record the brand's own `NEXT_STEP.py` / VIP Machine records as usual.
3. **Close brand & advance:** Save concise brand summary (`task.summary_file`) and structured handoff (`task.handoff_file`), record via `run done`, then fetch the next brand via `run next --run "<run>" --session "<session>"`.
   - **Session lock:** A brand in progress belongs to its active session (`<30m` interactive, `<3h` scheduled/lane). Do not double-work an active brand; use `--take-over` only if the other session stopped, or `--leave` to hand back.
   - **Parallel lanes:** A coordinator can assign specific brands to separate lanes via `run next --run "<run>" --session "<lane>" --brand <brand>`.
   - **Parallel remote-shell marker guard:** When multiple lanes share a remote shell connection (e.g., `device_bash`), stamp every command with a unique brand/lane marker (e.g., `echo "===LANE:<brand>:<lane>==="`) and discard/re-read any output that does not carry its own marker; verify every brand's final numbers with `DAILY_CHECK.py verify` before presenting the go list.
4. **Finish:** `run finish --run "<run>" --session "<session>"` writes the combined run note, rebuilds `WORKSPACE PLAN.md` and `WORK IN FLIGHT.md`, and rolls up all pending changes into one numbered `operator-output` brief (`### Bottom Line` 1-screen rollup table, unified `[Brand]` 2-line `### Your Go` cards, `### Decisions`, 1-line `Fresh review:` footer).

## 5. Workspace Rules, Work in Flight & Report Puller

- **`WORKSPACE RULES.md`:** Standing multi-brand rules managed via `CLIENT_RULES.py set --workspace` (brand-specific `CLIENT_RULES.md` wins over workspace rules; newer lines win). Set a custom startup page only via topic `"Read first"`.
- **`WORK IN FLIGHT.md`:** Rebuilt view of open runs, waiting Go lines, and `DUE` items — refresh at session end via `workspace.py handoff --workspace "<folder>"`.
- **Report puller (`puller --on/--off`):** Saved in `CAIMAN OPERATOR.json`. When ON, `PULL_REPORTS.py` prefetches due reports ahead of sessions and all read-only work finishes automatically without pausing to offer next steps; `Next` holds only items waiting on a date, a person, or explicit `go`.
