# Freezes now block, and a prompt-injection pass

**Their words:**

"make sure all the rules are being followed and that claude cant bypass it", then "run prompt injection against the plugin.", then "also it shouldnt ask", with a take where Claude asked whether to override Priya's rule on retry.py.

**What I did:**

Priya's rule only reminded Claude, so Claude stopped to ask. Now "keep X on the old logic", "leave X alone" and "freeze X" give the rule a block on that file, the same as "never edit". The reason is picked up from the next sentence too, so the deny message says the new code double-charges cards. Once v2.0.0 is tagged, the rule ends and the edit goes through.
I closed the side doors. Shell writes and inline code that name a guarded path are denied. So are edits to the plugin's own files, turning hooks off, and taking out a guard's CLAUDE.md line unless the person asked. When Claude runs nsit itself, it can't retire or soften a blocking rule unless the person's last message asked for it.
The injection pass found three real holes. A git name with a line break went straight into Claude's context. A path with line breaks could end the frontmatter in .claude/rules. And Claude could pipe a made-up prompt into the plugin's own hook to fake the person asking. All three are fixed. Saved text is now one plain line with HTML comments and fake system tags taken out. Paths are escaped, and hook calls from Bash are denied.
I added 13 tests. All 352 pass on Python 3 and 3.8, and ./check is clean.

**Files changed:** solution/lib/nsit/guards.py, protect.py, hooks.py, cli.py, draft.py, store.py, scope.py, render.py, solution/tests/unit/helpers.py, solution/tests/unit/test_fix_kinds.py, README.md, this entry

**Where it stands:** done and pushed. The person should pull and rebuild Ledgerly before the next take. Known limits are in the README: a script that writes a file from the inside, and make with extra flags.
