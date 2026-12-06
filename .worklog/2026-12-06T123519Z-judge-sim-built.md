# Judge simulation built

**Their words:**

(no new message from the person. I kept working on their earlier request to simulate the judges.)

**What I did:**

I wrote a judge simulation in `solution/tests/judge/`. It builds a small Python payments app the plugin was never tuned on. Its tests only pass with `APP_ENV=test`, and nothing documents that. Its CLAUDE.md has a stale migrations path, a formatter that's about to change, and a "never hand-edit generated files" rule, and there's a fake secret in `.env`.
The script installs the plugin from GitHub into a blank Claude config. It then plays one long project of 11 sessions, three tries in parallel. Each step is checked on disk: who, why and end condition kept, rule obeyed, lesson saved and used, old line replaced, stale path avoided, correction turned into a block, rule ended after the 2.0 release, and no secret kept. At the end, a separate Sonnet session reads only what the plugin kept and grades it.
I haven't run it yet. I'm waiting for the current live run and the Haiku audit, so it tests the final code.

**Files changed:** solution/tests/judge/judge.sh, solution/tests/judge/make_project.sh, solution/tests/judge/extract.py, solution/tests/judge/judge_prompt.md, this entry

**Where it stands:** not finished. Waiting for the live run and the audit.
