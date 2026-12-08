# Full paths instead of the tilde

**Their words:**

(pasted terminal output: `cd \~/ledgerly` and the `nsit explain` line failed, because the copied `~` came with a backslash)

**What I did:**

Their copy keeps putting a backslash before `~`, which turns it into a folder literally named "~". I gave the same commands with the full home path the error message showed, so there's no `~` left to break.

**Files changed:** this entry

**Where it stands:** waiting for the person to run the quick check.
