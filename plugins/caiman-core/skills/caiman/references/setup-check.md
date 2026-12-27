# When the setup check needs help

Give the member one step at a time: the first thing that blocks the work, in plain words. Never ask them to open Terminal (except for Claude Code on a Mac, below), to reinstall the plugin over a sign-in, or to change a network setting before a download was really refused.

## Python

Mac, Linux and Claude's own workspace: `python3`. Windows: `py -3`, else `python` (`python3` opens the Microsoft Store there). If it is missing: `winget install --id Python.Python.3.12 --exact --scope user --accept-package-agreements --accept-source-agreements`.

## No folder, or commands don't run

- **No folder attached:** ask for the one brand folder, or the folder that holds several brands. Not a whole Documents or Dropbox.
- **Errno 35, or a file that won't open:** the folder is online-only. In Dropbox, OneDrive, iCloud or Google Drive, make it available offline.
- **A cloud task linked to a computer:** run the kit's scripts on that computer, in the foreground, with `--max-seconds`.
- **"Workspace unavailable" on Windows:** copy `windows-workspace-fix.cmd` (beside this page) into the business folder as `Fix Claude Workspace.cmd`. The member double-clicks it, clicks Yes, follows the restart if it asks for one, then starts a new task. It leaves `claude-workspace-fix.txt` in the folder: read that if it didn't help.
- **"Workspace unavailable" on a Mac:** Claude menu, Check for Updates, relaunch, attach only the business folder. It needs about 20 GB free. If this Mac can't run it, use Claude Code: Terminal, `curl -fsSL https://claude.ai/install.sh | bash`, open Terminal again, `cd` to the folder, `claude`, then `/mcp` to sign in to `caiman-amazon`.
- **Nothing runs at all:** read `RELEASE_MANIFEST.json` and `outputs/v2/decision_package.json` with the file tools, answer from them, and say what couldn't be checked.

## The connector is missing or refused

1. Check that the Claude app uses the same email as Claude on the web.
2. Customize, Connectors, `caiman-amazon`: Connect, with the caimandata.ai login.
3. Start a new task with the folder.
4. Still missing: Settings, Capabilities, and let connectors be available in new chats.

An older "Caiman" connector that fails can be removed, but if scheduled tasks use it, point them at `caiman-amazon` first. **Seller Central to reconnect:** the member clicks Reconnect Seller Central on that store's own row. Add another store makes a second one.

## Downloads refused

A 403 from the proxy while the connector works: Settings, Capabilities, Create and edit files. Turn on "Use the internet while making files" and add `tools.caimandata.ai` under Allowed websites. On Team or Enterprise the organization's owner does it. It counts from the next task. A 403 on one link means the link expired: ask for a new one. A 5xx means try again later. Meanwhile work from saved files, or install a kit zip the member saved from Get Caiman (`kit-sync`, `--zip`).

## `.claude/skills/` can't be written

`why: locked` means another program holds the folder: close it and install again. Otherwise the member does it once: open the kit zip, show hidden files (Cmd+Shift+. on a Mac), rename the folder's `.claude/skills` to `skills-old`, copy the zip's `skills` in, and start a new chat.

## Approvals and old copies

Reads can be on "Always allow"; writes stay on "Needs approval". Old copies of Caiman skills in the member's account are listed as `old_skills`: use the folder's own, and say once how to delete the others.
