# README install section fixed

**Their words:**

ok skip graphify, keep building

**What I did:**

I dropped graphify. I put the real repo name, 1AMTEDDY/proxify-hackaton, into the README install command. I also changed the local install line to use a full path, because `try-plugin` notes that Claude loads no hooks from a relative `--plugin-dir` once it starts in another folder. The marketplace still validates.
I checked on the core agent. It has written the CLI entry and the library, but no hooks or unit tests yet.

**Files changed:** README.md, this entry

**Where it stands:** not finished. Waiting for the core build agent.
