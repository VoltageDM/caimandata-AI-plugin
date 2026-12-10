# Free Trial Week & CDQ Score

Applies only during a new member's 7-day free trial (never in scheduled runs, agency/staff accounts, or folders where `TRIAL_WEEK.py` returns `none`).

## 1. Session Check & Brand Binding

Right after `SETUP_CHECK.py`, run `TRIAL_WEEK.py` (use the folder copy when present, else `scripts/trial_week.py`; `--help` lists all flags):

```bash
python3 "<business folder>/TRIAL_WEEK.py" check --project-root "<business folder>" --connector-brands-json @<list_brands file>
```

- **`none` / `check_failed`:** Do not mention a trial week; continue normally (`whole_answer_needed` means pass the complete `list_brands` answer).
- **`start`:** Run `TRIAL_WEEK.py start ...` immediately (after any kit update). Add the opening message if `announce: true`.
- **`active`:** Run at full speed without artificial day holds. If `recap_due: true`, deliver the recap first. If `needs_brand: true`, bind once the member confirms the brand (`TRIAL_WEEK.py bind --brand-slug <slug>` or `--not-on-trial`). Never edit `.caiman/trial-week.json` by hand.

## 2. Opening Message & Pace

- **Opening (2–3 sentences):** State what the free week delivers (business view, ranked plan, CDQ score before/after, first Go list, Listing & Creative Pack, Stock & Profit Plan, and recap before `{end_date}`). Always include the progress line: *"While the free week runs, I let Caiman know when you reach each step, with a few headline numbers such as ad spend on searches with no orders, so your emails match where you are. Never product IDs or account numbers. Say 'don't send my progress' any time to turn that off."*
- **Pace:** Run Deep Seed straight through as soon as Amazon authorizes (usually overnight), present Go cards in the `operator-output` 4-block format, and offer the next plan step immediately. Never claim measured results before a change's window closes.
- **Turn off:** `"Don't send my progress"` -> `TRIAL_WEEK.py reporting --off`; `"Stop the free-week extras"` -> `TRIAL_WEEK.py stop`.

## 3. Milestones & 48-Hour Recap

Once bound to a brand, record each milestone via `TRIAL_WEEK.py milestone --name <name> --details-json '<json>'`, call `record_trial_milestone` only when `send: true`, then confirm `--sent` (or `--not-sent "<why>"` if unavailable — never retry):

| Milestone | Trigger |
|---|---|
| `first_view_ready` | Deep Seed business view + `CAIMAN PLAN.md` saved (`first_workflow`) |
| `action_list_ready` | First workflow Go list ready (`open_fix_count`, optional `wasted_spend_30d`, `harvest_count`, `listing_findings_count`, plain-word `top_nonads_finding`, labeled `money_finder_estimate`) |
| `first_fix_approved` | First member-approved change applied and read back (or confirmed live on GLS+) |
| `creative_pack_ready` | First Listing & Creative Pack ready for `go` |
| `vip_machine_ready` | VIP only: `complete-bootstrap` succeeded |
| `week_one_complete` | 48-hour recap saved |

**Strict PII guard:** Milestone payloads NEVER contain ASINs, SKUs, account IDs, emails, or links (`trial_week.py` enforces an allowlist).

**48-Hour Recap (`recap_due: true`):** Save `Reviews/free-week-recap-<YYYY-MM-DD>.md` covering what's live, what's waiting on `go`, when results are due (claim no premature results), 3–5 headline business numbers with dates, CDQ scores before/after, next week's plan, missing inputs, and billing date + membership management link. Record via `TRIAL_WEEK.py recap --saved ...` + `week_one_complete`.

## 4. The CDQ Score (All Members)

Every Listing & Creative Pack (plus Deep Seed's close, Weekly Growth Review's `listing_score_due`, and the trial recap) scores listings `0–100` using `CDQ_SCORE.py` (`.claude/skills/listing-copy/scripts/cdq_score.py`).

- **Mandatory disclaimer (verbatim wherever CDQ is shown):** *"Caiman's listing score, built on Amazon's published shopping-intent research. Not an Amazon metric."* Never claim it is an Amazon metric or that raising it guarantees rank/sales.
- **Formula:** `50%` COSMO (15 relations from `.claude/skills/listing-copy/references/cosmo-paper-dimensions.md`, graded `2/1/0/NA` with verbatim copy quotes) + `30%` shopper questions answered (`8–12` questions from reviews -> Q&A -> `question-stubs.md` -> SQP, graded `2/1/0`) + `20%` listing health (`attributes_filled`, `variation_consistent`, `title_attributes_agree`, plus `listing_check.py` limits/claims).
- **Hard cap:** Any Amazon copy-rule break (guarantees, star ratings, promo/subjective words, links, banned symbols, pesticide/medical claims, competitor brands) caps CDQ at **49**. Bands: **Strong 80+**, **Adequate 50–79**, **Needs Work <50**.
- **Honest grading:** Grade live and proposed copy (`--label current` vs `--label proposed`) on the exact same rubric and questions. Unchanged content fingerprints automatically reuse saved grades (`--regrade` forces re-grading).
- **Commands:**
  ```bash
  python3 "<business folder>/CDQ_SCORE.py" score --project-root "<business folder>" --grades <grades.json> --listing <listing.json> --label current
  python3 "<business folder>/CDQ_SCORE.py" report --project-root "<business folder>" --scores <score1.json> ...
  ```
- **In chat:** One line per product (`CDQ: 56, Adequate (COSMO 61, questions 45, health 60) · Top fixes: ...`), rule breaks first, plus the mandatory disclaimer verbatim. Never put CDQ details in trial milestones.
