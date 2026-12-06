---
description: Retire a saved rule by id or description, and keep the reason
argument-hint: <rule id or a few words describing it> [reason]
allowed-tools: Bash(nsit:*), Bash(python3:*), Read
---

Retire this rule: $ARGUMENTS

1. Run `nsit list --json` and find the rule. If more than one could match, show me the candidates and ask which one.
2. If I did not give a reason, ask for one. A retired rule keeps its history, so the reason matters.
3. Run `nsit retire <id> --reason "<reason>"`.
4. Confirm what was retired. If a copy of that rule is still written in a CLAUDE.md file outside the managed block, show me the line and offer to remove it.
