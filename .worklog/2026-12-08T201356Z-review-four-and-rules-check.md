# Fourth review, and a check against the hackathon rules

**Their words:**

"from codex do only what is neccessary from the hackaton rules:" followed by [pasted: Codex's remaining findings, about 5 lines, on Windows test failures, the rollback copying an untracked file into .git/objects, and a starter-kit author's name in the worklog]

"also check that we are not breaking rules"

**What I did:**

I checked each finding against the rules in the starter README. The rules say macOS or Linux, so I left Windows alone. The worklog rule only asks to remove secrets, emails, personal paths and client code, and it forbids changing an earlier entry, so I left the name alone too.
The .git/objects copy did matter. The README has to say what the plugin writes where, and anything kept between sessions that holds a secret scores 0. So the rollback no longer copies any file. A file that matches the last commit still comes back from git. A file with changes that were never committed is now reported to Claude, who should tell the person. I added Codex's exact probe as a test, and listed the snapshot and last-prompt files in the README's table, plus a row for the rollback itself.
Then I went through the rules. The work-log section of CLAUDE.md is unchanged, the manifests and README sections are there, and there are no network calls. I found no personal paths or emails, and no rebase or force-push in the history. The only Linux-only bits were two `sed -i` calls in a test and the judge script. They would break on a Mac, so I switched them to perl.
All 381 tests pass on Python 3 and on Python 3.8, and ./check is clean.

**Files changed:** solution/lib/nsit/protect.py, solution/tests/unit/test_rollback_edges.py, solution/tests/judge/judge.sh, README.md, this entry

**Where it stands:** done and pushed.
