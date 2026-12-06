"""Auto-lessons for the two most common fixes: a missing step before a command, and a missing setting.

Found in live runs: `npm test` failed, then `npm run build && npm test` worked, and nothing was saved because the
last part of the chain looked like the same command. These lessons must not block the command itself, because it
works once the step or setting is in place."""
from helpers import *


class FixKindsTest(RepoCase):
    def lessons(self):
        if not os.path.exists(os.path.join(self.root, ".claude", "nsit", "ledger.json")):
            return []
        return [r for r in ledger(self.root)["rules"] if r.get("type") == "lesson"]

    def test_prep_step_in_same_chain(self):
        post_fail(self.root, "npm test", "Exit code 1\nError: Cannot find module dist/app.js")
        post_ok(self.root, "npm run build && npm test")
        ls = self.lessons()
        self.assertEqual(len(ls), 1)
        self.assertIn("Run `npm run build` before `npm test`", ls[0]["text"])
        self.assertIsNone(ls[0]["enforce"])
        self.assertIn("npm run build", read(self.root, "CLAUDE.md"))
        rc, parsed, out, err = pre_bash(self.root, "npm test", session="sess-2")
        self.assertNotIn("deny", out)

    def test_prep_step_as_separate_call(self):
        post_fail(self.root, "npm test", "Exit code 1\nError: Cannot find module dist/app.js")
        post_ok(self.root, "cat scripts/build.js")
        post_ok(self.root, "npm run build")
        post_ok(self.root, "npm test")
        ls = self.lessons()
        self.assertEqual(len(ls), 1)
        self.assertIn("Run `npm run build` before `npm test`", ls[0]["text"])

    def test_env_setting(self):
        post_fail(self.root, "make test", "Exit code 2\nRuntimeError: APP_ENV is not set")
        post_ok(self.root, "APP_ENV=test make test")
        ls = self.lessons()
        self.assertEqual(len(ls), 1)
        self.assertIn("APP_ENV=test", ls[0]["text"])
        self.assertIsNone(ls[0]["enforce"])
        for cmd in ("APP_ENV=test make test", "make test"):
            rc, parsed, out, err = pre_bash(self.root, cmd, session="sess-2")
            self.assertNotIn("deny", out, cmd)
        self.assertIn("APP_ENV=test", read(self.root, "CLAUDE.md"))

    def test_wrong_command_still_blocked(self):
        post_fail(self.root, "npm run test:unit", "Exit code 1\nmissing script: test:unit")
        post_ok(self.root, "npm test")
        ls = self.lessons()
        self.assertEqual(len(ls), 1)
        self.assertEqual(ls[0]["enforce"]["mode"], "block")

    def test_rerun_with_nothing_between_is_not_a_lesson(self):
        post_fail(self.root, "npm test", "Exit code 1\nflaky")
        post_ok(self.root, "npm test")
        self.assertEqual(self.lessons(), [])

    def test_weak_cue_does_not_arm_stop(self):
        prompt(self.root, "Run the tests and don't change any source files.")
        rc, parsed, out, err = stop(self.root)
        self.assertNotIn("block", out)
