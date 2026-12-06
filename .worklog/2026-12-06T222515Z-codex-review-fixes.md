# Fixes from the outside review

**Their words:**

(pasted review from Codex, which tested main at a575cf2 and listed four findings)

**What I did:**

I checked each finding before changing anything. Two were real bugs. A plain-word password like "password is stargazing" got past redaction, because words ending in -ing, -ed or -ly were left alone. Now only a fixed list of state words such as "required" or "expired" stays, and anything else after "password is" is redacted. Also, a rule that ends "until v2.0 ships" only checked the version file, so a v2.0.0 tag alone didn't end it. Now a release tag at or above the target ends it too.
I replayed both of the reviewer's exact steps. The password is in none of the three files now, and the rule expires with "release tag v2.0.0 reached 2.0". I added two tests. 330 pass on Python 3.13 and 3.8, and `./check` says "All good."
The other two findings needed no change. Blocking `make test 2>&1 | tail` is right, and my prompt listed it wrongly. The check warning came from the reviewer's machine not having Claude Code. "Sam Rivera" is a made-up name in the e2e test project.

**Files changed:** solution/lib/nsit/redact.py, solution/lib/nsit/expiry.py, solution/tests/unit/test_fix_kinds.py, this entry

**Where it stands:** done. Both real findings are fixed and pushed.
