# Judge simulation: harness bug, and a control result

**Their words:**

(no new message from the person. This turn started when the first judge simulation finished.)

**What I did:**

The first judge simulation scored about 2 out of 10 on all three tries, and RULES.md was empty every time. I checked the session logs. No plugin hook ran, and the plugin wasn't in the loaded list. My harness installed it at user scope, but the judges' flags skip user settings, so it was installed but switched off. That was my bug, not the plugin's.
I kept those results as a control: plain Claude with no plugin fails 11 of 16 checks, and the judge model gives it 2 out of 10.
I fixed the harness. It now reinstalls fresh from GitHub each run and loads that installed copy with `--plugin-dir`, like `try-plugin` does. A new first check confirms the hooks ran, so this can't fail silently again.

**Files changed:** solution/tests/judge/judge.sh, this entry

**Where it stands:** not finished. Waiting for fix round 3, then the real judge run.
