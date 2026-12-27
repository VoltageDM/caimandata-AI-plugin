# The free week

Only for a member on Caiman's seven-day trial, never in a scheduled run. Run `check` once a session, after the setup check. In the brand's folder the script is `TRIAL_WEEK.py`; before a kit is there it is this skill's `scripts/trial_week.py`.

```bash
python3 TRIAL_WEEK.py check --project-root "<folder>" --connector-brands-json @<file with the whole list_brands answer>
```

- `none` or `check_failed`: say nothing about a free week.
- `start`: run `start` with the same arguments, after any kit update. With `announce: true`, open with the message below.
- `active`: work at full speed. `recap_due: true`: the recap comes first. `needs_brand: true`: once the member says which store it is, `bind --brand-slug <slug>`.

**Opening, in two or three sentences:** what this week brings (the dashboard, the plan, the first changes to approve, better listings, a stock plan) and when it ends. Always add: *"While the free week runs, I let Caiman know when you reach each step, with a few headline numbers such as ad spend on searches with no orders, so your emails match where you are. Never product IDs or account numbers. Say 'don't send my progress' any time to turn that off."* Then `reporting --off` does it, and `stop` ends the week's extras.

**Milestones.** Record each when it happens with `milestone --name <name> --details-json '<json>'`. Call `record_trial_milestone` only when it answers `send: true`, then confirm with `--sent`, or `--not-sent "<why>"`. No ASIN, SKU, account number, email or link goes in one.

| Name | When |
|---|---|
| `first_view_ready` | The first dashboard is built (`first_workflow`) |
| `action_list_ready` | The first list of moves is ready (`open_fix_count`, and what you know of `wasted_spend_30d`, `harvest_count`, `listing_findings_count`) |
| `first_fix_approved` | The first approved change is made and read back |
| `creative_pack_ready` | The first new listing or images are ready to approve |
| `week_one_complete` | The recap is saved |

**Recap, in the last two days:** save `Reviews/free-week-recap-<date>.md` with what is live, what waits for a go, when each result can be read, the headline numbers with their dates, next week's plan, what is still missing, and the billing date with the link to manage the membership. Don't claim a result before its days are over. Then `recap --saved <file>`.
