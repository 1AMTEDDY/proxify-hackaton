# Plan a judge simulation

**Their words:**

when done run this plugin in an isolated environment simulate the judges

**What I did:**

I planned how to copy the judges' setup once the fix round lands. I checked which Claude settings this container passes to child sessions (names only, no values). Some point at other folders' instruction files, so the simulation will strip those so nothing of our own setup leaks in.

**Files changed:** this entry

**Where it stands:** waiting. The fix round and the baseline live run are still going. The judge simulation runs after both.
