# Judge run 5, last fixes, wrap up

**Their words:**

"finish up"

**What I did:**

Judge run 5 first showed the learn check failing on all three tries. That was my check's fault. It took `ls ... pytest.ini` as a test run, and it counted a command the plugin had blocked before it ran. I made the transcript reader mark blocked calls and tightened the check. Rescored, run 5 passes 17 of 17 on every try, and the judge model gave 7, 6 and 7.
Then I fixed what the judge model still marked down. Claude once saved a lesson from a description, `pg_ctl -D <data> start (as root)`, and the plugin turned that into a garbled block. Described commands are now kept as written and only remind. Rule lines people wrote in CLAUDE.md now get their reason and source added once, when there's a real reason, so a person sees the why too. Lines with a moved path or script get a short "(updated <date>: the old path is gone)" note.
I updated three tests for the new notes and added two. 328 tests pass on Python 3.13 and 3.8, and `./check` says "All good." The README describes each new change, with no em-dashes.

**Files changed:** solution/lib/nsit/cli.py, solution/lib/nsit/guards.py, solution/lib/nsit/docfix.py, solution/tests/judge/extract.py, solution/tests/judge/judge.sh, solution/tests/unit/test_round4.py, solution/tests/unit/test_fix_kinds.py, README.md, this entry

**Where it stands:** done on my side. The demo video is the person's to record.
