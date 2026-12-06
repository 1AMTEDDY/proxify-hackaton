import json
import os
import unittest

from helpers import *


class FailureTests(RepoCase):
    def failures(self):
        path = os.path.join(self.root, ".claude/nsit/state/failures.jsonl")
        with open(path) as f:
            return [json.loads(l) for l in f if l.strip()]

    def test_failure_logged_and_lesson_nudge(self):
        rc, parsed, out, err = post_fail(self.root, "npm test", "Exit code 127\nsh: 1: jest: not found")
        self.assertEqual(rc, 0)
        self.assertEqual(parsed["hookSpecificOutput"]["hookEventName"], "PostToolUseFailure")
        c = ctx(parsed)
        self.assertIn("nsit learn --failed 'npm test' --works", c)
        recs = self.failures()
        self.assertEqual(recs[0]["command"], "npm test")
        self.assertEqual(recs[0]["exit"], 127)
        self.assertEqual(recs[0]["error"], "not found")  # a class label, never raw output
        self.assertNotIn("jest", json.dumps(recs[0]))

    def test_nudge_only_once_per_command_but_always_logged(self):
        post_fail(self.root, "npm test", "Exit code 1\nboom")
        rc, parsed, out, err = post_fail(self.root, "npm test", "Exit code 1\nboom again")
        self.assertEqual(out.strip(), "")
        self.assertEqual(len(self.failures()), 2)

    def test_silent_exit1_and_nsit_and_trivial_are_ignored(self):
        for cmd, err in (("grep foo bar.txt", "Exit code 1"), ("nsit add --text x", "Exit code 2\nbad"),
                         ("cat nope.txt", "Exit code 1\ncat: nope.txt: No such file")):
            rc, parsed, out, e = post_fail(self.root, cmd, err)
            self.assertEqual(out.strip(), "", cmd)
        self.assertFalse(os.path.exists(os.path.join(self.root, ".claude/nsit/state/failures.jsonl")))

    def test_success_after_similar_failure_pushes_lesson_and_sets_pending(self):
        post_fail(self.root, "python script.py", "Exit code 127\npython: command not found")
        rc, parsed, out, err = post_ok(self.root, "python3 script.py")
        c = ctx(parsed)
        self.assertIn("Saved lesson draft", c)
        self.assertIn("nsit learn --failed 'python script.py' --works 'python3 script.py'", c)
        les = [r for r in ledger(self.root)["rules"] if r["type"] == "lesson"][0]
        self.assertTrue(les["draft"])
        self.assertEqual(les["enforce"]["mode"], "block")
        self.assertIn("python3 script.py", les["enforce"]["message"])
        # stop hook then blocks once for the lesson
        rc, parsed, out, err = stop(self.root)
        self.assertEqual(parsed["decision"], "block")
        self.assertIn("nsit learn", parsed["reason"])

    def test_success_unrelated_to_failure_is_quiet(self):
        post_fail(self.root, "npm test", "Exit code 1\nboom")
        rc, parsed, out, err = post_ok(self.root, "ls -la")
        self.assertEqual(out.strip(), "")
        rc, parsed, out, err = post_ok(self.root, "git status")
        self.assertEqual(out.strip(), "")

    def test_success_after_failure_only_nudges_once(self):
        post_fail(self.root, "npm test", "Exit code 1\nboom")
        rc, parsed, out, err = post_ok(self.root, "pnpm test")
        self.assertIn("Saved lesson draft", ctx(parsed))
        rc, parsed, out, err = post_ok(self.root, "pnpm test")
        self.assertEqual(out.strip(), "")

    def test_other_session_failure_does_not_count(self):
        post_fail(self.root, "npm test", "Exit code 1\nboom", session="a")
        rc, parsed, out, err = post_ok(self.root, "pnpm test", session="b")
        self.assertEqual(out.strip(), "")

    def test_learn_creates_command_scoped_lesson_that_injects_next_time(self):
        post_fail(self.root, "npm test", "Exit code 127\njest: not found")
        rc, out, err = run_cli(self.root, "learn", "--failed", "npm test", "--works", "pnpm test", "--why",
                               "deps are installed with pnpm so npm cannot find jest")
        self.assertEqual(rc, 0, err)
        r = [r for r in ledger(self.root)["rules"] if r["type"] == "lesson"][0]
        self.assertEqual(r["source"]["kind"], "failure")
        self.assertIn("`npm test` failed: not found", r["source"]["quote"])
        self.assertEqual(r["scope"]["commands"], [r"^npm\s+test\b"])
        self.assertIn("pnpm test", r["text"])
        md = read(self.root, "CLAUDE.md")
        self.assertIn("### How this project really works", md)
        self.assertIn("pnpm test", md)
        rc, parsed, out, err = pre_bash(self.root, "npm test -- --watch", session="next-session")
        c = ctx(parsed)
        self.assertIn("pnpm test", c)
        self.assertIn("cannot find jest", c)
        rc, parsed, out, err = pre_bash(self.root, "npm run build", session="third")
        self.assertEqual(out.strip(), "")

    def test_learn_requires_why_and_block_enforces(self):
        rc, out, err = run_cli(self.root, "learn", "--failed", "npm test", "--works", "pnpm test")
        self.assertNotEqual(rc, 0)
        run_cli(self.root, "learn", "--failed", "npm test", "--works", "pnpm test", "--why", "pnpm project", "--block")
        rc, parsed, out, err = pre_bash(self.root, "npm test")
        self.assertEqual(parsed["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIn("pnpm test", parsed["hookSpecificOutput"]["permissionDecisionReason"])

    def test_lesson_supersedes_older_lesson_on_same_topic(self):
        run_cli(self.root, "learn", "--failed", "npm test", "--works", "pnpm test", "--why", "a")
        run_cli(self.root, "learn", "--failed", "npm test", "--works", "pnpm run test", "--why", "b")
        lessons = [r for r in ledger(self.root)["rules"] if r["type"] == "lesson"]
        self.assertEqual(sorted(r["status"] for r in lessons), ["active", "superseded"])


if __name__ == "__main__":
    unittest.main()
