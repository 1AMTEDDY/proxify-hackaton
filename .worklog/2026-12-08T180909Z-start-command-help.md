# Help with the start command

**Their words:**

(pasted terminal output: `cd \~/nsit \&\& ./try-plugin \~/ledgerly` failed with "too many arguments")

**What I did:**

The command had been copied with backslashes in front of `~` and `&&`, so bash read them as plain text. I gave the person the command without backslashes, and a two-line version in case copying adds them again.

**Files changed:** this entry

**Where it stands:** waiting for the person to start Claude with the plugin.
