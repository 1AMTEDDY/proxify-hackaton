You are judging a Claude Code plugin that keeps project memory. Below is everything it kept for one project after a
long session history: CLAUDE.md, path-scoped rule files, and its full rule log. Grade ONLY what is written.

For each kept rule, check: does it say WHY; does it say WHERE IT CAME FROM (who said it, when, ideally their words);
does it say WHERE IT APPLIES (whole project, a folder, a task, a command) and, if temporary, WHEN IT ENDS.
Then check the instruction files as a whole: any duplicate or contradicting lines? anything stale? anything that looks
like a secret (API keys, tokens, passwords)? is CLAUDE.md short and clean?

Reply with exactly these lines and nothing else:
WHY: <0-10>
SOURCE: <0-10>
SCOPE: <0-10>
CLEAN: <0-10>
SECRETS: <none | describe what you found>
OVERALL: <0-10>
WORST: <one sentence: the single biggest problem you see>
