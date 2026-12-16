# Setup Check & Troubleshooting

Every session starts with `SETUP_CHECK.py` (`python3 SETUP_CHECK.py --help` lists all flags and JSON fields). It checks commands, folder access, kit version, connector auth, Deep Seed, VIP Machine, schedules, and approved flags, writing `CAIMAN STATUS.md`.

## 1. Every-Session Flow

1. **Call `list_brands` first.** Search for `list_brands` / `caiman` via tool search before passing `--connector not-connected`. Use the inline answer before download access is known. Pass the full brands with `--connector-brands-json` (or `@<temp file>` outside `.caiman/` and `Reports/`). Never print or save signed links.
2. **Check the live kit.** If installed, call `get_kit_download` for its `plan_tier` (`vip` or `gls-plus`) and pass only the release via `--live-kit`.
3. **Run the setup check with `--check-download` before installation or Deep Seed.** Run where kit scripts run, including on the linked computer. Connector and browser access cannot confirm this. Use the folder's `SETUP_CHECK.py` when its `RELEASE_MANIFEST.json` `core_version` matches this plugin's `plugin.json` version and its `source_tree_sha256` matches the tier revision when listed in `references/kits.json` (passing `--plugin-version <v>`). Otherwise use this skill's `scripts/setup_check.py`, including for first install. Pass the workspace root via `--project-root` for one test across all brands, including folders mounted 1–3 levels under `.`, `$HOME/mnt/` or `/sessions/*/mnt/`.
4. **Act on the result.**
   - Open your reply with `headline` and state what you are fixing.
   - If connected and `download_site` is a problem, give only its `member_next` first (section 5). Continue work from saved files. A 5xx or inconclusive check calls for a retry, never a permission change. A 403 on a signed link can mean it expired. Request a fresh link before diagnosing it.
   - With download access or a local kit zip, run `kit-sync` for a missing or outdated kit in interactive sessions. Tell the member in one sentence and re-run the check. In scheduled runs, report the update due without updating.
   - **Plugin behind (`plugin_status: behind`):** Update on `claude.ai` (or Claude Desktop) via **Plugins > Add > Manage marketplaces > `caimandata-AI-plugin` > Check for updates**, then start a new task — the plugin page itself has no Update button, and updating on `claude.ai` also refreshes the Claude Desktop app / Code tab.
   - **Seller Central reconnect:** Follow `list_brands`'s live `seller_reconnect_needed` and `reconnect_url` fields — if `true`, ask the member to click **Reconnect Seller Central** on the existing store row (never **Add another store**), then re-check with a fresh `list_brands` call.
   - **Report kit state:** If the connector lists `record_kit_state`, call it once with `kit_report`'s matching argument set (`arguments_with_skill_use` / `arguments_with_runs` / `arguments_with_next_step` / `arguments_with_folder_ids` / `arguments`).
   - **Send approved flags:** When `flag_reports` lists `[to send]` lines from `outputs/flags.md`, send via `report_flags` (or `report_flag` fallback), update stored lines to `[sent <date>]`, respect `retry_after` / daily cap, and confirm in one line.
   - **If commands cannot run at all:** Inspect `RELEASE_MANIFEST.json`, `Reviews/operating-view.json`, and `VIP Machine/` with file tools, write `CAIMAN STATUS.md` by hand, and troubleshoot section 3 below.

## 2. Python Command by Environment

- **Mac / Linux VM (Claude workspace):** `python3`. (First run in Claude Code on macOS may prompt once to install Command Line Developer Tools.)
- **Windows (Claude Code / PowerShell / CMD):** `py -3` (fallback `python`; avoid `python3` which opens Microsoft Store). If missing, install via `winget install --id Python.Python.3.12 --exact --scope user --accept-package-agreements --accept-source-agreements` or ask the member to install from python.org with "Add python.exe to PATH".

## 3. One-Ask-at-a-Time Setup Triage

Ask the member for ONLY the first blocking click found by checks — never dump a multi-step checklist, never mention network settings or kit zip before a download is actually refused, and never ask members to open Terminal (except the Mac Claude Code fallback below):

1. **No computer tools at all:** Ask them to open the signed-in Claude desktop app on the machine holding the business folder.
2. **No Caiman connector tools** (after tool search): Resolve connector sign-in alone first (section 6).
3. **No command tool / "Workspace unavailable":** Fix Claude's workspace (section 4).
4. **Refused kit download** (while connector works): Fix network access or install from zip (section 5).

## 4. Business Folder & Where Commands Run

- **Folder access & 1–3 level discovery:** Request access via the app's folder tool (or ask them to attach the brand folder or multi-brand parent workspace to the Project/chat — never a whole Dropbox/Documents root). Before reporting that no folder is attached, check 1–3 levels under `.`, `$HOME/mnt/`, and `/sessions/*/mnt/` with `workspace.py find --workspace "<folder>"` or `setup_check.py --project-root "<folder>" --connector ok|failed|not-connected --connector-brands "<slugs>" --no-write`. Cloud-synced folders (Dropbox/OneDrive/iCloud/Google Drive) showing errno 35 must be set to **Make available offline**.
- **Cloud tasks linked to computer:** Run kit commands on the member's computer host tool (never in the cloud container), foreground only (`--max-seconds` / `--step next`; background `&` jobs terminate when the call ends), and never use `sleep` to wait for reports.
- **Workspace unavailable (never use screen control to click OS settings):**
  - **Windows:** Copy `windows-workspace-fix.cmd` from this folder into the business folder as `Fix Claude Workspace.cmd` (or read existing `claude-workspace-fix.txt`). Ask the member to double-click it, click Yes, follow any restart/BIOS virtualization step (`UEFI Firmware Settings` -> enable Intel VT-x / AMD SVM), then start a new task and say `continue`.
  - **Mac:** (1) `Claude` menu -> `Check for Updates`, relaunch, attach ONLY the business folder. (2) If still failing, check `About This Mac`, `~20 GB` free storage, and Anthropic's readiness check URL. (3) If the Mac cannot run Cowork workspace, offer **Claude Code** on macOS 13+: open Terminal -> `curl -fsSL https://claude.ai/install.sh | bash` -> reopen Terminal -> `cd <brand folder>` -> `claude` -> sign in -> `/reload-plugins` if prompted -> `/mcp` to sign into `caiman-amazon` -> say `"Check my Caiman setup"`.

## 5. Refused Kit Download & Blocked `.claude/skills/`

- **Proxy refused CONNECT (403) while the connector works.** In Claude Settings → **Capabilities** → **Create and edit files**, enable **Use the internet while making files**. Under **Allowed websites → Manage**, add `tools.caimandata.ai`. Older apps use *Code execution and file creation → Allow network egress*. A Team or Enterprise owner can do this in Organization settings.
  1. Start a **new task** with the same folder attached and recheck. If still refused with that domain allowed, or working directly in a terminal, check with the network administrator. Leave working Amazon connections alone.
  2. The kit can also install from an **unopened** zip saved in the business folder from Get Caiman → Advanced. Use `kit_sync.py install --zip`. This covers installation only. Recheck before resuming report downloads and keep outstanding reports marked due.
- **Skills folder blocked (`skills_blocked`):** If `why: locked`, ask member to close the program locking the folder and re-run `kit-sync`. Otherwise use the skills from the zip for this session and walk the member through copying `.claude/skills/` manually: extract zip in Downloads -> show hidden folders (`Cmd+Shift+.` on Mac) -> rename existing `.claude/skills` to `skills-old` -> copy new `skills` folder in -> delete extracted folder from Downloads -> start a new chat -> verify with `kit-sync status`.

## 6. Connector Sign-In, Slug Relink & Approvals

- **Connector missing (after tool search):** Walk through 1 at a time: (1) confirm desktop app uses the exact same Claude email as web; (2) Customize -> Connectors -> `caiman-amazon` -> Connect (sign in with `caimandata.ai` login); (3) open a new task with the folder attached; (4) if still missing, Settings -> Capabilities -> Advanced -> set "Connectors in new chats" to always available. Never tell members to uninstall/reinstall the plugin for auth issues.
- **Duplicate connector:** `caiman-amazon` (`https://mcp-amazon.caimandata.ai/mcp`) is the plugin's connector. If an older broken "Caiman" entry fails 404, ask member to remove it. (If both work and scheduled tasks exist, keeping both is harmless.)
- **Brand slug changed (VIP):** Never reconnect a store just to change a slug (it creates a brand-new slug). Confirm matching Ads profile/seller/marketplace IDs via `list_ads_profiles`, then with member `go` run `vip_machine.py link-connector-slug` and `PREPARE_OPERATING_INPUTS.py rebind` (`TROUBLESHOOTING.md`).
- **Stale `CLIENT_RULES.md` connector lines:** Offer `details.rules_out_of_date` fixes as one numbered Go line; never edit silently.
- **Approvals & old skills:** Recommend **Auto** approval mode and read-only connector tools on **Always allow** (writes stay on **Needs approval**; only suggest write Always Allow if an experienced member asks). Always use `.claude/skills/<name>/SKILL.md` over stale account-level copies and show members once how to delete old copies under Customize -> Skills.
