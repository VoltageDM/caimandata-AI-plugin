# Several brands in one folder

Each brand keeps its own business folder, kit, Amazon account and rules. The folder above them only holds them: never install a kit there.

- **Never mix brands.** Work inside one brand's folder at a time, with its own `brand_slug`. One brand's numbers, IDs or files never go into another's.
- **One brand's trouble never stops the others.** Say what is wrong and go on.
- **A go counts only for the lines it names.** Start each line with the brand.

The scripts are in this skill's `scripts/`; `python3 workspace.py --help` shows them all.

| Ask | Do |
|---|---|
| Daily checks for all brands | `next --session <name>` gives one brand and its reads. Do the Daily Check in its folder, then `done <brand>` and `next` again until nothing is left. On Mondays, or for the weekly review, add `--week`. |
| How are they all doing? | `status`: each brand's day, and one page for all of them |
| One brand | Work in its folder. If it isn't clear which one, ask once. |
| Update every kit | Download one kit for each membership, then `update --zip <zip>`. Repeat it while it answers partial. |

- `next` holds a brand for one session for 45 minutes, so several sessions can share the work. A brand is done when Caiman V2 built its package today on yesterday's numbers. A run that stopped is carried on by asking for `next` again.
- **Queue every brand's slow reports first,** all of a brand's ad reports in one go, then work the brands as they arrive.
- **Then work ahead, once for all of them.** `status` names the two pages with the most profit in them across the brands (`pages_to_finish`). Do each in its own folder, a fresh agent for each when you can start one, and run `status` again.
- **Finish with one message:** a line for each brand (sales, profit, what changed), then what is ready for a go, numbered, the most profit first, each with its brand. The page `status` makes has it all to tick and copy once.
- Rules for every brand go in `WORKSPACE RULES.md`. A brand's own `CLIENT_RULES.md` wins. A line "Brands left out: ..." keeps a brand out of runs.
- Two folders for one store: ask which one is live, and leave the other out.
