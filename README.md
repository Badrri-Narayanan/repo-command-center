# ⌘ Repo Command Center

[![CI](https://github.com/Badrri-Narayanan/repo-command-center/actions/workflows/ci.yml/badge.svg)](https://github.com/Badrri-Narayanan/repo-command-center/actions/workflows/ci.yml)

**One dashboard for every git repo in a folder.** See which repos are behind, dirty, or on the wrong
branch at a glance, then pull, switch, stash, or open them in your editor, one at a time or dozens at once.

![Repo Command Center showing nine repositories as tiles with branch, status badges and actions](docs/screenshot.png)

- **Zero install:** Python standard library and vanilla JS only. No `pip`, no `npm install`, no build step.
- **Cross-platform:** macOS, Linux and Windows (tested on all three in CI). Needs Python 3.9+ and git.
- **Fast:** status for ~100 repos loads in about 1.5 seconds.
- **Safe by default:** fast-forward-only pulls, never deletes unmerged work, never hangs on a password prompt.

---

## Why

If you work across many microservices, deploy repos and libraries, your mornings look like this:

```bash
for d in */; do (cd "$d" && git switch main && git pull); done   # ...and then untangle the failures
```

Repo Command Center replaces that with a page where every repo is a tile showing its branch, how far
behind or ahead it is, uncommitted changes and stashes. You can filter to the repos that need attention
and act on all of them with one click, with per-repo results, so nothing fails silently.

## Quick start

**One file:** download `rcc.pyz` from the
[latest release](https://github.com/Badrri-Narayanan/repo-command-center/releases/latest). It's the whole app,
and it needs only Python 3.9+ and git:

```bash
cd ~/code                                         # any folder that contains git repos
python3 ~/Downloads/rcc.pyz                       # opens http://127.0.0.1:8765
```

Every command in this README works the same way with `python3 rcc.pyz` in place of `python3 server.py`.

**From a clone,** to follow changes or work on it:

```bash
git clone git@github.com:Badrri-Narayanan/repo-command-center.git ~/tools/repo-command-center

cd ~/code                                         # any folder that contains git repos
python3 ~/tools/repo-command-center/server.py     # opens http://127.0.0.1:8765
```

Add an alias so it's one word from anywhere:

```bash
# ~/.zshrc or ~/.bashrc
alias rcc='python3 ~/tools/repo-command-center/server.py'
```

```powershell
# Windows: PowerShell profile
function rcc { py $HOME\tools\repo-command-center\server.py @args }
```

Then just `cd ~/code && rcc`, or `rcc ~/code`.

## Usage

```
python3 server.py [FOLDER] [--depth N] [--port PORT] [--no-browser]
```

| Option | Default | Description |
|---|---|---|
| `FOLDER` | current directory | Folder containing your repos |
| `--depth N` | `1` | Folder levels to search (1–4). Use `2` for `~/code/<org>/<repo>` layouts |
| `--port PORT` | `8765` | Starting port; the next free one is used if it's taken |
| `--no-browser` | off | Don't open a browser tab automatically |

You can also switch folder or depth at runtime: **click the folder path in the header**. Recent folders are remembered.

### Without the browser

The same status and operations run headless, for scripts, cron jobs or a quick look from the terminal:

```
python3 server.py COMMAND [FOLDER] [--depth N] [filters] [--json] [--jobs N]
```

| Command | What it does |
|---|---|
| `status` | Prints a table of every repo: branch, behind/ahead, changes, stashes, last fetch |
| `fetch` | `git fetch --all --prune` |
| `pull` | `git pull --ff-only` on the current branch |
| `sync` | Morning sync: fetch → switch to the default branch → `pull --ff-only`. A repo with uncommitted changes stays on its branch and gets its default branch updated in place |
| `switch-default` | Switch to each repo's default branch |
| `update-default` | Fetch, then fast-forward each repo's default branch without switching to it |
| `digest` | Your own commits in every repo since the last workday, for a standup (see [Standup digest](#standup-digest)). `--since YYYY-MM-DD` picks another date |

Filters are the dashboard's chips: `--behind`, `--ahead`, `--dirty`, `--off-default`, `--has-stash`, `--stale`,
`--errors`, plus `--name GLOB` (repo name) and `--search TEXT` (repo or current branch contains it). Given
together, a repo must match all of them.

```bash
rcc status ~/code --dirty                 # what have I left uncommitted?
rcc pull ~/code --behind                  # fast-forward only what's stale
rcc status ~/code --search OFF-1234       # every repo with a branch for this ticket
rcc fetch ~/code --json | jq '.summary'   # for scripts
rcc digest ~/code                         # what did I do since Friday / yesterday?
```

The safety rules are the dashboard's: pulls are fast-forward only, repos with uncommitted changes are skipped
rather than switched, and git never waits for a password. `--jobs` sets how many repos run at once (default 6).
The exit code is `0` when every repo was ok or skipped and `1` when any failed. Failed repos print git's output.
With no command, `server.py` starts the dashboard as before (`serve` is the explicit name).

#### Scheduling a morning sync

`sync` switches clean repos to their default branch. If you'd rather nobody moves your branches, schedule
`fetch` followed by `pull --behind` instead.

```bash
# crontab -e: weekdays at 08:30
30 8 * * 1-5  /usr/bin/python3 $HOME/tools/repo-command-center/server.py sync $HOME/code --depth 2 >> $HOME/rcc-sync.log 2>&1
```

On macOS, a LaunchAgent does the same and runs at the next wake if the Mac was asleep at 08:30. Save this as
`~/Library/LaunchAgents/local.rcc.sync.plist`, adjust the paths, and run
`launchctl load ~/Library/LaunchAgents/local.rcc.sync.plist`:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>local.rcc.sync</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/python3</string>
    <string>/Users/you/tools/repo-command-center/server.py</string>
    <string>sync</string>
    <string>/Users/you/code</string>
    <string>--depth</string><string>2</string>
  </array>
  <key>StartCalendarInterval</key><dict><key>Hour</key><integer>8</integer><key>Minute</key><integer>30</integer></dict>
  <key>StandardOutPath</key><string>/Users/you/Library/Logs/rcc-sync.log</string>
  <key>StandardErrorPath</key><string>/Users/you/Library/Logs/rcc-sync.log</string>
</dict>
</plist>
```

**SSH keys:** a scheduled job may not see the SSH agent of your login session (cron jobs never do). Git runs
with SSH `BatchMode`, so those repos fail fast with *Permission denied (publickey)* instead of hanging. Use a
key the job can load without a prompt, for example one stored in the macOS keychain (`UseKeychain yes` and
`AddKeysToAgent yes` in `~/.ssh/config`), and check the log after the first run.

### For AI agents (MCP)

`rcc mcp` serves the repos to an AI agent such as Claude Code over the
[Model Context Protocol](https://modelcontextprotocol.io), on stdin/stdout. Register it once:

```bash
claude mcp add repos -- python3 /path/to/repo-command-center/server.py mcp ~/code --depth 2
```

Then ask things like *which repos are behind?*, *what's uncommitted in payments-api?* or *which repos are on
the OFF-1234 branch?*

| Tool | What it does |
|---|---|
| `list_repos` | Status of every repo, with the dashboard's filters (`behind`, `dirty`, `ahead`, `offdefault`, `stash`, `stale`, `error`), a name glob and a search on repo or branch name |
| `repo_status`, `list_branches`, `changes` | One repo's status, branches, and uncommitted files |
| `log` | One repo's commits: current branch, all branches, incoming (not pulled) or outgoing (not pushed), with search |
| `fetch`, `pull`, `sync`, `switch` | Only with `--allow-write`. The same operations as the dashboard, on the repos named |

It's **read-only unless you add `--allow-write`**. Even then it can't drop stashes, prune or delete branches,
or open other programs, and `pull` never merges. It speaks protocol version 2026-07-28 (`server/discover`) and
the earlier `initialize` handshake (2025-11-25 back to 2024-11-05).

## Features

### Every repo at a glance

| Signal | Meaning |
|---|---|
| `⎇ main` (green) / `⎇ feat/x` (amber) | On the default branch / on another branch (default auto-detected from `origin/HEAD`) |
| `↓ 3` `↑ 2` | Behind / ahead of upstream |
| `± 4` `? 5` | Modified tracked files / untracked files |
| `⧉ 1` | Stash entries you may have forgotten |
| `⚠ conflicts`, `no upstream`, `✓ clean` | Self-explanatory |
| Amber / red left edge | Needs attention / error or conflicts. Sorted to the top by default |

Each tile also shows the last commit (message, author, age) and **when the repo was last fetched**.

### Live tiles

While the page is visible, it checks every 3 seconds whether any repo changed and redraws only the tiles
that did. A commit, stage, stash, branch switch, fetch, pull or push made in a terminal or your IDE shows
up within a few seconds, and a repo added to or removed from the folder reloads the grid. The check runs
no git command: the server compares the timestamps and sizes of a few files under `.git` (`HEAD`, the
index, `FETCH_HEAD`, the reflogs). Editing a file without running git changes nothing there, so those
edits show up when you come back to the tab after 30+ seconds away, or press `r`.

### Per-repo actions

- **Pull:** `git pull --ff-only`
- **→ main:** switch to the repo's default branch
- **Fetch:** `git fetch --all --prune`
- **Branch ▾:** searchable picker of local and remote branches, newest first
- **Open in** VS Code, Cursor, IntelliJ, plus your file manager and terminal (only installed tools are shown)
- **GH / GL / BB:** open the repo on GitHub, GitLab or Bitbucket, with links to PRs/MRs, CI, and *open a PR for this branch*
- **Log:** open the inspector (history, changes, stashes, tags; see below)
- **⋯ menu:** update the default branch in place, stash (incl. untracked), pop stash, prune branches, your own
  commands (see [Your own commands](#your-own-commands)), inspector tabs, copy path, refresh

### Pruning branches

**Prune branches…** (in ⋯ and in bulk **More ▾**) opens a preview of the local branches it would delete,
grouped by repo:

- **merged**: fully merged into the default branch. Deleted with `git branch -d`.
- **remote deleted**: its upstream was deleted on the remote, which is how squash- and rebase-merged
  branches look after a fetch (`git branch --merged` can't see those). Deleted with `git branch -D`. The
  preview says how many of its commits aren't on the default branch by hash, so you can spot one that
  was deleted on the remote without being merged.

Everything starts ticked; untick what you want to keep. **Fetch first** refreshes the remote state so newly
deleted remote branches show up. The current branch, the default branch and branches checked out in
another worktree are never listed, and the server re-checks every name before deleting it. Each prune's
entry in the **Activity log** has an **Undo** button that recreates the deleted branches at their old commits.

### Inspector: history, changes, stashes and tags

Click **Log** on a tile (or its last-commit line, or a badge) to open a read-only inspector for that repo:

| Tab | What you see |
|---|---|
| **History** | Commit log with branch and tag labels. Switch between *This branch*, *All branches*, **↓ Incoming** (exactly what Pull will bring in) and **↑ Outgoing** (unpushed). Filter by author from a picker (you're first, as *Me*) or by clicking any author's name; search messages (matches highlighted) or `@name` for authors, and combine the two. Each commit shows its full diff, with *Copy hash*, *Copy diff* and *Open on web* |
| **Changes** | Conflicted, staged, unstaged and untracked files, each with its diff. **View file** shows the whole file, read-only |
| **Stashes** | Every stash entry and its contents (including stashed untracked files). **Apply** keeps the entry; **Drop** asks first |
| **Tags** | Newest first, annotated or lightweight, with the tagged commit. The latest tag reachable from HEAD is marked |

Badges are shortcuts: `↓` opens incoming commits, `↑` unpushed ones, `±`/`?`/`⚠` the changes, `⧉` the stashes.
In the inspector, `j`/`k` (or arrows) move through the list and `1`–`4` switch tabs. Apart from stash
Apply/Drop, nothing in the inspector changes the repo.

### Standup digest

**📝 Standup** (or the `d` key) answers "what did I do, and what changed?" across every repo:

- **Your commits since** the last workday (Friday on a Monday, otherwise yesterday; pick any date). Commits on
  any local or remote branch whose author email is your `git config user.email` in that repo, merges left
  out, grouped by repo with a branch each is on. Uses the commit date, so work you rebased or amended counts
  as when you did that. Repos with nothing, or with no `user.email` set, are listed under the groups.
- **Pulled in this session**: the commits that Pull, Morning sync or Update default brought into each repo
  since the page was opened, with their authors. Several pulls of the same branch add up.
- **Copy as text** puts a plain-text version on the clipboard, ready for a chat or a standup note.

`rcc digest ~/code` prints the first part in the terminal (`--json` for scripts).

### Tickets view

**🎫 Tickets** (or the `t` key) swaps the tiles for a table of every ticket key found in branch names across
all repos, newest activity first. Each row shows, per repo:

- the branch for that ticket, with **●** when it's checked out (if a repo has several, the checked-out one,
  else the newest local one; the others are listed on hover)
- ↑ unpushed and ↓ behind counts, *not pushed*, *remote deleted* or *remote only*
- *± uncommitted* when the branch is checked out with changes
- **PR ↗**: the forge's page for opening (or finding) a PR for that branch

And per ticket:

- **Switch N**: switches every repo that isn't on its branch for the ticket yet. Remote-only branches get a
  local tracking branch; repos with uncommitted changes are skipped, as with any switch.
- **Select**: back to the tiles with just those repos selected, ready for Pull, Sync or any bulk action.
- **VS / Cu / IJ…**: open all of the ticket's repos in an editor.

The search box filters tickets by key, repo or branch. Keys are found with `[A-Z][A-Z0-9]+-\d+`
(`PROJ-123`, `OFF-1234`). Set your own pattern and a link for each key in the
[config file](#configuration):

```json
{
  "ticketPattern": "(?:PAY|OFF)-\\d+",
  "ticketUrl": "https://example.atlassian.net/browse/{key}"
}
```

Keys are shown in upper case, so a pattern such as `[A-Za-z]+-\d+` puts `feat/off-12` and `fix/OFF-12` on
one ticket. A pattern or URL that isn't valid is ignored with a warning at startup.

### Group operations

Select repos with checkboxes, **All visible**, or the `a` key, then run:

| Action | What it does |
|---|---|
| **☀ Morning sync** | `fetch` → switch to default branch → `pull --ff-only`, per repo. Repos with uncommitted changes stay on their branch; their default branch is updated in place |
| **Pull** | Fast-forward each repo's current branch |
| **→ Default branch** | Switch every selected repo to its own default branch |
| **Checkout…** | Switch every selected repo to a named branch (repos without it are skipped) |
| **Fetch / Update default / Stash / Pop / Prune / Open** | Under the bulk bar and **More ▾** |
| **Run *your command*** | In **More ▾**: runs one of [your own commands](#your-own-commands) in every selected repo, two at a time |

Up to 6 repos run in parallel, each with its own spinner and result line (ok / skipped with reason /
failed). A summary toast shows totals, and the **Activity log** keeps the full git output.

### Filters and recipes

Filter chips: **Behind · Uncommitted · Unpushed · Off default · Has stash · Not fetched 24h+ · Errors · Pinned · Selected**.
They combine with search (which also matches branch names) and **All visible**:

- *Update only what's stale:* **Behind** → All visible → Pull
- *Get everything back on main:* **Off default** → All visible → → Default branch
- *Find forgotten work:* **Unpushed**, **Uncommitted**, **Has stash**
- *Work on one ticket across repos:* **🎫 Tickets** → **Switch** to put every repo on its branch → **Select** to pull or sync them

### Keyboard

| Key | Action |
|---|---|
| `/` | Focus search |
| `a` | Select all visible tiles |
| `Esc` | Close popup → leave search → clear selection |
| `r` | Refresh status (local only, no network) |
| `t` | Tickets view on / off |
| `d` | Standup digest |
| `?` | Open the in-app guide |
| `j` / `k`, `/`, `1`–`4` | In the inspector: next / previous item, search, switch tab |

## Configuration

Editors and tools are detected automatically:

| Tool | macOS | Linux | Windows |
|---|---|---|---|
| VS Code / Cursor / IntelliJ | CLI on `PATH` (`code`, `cursor`, `idea`) or the `.app` | CLI on `PATH` | CLI on `PATH` |
| File manager | Finder | `xdg-open` | Explorer |
| Terminal | iTerm if installed, else Terminal | gnome-terminal, konsole, xfce4-terminal, x-terminal-emulator | Windows Terminal, else cmd |

Add, relabel or hide tools in `~/.repo-command-center.json`:

```json
{
  "openers": [
    { "id": "sublime", "label": "Sublime Text", "short": "ST", "cmd": ["subl", "{path}"] },
    { "id": "pycharm", "label": "PyCharm",      "short": "PC", "cmd": ["pycharm", "{path}"] },
    { "id": "terminal", "cmd": ["open", "-a", "Warp", "{path}"] },
    { "id": "cursor", "cmd": null }
  ]
}
```

- `{path}` is replaced with the repo's folder.
- `"kind": "editor"` (default for new tools) adds a button on every tile; `"kind": "system"` lists it only in the ⋯ menu.
- `"cmd": null` hides a built-in tool.

### Your own commands

Run your test suite, build or linter in one repo or across a selection, from the same config file:

```json
{
  "commands": [
    { "id": "test", "label": "Gradle test", "cmd": ["./gradlew", "test"], "timeout": 600 },
    { "id": "lint", "label": "ESLint",      "cmd": ["npx", "eslint", "."] },
    { "id": "ci",   "label": "make ci",     "cmd": ["make", "-C", "{path}", "ci"] }
  ]
}
```

- They appear as **Run *label*** in each tile's ⋯ menu and in bulk **More ▾**, and always ask before running.
- `id`: letters, digits, `-` and `_`. `label` defaults to the id. `timeout` is in seconds (default 300, at
  most 3600); a command that runs longer is stopped, along with anything it started.
- Each runs in the repo's folder **without a shell** (no pipes, `&&` or `~`; put those in a script and run the
  script), with no input, two repos at a time. `{path}` is replaced with the repo's folder.
- The tile shows the exit status (`exit 0 after 12s`, `failed: exit 1 after 40s`, `timed out after 600s`);
  the **Activity log** has the output (the last 100,000 characters).
- The page only knows each command's id and label. Commands come only from this file: the browser can ask to
  run one by id, but can't define or change one. Edit the file and restart the server to pick up changes.

### Changing the "uncommitted changes" policy

When a switch hits a repo with uncommitted tracked changes, that repo is **skipped** and the reason is
shown on its tile. Morning sync doesn't skip it: the repo stays on its branch and its default branch is
fast-forwarded in place, e.g. `main updated: 3 new commit(s); stayed on feat/x (2 uncommitted change(s))`.
**Update main** in the ⋯ and **More ▾** menus does the same for any repo, dirty or not. The rule lives in `SwitchPolicy` (`rcc/policy.py`). To auto-stash
instead, subclass it (the docstring has a ready-made `AutoStashPolicy`) and pass it to `Operations` in
`rcc/cli.py`.

## How it works

```
┌──────────────── browser ────────────────┐        ┌───────────── rcc/ ────────────────┐
│ rcc/ui/static/js (ES modules, no CDN)   │  HTTP  │ ThreadingHTTPServer on 127.0.0.1  │
│ • one status request per repo (×10)     │ ─────▶ │ • GET  /api/repos, /api/status,   │
│ • one op request per repo (×6) so each  │ ◀───── │        /api/branches, read-only   │
│   tile gets its own spinner + result    │  JSON  │        /api/log, authors, commit, │
│ • inspector: read-only views per repo   │        │        changes, diff, file, stash,│
│ • polls /api/fingerprints every 3 s     │        │        stashes, tags, fingerprints│
│                                         │        │ • POST /api/op, /api/root         │
└─────────────────────────────────────────┘        │ • runs `git -C <repo> …` per call │
                                                   └───────────────────────────────────┘
```

- Status comes mainly from one `git status --porcelain=v2 --branch` call per repo (branch, upstream,
  ahead/behind and file counts together), plus small calls for the last commit, stashes and remote URL.
- The server is stateless: each request names one repo and one operation. Bulk work is fanned out by
  the browser, which is what gives per-tile progress for free.
- Settings like pins, sort and recent folders live in your browser's `localStorage`.

### Code structure

Both halves are small single-purpose classes with their dependencies passed in, so tests can hand
in fakes (a fake OS, git runner, launcher, `fetch` or storage) instead of patching globals.

| Python (`rcc/`) | Responsibility |
|---|---|
| `gitcmd.py` | `Git` runs git non-interactively → `GitResult` |
| `explorer.py` | `Explorer`: read-only log, commit, changes, diff, file, stashes, tags, your commits since a date (input-validated, size-capped) |
| `repository.py` | `Repository` (one repo's queries), `RepoStatus`, `PorcelainParser`, `Commit`, `web_url()` |
| `workspace.py` | `Workspace`: the managed folder, repo discovery (depth, skips), changing folder |
| `operations.py` | `Operations`: fetch, pull, switch, checkout, sync, update default in place, stash, prune, open → `OpResult` |
| `policy.py` | `SwitchPolicy`: what to do with uncommitted work before switching |
| `openers.py` | `Platform` (what's installed), `Opener`, `OpenerRegistry` (+ config overrides) |
| `commands.py` | Your own commands: `Command`, `CommandRegistry` (from the config file), `CommandRunner` (no shell, time limit, capped output) |
| `tickets.py` | `TicketSettings`: the ticket key pattern and link from the config file, checked at startup |
| `web.py` | `App` (the API, HTTP-agnostic), `RequestHandler`, `StaticAssets`, `make_server()` |
| `cli.py` | Argument parsing, wiring, startup banner, headless commands |
| `bulk.py` | `BulkRunner`: one status or operation per repo on a thread pool, failures isolated per repo |
| `filters.py` | `RepoFilter`: the dashboard's filter chips, name globs and search, for headless commands |
| `report.py` | Plain-text tables and summaries for headless output |
| `mcp.py` | `McpServer`: the MCP protocol over stdio (JSON-RPC, version negotiation, tools/list, tools/call) |
| `mcp_tools.py` | `RepoTools`: the tools an agent can call, their input schemas, and the read-only/write split |

| JavaScript (`rcc/ui/static/js/`) | Responsibility | Unit tested |
|---|---|---|
| `model.js` | `RepoStore` (all UI state), filters, attention score, sorting | ✓ |
| `runner.js` | `OperationRunner`: loads statuses, runs ops with limited concurrency, tallies | ✓ |
| `api.js` | `ApiClient`: token-authenticated calls to the server | ✓ |
| `view.js` | Pure functions that build HTML (tiles, badges, menus, log entries) | ✓ |
| `forge.js` | GitHub / GitLab / Bitbucket links | ✓ |
| `diff.js` | Unified-diff parser (incl. git's quoted file names), porcelain grouping | ✓ |
| `inspector-view.js` | Pure HTML for the inspector (lists, commit detail, diffs, file view) | ✓ |
| `live.js` | `LiveTiles`: polls fingerprints and refreshes the tiles whose repo changed on disk | ✓ |
| `prune-view.js` | Pure HTML for the prune preview, and grouping the ticked branches by repo | ✓ |
| `tickets.js` | Ticket keys from branch names, grouping across repos, which branch to switch to | ✓ |
| `tickets-view.js` | Pure HTML for the Tickets view | ✓ |
| `digest.js` | Standup digest: last workday, combining pulls, the dialog's HTML and the copied text | ✓ |
| `util.js` | Escaping, time-ago, concurrency pool, `Prefs` (localStorage) | ✓ |
| `dashboard.js`, `inspector.js`, `prune.js`, `ticket-board.js`, `digest-dialog.js`, `popover.js`, `help.js`, `main.js` | DOM wiring and events | browser-checked |

## Security

The server executes git commands, so it's locked down:

- Listens on **`127.0.0.1` only**, never on your network.
- Every API call needs a **random per-run token** embedded in the page. Other websites can't read the
  page, so they can't get the token. Programs running on your own machine can, by requesting the page
  from `127.0.0.1`: anything you run locally can already run git in your repos, so this adds no new access.
- A **Content-Security-Policy** lets the page run only the app's own scripts and styles, so a hostile repo
  or branch name that slipped past escaping still couldn't execute code with the token.
- The **`Host` header is checked**, which blocks DNS-rebinding attacks.
- Your own commands are defined only in `~/.repo-command-center.json`. The API runs them by id and never
  accepts a command line, so a request can't run anything you didn't put in that file.
- Commands run **without a shell**, with arguments as lists. Branch names are validated with
  `git check-ref-format`, and repo names must match a discovered repo (no path traversal).
- Inspector endpoints only accept commit hashes (never ref names that could be read as options), diff only
  files git reports as changed, refuse working-tree paths outside the repo, and cap diff and file sizes.
- Git runs with `GIT_TERMINAL_PROMPT=0` and SSH `BatchMode`, so it fails fast instead of waiting for credentials.
- `rcc mcp` has no network listener at all: it talks only to the program that started it, read-only unless
  started with `--allow-write`.

## Troubleshooting

| Problem | Fix |
|---|---|
| "No git repositories found" | Repos are nested deeper: use `--depth 2`, or click the folder path and change depth |
| Pull says *not possible to fast-forward* | Your branch has diverged from upstream. Resolve it in your IDE or terminal (by design, nothing is merged for you) |
| Pull or fetch fails with *Permission denied (publickey)* | Git can't use your SSH key non-interactively. Load it into your agent (`ssh-add`) or check `~/.ssh/config` |
| An editor button is missing | Its CLI isn't on `PATH`. Install the shell command (e.g. VS Code: *Shell Command: Install 'code'*) or add it in `~/.repo-command-center.json` |
| Pins and settings reset | They're stored per browser and port. Use the same `--port` to keep them |

## Project layout

```
server.py              Launcher (python3 server.py ..., same as python3 -m rcc ...)
rcc/                   Python package: the server (see "Code structure")
rcc/ui/index.html      Page markup and the in-app guide
rcc/ui/static/css/     Styles (light + dark theme via prefers-color-scheme)
rcc/ui/static/js/      ES modules: model, runner, api, view, forge, util + DOM wiring
scripts/build_pyz.py   Builds the single-file rcc.pyz
tests/test_*.py        Python tests (unittest + real temporary git repos)
tests/js/*.test.js     JavaScript tests (node:test)
tests/e2e/             Browser smoke test (Playwright, test-only)
.github/workflows/     CI: lint + type-check, Python on Linux/macOS/Windows × 3.9/3.15, JS on Node 22;
                       release: on a version tag, every check, then build, run and publish rcc.pyz
package.json           Only declares ES modules and test scripts. No dependencies
ruff.toml, mypy.ini    Lint and type-check settings (development only)
docs/                  README assets
```

## Testing

Both suites use only built-in tooling: `unittest` for Python, `node:test` for JavaScript. Every push and
pull request runs them in GitHub Actions (badge at the top).

### Python

Git-facing tests build real throwaway repos (a bare "remote", a clone, and a second clone that pushes
upstream commits), so pull, switch, stash, prune, conflicts and worktrees run against real git. Your own
git config is ignored during the run. Everything else uses injected fakes.

```bash
python3 -m unittest discover -s tests -v
```

Coverage (currently **100% line and branch** for `rcc/`; the build fails below 95%):

```bash
# with uv: nothing to install globally
uv run --with coverage coverage run -m unittest discover -s tests
uv run --with coverage coverage report        # or: coverage html → htmlcov/index.html

# or with pip
pip install coverage && coverage run -m unittest discover -s tests && coverage report
```

| Area | What's covered |
|---|---|
| Git status | Porcelain parsing in isolation, then clean, dirty, ahead/behind, detached HEAD, merge conflicts, stashes, empty and broken repos |
| Operations | Fetch, ff-only pull (incl. diverged → error), switch/checkout (invalid names, remote-only branches, dirty → skipped), morning sync short-circuiting and its update-in-place fallback, default branch fast-forwarded without switching (behind, up to date, diverged, checked out in a worktree), stash round-trip, prune: merged and remote-deleted branches listed, protected branches never listed, only still-prunable names deleted, undo restores the old commits |
| Tickets | Branches report their SHA, commit time and ahead/behind/gone against their upstream; ticket settings: defaults, custom pattern and link, each bad value ignored on its own |
| Inspector diffs | Every diff, including untracked files, is a patch `git apply` accepts: applying the copied diff to an empty repo recreates each new file byte for byte (CRLF, no final newline, empty, spaces and accents in names, executable bit) |
| Discovery | Depth, nested repos, skipped folders, worktrees, app folder excluded, unknown/traversal repo ids |
| Tools | Per-platform detection via a fake `Platform` (macOS/Linux/Windows), config add/override/hide, invalid config |
| Your commands | Config validation (bad ids, commands, labels and timeouts skipped with a warning), real processes: working folder, combined output, no input, missing program, timeout that also stops child processes, output capped to its end, run by id only over the API |
| HTTP API | Token + Host checks, static whitelist and path traversal, every route, 400/401/403/404/500 |
| Single file | `rcc.pyz` built from the source holds only the package and the page; run from another folder it prints its version, keeps exit codes, and serves the page, its scripts and the API from inside the file; `python -m rcc` |
| CLI | Port fallback, `--no-browser`, bad folder, git missing; headless status and operations against real repos, filters, JSON, exit codes |
| Digest | Your commits since midnight of a date on local and remote branches, not others', not merges or stash entries; dates and commit ranges validated; pull, sync and update default report the commits they brought in; `rcc digest` text, JSON, last workday, unreadable repos |

### JavaScript

```bash
npm test             # or: node --test "tests/js/*.test.js"
npm run coverage     # fails below 95% lines / 90% branches / 95% functions
```

Requires Node 22+; there's nothing to `npm install`. The logic modules are at **100% line coverage**:
filters, sorting and pinning, chip counts, select-all state, op labels, the concurrency pool, API errors,
confirm-before-destructive, per-repo tallies, and HTML output (including escaping of hostile repo and
branch names). The DOM wiring (`dashboard.js`, `inspector.js`, `popover.js`, `help.js`) is kept thin and
covered by the browser smoke test below.

### Browser smoke test

One end-to-end pass through the real page in headless Chromium, against the real server and real repos:
status badges and the first-visit guide, a filter chip, select all and a bulk pull, Fetch all, the branch
picker checking out a remote-only branch, every inspector tab, a pin surviving a reload, the folder picker,
updating main from a dirty branch, pruning with the preview and undoing it, and an "open in" tool. Any console error, uncaught exception or Content-Security-Policy violation fails it.

Playwright is a test-only dependency, like `coverage`; the app itself still needs nothing installed. The
unit suite doesn't pick this test up (`tests/e2e/` has no `__init__.py`).

```bash
uv run --with playwright playwright install chromium     # once
uv run --with playwright python -m unittest discover -s tests/e2e -v

# or with pip
pip install playwright && playwright install chromium
python -m unittest discover -s tests/e2e -v
```

## Contributing

Issues and PRs are welcome. Keep the zero-dependency rule: standard-library Python and vanilla JS only.
Run both test suites and the checks below before opening a PR. CI runs all of them on every push and pull request.

```bash
uvx ruff check                      # lint (or: pip install ruff && ruff check)
uvx mypy                            # type-check rcc/ (or: pip install mypy && mypy)
```

### Releasing

1. Set the new version in `rcc/__init__.py` (`__version__`) and merge it.
2. Tag that commit and push the tag:

   ```bash
   git tag v2.1.0 && git push origin v2.1.0
   ```

The **Release** workflow runs every CI check, refuses a tag that doesn't match `__version__`, builds `rcc.pyz`,
runs the built file on Linux, macOS and Windows with Python 3.9 and 3.15, then publishes a GitHub Release
with `rcc.pyz` attached and generated notes. To build it locally: `python3 scripts/build_pyz.py` (→ `dist/rcc.pyz`).
