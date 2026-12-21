# Tiers: VIP vs GLS+

The folder's `ENTITLEMENTS.json` (`plan_tier`: `vip` or `gls_plus`) records the tier. The Caiman server only serves the kit matching the member's tier; if their membership changes, `kit-sync` switches the folder after member confirmation.

| Capability | Caiman GLS+ | Caiman VIP |
|---|---|---|
| Amazon Ads | Connected via Caiman connector | Connected via Caiman connector |
| Seller Central data | Member downloads (`MANUAL DATA GUIDE.md`) | Connected via Caiman connector |
| Seller Central changes | Prepared for member to apply | Applied via connector after explicit `go` |
| Scheduled routines | Caiman Dashboard daily refresh only (OFF until approved; read-only) | OFF until approved; never mutate Amazon |
| Verified-dollar ledger | No | Yes (USD only) |
| Setup helper | `GLS_GUIDED_SETUP.py` | `GUIDED_SETUP.py` |

## Hard Tier Boundaries

- **GLS+ exports only:** Read Seller Central strictly from member downloads (Business Report by child ASIN, FBA inventory, SQP export, Category Listings Report). Ask only for the files the active step needs in one message with exact clicks while continuing Ads work. Never call Seller Central API tools on GLS+, even if listed.
- **VIP outside USD:** VIP Machine and `BUILD_OPERATING_VIEW.py` run in USD only. Do not convert currencies or alter settings to bypass the check. Record currency in `CLIENT_RULES.md` / `brand_policy.json`, tell the member once, and use `READ ONLY REVIEW.md` + Caiman V2 (`python3 -m caiman_v2 run --brand-dir . --out-dir outputs/v2`).
- **Refused connector tool:** Tell the member plainly what could not be read, then use exports (GLS+) or ask to reconnect (VIP). Never retry in a loop or switch connectors.
- **Unclear tier (no kit yet):** Call `get_kit_download` for `vip`, then `gls-plus`. Never infer tier from available tools.
