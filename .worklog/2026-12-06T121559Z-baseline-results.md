# Baseline live results

**Their words:**

(no new message from the person. This turn started when the baseline live run finished.)

**What I did:**

The baseline live run finished with 9 of 11 checks passing. The "learn" scenario failed. A test command failed, Claude worked around it, and nobody saved a lesson.
I also saw that the first session ran `npm install` even though `CLAUDE.md` says never to. It happened because guards only warn on the first break. I sent the core agent an extra item: explicit "never run X" lines block on the first try.
I made my e2e checks stricter. They now record the Bash commands each session really ran, and they fail if `npm install` ever ran. I also took `nsit` out of the tests' pre-approved tools, so the runs show whether the plugin can approve its own command the way it must for the judges. And I strip two settings that would load other folders' instruction files into the test sessions.

**Files changed:** solution/tests/e2e/run.sh, this entry

**Where it stands:** not finished. Waiting for the core agent's fix round.
