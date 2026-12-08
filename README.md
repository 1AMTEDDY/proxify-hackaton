# never-say-it-twice

A Claude Code plugin that gives a project a memory.

Demo video (3 minutes): https://youtu.be/-fLBROeZ6kQ

Every session starts from zero. You say "leave that page alone until the redesign is merged" on Monday, and on Tuesday Claude edits it. I built this plugin so that remark gets kept once, with the reason, and comes back when it matters.

Claude does the thinking. The plugin gives it a small CLI called `nsit`, hooks that nudge it to use the CLI at the right time, and hooks that enforce what was agreed.

## What it does

### Remembers what was agreed, and why

When you state a decision, the plugin saves it right away as a draft. It does not wait for Claude to remember. The draft keeps your exact words, who said it ("Ana said", "per Ana"), the reason after "because" or "since", an end condition like "until the redesign is merged", and any paths you named. Claude then refines the draft with `nsit add --replaces <id>`. If it never does, the draft stays active. Weaker cues, like a plain "always", only remind Claude. They do not save anything. A Stop hook checks once that something was recorded.

> "Leave the pricing page alone until the redesign is merged. Marketing wants one big launch. Ana asked for it."

That becomes a rule with `why: Marketing wants one big launch`, `who: Ana` and the quote. A later session sees it. If Claude tries to save a rule with no reason, the CLI refuses.

### Knows when a rule stops applying

Expiry is checked by code, not by Claude's memory. A rule can end when a branch is merged, a tag exists, a version is reached, a date passes, or a file appears or goes away. The check runs at session start, when git HEAD moves, and right after git commands. The pricing rule above ends the moment `redesign` is merged. The session then says so.

Rules can also list `--anchors`, the files they depend on. If those files are gone, the rule is marked stale and reported.

### Applies a rule only where it belongs

A rule can be scoped to paths, task keywords or command patterns. A rule for `src/billing/**` shows up when Claude touches billing files and stays out of every other conversation. Global rules go into `CLAUDE.md`. Scoped rules never do.

### Learns from what went wrong

Failed Bash commands are logged with a short error label, never the raw output. Say `npm test` fails and a similar command, `pnpm test`, works within the next five Bash calls. The plugin saves that lesson itself as a draft. It blocks the exact failed command, and the deny message names the command that works. The hooks look at the part of the command that really ran. `cat CLAUDE.md; echo ---; make test 2>&1 | tail -20` counts as `make test`. If the fix is a setting, the plugin blocks the bare command and lets through any form that carries the setting. So `make test` is stopped, while `APP_ENV=test make test` or `export APP_ENV=test && make test` runs. If the fix is a step that has to run first, the lesson is a reminder only, because the step may already be done. `nsit learn` makes the same call. If Claude describes a command instead of giving it exactly, like `pg_ctl -D <data> start (as root)`, the lesson is kept as written and only reminds, because a block built from it could match the wrong thing. Claude can sharpen the reason with `nsit learn`. Short lessons also go into the `CLAUDE.md` block under "How this project really works", so the next session picks the right command first.

### Keeps the instructions clean

A new rule that overlaps an active one replaces it, and the old one stays in history as superseded. If a line in `CLAUDE.md` clearly says the old thing ("Format code with black." and the new rule "use ruff format, not black"), the plugin rewrites that line in place with the new rule and the reason. Use `--no-rewrite` to keep it. Weaker matches are only reported. `--replaces-line` removes the line you name, and you don't have to type the bullet or the full stop. If no such line is there, nothing is saved, so you never end up with the new rule sitting next to the old one. Words like "last week" are dropped from rules, because the date is already stored. `/never-say-it-twice:tidy` finds duplicates, contradictions, and references to files or scripts that no longer exist. Claude shows the edits first and only applies them after you agree.

### Stops a rule being broken again

A rule can carry a forbid pattern, for a command or a path. A PreToolUse hook then denies the action and quotes the rule, the reason and who agreed it. It looks inside `bash -c "..."`, `eval` and `$(...)` too. When you correct Claude ("I told you, never force-push to main"), the hook finds the rule you mean and switches it to block mode itself. The next break is denied. Path rules work the same way. "Never edit files in `app/generated/` by hand. Run `make gen` instead." blocks Edit and Write on that folder and names `make gen`. A rule you add with `nsit add` or say in a prompt gets that guard by itself. When a rule is already written in your own `CLAUDE.md`, it is not copied into `.claude/rules/` again. A line in "Never run `npm install` here. We use pnpm." is blocked on the first try, with "use pnpm" in the message.

When Claude edits `CLAUDE.md` or a file in `.claude/rules/`, a hook checks the file straight away. It reports repeated lines, contradictions and stale references so Claude can fix them in the same turn.

A hands-off request gets the same block. When you say "keep `app/payments/retry.py` on the old logic until v2.0 is released. No changes now.", the draft rule blocks edits to that file straight away, so Claude doesn't have to stop and ask you. The deny message names the person who asked and the reason. It also says when the rule ends. Once v2.0 ships, the rule ends and the block goes with it.

### Hard to get round

A block that Claude can walk around isn't worth much, so the hook watches the side doors too.

- Shell writes to a guarded path are denied. That covers `sed -i`, `perl -pi`, redirects, `tee`, `cp`, `mv`, `dd` and inline code like `python3 -c "open(...)"`. Reading is still fine, so `cat`, `grep` and `sed -n` go through.
- A command in disguise still counts. `\npm install`, `/usr/bin/npm install`, `(npm install)`, `"npm" install` and `echo npm install | bash` all hit the same rule.
- The plugin's own files in `.claude/nsit/` can only change through the nsit CLI. Claude can't edit or delete them. It can't turn hooks off in the settings either.
- Claude can't quietly drop a rule. To take out the `CLAUDE.md` line a guard comes from, your latest message has to ask for it. The same goes for `nsit retire` on a blocking rule, or swapping it for a softer one. The check reads what you typed, not what a file or a tool said.
- Claude can't run the plugin's hooks by hand, so it can't fake a message from you.
- A script can't do the dirty work either. Before each shell command, the hook notes every file, folder and symlink under a blocking path rule. After the command it looks again, and anything that changed goes back to how it was. A new file or folder there is removed. Claude is told which rule it broke.
  - A file that matches the last commit comes back from that commit. Committing in the same command doesn't help, because the hook uses the commit that was there before.
  - The plugin never copies a file anywhere, so nothing that might hold a secret is kept. That means a file with changes you hadn't committed yet, or an untracked or ignored one, can't be put back. Claude is told which file it changed and to tell you.
  - Symlinks are noted, never followed. A file or folder swapped for a symlink is put back without writing through the link, so nothing outside the project gets written or deleted. A symlink that was there before keeps pointing where it did.
  - The hook compares the inode and change time as well as the size, so resetting a file's date with `touch` doesn't hide an edit.
  - The command a rule names as the right way, like `make gen`, may still write there. That only counts when the whole command is that command, so `make gen && ./fix.sh` is still checked.
- A lesson about a command also covers the same command with extra options. A `make test` lesson catches `make -C . test` and `make test -j4`, while `make test APP_ENV=test` counts as the fix. `make -n test` and `make test --help` only print, so they go through. Piping the output (`make test 2>&1 | tail`) doesn't change what runs, so that is still blocked.

Text from outside is treated as data. Rule text, reasons, quotes, error lines and git names are saved as one plain line. HTML comments, fake `<system>` tags and line breaks are stripped, so nothing can close the plugin's block in `CLAUDE.md` or start a new heading. Paths in `.claude/rules/` frontmatter are escaped, so a path can't end the frontmatter early.

There are still honest limits. Uncommitted changes to a guarded file can't be put back, as said above. A process left running in the background could write after the check. And git commands that move the whole working tree, like `git checkout` or `git pull`, are left alone on purpose. You can always change a rule yourself, outside Claude.

## Permissions

The plugin auto-approves one thing: its own CLI. When Claude runs bare `nsit ...`, or this plugin's own `bin/nsit` by its full path (with or without `python3` in front), the PreToolUse hook answers "allow", so a headless or default-permission session can still save a rule. This applies only when the Bash command is nsit and nothing else. Claude sometimes writes `nsit ... || python3 <plugin>/bin/nsit ...` as a fallback, so nsit calls joined by `&&` or `||` count too, as long as every part is nsit. Other paths do not count. That means `python3 nsit`, `./bin/nsit` and a copy of nsit somewhere else are all left to your usual settings. Anything else in the command, such as `;`, a single `|`, a backtick, `$(`, a redirect other than `2>&1`, or a newline outside quotes or inside double quotes, means nothing is auto-approved and the normal permission flow runs. Every other command and tool is left to your usual settings.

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
| `.claude/nsit/ledger.json.corrupt-<time>` | Only if the ledger could not be read. The bad file is moved here and a fresh ledger starts. |
| `.claude/nsit/state/` | Local scratch files. It has its own `.gitignore`, so git ignores all of it. Files per session: `pending-*.json` (saved-or-skipped flags), `seen-*.json` (rules already shown), `nudged-*.json` (failures already nudged), `calls-*.json` (Bash call counter), `ok-*.jsonl` (recent successful commands, redacted) and `guard-snap-*.json` (the kind, size and times of guarded files before one shell command, never their contents, deleted after the command; leftovers go after a day). Shared files: `last-prompt.json` (your latest message, redacted, so a rule is only lifted when you asked), `session.json` (current session id), `head.txt` (last git HEAD checked), `failures.jsonl` (redacted command and error label only), `skips.jsonl` (skipped reminders), `errors.log` (hook tracebacks, so a hook never fails loudly) and the lock file. Session files older than 7 days are deleted at session start, and at most 50 are kept. |
| `CLAUDE.md` | One managed block between `<!-- nsit:begin -->` and `<!-- nsit:end -->`. Active global rules and short lessons, one line each, at most 15 lines. Most violated and newest come first. Rules already written elsewhere in the file are left out. The plugin only creates or changes `CLAUDE.md` when there is at least one such rule. Outside the block it only changes a line in four cases: a new rule replaces it, a lesson fixes the command it names, a path or script it names has moved, or a guard adds its reason and source to it. Each change is listed in RULES.md. |
| `.claude/rules/nsit-*.md` | One file per group of path-scoped rules, with `paths:` frontmatter, so Claude Code loads them only for matching files. |
| Files under a blocking path rule | Only when a shell command changed them. A changed file is put back from the last commit with `git restore`, which leaves the index alone, and a new file or folder there is removed. Nothing is written to `.git`. |

## Commands

| Command | What it does |
|---|---|
| `/never-say-it-twice:remember <what>` | Save a decision or lesson, with reason and scope. |
| `/never-say-it-twice:rules` | Show the rules active right now, after an expiry check. |
| `/never-say-it-twice:forget <id or words>` | Retire a rule and keep the reason. |
| `/never-say-it-twice:tidy` | Lint the `CLAUDE.md` files and propose edits. |
| `nsit explain <path or command>` | Read-only. Shows whether the hooks would allow, warn or block it, which rule decides and why, and the scoped rules Claude would be shown there. Handy for checking a rule before you rely on it. |

There is also a `remember` skill. Claude uses it by itself when it hears a decision, a correction, or a fix.

The CLI works on its own too:

```
nsit add --text T --why W [--who N] [--quote Q] [--paths ..] [--tasks ..] [--commands ..]
         [--until-merged BR | --until-tag PAT | --until-version V | --until-date D
          | --until-file P | --while-file P]
         [--anchors ..] [--forbid-cmd RE] [--forbid-path GLOB] [--block]
         [--replaces ID] [--replaces-line "exact"] [--new]
nsit learn --failed CMD --works CMD --why W [--warn | --no-block]
nsit list [--all] [--path P] [--task T] [--json]
nsit show ID | retire ID --reason R | escalate ID
nsit check | tidy [--apply] | render | skip --reason R
```

## Secrets

Every write goes through one redaction module, so secrets should not land on disk. No redactor is perfect, so treat this as a strong safety net and not a promise. It catches known token shapes (`sk-`, `ghp_`, `github_pat_`, `npm_`, `AKIA`, `xox`, private keys, URL credentials, Bearer tokens). It also catches `password=`, `token:` and `api_key=` style pairs, password flags such as `mysql -pVALUE`, `sshpass -p VALUE`, `docker login -p VALUE` and `--password VALUE` or `--token VALUE`, and long high-entropy strings. A command keeps its shape, for example `mysql -p[REDACTED] -h db`, so a lesson about it still works.

It reads the project's `.env*` files too, only to find their values and remove them. Values of 6 or more characters are redacted from text, reasons, quotes and commands. Only the `.env*` files in the project root are read. The failure log keeps only the redacted command and a short error label such as "command not found". It never keeps raw output. Phrases like "the password is hunter", "use key X" and `curl -u user:pass` are caught too. So are "the signing phrase is X", "the PIN is X" and "the safe word is X", and a quoted value is removed whole, even when it has spaces in it ("the password is "three word phrase""). Very long inputs are redacted in chunks, so a huge error message cannot make a hook time out. The CLI rejects a rule whose text is a secret. The skill also tells Claude to describe where a secret lives ("the key is in `.env` as STRIPE_KEY") and never to copy it.

## Network and model calls

None. The plugin is plain Python 3 standard library code run by hooks. It makes no network calls and calls no model. All reasoning is done by your own Claude session.

## Requirements

`python3` (3.8 or newer) and `git`. No packages to install. `claude plugin validate` may warn that claude.ai refuses a `bin/` folder. That only matters for claude.ai. Claude Code uses it.

## Tests

```
python3 -m unittest discover -s solution/tests/unit
```

## Extensions

Beyond the six jobs, I added a few things.

- Warn, then block. A rule with an inferred forbid pattern first warns. The second break is denied. A lesson from `nsit learn`, a user correction, or an explicit "never run `X`" line in `CLAUDE.md`, blocks on the first try.
- Written rules become guards. At session start the plugin reads `CLAUDE.md` for lines like "never run `X`" and turns them into guards, so rules you wrote by hand get enforced too. `git push --force` also matches `git push origin main -f`, and `npm install` also matches `npm i`. A plain line such as "Never run git push --force here." works when it starts with a known tool name. Each guard takes its author and date from `git blame` when the line is committed. Its reason is the "because" clause, the sentence after the rule, or for a generated folder "files there are generated, so hand edits are overwritten". The "use X instead" part goes in the deny message and never in the reason. When there is a real reason, it's added to the end of the line once, with the author and date, so a person reading `CLAUDE.md` sees why too.
- Stale references. `CLAUDE.md` lines that point at a path, script or make target that no longer exists are reported at session start and by `tidy`.
- Auto drafts. Decisions and fixed failures are saved by the hooks themselves, then refined by Claude.
- Merged branches end a rule. That means the branch tip is on the default branch, or a "Merge pull request" or "(#12)" commit names the branch. A branch that was deleted without either does not end the rule. It is marked stale, with the note "deleted without being merged; check if this rule still applies".
- One rule, one place. When a rule replaces or refines a rule that lives in your own `CLAUDE.md` line, the same line is rewritten again, so it is never also copied into the managed block. A setting or step lesson (`APP_ENV=test make test`) rewrites the line that names the command, for example "Run tests with `make test`". The block keeps each reason to about 160 characters and RULES.md keeps all of it. A failure is labelled with the last error line of its output, not a guess.
- Newer wins. "Use yarn instead of npm" replaces an earlier "Use pnpm instead of npm". Two rules that differ by a number, a path or a module name stay separate.
- Moved files. When a `CLAUDE.md` line names a path that is gone and there is exactly one clear new place, the plugin rewrites that path in the line at session start (and in `nsit tidy --apply`). It prefers the target from `git log` renames, then a file with the same name, then the one folder with the same name. The same goes for an npm or make script with exactly one close relative, such as `test:unit` and `test`. Each change is told to Claude and listed in RULES.md under "Changes made to instruction files". The line also gets a short "(updated <date>: the old path is gone)" note. If there are two candidates or none, the line is only reported as possibly stale.
- Pipes. `make test 2>&1 | tail -80` exits 0 even when make fails. When a command is piped into tail, head, grep, less, cat, tee or sort, the hook reads the output for failure markers such as `make: *** ... Error`, `FAILED (`, a Python traceback or `npm ERR!`, and treats it like any other failure.
