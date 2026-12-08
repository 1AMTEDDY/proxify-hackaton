# Rollback edge cases, and the third outside review

**Their words:**

"there is some edge cases issues. please check like for example if files already exist as well as symlinking files etc on the rollback feature". Then, while I was on it, they pasted a third review from Codex with four findings.

**What I did:**

I wrote 20 edge-case tests for the rollback first, and 15 of them failed. The worst was a guarded file swapped for a symlink. The old code followed the link when it put the file back, so it could write over a file outside the project. I rewrote the rollback. Files with uncommitted changes, untracked files and ignored files now go back to how they were. Git keeps a copy in the project's own .git, and the plugin only notes the id. A file that looks like a secret is never copied. Symlinks are never followed. A file, folder or parent folder swapped for a link is put right without touching anything outside. Deleted files come back, and new nested folders are removed. Modes come back too, and tracked symlinks stay symlinks. Resetting the date with touch no longer hides an edit. And `make gen && ./fix.sh` no longer counts as the safe command.
Codex's findings, in order. "The signing phrase is X" and a quoted password with spaces were kept. Both are redacted now, along with PINs and safe words. `make -n test` and `make test --help` were blocked, and now they pass. I kept `make test 2>&1 | tail` blocked on purpose, because it fails without APP_ENV whether it's piped or not. `--replaces-line` now finds the line without its bullet or full stop. When it can't find the line, it saves nothing instead of leaving two rules that clash. Malformed hook fields are now dropped quietly instead of writing a traceback.
The repo check then flagged a made-up API key in my new test file. It was already pushed in 2a2711b. It isn't a real key, but it stays in git history because we don't rewrite history. The test now builds it at run time.
All 382 tests pass on Python 3 and 3.8, and ./check is clean.

**Files changed:** solution/lib/nsit/protect.py, guards.py, hooks.py, redact.py, dedupe.py, cli.py, solution/tests/unit/test_rollback_edges.py, test_fix_kinds.py, test_add.py, test_robustness.py, README.md, this entry

**Where it stands:** done and pushed.
