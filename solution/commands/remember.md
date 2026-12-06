---
description: Save a decision, rule or lesson to the project's memory, with the reason and where it applies
argument-hint: <what to remember, and why if you know it>
allowed-tools: Bash(nsit:*), Bash(python3:*), Read
---

Record this in the project's memory: $ARGUMENTS

Follow the `remember` skill. Work out the short imperative text, the reason, who said it, the exact quote, the scope and any expiry. If the reason is not clear from what I wrote, ask me one short question before saving.

Run `nsit list --json` first, so an older rule on the same topic gets replaced and not duplicated. Then run `nsit add` (or `nsit learn` for a failure). Never store a secret or an env value.

Finish by telling me in one or two lines what was saved, where it applies and when it ends.
