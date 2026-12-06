# never-say-it-twice

A Claude Code plugin that gives a project a memory.

Every session starts from zero. You say "leave that page alone until the redesign is merged" on Monday, and on Tuesday Claude edits it. I built this plugin so that remark gets kept once, with the reason, and comes back when it matters.

Claude does the thinking. The plugin gives it a small CLI called `nsit`, hooks that nudge it to use the CLI at the right time, and hooks that enforce what was agreed.

## What it does

### Remembers what was agreed, and why

When you state a decision, a hook reminds Claude to save it. Each rule keeps the reason, who said it, when, and your exact words.

> "Leave the pricing page alone until the redesign is merged. Marketing wants one big launch. Ana asked for it."

That becomes a rule with `why: Marketing wants one big launch`, `who: Ana` and the quote. A later session sees it. If Claude tries to save a rule with no reason, the CLI refuses.

### Knows when a rule stops applying

Expiry is checked by code, not by Claude's memory. A rule can end when a branch is merged, a tag exists, a version is reached, a date passes, or a file appears or goes away. The check runs at session start, when git HEAD moves, and right after git commands. The pricing rule above ends the moment `redesign` is merged. The session then says so.

Rules can also list `--anchors`, the files they depend on. If those files are gone, the rule is marked stale and reported.

### Applies a rule only where it belongs

A rule can be scoped to paths, task keywords or command patterns. A rule for `src/billing/**` shows up when Claude touches billing files and stays out of every other conversation. Global rules go into `CLAUDE.md`. Scoped rules never do.

### Learns from what went wrong

Failed Bash commands are logged (redacted). When a later command works, Claude is pushed to save the pair with `nsit learn`. Say `npm test` fails and `pnpm test` works. The next session gets "this repo uses pnpm" just before it runs an npm command.

### Keeps the instructions clean

A new rule that overlaps an active one replaces it, and the old one stays in history as superseded. If a line in `CLAUDE.md` contradicts the new rule, `--replaces-line` removes that exact line. `/never-say-it-twice:tidy` finds duplicates, contradictions, and references to files or scripts that no longer exist. Claude shows the edits first and only applies them after you agree.

### Stops a rule being broken again

A rule can carry a forbid pattern, for a command or a path. A PreToolUse hook then denies the action and quotes the rule, the reason and who agreed it. When you correct Claude ("I told you, never force-push to main"), the rule goes straight to block mode.

## Install

From GitHub, inside Claude Code:

```
/plugin marketplace add 1AMTEDDY/proxify-hackaton
/plugin install never-say-it-twice@never-say-it-twice
```

From a local clone, run this in the project you want it on. Use the full path, because with a relative one Claude loads no hooks once it starts in another folder.

```
claude --plugin-dir /full/path/to/proxify-hackaton/solution
```

To try it on another project with nothing of your own setup around it:

```
./try-plugin ~/some-project
```

## What it writes, and where

All paths are relative to the project you are working in.

| Path | What it is |
|---|---|
| `.claude/nsit/ledger.json` | The source of truth. Every rule with why, who, when, quote, scope, expiry and history. Commit it. |
| `.claude/nsit/RULES.md` | Generated. The same rules in a form you can read. |
| `.claude/nsit/state/` | Session-local things like pending flags and the redacted failure log. It has its own `.gitignore`, so git ignores it. |
| `CLAUDE.md` | One managed block between `<!-- nsit:begin -->` and `<!-- nsit:end -->`. Active global rules only, one line each. The plugin creates the file if it is missing. It touches nothing outside the block unless you accept a change. |
| `.claude/rules/nsit-*.md` | One file per group of path-scoped rules, with `paths:` frontmatter, so Claude Code loads them only for matching files. |

## Commands

| Command | What it does |
|---|---|
| `/never-say-it-twice:remember <what>` | Save a decision or lesson, with reason and scope. |
| `/never-say-it-twice:rules` | Show the rules active right now, after an expiry check. |
| `/never-say-it-twice:forget <id or words>` | Retire a rule and keep the reason. |
| `/never-say-it-twice:tidy` | Lint the `CLAUDE.md` files and propose edits. |

There is also a `remember` skill. Claude uses it by itself when it hears a decision, a correction, or a fix.

The CLI works on its own too:

```
nsit add --text T --why W [--who N] [--quote Q] [--paths ..] [--tasks ..] [--commands ..]
         [--until-merged BR | --until-tag PAT | --until-version V | --until-date D
          | --until-file P | --while-file P]
         [--anchors ..] [--forbid-cmd RE] [--forbid-path GLOB] [--block]
         [--replaces ID] [--replaces-line "exact"] [--new]
nsit learn --failed CMD --works CMD --why W
nsit list [--all] [--path P] [--task T] [--json]
nsit show ID | retire ID --reason R | escalate ID
nsit check | tidy [--apply] | render | skip --reason R
```

## Secrets

Nothing secret should ever land on disk, so every write goes through one redaction module. It catches known token shapes (`sk-`, `ghp_`, `github_pat_`, `npm_`, `AKIA`, `xox`, private keys, URL credentials, Bearer tokens). It also catches `password=`, `token:` and `api_key=` style pairs, and long high-entropy strings.

It reads the project's `.env*` files too, only to find their values and remove them. Any value found there is redacted from text, reasons, quotes, commands and the failure log. The CLI rejects a rule whose text is a secret. The skill also tells Claude to describe where a secret lives ("the key is in `.env` as STRIPE_KEY") and never to copy it.

## Network and model calls

None. The plugin is plain Python 3 standard library code run by hooks. It makes no network calls and calls no model. All reasoning is done by your own Claude session.

## Requirements

`python3` (3.8 or newer) and `git`. No packages to install.

## Tests

```
python3 -m unittest discover -s solution/tests/unit
```

## Extensions

Beyond the six jobs, I added a few things.

- Warn, then block. A guard imported from a "never run X" line first warns. The second break is denied. A user correction skips the warning.
- Written rules become guards. At session start the plugin reads `CLAUDE.md` for lines like "never run `X`" and turns them into watch guards, so rules you wrote by hand get enforced too.
- Stale references. `CLAUDE.md` lines that point at a path, script or make target that no longer exists are reported at session start and by `tidy`.
- Failure nudges. After a failed command, and again when a similar one succeeds, Claude gets a prefilled `nsit learn` line. A Stop hook blocks once if a decision was detected and nothing was recorded.
