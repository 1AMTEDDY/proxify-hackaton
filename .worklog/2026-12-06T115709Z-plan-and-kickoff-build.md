# Plan and kick off the build

**Their words:**

[pasted: the hackathon brief for "Never say it twice", about 45 lines: what to build, rules, the six core jobs, scoring, submission items]

first of all make a plan that will win this agentic hackathon. Then spin up agents in sonnet 5.5 medium to implement it. and then another agent in haiku 5.5 to audit and test

go make no mistake make me win this

**What I did:**

I cloned the starter kit and read the spec, `./check` and `try-plugin`. I checked that Claude Code and Python 3 are here and that a headless `claude -p` run works, so real end-to-end tests are possible.
I wrote a build plan: a Python plugin with no network or model calls. It keeps a rule ledger with why, who, when, quote, scope and expiry. Hooks capture decisions, end rules when their condition is met, inject scoped rules only where they apply, log failures as lessons, tidy CLAUDE.md, and block rules that keep getting broken.
I started two Sonnet helper agents at medium effort. One builds the core library, CLI, hooks and unit tests. The other writes the skill, slash commands, manifest and README. My first launch of the core agent was refused by a safety check because its brief asked it to run Claude with permissions bypassed. I took that part out and launched it again.
I also wrote a script that builds a small sample project for end-to-end runs.

**Files changed:** .worklog/2026-12-06T115709Z-plan-and-kickoff-build.md (the helpers are still writing files in solution/ and README.md)

**Where it stands:** not finished. Waiting for the two build agents. A Haiku audit agent runs after that.
