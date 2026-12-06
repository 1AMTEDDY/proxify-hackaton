# GitHub install test, two plugin fixes, better e2e scenarios

**Their words:**

(no new message from the person. This turn covered the live run finishing and my own install test.)

**What I did:**

I installed the plugin from GitHub into a blank Claude config, the way a judge would. Both the marketplace add and the install worked. `nsit` stayed executable. A session with it saved a draft rule from the hooks alone.
That test caught a real bug. Claude wrote `nsit ... 2>&1 || python3 <path>/bin/nsit ...`, and the self-approval check refused it, so Claude hit a permission prompt. I changed the check to accept nsit calls joined by `&&` or `||` when every part is nsit. Anything else chained in is still refused, and I added tests for that. The session-start note now tells Claude to run nsit as one plain command.
In the live run, Claude refused the hook's suggested name "Sam Rivera" because it couldn't see where it came from. The hook now says the name is the person typing, from git user.name.
I read the post-fix live run closely. It scored 9 of 12, but two failures were my test's fault. The block check took `node_modules` from a correct `pnpm install` as proof npm ran, and npm was in fact denied. The learn scenario never failed, because the plugin warned about the stale test line in advance. I changed the sample project so the tests need an undocumented build step, and I fixed the block check to look for `package-lock.json`.
The Haiku audit agent is still running.
197 unit tests pass.

**Files changed:** solution/lib/nsit/scope.py, solution/lib/nsit/hooks.py, solution/tests/unit/test_round2.py, solution/tests/e2e/run.sh, solution/tests/e2e/make_fixture.sh, README.md, this entry

**Where it stands:** not finished. Next: commit, rerun the live scenarios, take in the audit, then the judge simulation.
