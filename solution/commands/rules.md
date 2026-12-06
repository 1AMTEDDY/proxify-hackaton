---
description: Show the rules that are active for what we are working on now
argument-hint: [path or task keyword]
allowed-tools: Bash(nsit:*), Bash(python3:*), Read
---

Show me the project's saved rules.

1. Run `nsit check` so expired and stale rules are updated first.
2. Run `nsit list` (add `--path <p>` or `--task <t>` if I gave one: $ARGUMENTS). Use `nsit list --all` if I ask for the full history.
3. Summarise what you find. For each rule give the text, why, who and when, where it applies, and when it ends. Say which ones apply to the files or task in front of us right now.
4. Report anything `nsit check` marked expired or stale, with the reason it gave.
