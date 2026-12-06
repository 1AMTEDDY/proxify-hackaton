---
description: Find duplicate, contradicting and stale lines in CLAUDE.md files, and propose fixes
argument-hint: [--apply]
allowed-tools: Bash(nsit:*), Bash(python3:*), Read, Edit
---

Clean up the project's instruction files.

1. Run `nsit tidy`. Run `nsit check` too if it has not been run this session.
2. Read the findings. They cover duplicates, near-duplicate paraphrases, lines that contradict a saved rule, references to files, scripts or make targets that no longer exist, and files that have grown too long.
3. For each finding, write the exact edit you would make to the CLAUDE.md file: the old line and what replaces it (or "delete"). Show them all to me.
4. Apply nothing until I say yes. Then make the edits, or run `nsit tidy --apply` for exact duplicates and lines that are already superseded.
5. Run `nsit tidy` again and report what is left.

Never touch text inside the `<!-- nsit:begin -->` block by hand. That block is generated.
