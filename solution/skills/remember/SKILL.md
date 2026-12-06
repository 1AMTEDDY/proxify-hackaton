---
name: remember
description: Record what the person just told you so it survives the session. Use it whenever they state a decision, preference, constraint or temporary rule ("until the redesign is merged", "for now", "before the release"), correct you or repeat themselves ("I told you", "we don't use X"), or when a command failed and you found what works. Also use it when a rule you wrote earlier is now outdated. Run it before you carry on with the task.
---

# Remember it once, so nobody says it twice

The CLI is `nsit`. The session start message gives its absolute path. If you only see the plugin folder, run `python3 "${CLAUDE_PLUGIN_ROOT}/bin/nsit" ...`. Below I write `nsit`.

Every rule needs a reason, a source and a scope. `nsit add` refuses a rule with no `--why`.

## 1. Add the rule

```
nsit add --text "<short imperative>" --why "<reason>" --who "<name>" --quote "<their words>" \
  [--paths "glob,glob"] [--tasks "kw,kw"] [--commands "regex"] \
  [--until-merged BRANCH | --until-tag PATTERN | --until-version V | --until-date YYYY-MM-DD \
   | --until-file PATH | --while-file PATH] [--anchors "path,path"]
```

- text: one imperative line. "Use pnpm, not npm." Not a story.
- why: ask if you can't tell. Otherwise take it from their words. Never leave it empty or write "because the user said so".
- who: the name they gave. If none, leave `--who` out and the hook default is used. For `nsit learn`, leaving `--who` out records "Claude".
- quote: their exact words. Trim to the useful part. No secrets.
- scope: pick the narrowest one that is true.
  - `--paths` when it is about a folder or file type (`src/billing/**`).
  - `--tasks` when it is about a kind of work (`migration,release`).
  - `--commands` when it is about running something (`^npm (i|install)`).
  - No scope at all means global. Do that only when it really covers the whole project.
- expiry: any "until", "for now", "before", "after" is an expiry. Pick the matching `--until-*` flag. Use `--while-file` when the rule only holds while a file exists.
- anchors: files or folders the rule depends on. If they all disappear, the rule is flagged stale.

The hooks may already have saved a draft from the person's words ("Saved draft <id>"). Do not add a second rule. Refine the draft: pass `--replaces <id>` with the exact text, a real reason, the right scope and expiry. If the draft was not a lasting rule, run `nsit retire <id> --reason "..."`.

## 2. Check for an older rule first

Run `nsit list --json` and look for the same topic. If one exists, pass `--replaces <id>`. If the new rule just overlaps, `add` supersedes the old one on its own. Use `--new` only when both really should stay. A rule that differs only by a number, a path or a module name is a different rule and stays. "Use yarn instead of npm" replaces an older "use pnpm instead of npm".

`add` also prints any line in CLAUDE.md or `.claude/rules/` that conflicts with the new rule. If one of them contradicts it, rerun with `--replaces-line "<the exact line>"` so it is removed in place. Don't leave two lines that disagree.

`add` rewrites a CLAUDE.md line in place when the new rule clearly replaces it (add `--no-rewrite` to stop that). A rule that says never to edit a path gets a path guard on its own.

## 3. Repeat corrections get blocked

If they are correcting something that is already written down, or you broke the same rule before, a reminder isn't enough. Add a guard:

```
--forbid-cmd "<regex of the command>" --block
--forbid-path "<glob of the file>" --block
```

Then the hook denies the action and says why.

## 4. Lessons from failures

When a command failed and you found what works, record it:

```
nsit learn --failed "<command that failed>" --works "<command that works>" --why "<what is true about this project>" [--paths ...] [--block]
```

Do it as soon as the fix works, not at the end of the session. If the fix is a setting (`APP_ENV=test make test`), `learn` blocks only the bare command and lets the fixed form through. If it's a step that must run first, `learn` records a reminder and blocks nothing. Say why it failed (wrong version, missing flag, other directory), not just what to type.

`learn` blocks the exact failed command by default, and the deny message names the working command. Use `--warn` to warn first or `--no-block` for a reminder only. The hooks may have saved a lesson draft already. If so, run `nsit learn` with the same commands and a better `--why`. It replaces the draft.

## 5. No secrets

Never put a key, token, password or `.env` value in text, why, quote or a command, including `-p VALUE`, `--password VALUE` and `--token VALUE` flags. Describe where it lives instead: "the Stripe key is in `.env` as STRIPE_KEY" is fine. The value never is. The CLI redacts and refuses secrets, but don't rely on that. A redacted command such as `mysql -p[REDACTED] -h db` is still a fine lesson.

If the message was not worth keeping (a one-off request, a joke), run `nsit skip --reason "<why>"`. That clears the pending flag.

After recording, say in one line what you saved and where it applies. Then go on with the task.

## Examples

**Decision with a reason and an expiry.** "Leave the pricing page alone until the redesign branch is merged, marketing wants one big launch. Ana asked for it."

```
nsit add --text "Do not edit the pricing page" --why "Marketing wants one big launch with the redesign" \
  --who Ana --quote "Leave the pricing page alone until the redesign branch is merged" \
  --paths "src/pages/pricing/**" --until-merged redesign --anchors "src/pages/pricing"
```

**Scoped rule, not global.** "In the billing folder, amounts are always integer cents, we had rounding bugs."

```
nsit add --text "Store money as integer cents in billing code" --why "Float amounts caused rounding bugs" \
  --quote "In the billing folder, amounts are always integer cents" --paths "src/billing/**"
```

**Failure turned into a lesson.** `npm test` fails with a missing module. `pnpm test` works.

```
nsit learn --failed "npm test" --works "pnpm test" --why "This repo uses pnpm workspaces; npm does not link the packages"
```

**Outdated line replaced.** CLAUDE.md says "Use yarn." They now say "We moved to pnpm last week."

```
nsit add --text "Use pnpm for installs and scripts" --why "Team moved from yarn to pnpm" \
  --quote "We moved to pnpm last week" --commands "^(yarn|npm)\b" --replaces-line "Use yarn."
```

**Repeat correction, so block it.** "I told you, never run `git push --force` on main."

```
nsit add --text "Never force-push to main" --why "It rewrote shared history once" \
  --quote "I told you, never run git push --force on main" \
  --forbid-cmd "git push.*(--force|-f).*main" --block
```
