# Closing the two gaps I'd listed

**Their words:**

"fix these: The hook only sees the command Claude runs. A script that writes a guarded file from the inside gets past it. A make lesson only matches the exact command. `make -C . test` and `make test -j4` get past it."

**What I did:**

A lesson now allows extra options on the same command. For make, that includes flags that take a value, like `-C dir` and `-f file`. So `make -C . test`, `make test -j4` and `make -k test` all hit the `make test` lesson. `make test APP_ENV=test` counts as the fix, because make passes that setting on to the recipe. `make testall` and `make lint test` still go through.
For scripts, the hook can't see inside, so it checks afterwards. Before each shell command it notes the size and time of the files under a blocking path rule. After the command, a changed file is put back from the commit that was there before, and a new file is removed. Claude gets told which rule it broke. The rule's own command, like `make gen`, may still write there. Only sizes and times are kept, never contents, so a guarded secret file is never copied.
One snag came up on the way. The secret filter blanked out the commit id, so nothing could be put back. A commit id isn't a secret, so it's now stored in short groups the filter leaves alone.
One older test expected `npm test --watch` to pass a lesson about `npm test`. It now expects a block, since that's the gap being closed. All 357 tests pass on Python 3 and 3.8.

**Files changed:** solution/lib/nsit/guards.py, protect.py, hooks.py, solution/tests/unit/test_fix_kinds.py, solution/tests/unit/test_round2.py, README.md, this entry

**Where it stands:** done and pushed. The limits that are left are in the README.
