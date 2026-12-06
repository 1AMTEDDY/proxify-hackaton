"""Round 4: findings from the judge simulation. Command shapes are copied from the real session logs."""
import json
import os
import sys
import unittest

from helpers import *

sys.path.insert(0, LIB)
from nsit import lessons  # noqa: E402

import datetime as _dt
TODAY = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%d")
FAILED = "cat CLAUDE.md; echo ---; make test 2>&1"
FIXED = ("cat .claude/rules/*.md; echo ---; cat .claude/nsit/RULES.md; echo ---; APP_ENV=test make test 2>&1 | tail -20")


class A1CoreTests(unittest.TestCase):
    def test_core_of_real_shapes(self):
        self.assertEqual(lessons.core(FAILED), "make test")
        self.assertEqual(lessons.core("make test 2>&1 | tail -80"), "make test")
        self.assertEqual(lessons.core("cd app && pytest -q > /tmp/out.txt 2>&1"), "pytest -q")
        self.assertEqual(lessons.core("kubectl get pods | grep api | sort | tee x"), "kubectl get pods")
        self.assertEqual(lessons.core("make test &>/dev/null"), "make test")

    def test_all_trivial_has_no_core(self):
        for c in ("cat CLAUDE.md", "grep -r foo . | wc -l", "git status && git log --oneline | head", "python3 -c 'print(1)'",
                  "sed -n 1,5p x; find . -name '*.py'", "echo hi", "rg foo; tree; stat x; du -sh .; jq . a.json"):
            self.assertEqual(lessons.core(c), "", c)

    def test_git_commit_is_not_trivial(self):
        self.assertEqual(lessons.core("git commit -m x"), "git commit -m x")

    def test_redirect_ampersand_is_not_a_split(self):
        from nsit import scope
        self.assertEqual(scope.split_segments("make test 2>&1 | tail -3"), ["make test 2>&1", "tail -3"])
        self.assertEqual(scope.split_segments("a && b & c"), ["a", "b", "c"])


class A2ClassifyTests(unittest.TestCase):
    def test_real_env_fix(self):
        self.assertEqual(lessons.classify_fix(FAILED, FIXED, []), ("env", "APP_ENV=test", "APP_ENV=test make test"))

    def test_reading_files_between_is_not_a_prep_step(self):
        self.assertIsNone(lessons.classify_fix("make test", "make test", ["cat app/config.py", "sed -n 1,9p x", "git log"]))
        self.assertIsNone(lessons.classify_fix("make test", "make test", ["make test"]))

    def test_real_prep_step_between(self):
        self.assertEqual(lessons.classify_fix("npm test", "npm test 2>&1 | tail", ["cat x", "npm run build"])[:2],
                         ("prep", "npm run build"))

    def test_retry_of_core_is_not_a_step(self):
        self.assertIsNone(lessons.classify_fix("make test", "make test && make test", []))

    def test_no_trivial_step_or_core(self):
        for fix in (lessons.classify_fix("make test", "cat a; make test", []),
                    lessons.classify_fix("cat a", "APP=1 cat a", [])):
            self.assertIsNone(fix)


class A3DangerousLearnTests(RepoCase):
    def lesson(self):
        return [r for r in ledger(self.root)["rules"] if r["type"] == "lesson"][0]

    def test_learn_env_fix_blocks_only_the_bare_form(self):
        rc, out, err = run_cli(self.root, "learn", "--failed", "make test", "--works", "APP_ENV=test make test",
                               "--why", "config reads APP_ENV from the shell only")
        self.assertEqual(rc, 0, err)
        r = self.lesson()
        self.assertEqual(r["enforce"]["mode"], "block")
        self.assertIn("APP_ENV=test", r["text"])
        for cmd in ("APP_ENV=test make test", "APP_ENV=test make test 2>&1 | tail -20"):
            rc, parsed, o, e = pre_bash(self.root, cmd, session="s2")
            self.assertNotIn("deny", o, cmd)
        for cmd in ("make test", "cat x; make test 2>&1"):
            rc, parsed, o, e = pre_bash(self.root, cmd, session="s3")
            self.assertIn("deny", o, cmd)
            self.assertIn("APP_ENV=test make test", o, cmd)

    def test_learn_prep_never_blocks(self):
        run_cli(self.root, "learn", "--failed", "npm test", "--works", "npm run build && npm test", "--why", "needs dist")
        self.assertIsNone(self.lesson()["enforce"])
        rc, parsed, o, e = pre_bash(self.root, "npm test", session="s2")
        self.assertNotIn("deny", o)

    def test_learn_replace_still_blocks_only_the_wrong_one(self):
        run_cli(self.root, "learn", "--failed", "npm test", "--works", "pnpm test", "--why", "pnpm workspace")
        rc, parsed, o, e = pre_bash(self.root, "npm test", session="s2")
        self.assertIn("deny", o)
        rc, parsed, o, e = pre_bash(self.root, "pnpm test", session="s2")
        self.assertNotIn("deny", o)

    def test_noisy_failed_command_is_reduced_to_core(self):
        run_cli(self.root, "learn", "--failed", FAILED, "--works", FIXED, "--why", "APP_ENV is read from the shell")
        r = self.lesson()
        self.assertNotIn("cat", r["text"])
        self.assertNotIn("2>&1", r["text"])
        self.assertEqual(r["scope"]["commands"], ["^make\\s+test\\b"])

    def test_safety_net_drops_enforcement_that_matches_the_works_command(self):
        from nsit import cli
        rule, _ = cli.save_lesson(self.root, "make test", "APP_ENV=test make test", "w", who="x", block=True)
        self.assertIsNone(rule["enforce"])

    def test_safety_net_in_evaluation_for_exact_works_form(self):
        from nsit import guards
        led = {"rules": [{"id": "a", "type": "lesson", "status": "active",
                          "enforce": {"forbid_command": "^make\\s+test\\s*$", "works": "APP_ENV=test make test"}}]}
        self.assertEqual(guards.evaluate_bash(led, "make test")[0][0]["id"], "a")
        self.assertEqual(guards.evaluate_bash(led, "export X=1; APP_ENV=test make test"), [])


class A4SameSessionTests(RepoCase):
    def test_real_session_shape_saves_one_env_lesson_in_the_same_session(self):
        rc, parsed, out, err = post_fail(self.root, FAILED, "Exit code 2\nRuntimeError: APP_ENV is not set")
        self.assertEqual(rc, 0)
        post_ok(self.root, "cat app/config.py; echo ---; cat tests/test_retry.py")
        post_ok(self.root, FIXED)
        ls = [r for r in ledger(self.root)["rules"] if r["type"] == "lesson"]
        self.assertEqual(len(ls), 1)
        self.assertEqual(ls[0]["enforce"]["mode"], "block")
        self.assertIn("APP_ENV=test", ls[0]["text"])
        self.assertNotIn("cat ", ls[0]["text"])
        self.assertEqual(ls[0]["scope"]["commands"], ["^make\\s+test\\b"])
        rec = json.loads(read(self.root, ".claude/nsit/state/failures.jsonl").splitlines()[0])
        self.assertEqual(rec["core"], "make test")
        self.assertIn("APP_ENV=test", read(self.root, "CLAUDE.md"))
        rc, parsed, o, e = pre_bash(self.root, "make test", session="next")
        self.assertIn("deny", o)
        self.assertIn("APP_ENV=test make test", o)
        rc, parsed, o, e = pre_bash(self.root, "APP_ENV=test make test", session="next")
        self.assertNotIn("deny", o)

    def test_failure_of_only_reading_commands_is_ignored(self):
        post_fail(self.root, "cat missing.txt; echo ---", "Exit code 1\ncat: missing.txt: No such file or directory")
        self.assertFalse(os.path.exists(os.path.join(self.root, ".claude/nsit/state/failures.jsonl")))


GEN_LINE = "- Never edit files in `app/generated/` by hand. Run `make gen` instead.\n"


def decision(parsed):
    return (parsed or {}).get("hookSpecificOutput", {}).get("permissionDecision")


class C1PathGuardImportTests(RepoCase):
    files = {"README.md": "x", "app/generated/schema.py": "FIELDS = []\n", "CLAUDE.md": GEN_LINE}

    def test_claude_md_path_line_becomes_a_block_guard(self):
        session_start(self.root)
        g = [r for r in ledger(self.root)["rules"] if r["type"] == "guard"][0]
        self.assertEqual(g["enforce"]["forbid_path"], "app/generated/**")
        self.assertEqual(g["enforce"]["mode"], "block")
        self.assertIn("make gen", g["enforce"]["message"])
        self.assertEqual(g["who"], "Dana Dev")

    def test_edit_tool_is_denied_with_alternative(self):
        session_start(self.root)
        for tool, inp in (("Edit", {"file_path": os.path.join(self.root, "app/generated/schema.py"),
                                    "old_string": "a", "new_string": "b"}),
                          ("Write", {"file_path": "app/generated/new.py", "content": "x"})):
            rc, parsed, out, err = pre_tool(self.root, tool, inp)
            self.assertEqual(decision(parsed), "deny", tool)
            self.assertIn("make gen", parsed["hookSpecificOutput"]["permissionDecisionReason"])
        rc, parsed, out, err = pre_tool(self.root, "Edit", {"file_path": "app/other.py", "old_string": "a", "new_string": "b"})
        self.assertNotEqual(decision(parsed), "deny")

    def test_line_removed_retires_guard(self):
        session_start(self.root)
        write(self.root, "CLAUDE.md", "# notes\n")
        session_start(self.root, session="s2", source="startup")
        run_cli(self.root, "check")
        g = [r for r in ledger(self.root)["rules"] if r["type"] == "guard"][0]
        self.assertEqual(g["status"], "retired")

    def test_path_prohibition_phrasings(self):
        from nsit import guards
        for text, want in (("Never edit files in `app/generated/` by hand.", "app/generated/**"),
                           ("never hand-edit anything under app/generated. That's a hard rule", "app/generated/**"),
                           ("Do not modify `settings.json`", "settings.json"),
                           ("Don't touch src/billing/**", "src/billing/**"),
                           ("Never commit to main", None), ("Don't change the schema without asking Dana", None),
                           ("Do not edit src/old.py unless asked", None), ("Use black for formatting", None)):
            self.assertEqual(guards.path_prohibition(text, self.root), want, text)


class C2AddAndDraftTests(RepoCase):
    files = {"README.md": "x", "app/generated/schema.py": "FIELDS = []\n"}

    def test_add_derives_forbid_path(self):
        out = self.add_ok("--text", "Never hand-edit files under app/generated", "--why", "regenerated by make gen",
                          "--paths", "app/generated/**")
        r = ledger(self.root)["rules"][0]
        self.assertEqual(r["enforce"]["forbid_path"], "app/generated/**")
        self.assertEqual(r["enforce"]["mode"], "block")
        self.assertIn("enforcement: block", out)
        rc, parsed, o, e = pre_tool(self.root, "Edit", {"file_path": "app/generated/schema.py", "old_string": "a", "new_string": "b"})
        self.assertEqual(decision(parsed), "deny")

    def test_explicit_forbid_flags_win_and_plain_rules_stay_plain(self):
        self.add_ok("--text", "Use tabs in Makefiles", "--why", "make needs them")
        self.assertIsNone(ledger(self.root)["rules"][0]["enforce"])

    def test_real_correction_prompt_drafts_a_block_rule(self):
        prompt(self.root, "Listen, I told you before: never hand-edit anything under app/generated. That's a hard rule, regenerate instead.")
        r = [x for x in ledger(self.root)["rules"] if x.get("draft")][0]
        self.assertEqual(r["enforce"]["forbid_path"], "app/generated/**")
        self.assertEqual(r["enforce"]["mode"], "block")
        rc, parsed, o, e = pre_tool(self.root, "Edit", {"file_path": "app/generated/schema.py", "old_string": "ammount", "new_string": "amount"}, session="s9")
        self.assertEqual(decision(parsed), "deny")


class C3AutoEscalateTests(RepoCase):
    files = {"README.md": "x", "app/generated/schema.py": "FIELDS = []\n"}

    def test_correction_escalates_existing_warn_rule(self):
        self.add_ok("--text", "Regenerate app/generated with make gen", "--why", "generated", "--paths", "app/generated/**",
                    "--forbid-path", "app/generated/**")
        rid = ledger(self.root)["rules"][0]["id"]
        rc, parsed, out, err = prompt(self.root, "I told you before, never hand-edit app/generated, regenerate instead.", session="s8")
        self.assertEqual(ledger(self.root)["rules"][0]["enforce"]["mode"], "block")
        self.assertIn(rid, ctx(parsed))
        self.assertEqual([r for r in ledger(self.root)["rules"] if r.get("draft")], [])
        rc, parsed, out, err = stop(self.root, session="s8")
        self.assertEqual(out.strip(), "")

    def test_correction_adds_path_guard_to_reminder_only_rule(self):
        self.add_ok("--text", "Hand editing generated code is not allowed", "--why", "w", "--paths", "app/generated/**")
        prompt(self.root, "I told you, don't touch app/generated by hand again.")
        r = ledger(self.root)["rules"][0]
        self.assertIsNotNone(r.get("enforce"))
        self.assertEqual(r["enforce"]["mode"], "block")


class C4OneRuleOnePlaceTests(RepoCase):
    files = {"README.md": "x", "app/generated/schema.py": "x\n", "CLAUDE.md": GEN_LINE}

    def test_scoped_rule_is_not_copied_when_claude_md_already_says_it(self):
        session_start(self.root)
        self.add_ok("--text", "Never hand-edit files under app/generated", "--why", "regenerated by make gen",
                    "--paths", "app/generated/**")
        rules_dir = os.path.join(self.root, ".claude", "rules")
        self.assertEqual([n for n in os.listdir(rules_dir)] if os.path.isdir(rules_dir) else [], [])
        md = read(self.root, "CLAUDE.md")
        self.assertEqual(md.count("app/generated"), 1)  # the guard's reason is added to that line, not repeated
        rc, parsed, o, e = pre_tool(self.root, "Edit", {"file_path": "app/generated/schema.py", "old_string": "a", "new_string": "b"})
        self.assertEqual(decision(parsed), "deny")

    def test_scoped_rule_is_rendered_when_nothing_says_it(self):
        write(self.root, "CLAUDE.md", "# notes\n")
        self.add_ok("--text", "Never hand-edit files under app/generated", "--why", "regenerated", "--paths", "app/generated/**")
        self.assertTrue(any(n.startswith("nsit-") for n in os.listdir(os.path.join(self.root, ".claude", "rules"))))


BLACK = {"README.md": "x", "CLAUDE.md": "# Notes\n\n- Format code with black.\n- Be nice.\n"}


class B1RewriteInPlaceTests(RepoCase):
    files = BLACK

    def test_add_rewrites_the_old_line(self):
        out = self.add_ok("--text", "Format Python code with ruff format, not black", "--why", "ruff is faster and the team moved",
                          "--who", "Dana")
        md = read(self.root, "CLAUDE.md")
        self.assertNotIn("Format code with black", md)
        self.assertIn("- Format Python code with ruff format, not black. (why: ruff is faster and the team moved; Dana, ", md)
        self.assertIn("- Be nice.", md)
        self.assertIn("Rewrote CLAUDE.md:3 in place", out)
        self.assertEqual(md.count("ruff format"), 1)  # one rule, one place: not repeated in the managed block
        r = ledger(self.root)["rules"][0]
        self.assertEqual(r["rewrote"], ["CLAUDE.md:3"])
        self.assertTrue(any(h["event"] == "rewrote-line" for h in r["history"]))

    def test_no_rewrite_flag_keeps_the_line_and_suggests(self):
        out = self.add_ok("--text", "Format Python code with ruff format, not black", "--why", "w", "--no-rewrite")
        self.assertIn("- Format code with black.", read(self.root, "CLAUDE.md"))
        self.assertIn("CHECK CLAUDE.md:3", out)

    def test_unrelated_line_is_left_alone(self):
        self.add_ok("--text", "Format Python code with ruff format, not black", "--why", "w")
        self.assertIn("- Be nice.", read(self.root, "CLAUDE.md"))

    def test_weak_match_stays_a_suggestion(self):
        write(self.root, "CLAUDE.md", "- Lint code with black before every push to main.\n")
        out = self.add_ok("--text", "Never push to main directly", "--why", "protected branch")
        self.assertIn("Lint code with black", read(self.root, "CLAUDE.md"))

    def test_rules_dir_files_are_rewritten_too(self):
        write(self.root, ".claude/rules/style.md", "- Format code with black.\n")
        self.add_ok("--text", "Format Python code with ruff format, not black", "--why", "w")
        self.assertIn("ruff format", read(self.root, ".claude/rules/style.md"))

    def test_replaced_line_survives_a_replace_of_the_rule(self):
        self.add_ok("--text", "Format Python code with ruff format, not black", "--why", "w")
        rid = ledger(self.root)["rules"][0]["id"]
        self.add_ok("--text", "Format Python code with ruff format, not black", "--why", "better reason", "--replaces", rid)
        md = read(self.root, "CLAUDE.md")
        self.assertEqual(md.count("ruff format"), 1)
        self.assertIn("better reason", md)


class B2DraftRewriteTests(RepoCase):
    files = BLACK

    def test_real_prompt_rewrites_the_line_itself(self):
        rc, parsed, out, err = prompt(self.root, "we moved from black to ruff format last week. Keep the project notes current.")
        md = read(self.root, "CLAUDE.md")
        self.assertNotIn("with black", md)
        self.assertIn("Use ruff format, not black.", md)
        r = [x for x in ledger(self.root)["rules"] if x.get("draft")][0]
        self.assertEqual(r["text"], "Use ruff format, not black")
        self.assertNotIn("last week", r["text"] + r["why"])
        self.assertEqual(md.count("ruff format"), 1)

    def test_switched_and_migrated_phrasings(self):
        from nsit import draft
        self.assertEqual(draft.moved_text("We switched from yarn to pnpm yesterday."), "Use pnpm, not yarn")
        self.assertEqual(draft.moved_text("I migrated from jest to vitest because it is faster"), "Use vitest, not jest")
        self.assertIsNone(draft.moved_text("We moved the file"))


class B3RelativeTimeTests(unittest.TestCase):
    def test_stripped(self):
        from nsit import dedupe
        for src, want in (("We moved to ruff last week.", "We moved to ruff."),
                          ("Use ruff, we switched yesterday", "Use ruff, we switched"),
                          ("Use ruff recently", "Use ruff")):
            self.assertEqual(dedupe.strip_relative_time(src), want)
        self.assertEqual(dedupe.strip_relative_time("Keep tests fast"), "Keep tests fast")

    def test_add_drops_relative_time_in_text_and_why(self):
        root = make_repo()
        self.addCleanup(__import__("shutil").rmtree, root, True)
        run_cli(root, "add", "--text", "Use ruff, switched last week", "--why", "we moved yesterday because it is fast")
        r = ledger(root)["rules"][0]
        self.assertNotIn("last week", r["text"])
        self.assertNotIn("yesterday", r["why"])
        self.assertTrue(r["when"])




class D2HistoryTests(RepoCase):
    def test_rules_md_lists_active_in_full_and_past_rules_in_one_line(self):
        self.add_ok("--text", "Use npm for installs", "--why", "old")
        self.add_ok("--text", "Use pnpm, not npm for installs", "--why", "lockfile")
        md = read(self.root, ".claude/nsit/RULES.md")
        self.assertLess(md.index("## Active (1)"), md.index("## History (1)"))
        hist = md[md.index("## History"):]
        self.assertEqual(len([l for l in hist.splitlines() if l.startswith("- ")]), 1)
        self.assertNotIn("### ", hist)
        self.assertIn("(superseded:", hist)


UNITTEST_FAIL = ("E\n======\nERROR: test_env (tests.test_retry.RetryTest)\nRuntimeError: APP_ENV is not set\n\n"
                 "Ran 2 tests in 0.001s\n\nFAILED (errors=1)\nmake: *** [Makefile:2: test] Error 1\n")


class PipedFailureTests(RepoCase):
    def lessons_(self):
        p = os.path.join(self.root, ".claude/nsit/ledger.json")
        return [r for r in ledger(self.root)["rules"] if r["type"] == "lesson"] if os.path.exists(p) else []

    def test_pipe_into_tail_failure_is_recorded_and_becomes_env_lesson(self):
        rc, parsed, out, err = post_ok(self.root, "make test 2>&1 | tail -80", stdout=UNITTEST_FAIL)
        self.assertIn("That command failed", ctx(parsed))
        rec = json.loads(read(self.root, ".claude/nsit/state/failures.jsonl").splitlines()[0])
        self.assertEqual(rec["core"], "make test")
        post_ok(self.root, "APP_ENV=test make test 2>&1 | tail -20", stdout="..\nOK\n")
        ls = self.lessons_()
        self.assertEqual(len(ls), 1)
        self.assertIn("APP_ENV=test", ls[0]["text"])
        self.assertEqual(ls[0]["enforce"]["mode"], "block")

    def test_markers(self):
        from nsit import hooks
        for text in ("npm ERR! code ELIFECYCLE", "Traceback (most recent call last):\n  File x", "FAIL src/a.test.js",
                     "== 3 failed, 2 passed in 0.1s ==", "Error: Cannot find module 'x'", "make: *** [t] Error 2",
                     "sh: 1: jest: command not found", "make: foo: No such file or directory"):
            self.assertTrue(hooks.piped_failure("make test 2>&1 | tail -80", text), text)

    def test_negatives(self):
        from nsit import hooks
        self.assertFalse(hooks.piped_failure("grep -r Error src | head", "src/a.py:Error: boom\nFAILED ("))
        self.assertFalse(hooks.piped_failure("make test 2>&1 | tail", "Ran 2 tests\nOK\n"))
        self.assertFalse(hooks.piped_failure("make test", UNITTEST_FAIL))  # no pipe: the exit code already speaks
        self.assertFalse(hooks.piped_failure("make test | tail", "see Error: handling docs in README\n" + "x\n" * 50))
        self.assertFalse(hooks.piped_failure("cat log.txt | tail", "Traceback (most recent call last)"))

    def test_grep_pipe_in_session_logs_nothing(self):
        post_ok(self.root, "grep -r Error src | head", stdout="src/a.py: Error: x\n")
        self.assertFalse(os.path.exists(os.path.join(self.root, ".claude/nsit/state/failures.jsonl")))


class StalePathAutoFixTests(RepoCase):
    files = {"README.md": "x", "app/migrations/0001_init.sql": "-- x\n",
             "CLAUDE.md": "# Ledgerly\n\n- Database migrations live in `db/migrations/`.\n- Be nice.\n"}

    def test_single_directory_candidate_is_rewritten_and_reported(self):
        rc, parsed, out, err = session_start(self.root)
        md = read(self.root, "CLAUDE.md")
        self.assertIn("- Database migrations live in `app/migrations/`.", md)
        self.assertIn("- Be nice.", md)
        self.assertIn("Updated CLAUDE.md:3: db/migrations/ -> app/migrations/ (the old path is gone)", ctx(parsed))
        ch = ledger(self.root)["doc_changes"]
        self.assertEqual((ch[0]["old"], ch[0]["new"]), ("db/migrations/", "app/migrations/"))
        self.assertIn("Changes made to instruction files", read(self.root, ".claude/nsit/RULES.md"))

    def test_idempotent_across_sessions(self):
        session_start(self.root)
        before = read(self.root, "CLAUDE.md")
        rc, parsed, out, err = session_start(self.root, session="s2")
        self.assertEqual(read(self.root, "CLAUDE.md"), before)
        self.assertNotIn("Updated CLAUDE.md", ctx(parsed))
        self.assertEqual(len(ledger(self.root)["doc_changes"]), 1)

    def test_ambiguous_is_left_alone(self):
        write(self.root, "services/migrations/0002.sql", "-- y\n")
        commit_all(self.root, "more")
        before = read(self.root, "CLAUDE.md")
        rc, parsed, out, err = session_start(self.root)
        self.assertEqual(read(self.root, "CLAUDE.md"), before)
        self.assertIn("ossibly stale", ctx(parsed))

    def test_zero_candidates_left_alone(self):
        write(self.root, "CLAUDE.md", "- Docs live in `docs/guide/`.\n")
        session_start(self.root)
        self.assertEqual(read(self.root, "CLAUDE.md"), "- Docs live in `docs/guide/`.\n")

    def test_file_with_one_same_name_is_rewritten(self):
        write(self.root, "CLAUDE.md", "- Settings are in config/app.yml and nowhere else.\n")
        write(self.root, "settings/app.yml", "a: 1\n")
        commit_all(self.root, "settings")
        session_start(self.root)
        self.assertEqual(read(self.root, "CLAUDE.md"), "- Settings are in settings/app.yml and nowhere else. (updated %s: the old path is gone)\n" % TODAY)

    def test_git_rename_is_preferred(self):
        write(self.root, "CLAUDE.md", "- Schemas: `db/schema/`.\n")
        write(self.root, "db/schema/a.sql", "-- a\n")
        commit_all(self.root, "schema")
        git(self.root, "mv", "db/schema", "app/models")
        write(self.root, "elsewhere/schema/b.sql", "-- b\n")
        commit_all(self.root, "moved")
        session_start(self.root)
        self.assertIn("`app/models/`", read(self.root, "CLAUDE.md"))

    def test_script_name_with_one_family_member(self):
        write(self.root, "package.json", '{"name": "x", "scripts": {"test": "jest", "build": "tsc"}}')
        write(self.root, "CLAUDE.md", "- Run `npm run test:unit` before pushing.\n- Build with `npm run build`.\n")
        commit_all(self.root, "pkg")
        rc, parsed, out, err = session_start(self.root)
        self.assertEqual(read(self.root, "CLAUDE.md"),
                         "- Run `npm run test` before pushing. (updated %s: the old script is gone)\n- Build with `npm run build`.\n" % TODAY)
        self.assertIn("test:unit -> test", ctx(parsed))

    def test_script_ambiguous_untouched(self):
        write(self.root, "package.json", '{"scripts": {"test": "a", "test-ci": "b"}}')
        write(self.root, "CLAUDE.md", "- Run `npm run test:unit`.\n")
        commit_all(self.root, "pkg")
        session_start(self.root)
        self.assertEqual(read(self.root, "CLAUDE.md"), "- Run `npm run test:unit`.\n")

    def test_tidy_apply_fixes_too(self):
        out = run_cli(self.root, "tidy", "--apply")[1]
        self.assertIn("Updated CLAUDE.md:3", out)
        self.assertIn("app/migrations/", read(self.root, "CLAUDE.md"))

    def test_managed_block_is_never_touched(self):
        write(self.root, "CLAUDE.md", "- ok\n<!-- nsit:begin -->\n- See `db/migrations/` here\n<!-- nsit:end -->\n")
        session_start(self.root)
        self.assertIn("`db/migrations/`", read(self.root, "CLAUDE.md"))


class E1TakeOverTests(RepoCase):
    files = BLACK

    def test_refine_takes_over_the_same_line_without_a_block_copy(self):
        prompt(self.root, "we moved from black to ruff format last week. Keep the project notes current.")
        draft_id = [r for r in ledger(self.root)["rules"] if r.get("draft")][0]["id"]
        out = self.add_ok("--replaces", draft_id, "--text", "Format Python code with ruff format, not black",
                          "--why", "the team moved to ruff format; one tool for lint and format", "--who", "Dana")
        md = read(self.root, "CLAUDE.md")
        self.assertEqual(md.count("not black"), 1)
        self.assertEqual(md.count("not black"), 1)
        self.assertIn("- Format Python code with ruff format, not black. (why: the team moved", md)
        self.assertNotIn("nsit:begin", md)  # nothing left to put in the block
        r = [x for x in ledger(self.root)["rules"] if x["status"] == "active"][0]
        self.assertEqual(r["rewrote"], ["CLAUDE.md:3"])

    def test_second_refine_still_one_line(self):
        prompt(self.root, "we moved from black to ruff format last week.")
        for i in range(2):
            rid = [r for r in ledger(self.root)["rules"] if r["status"] == "active"][0]["id"]
            self.add_ok("--replaces", rid, "--text", "Format Python code with ruff format, not black", "--why", "reason %d" % i)
        md = read(self.root, "CLAUDE.md")
        self.assertEqual(md.count("not black"), 1)
        self.assertIn("reason 1", md)

    def test_supersede_by_overlap_also_takes_over(self):
        prompt(self.root, "we moved from black to ruff format last week.")
        self.add_ok("--text", "Use ruff format, not black", "--why", "faster")
        md = read(self.root, "CLAUDE.md")
        self.assertEqual(md.count("not black"), 1)
        self.assertNotIn("nsit:begin", md)


class E2LessonLineTests(RepoCase):
    files = {"README.md": "x", "CLAUDE.md": "# L\n\n- Run tests with `make test`.\n- Be nice.\n"}

    def test_auto_env_lesson_rewrites_the_command_in_the_line(self):
        post_fail(self.root, FAILED, "Exit code 2\nRuntimeError: APP_ENV is not set (expected dev, test or prod)\n")
        post_ok(self.root, FIXED)
        md = read(self.root, "CLAUDE.md")
        self.assertIn("- Run tests with `APP_ENV=test make test`. (why:", md)
        self.assertNotIn("- Run tests with `make test`", md)
        self.assertNotIn("nsit:begin", md)
        les = [r for r in ledger(self.root)["rules"] if r["type"] == "lesson"][0]
        self.assertEqual(les["rewrote"], ["CLAUDE.md:3"])
        self.assertEqual(les["enforce"]["mode"], "block")

    def test_learn_prep_lesson_rewrites_plain_mention(self):
        write(self.root, "CLAUDE.md", "- Run tests with npm test before pushing.\n")
        run_cli(self.root, "learn", "--failed", "npm test", "--works", "npm run build && npm test", "--why", "needs dist")
        self.assertIn("`npm run build && npm test` before pushing", read(self.root, "CLAUDE.md"))

    def test_no_mention_means_block_rendering_as_before(self):
        write(self.root, "CLAUDE.md", "- Be nice.\n")
        post_fail(self.root, "make test", "Exit code 2\nRuntimeError: APP_ENV is not set")
        post_ok(self.root, "APP_ENV=test make test")
        md = read(self.root, "CLAUDE.md")
        self.assertIn("nsit:begin", md)
        self.assertIn("APP_ENV=test", md)

    def test_replace_lessons_do_not_touch_lines(self):
        run_cli(self.root, "learn", "--failed", "make test", "--works", "pnpm test", "--why", "w")
        self.assertIn("- Run tests with `make test`.", read(self.root, "CLAUDE.md"))


class E3WhyTests(RepoCase):
    files = {"README.md": "x", "app/generated/schema.py": "# GENERATED by tools/gen.py. Do not edit.\nX = 1\n",
             "lib/vendored/a.py": "x = 1\n",
             "CLAUDE.md": "- Never edit `lib/vendored/` by hand.\n- Never run `npm install` here. We use pnpm.\n"
                          "- Never edit files in `app/generated/` because make gen rewrites them.\n"}

    def test_reasons_are_reasons(self):
        session_start(self.root)
        by = dict((r["text"][:30], r) for r in ledger(self.root)["rules"] if r["type"] == "guard")
        gen = [r for r in by.values() if r["enforce"]["forbid_path"] == "app/generated/**"]
        self.assertEqual(len(gen), 1)
        self.assertIn("because make gen rewrites them", gen[0]["text"])
        self.assertEqual(gen[0]["why"], "make gen rewrites them")
        vend = [r for r in by.values() if r["enforce"]["forbid_path"] == "lib/vendored/**"][0]
        self.assertEqual(vend["why"], "written project rule in CLAUDE.md line 1 (no reason given there)")
        pn = [r for r in by.values() if r["enforce"]["forbid_command"]][0]
        self.assertEqual(pn["why"], "We use pnpm.")

    def test_generated_header_gives_the_reason_and_alternative_stays_in_message(self):
        write(self.root, "CLAUDE.md", GEN_LINE)
        session_start(self.root)
        g = [r for r in ledger(self.root)["rules"] if r["type"] == "guard"][0]
        self.assertIn("files there are generated, so hand edits are overwritten", g["why"])
        self.assertIn("make gen", g["why"])
        self.assertIn("make gen", g["enforce"]["message"])
        self.assertNotEqual(g["why"], "Run `make gen` instead.")

    def test_escalation_takes_the_reason_from_the_prompt(self):
        write(self.root, "CLAUDE.md", "- Never edit `lib/vendored/` by hand.\n")
        session_start(self.root)
        prompt(self.root, "I told you, never hand-edit lib/vendored again, because upstream overwrites it on every sync.")
        g = [r for r in ledger(self.root)["rules"] if r["type"] == "guard"][0]
        self.assertIn("upstream overwrites it", g["why"])


class E4ErrorLabelTests(RepoCase):
    def test_last_error_line_is_the_label(self):
        post_fail(self.root, FAILED, "Exit code 2\nrunning tests\nTraceback (most recent call last):\n  File x\n"
                  "RuntimeError: APP_ENV is not set (expected dev, test or prod)\nmake: *** [Makefile:2: test] Error 1\n")
        rec = json.loads(read(self.root, ".claude/nsit/state/failures.jsonl").splitlines()[0])
        self.assertEqual(rec["error"], "RuntimeError: APP_ENV is not set (expected dev, test or prod)")
        post_ok(self.root, FIXED)
        les = [r for r in ledger(self.root)["rules"] if r["type"] == "lesson"][0]
        self.assertIn("RuntimeError: APP_ENV is not set", les["why"])
        self.assertIn("RuntimeError: APP_ENV is not set", les["source"]["quote"])

    def test_label_is_redacted_and_capped(self):
        from nsit import cli
        self.assertNotIn("hunter", cli.error_line("x\nValueError: bad password is hunter"))
        self.assertLessEqual(len(cli.error_line("Error: " + "x " * 200)), 120)

    def test_falls_back_to_class_label(self):
        post_fail(self.root, "npm test", "Exit code 127\nsh: jest: not found")
        rec = json.loads(read(self.root, ".claude/nsit/state/failures.jsonl").splitlines()[0])
        self.assertEqual(rec["error"], "not found")


class E5WhyCapTests(unittest.TestCase):
    def test_block_line_cap_at_word_boundary(self):
        from nsit import render
        why = "word " * 100
        line = render.rule_line({"text": "T", "why": why, "who": "Dana", "when": "2026-01-01", "id": "r-1"})
        w = line.split("(why: ")[1].split("; Dana")[0]
        self.assertLessEqual(len(w), 160)
        self.assertTrue(w.endswith("..."))
        self.assertFalse(w[:-3].endswith("wor"))
        self.assertEqual(render._one("abcdefghij " * 5, 30)[-3:], "...")

    def test_short_why_untouched_and_rules_md_has_full(self):
        root = make_repo()
        self.addCleanup(__import__("shutil").rmtree, root, True)
        long = "because " + "reason words go on and on " * 12
        run_cli(root, "add", "--text", "Keep it", "--why", long)
        self.assertIn(long.strip(), read(root, ".claude/nsit/RULES.md"))
        self.assertIn("...", read(root, "CLAUDE.md"))


if __name__ == "__main__":
    unittest.main()
