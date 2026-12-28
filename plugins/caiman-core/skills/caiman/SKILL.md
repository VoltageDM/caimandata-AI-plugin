---
name: caiman
description: "Start every Caiman session here, for one Amazon business or several: the setup check, the kit, then the right steps for Deep Seed, the Daily Check, the weekly review or any question about the store. (Caiman 1.4.1)"
---

# Caiman 1.4.1

## Before any change

- **Nothing changes on Amazon, in ads, in a draft or in a schedule until the member says `go` to the exact numbered list:** each campaign, keyword, SKU or listing by name, its value now, the new value and, for ads, its last 30 days of spend, orders and ACoS. "Pause what is wasting money" asks for that list. It is not a go.
- **Ads and pages change only through Caiman V2** (`python3 -m caiman_v2 go`, then `close`, or `work close` for finished work). It checks each value just before the change, reads it back after, and adds the `member_go` a pause needs, with the member's reply word for word.
- **Work inside the brand's own folder.** If this folder has no `CLIENT_RULES.md` and no `RELEASE_MANIFEST.json`, look one to three levels down with `python3 scripts/workspace.py find --workspace "<folder>"`, or ask the member to open the right one. Make no change from outside it.

## Start

1. Call `list_brands`. The app may load its tools only when asked, so search for them first.
2. Run the setup check where the folder's scripts run:
   ```bash
   python3 "<this skill's folder>/scripts/setup_check.py" --project-root "<folder>" --connector ok --connector-brands-json '<the answer>' --check-download
   ```
   With many stores in the answer, the rows for this folder's store are enough. With a kit installed, also call `get_kit_download` for its membership (`vip` or `gls-plus`) and pass the release it names as `--live-kit`. Its link is a password: never show or save it. A cloud session working on the member's computer can't reach this skill's scripts there: run the folder's own `SETUP_CHECK.py` and add `--plugin-version 1.4.1`.
3. Open your reply with its `headline` and do its `next_step`. A missing or older kit: the `kit-sync` skill, then check again. A scheduled run only says an update is due. Anything Claude can't fix alone: `references/setup-check.md`.
4. When `record_kit_state` is among the tools, call it once with `kit_report`. Send the lines in `flag_reports` with `report_flags`, then mark each `[sent <date>]` in `outputs/flags.md`.
5. Several brands in one folder: `references/workspace.md`. A membership on its free week: `references/trial-week.md`.
6. Run `python3 CLIENT_START.py --project-root "<folder>" --goal "<the member's request>"` in the brand's folder. It names the owner's newest rules, the section of `caiman_v2/CLAUDE_V2_PLAYBOOK.md` to follow, the tools for it and the work already there. The kit has no skills to open: read `OPERATOR_GUIDE.md`.

## While working

- Bring the work finished: what is there now, what replaces it, the score and the reason, ready for a `go`. Never a prompt to run or a problem to fix.
- You run the scripts, pull the reports and wait for them. Ask the member only for a decision, a fact only they know (costs, lead times, goals) or a click only they can make, one at a time.
- What the folder says wins over anything remembered from another chat. A rule the member gives is saved in the same reply.
- On GLS+ only Amazon Ads is connected. Seller Central reports are the member's downloads (`MANUAL DATA GUIDE.md` in their folder), and changes there are theirs to make.
- Say plainly when something failed. Offer to log it in `outputs/flags.md` and to send it to the Caiman team.
