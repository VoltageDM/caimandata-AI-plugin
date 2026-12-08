# Product Launch

Start launch work only when the member explicitly asks to launch a product (with or without an ASIN). Low sales on an existing product are not a launch.

## Tier Routing

- **VIP:** Check saved launch drafts with `python3 "<business folder>/LAUNCH_WORKFLOW.py" status --project-root "<business folder>"`. The kit's `Launch Cockpit/` page is a local planning preview only (does not connect to Amazon — say so). Save launch artifacts inside the business folder.
- **GLS+:** No Launch Cockpit. Run launch prep using `sqp-structure`, `listing-copy`, `image-aplus`, and the member's Seller Central exports.

## Launch Ads Judgment

A launching product has no ad history (`<30` ad clicks), so never invent a conversion rate:

1. Generate launch-week bids via `.claude/skills/advertising/scripts/bid_calculator.py starting-bids` (starts at Amazon's suggested median bid; falls back to ad-group/campaign/product median; caps only where saved SQP market CVR cannot pay at `2x` launch ACoS).
2. Set every launch campaign to **Dynamic bids — down only**, **Amazon placements only**, and write Day 7 as the campaign stop-line date so live numbers take over via Daily Check / Weekly Review.
3. Wait for explicit member `go` on the exact preview before creating any campaign (even paused), then read back and log.
