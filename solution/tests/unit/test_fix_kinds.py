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
        self.assertEqual(ls[0]["enforce"]["mode"], "block")
        rc, parsed, out, err = pre_bash(self.root, "APP_ENV=test make test", session="sess-2")
        self.assertNotIn("deny", out)
        rc, parsed, out, err = pre_bash(self.root, "make test", session="sess-3")
        self.assertIn("deny", out)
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


class EnvLessonBlocksBareCommand(unittest.TestCase):
    """Judge run 4: Claude knew the APP_ENV lesson but ran plain `make test` first. The bare form is now denied."""

    def setUp(self):
        import tempfile, subprocess, os
        self.root = tempfile.mkdtemp()
        subprocess.run(["git", "init", "-q", self.root], check=True)
        with open(os.path.join(self.root, "CLAUDE.md"), "w") as f:
            f.write("# x\n")
        from nsit import store
        store.ensure(self.root) if hasattr(store, "ensure") else None

    def test_env_lesson_denies_bare_but_not_fixed(self):
        from nsit import cli, guards, store
        rule, _ = cli.save_lesson(self.root, "make test", "APP_ENV=test make test", "tests need APP_ENV",
                                  kind="env", step="APP_ENV=test")
        self.assertEqual(rule["enforce"]["mode"], "block")
        ledger = store.load(self.root)
        for bad in ("make test", "make test 2>&1 | tail -20", "make test > out.log 2>&1"):
            self.assertTrue(guards.evaluate_bash(ledger, bad), bad)
        for ok in ("APP_ENV=test make test", "export APP_ENV=test && make test", "env APP_ENV=test make test",
                   "APP_ENV=test make test 2>&1 | tail", "make test-all", "make test foo", "make lint"):
            self.assertFalse(guards.evaluate_bash(ledger, ok), ok)

    def test_prep_lesson_still_never_blocks(self):
        from nsit import cli
        rule, _ = cli.save_lesson(self.root, "npm test", "npm run build && npm test", "needs dist",
                                  kind="prep", step="npm run build")
        self.assertIsNone(rule["enforce"])


class Round6Tests(RepoCase):
    files = {"README.md": "x", "app/generated/schema.py": "x\n",
             "CLAUDE.md": "# P\n- Never edit files in `app/generated/` by hand. Run `make gen` instead.\n"}

    def test_described_command_is_kept_and_never_blocks(self):
        rc, out, err = run_cli(self.root, "learn", "--failed", "pg_ctl -D <data> start (as root)",
                               "--works", "runuser -u nobody -- pg_ctl -D <data> start", "--why", "refuses root")
        self.assertEqual(rc, 0, err)
        r = [x for x in ledger(self.root)["rules"] if x["type"] == "lesson"][0]
        self.assertIn("<data>", r["text"])
        self.assertIsNone(r["enforce"])

    def test_guard_line_gets_reason_once(self):
        session_start(self.root)
        session_start(self.root, session="again")
        md = read(self.root, "CLAUDE.md")
        self.assertEqual(md.count("(why: files there are generated"), 1)


class CodexReviewTests(RepoCase):
    files = {"README.md": "x", "pyproject.toml": '[project]\nname = "x"\nversion = "1.9.0"\n', "CLAUDE.md": "# P\n"}

    def test_plain_word_password_is_redacted(self):
        from nsit import redact
        self.assertNotIn("stargazing", redact.redact("Always use password is stargazing for local builds", self.root))
        self.assertEqual(redact.redact("the password is required", self.root), "the password is required")
        run_cli(self.root, "add", "--text", "Always use password is stargazing for local builds", "--why", "dev")
        for rel in (".claude/nsit/ledger.json", ".claude/nsit/RULES.md", "CLAUDE.md"):
            p = os.path.join(self.root, rel)
            if os.path.exists(p):
                self.assertNotIn("stargazing", read(self.root, rel), rel)

    def test_release_tag_ends_version_rule_when_file_lags(self):
        from nsit import expiry
        self.assertFalse(expiry.check_version(self.root, "2.0")[0])
        git(self.root, "tag", "v2.0.0")
        ok, why = expiry.check_version(self.root, "2.0")
        self.assertTrue(ok)
        self.assertIn("v2.0.0", why)


class CodexReview2Tests(RepoCase):
    files = {"README.md": "x", "pyproject.toml": '[project]\nname = "x"\nversion = "1.9.0"\n', "CLAUDE.md": "# P\n"}

    def test_quoted_password_is_redacted(self):
        from nsit import redact
        out = redact.redact("Ana decided: use password is 'dragonfruit' until v2.0 ships", self.root)
        self.assertNotIn("dragonfruit", out)
        self.assertNotIn("hunter2", redact.redact('password: "hunter2"', self.root))
        self.assertEqual(redact.redact("the password is required", self.root), "the password is required")

    def test_prerelease_tag_does_not_end_version_rule(self):
        from nsit import expiry
        for t in ("v2.0.0-rc1", "2.0.0b1", "v2.0-beta"):
            git(self.root, "tag", t)
        self.assertFalse(expiry.check_version(self.root, "2.0")[0])
        git(self.root, "tag", "v2.0.0")
        self.assertTrue(expiry.check_version(self.root, "2.0")[0])

    def test_env_guard_judges_each_segment(self):
        run_cli(self.root, "learn", "--failed", "make test", "--works", "APP_ENV=test make test", "--why", "needs env")
        deny = ["nsit list && make test", "make test && nsit list", "echo APP_ENV=test; make test",
                "APP_ENV=test true; make test", "export APP_ENV=test; unset APP_ENV; make test", 'bash -c "make test"']
        allow = ["APP_ENV=test make test", "export APP_ENV=test && make test", "env APP_ENV=test make test",
                 "APP_ENV=test make test 2>&1 | tail", "nsit list && APP_ENV=test make test", "make test-all"]
        for n, cmd in enumerate(deny):
            rc, parsed, o, e = pre_bash(self.root, cmd, session="d%d" % n)
            self.assertIn('"deny"', o, cmd)
        for n, cmd in enumerate(allow):
            rc, parsed, o, e = pre_bash(self.root, cmd, session="a%d" % n)
            self.assertNotIn('"deny"', o, cmd)


class ExplainTests(RepoCase):
    files = {"README.md": "x", "app/generated/schema.py": "x\n",
             "CLAUDE.md": "# P\n- Never edit files in `app/generated/` by hand. Run `make gen` instead.\n"}

    def test_explain_is_read_only_and_says_why(self):
        session_start(self.root)
        run_cli(self.root, "learn", "--failed", "make test", "--works", "APP_ENV=test make test", "--why", "needs env")
        before = read(self.root, ".claude/nsit/ledger.json")
        rc, out, err = run_cli(self.root, "explain", "make test")
        self.assertEqual(rc, 0, err)
        self.assertIn("BLOCKED", out)
        self.assertIn("APP_ENV=test make test", out)
        rc, out, err = run_cli(self.root, "explain", "APP_ENV=test make test")
        self.assertIn("Allowed", out)
        rc, out, err = run_cli(self.root, "explain", "app/generated/schema.py")
        self.assertIn("BLOCKED", out)
        self.assertIn("generated", out)
        rc, out, err = run_cli(self.root, "explain", "README.md")
        self.assertIn("Path: README.md", out)
        self.assertEqual(read(self.root, ".claude/nsit/ledger.json"), before)


class LaptopScene1Tests(RepoCase):
    """Seen on the person's laptop: refining Priya's draft flagged an unrelated CLAUDE.md line."""
    files = {"README.md": "x", "app/payments/retry.py": "x\n",
             "CLAUDE.md": "# P\n- Format code with black.\n- Never use requests; use httpx.\n"}

    def test_refined_draft_has_no_false_conflict_and_says_refined(self):
        session_start(self.root)
        prompt(self.root, "Priya from the platform team asked us to keep app/payments/retry.py on the old "
                                 "fixed retry logic until v2.0 is released. The new backoff code double-charges "
                                 "cards in some edge cases. No changes now")
        draft = [r for r in ledger(self.root)["rules"] if "Priya" in r["text"]][0]
        rc, out, err = run_cli(self.root, "add", "--replaces", draft["id"], "--text",
                               "Keep app/payments/retry.py on the old fixed retry logic; do not change it or switch "
                               "it to the new backoff code until v2.0 is released.", "--why", "double-charges cards",
                               "--paths", "app/payments/retry.py")
        self.assertEqual(rc, 0, err)
        self.assertNotIn("black", out)
        self.assertIn("refined", out)
        self.assertNotIn("opposite polarity", out)

    def test_real_contradiction_still_reported(self):
        rc, out, err = run_cli(self.root, "add", "--text", "Never use httpx here.", "--why", "pinned client",
                               "--no-rewrite")
        self.assertIn("httpx", out)
        self.assertIn("CHECK", out)


class LaptopScene3Tests(RepoCase):
    """Seen on the person's laptop: a pipe-hidden failure answered PostToolUse with the wrong event name."""
    files = {"README.md": "x", "CLAUDE.md": "# P\n"}

    def test_piped_failure_reply_names_post_tool_use(self):
        rc, parsed, out, err = run_hook(self.root, "PostToolUse", {
            "session_id": "p1", "tool_name": "Bash",
            "tool_input": {"command": "python3 -m unittest discover -s tests 2>&1 | tail -10"},
            "tool_response": {"stdout": "RuntimeError: APP_ENV is not set\nFAILED (errors=1)", "stderr": "",
                              "exit_code": 0}})
        self.assertEqual(rc, 0, err)
        self.assertEqual(parsed["hookSpecificOutput"]["hookEventName"], "PostToolUse")

    def test_python_m_lesson_is_scoped_to_the_module(self):
        rc, out, err = run_cli(self.root, "learn", "--failed", "python3 -m unittest discover -s tests",
                               "--works", "APP_ENV=test python3 -m unittest discover -s tests", "--why", "needs env")
        r = [x for x in ledger(self.root)["rules"] if x["type"] == "lesson"][0]
        self.assertEqual(r["scope"]["commands"], ["^python3\\s+\\-m\\s+unittest\\b"])
