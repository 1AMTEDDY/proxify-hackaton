import os
import sys
import unittest

from helpers import *

sys.path.insert(0, LIB)
from nsit import cues  # noqa: E402


class CueTests(unittest.TestCase):
    def kind(self, text):
        d = cues.detect(text)
        return d["kind"] if d else None

    def test_decisions_detected(self):
        for t in ("From now on use pnpm instead of npm in this repo.",
                  "Going forward, never commit directly to main.",
                  "We agreed to freeze the API until v2 ships.",
                  "Let's use Postgres, not MySQL, for the new service.",
                  "Please leave the checkout page alone until the redesign branch is merged.",
                  "Don't touch the billing module until the audit is done.",
                  "Remember that staging resets every night.",
                  "Always run the linter before you commit.",
                  "We use tabs here and 4-width in Makefiles because make requires it",
                  "Hold off on the migration until after the release on 2027-01-15.",
                  "Per Dana we don't deploy on Fridays.", "Use yarn instead of npm for this project please"):
            self.assertEqual(self.kind(t), "decision", t)

    def test_corrections_detected(self):
        for t in ("I told you not to use npm.", "Stop using var, why did you do that again", "That's wrong, we use pnpm",
                  "No, we don't use moment here", "You keep editing the generated files",
                  "I said use the wrapper script!", "Don't run the seed script again"):
            self.assertEqual(self.kind(t), "correction", t)

    def test_ordinary_prompts_not_detected(self):
        for t in ("Fix the failing test in auth.py", "Please add a login button to the header component",
                  "Can you explain how the router works?", "Run it again", "What does this function return?",
                  "/review", "ok", "Should we always use tabs?", "Refactor utils.ts to use async/await"):
            self.assertIsNone(cues.detect(t), t)

    def test_who_extraction(self):
        self.assertEqual(cues.extract_who("Sam said we should use pnpm"), "Sam")
        self.assertEqual(cues.extract_who("per Dana Lee we never deploy on Fridays"), "Dana Lee")
        self.assertEqual(cues.extract_who("Priya and I agreed to freeze this"), "Priya")
        self.assertEqual(cues.extract_who("Sam wants tabs"), "Sam")
        self.assertIsNone(cues.extract_who("I said never do that. We decided. It wants tabs"))
        self.assertIsNone(cues.extract_who("Claude said hi"))


class PromptHookTests(RepoCase):
    def test_decision_context_prefilled(self):
        rc, parsed, out, err = prompt(self.root, "Per Dana we never deploy on Fridays because the on-call team is thin.")
        self.assertEqual(parsed["hookSpecificOutput"]["hookEventName"], "UserPromptSubmit")
        c = ctx(parsed)
        self.assertIn("nsit add --text", c)
        self.assertIn("--who Dana", c)
        self.assertIn("--why", c)
        self.assertIn("never deploy on Fridays", c)
        self.assertLess(len(c), 1200)

    def test_who_defaults_to_git_user(self):
        rc, parsed, out, err = prompt(self.root, "From now on always squash commits before merging.")
        self.assertIn("--who 'Dana Dev'", ctx(parsed))

    def test_ordinary_prompt_is_silent(self):
        rc, parsed, out, err = prompt(self.root, "Add a unit test for the parser")
        self.assertEqual(out.strip(), "")

    def test_correction_suggests_block(self):
        rc, parsed, out, err = prompt(self.root, "I told you not to use `npm install`, we use pnpm")
        c = ctx(parsed)
        self.assertIn("Saved draft", c)
        d = [r for r in ledger(self.root)["rules"] if r.get("draft")][0]
        self.assertEqual(d["enforce"]["mode"], "block")  # a correction goes straight to block
        self.assertRegex("npm install x", d["enforce"]["forbid_command"])


class StopHookTests(RepoCase):
    def test_blocks_once_when_decision_unrecorded(self):
        prompt(self.root, "From now on use pnpm instead of npm.")
        rc, parsed, out, err = stop(self.root)
        self.assertEqual(rc, 0)
        self.assertEqual(parsed["decision"], "block")
        self.assertIn("nsit add", parsed["reason"])
        self.assertIn("nsit skip", parsed["reason"])
        rc, parsed, out, err = stop(self.root)
        self.assertEqual(out.strip(), "")  # at most once per flag

    def test_never_blocks_when_stop_hook_active(self):
        prompt(self.root, "From now on use pnpm instead of npm.")
        rc, parsed, out, err = stop(self.root, active=True)
        self.assertEqual(out.strip(), "")
        # and the later non-active stop still gets its single block
        rc, parsed, out, err = stop(self.root)
        self.assertEqual(parsed["decision"], "block")

    def test_quiet_when_nothing_pending(self):
        prompt(self.root, "Add a unit test for the parser")
        rc, parsed, out, err = stop(self.root)
        self.assertEqual(out.strip(), "")
        rc, parsed, out, err = stop(self.root, session="never-seen")
        self.assertEqual(out.strip(), "")

    def test_add_clears_pending(self):
        prompt(self.root, "From now on use pnpm instead of npm.")
        self.add_ok("--text", "Use pnpm", "--why", "lockfile")
        rc, parsed, out, err = stop(self.root)
        self.assertEqual(out.strip(), "")

    def test_skip_clears_pending(self):
        prompt(self.root, "From now on use pnpm instead of npm.")
        rc, out, err = run_cli(self.root, "skip", "--reason", "only for this ticket")
        self.assertEqual(rc, 0)
        rc, parsed, out, err = stop(self.root)
        self.assertEqual(out.strip(), "")
        rc, out, err = run_cli(self.root, "skip")
        self.assertNotEqual(rc, 0)

    def test_nsit_add_seen_in_post_tool_use_clears_pending(self):
        prompt(self.root, "From now on use pnpm instead of npm.")
        post_ok(self.root, "nsit add --text x --why y")
        rc, parsed, out, err = stop(self.root)
        self.assertEqual(out.strip(), "")

    def test_new_prompt_after_block_re_arms(self):
        prompt(self.root, "From now on use pnpm instead of npm.")
        stop(self.root)
        prompt(self.root, "Never commit .env files, I told you.")
        rc, parsed, out, err = stop(self.root)
        self.assertEqual(parsed["decision"], "block")
        self.assertIn("correction", parsed["reason"])

    def test_pending_is_per_session(self):
        prompt(self.root, "From now on use pnpm instead of npm.", session="A")
        rc, parsed, out, err = stop(self.root, session="B")
        self.assertEqual(out.strip(), "")


class SessionStartTests(RepoCase):
    def test_static_context_has_commands_and_cli_path(self):
        rc, parsed, out, err = session_start(self.root)
        self.assertEqual(parsed["hookSpecificOutput"]["hookEventName"], "SessionStart")
        c = ctx(parsed)
        self.assertIn("nsit add --text", c)
        self.assertIn("nsit learn", c)
        self.assertIn("nsit skip", c)
        self.assertIn(NSIT, c)
        self.assertLess(len(c), 2200)

    def test_global_rules_listed_when_claude_md_just_changed(self):
        self.add_ok("--text", "Use pnpm", "--why", "lockfile")
        rc, parsed, out, err = session_start(self.root)
        self.assertIn("1 global", ctx(parsed))

    def test_state_gitignore(self):
        session_start(self.root)
        self.assertEqual(read(self.root, ".claude/nsit/state/.gitignore"), "*\n")


if __name__ == "__main__":
    unittest.main()
