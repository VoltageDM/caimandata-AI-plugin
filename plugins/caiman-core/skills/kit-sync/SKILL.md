---
name: kit-sync
description: "Installs or updates a member's Caiman kit (scripts and guides) in their business folder. The member's own files stay as they are, and every replaced kit file is kept in _previous-kit. (Caiman 1.4.1)"
---

# Install or update the kit

1. **Find the folder.** It holds `CLIENT_RULES.md` or `RELEASE_MANIFEST.json`, or it is the new, empty folder the member chose for this business. Nothing here? `python3 ../caiman/scripts/workspace.py find --workspace "<folder>"` looks three levels down. For several brands use `workspace.py update` (`../caiman/references/workspace.md`).
2. **See what is there:** `python3 scripts/kit_sync.py status --folder "<folder>"`. When it says an earlier kit's files, rules or instructions are still there, `python3 scripts/kit_sync.py tidy --folder "<folder>"` puts them aside. That needs no download.
3. **Download.** Call `get_kit_download` for the membership (`vip` or `gls-plus`) and give the installer its link and SHA-256. Unsure which membership? Ask for `vip`, then `gls-plus`: the server serves only the member's own. The link is a password: give it on stdin, and never show or save it.
   ```bash
   python3 scripts/kit_sync.py install --folder "<folder>" --sha256 "<sha256>" --max-seconds 60 --url - <<< "<link>"
   ```
   A zip the member saved from Get Caiman works too: `--zip "<file>"`. When downloads are refused: `../caiman/references/setup-check.md`.
4. **Repeat it while it answers partial** (exit 1): it carries on. It ends by reading the folder's saved reports into the database, so the next Daily Check starts current.
5. **Say in one sentence** what changed, name any file the member had edited and where their copy is, then run the setup check again.

## Good to know

- Only kit files are replaced, and the old ones move to `_previous-kit/<date>/`. Reports, outputs, rules, notes and data stay. In `CLAUDE.md` only Caiman's marked block changes. In `CLIENT_RULES.md` Caiman's own old rules come out, and every line of the owner's stays.
- A damaged database is rebuilt from the saved reports, and the damaged file is kept beside it. If it says `database_needs_attention`, close other Caiman sessions on this folder and repeat. Never delete a lock, a journal or the database by hand.
- A different membership's kit needs the member's yes, then `--switch-tier`.
- The kit has no skills of its own: an update moves the old ones out of `.claude/skills/` and leaves the member's. For an old copy `status` still finds: ask, then `move-aside --folder "<folder>" --path ".claude/skills/<name>"`.
- Never ask a member to upload a skill.
