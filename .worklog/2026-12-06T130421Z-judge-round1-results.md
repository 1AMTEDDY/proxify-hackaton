# Judge simulation, first real results

**Their words:**

(no new message from the person. This turn started when the judge simulation finished.)

**What I did:**

The judge simulation ran with the plugin installed from GitHub and loaded. Each try passed 11 or 12 of 17 checks, against 5 or 6 for plain Claude with no plugin. The judge model scored the three tries 4, 4 and 7 out of 10, against 2 for the control run.
Remember, apply, expiry, stale paths and secrets passed every time. Learn, clean and block failed every time. I read the transcripts and ledgers to find out why.
Learn: the failure was logged as the whole chained command, so the auto-lesson came out garbled. Worse, Claude's own `nsit learn` saved a block on `make test` that would also block the correct `APP_ENV=test make test`.
Clean: the plugin spotted the outdated "black" line and suggested replacing it, but Claude didn't act on it.
Block: the "never edit app/generated" rule was saved for the right folder, but with no path block, so the direct edit went through.
I wrote these up with the real command shapes and sent them to the core agent as round 4.

**Files changed:** this entry

**Where it stands:** not finished. Waiting for round 4, then another judge run.
