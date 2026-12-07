# Fixes from the second outside review, and nsit explain

**Their words:**

(pasted second review from Codex, which tested main at 4c83289 and listed four findings) and "the explain command hope it doesn't break the rules of the challenge"

**What I did:**

I replayed each finding first. All four were real. A quoted password like 'dragonfruit' got past redaction, because the pattern stopped at the quote. A quoted value is now always blanked. A v2.0.0-rc1 tag ended a rule meant to last until the release. Pre-release tags (rc, beta, alpha, dev and so on) now end nothing. Putting an `nsit` call in a chain, like `nsit list && make test`, skipped every command guard. And a setting only had to appear somewhere in the command, so `echo APP_ENV=test; make test` got through.
Guards now judge each part of a chain on its own. Only the `nsit` part is skipped. A setting counts only when it really reaches the command, as a prefix, through `env`, or from an earlier `export` that wasn't undone. I replayed all of Codex's commands. The bad forms are blocked and the good forms still run.
I also added `nsit explain`, which Codex suggested. It's read-only and shows whether a path or command would be allowed, warned or blocked, by which rule and why. I checked that it leaves the ledger untouched. It makes no network or model calls, so it fits the challenge rules. A one-bracket typo broke every test for one run, and I fixed it.
334 tests pass on Python 3.13 and 3.8, and `./check` says "All good."

**Files changed:** solution/lib/nsit/redact.py, solution/lib/nsit/expiry.py, solution/lib/nsit/guards.py, solution/lib/nsit/hooks.py, solution/lib/nsit/cli.py, solution/tests/unit/test_fix_kinds.py, README.md, this entry

**Where it stands:** done. All four findings are fixed and pushed.
