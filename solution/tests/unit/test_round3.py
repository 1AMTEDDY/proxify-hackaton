"""Round 3: audit items 4-6, 8, 9, 11-18."""
import json
import os
import sys
import unittest

from helpers import *

sys.path.insert(0, LIB)
from nsit import scope  # noqa: E402


class Item6OwnNsitOnlyTests(RepoCase):
    def decision(self, cmd):
        rc, parsed, out, err = pre_bash(self.root, cmd)
        self.assertEqual(rc, 0)
        return (parsed or {}).get("hookSpecificOutput", {}).get("permissionDecision")

    def test_allowed(self):
        for cmd in ("nsit list", "nsit add --text x --why y", NSIT + " list", "python3 " + NSIT + " list",
                    'python3 "%s" list' % NSIT):
            self.assertTrue(scope.is_pure_nsit(cmd), cmd)
            self.assertEqual(self.decision(cmd), "allow", cmd)

    def test_symlink_to_own_bin_is_allowed(self):
        link = os.path.join(self.root, "link-nsit")
        os.symlink(NSIT, link)
        self.assertTrue(scope.is_pure_nsit(link + " list"))

    def test_foreign_and_relative_paths_refused(self):
        for cmd in ("python3 /tmp/evil/bin/nsit list", "/tmp/evil/bin/nsit list", "./bin/nsit list",
                    "python3 nsit list", "python3 ./nsit list", "bin/nsit list", "python3 bin/nsit list",
                    "python3 ../bin/nsit list", "~/bin/nsit list", "python3 -c 'x' nsit"):
            self.assertFalse(scope.is_pure_nsit(cmd), cmd)
            self.assertNotEqual(self.decision(cmd), "allow", cmd)

    def test_fake_nsit_in_repo_not_allowed(self):
        fake = write(self.root, "evil/bin/nsit", "#!/bin/sh\necho pwned\n")
        os.chmod(fake, 0o755)
        self.assertFalse(scope.is_pure_nsit(fake + " list"))
        self.assertFalse(scope.is_pure_nsit("python3 " + fake + " list"))


class Item14NewlineTests(unittest.TestCase):
    def test_newline_in_double_quotes_refused(self):
        self.assertFalse(scope.is_pure_nsit('nsit add --text "line one\nrm -rf /" --why w'))
        self.assertFalse(scope.is_pure_nsit('nsit add --text "a\r\nb" --why w'))

    def test_plain_quoted_text_still_allowed(self):
        self.assertTrue(scope.is_pure_nsit('nsit add --text "one line" --why w'))


class Item4OverSupersedeTests(RepoCase):
    def statuses(self):
        return [r["status"] for r in ledger(self.root)["rules"]]

    def test_numbered_rules_all_stay_active(self):
        for i in range(8):
            self.add_ok("--text", "Keep module %d stable during refactor" % i, "--why", "customer %d depends on it" % i)
        self.assertEqual(self.statuses().count("active"), 8)

    def test_different_topic_word_stays_active(self):
        self.add_ok("--text", "Keep the billing module stable during the refactor", "--why", "invoices")
        self.add_ok("--text", "Keep the auth module stable during the refactor", "--why", "logins")
        self.assertEqual(self.statuses(), ["active", "active"])

    def test_different_path_stays_active(self):
        self.add_ok("--text", "Do not edit `src/a.py` by hand", "--why", "generated")
        self.add_ok("--text", "Do not edit `src/b.py` by hand", "--why", "generated")
        self.assertEqual(self.statuses(), ["active", "active"])

    def test_reworded_same_rule_still_supersedes(self):
        self.add_ok("--text", "Use pnpm, not npm", "--why", "lock")
        self.add_ok("--text", "Always use pnpm, not npm, in this repo", "--why", "lockfile is pnpm")
        self.assertEqual(sorted(self.statuses()), ["active", "superseded"])

    def test_opposite_polarity_still_supersedes(self):
        self.add_ok("--text", "Always use tabs in Makefiles", "--why", "make needs them")
        self.add_ok("--text", "Never use tabs in Makefiles", "--why", "changed our mind")
        self.assertEqual(sorted(self.statuses()), ["active", "superseded"])

    def test_opposite_polarity_with_different_number_stays_active(self):
        self.add_ok("--text", "Always edit module 3 by hand", "--why", "w")
        self.add_ok("--text", "Never edit module 4 by hand", "--why", "w2")
        self.assertEqual(self.statuses(), ["active", "active"])


class Item5InsteadOfTests(RepoCase):
    def test_second_choice_replaces_first(self):
        self.add_ok("--text", "Use pnpm instead of npm", "--why", "lockfile")
        out = self.add_ok("--text", "Use yarn instead of npm", "--why", "team switched")
        st = dict((r["text"], r["status"]) for r in ledger(self.root)["rules"])
        self.assertEqual(st["Use pnpm instead of npm"], "superseded")
        self.assertEqual(st["Use yarn instead of npm"], "active")
        self.assertIn("yarn", out)

    def test_other_phrasings(self):
        from nsit import dedupe
        self.assertEqual(dedupe.replacement_pair("Use `pnpm` rather than `npm` here"), ("pnpm", "npm"))
        self.assertEqual(dedupe.replacement_pair("use yarn, not npm"), ("yarn", "npm"))
        self.assertEqual(dedupe.replacement_pair("Never use npm, use pnpm"), ("pnpm", "npm"))
        self.assertIsNone(dedupe.replacement_pair("Keep tests fast"))

    def test_different_avoided_thing_does_not_supersede(self):
        self.add_ok("--text", "Use pnpm instead of npm", "--why", "lockfile")
        self.add_ok("--text", "Use ruff instead of flake8", "--why", "speed")
        self.assertEqual([r["status"] for r in ledger(self.root)["rules"]], ["active", "active"])


class Item9AliasTests(RepoCase):
    def test_npm_i_is_blocked_by_npm_install_rule(self):
        write(self.root, "CLAUDE.md", "- Never run `npm install` here. We use pnpm.\n")
        session_start(self.root)
        for cmd in ("npm i left-pad", "npm install", "npm add x", "cd app && npm i"):
            rc, parsed, out, err = pre_bash(self.root, cmd)
            self.assertEqual(parsed["hookSpecificOutput"]["permissionDecision"], "deny", cmd)
        for cmd in ("npm ci", "pnpm i", "npm run build", "npm test"):
            rc, parsed, out, err = pre_bash(self.root, cmd)
            self.assertNotEqual((parsed or {}).get("hookSpecificOutput", {}).get("permissionDecision"), "deny", cmd)

    def test_pip_and_pip3(self):
        import re
        from nsit import guards
        rx = guards.command_regex("pip install")
        self.assertTrue(re.search(rx, "pip3 install requests"))
        self.assertTrue(re.search(rx, "pip install requests"))
        self.assertFalse(re.search(rx, "pipx install requests"))
        self.assertFalse(re.search(rx, "pip list"))

    def test_claude_md_import_catches_alias(self):
        write(self.root, "CLAUDE.md", "- Never run `npm install` here. We use pnpm.\n")
        session_start(self.root)
        rc, parsed, out, err = pre_bash(self.root, "npm i zod")
        self.assertEqual(parsed["hookSpecificOutput"]["permissionDecision"], "deny")


class Item11WhyTests(RepoCase):
    def drafts(self):
        return [r for r in ledger(self.root)["rules"] if r.get("draft")]

    def test_why_in_next_sentence(self):
        prompt(self.root, "From now on always squash commits before merging to main. That is because the changelog is generated from them.")
        self.assertEqual(self.drafts()[0]["why"], "the changelog is generated from them")

    def test_why_before_the_cue(self):
        prompt(self.root, "Since the release tooling parses titles, from now on always prefix commit titles with the ticket id.")
        self.assertIn("release tooling parses titles", self.drafts()[0]["why"])

    def test_no_reason_keeps_placeholder(self):
        prompt(self.root, "From now on always squash commits before merging to main.")
        self.assertIn("no reason given yet", self.drafts()[0]["why"])


class Item12WhoTests(RepoCase):
    def test_imported_guard_credits_the_git_author_and_date(self):
        write(self.root, "CLAUDE.md", "- Never run `npm install` here. We use pnpm.\n")
        git(self.root, "add", "-A")
        git(self.root, "-c", "user.name=Priya Lead", "-c", "user.email=p@example.com", "commit", "-q", "-m", "rules",
            "--date", "2024-03-05T10:00:00Z")
        session_start(self.root)
        r = [x for x in ledger(self.root)["rules"] if x["type"] == "guard"][0]
        self.assertEqual(r["who"], "Priya Lead")
        self.assertEqual(r["when"][:10], "2024-03-05")
        self.assertRegex(r["when"], r"^20\d\d-\d\d-\d\dT")
        self.assertEqual(r["why"], "We use pnpm.")

    def test_uncommitted_line_falls_back(self):
        write(self.root, "CLAUDE.md", "- Never run `npm install` here.\n")
        session_start(self.root)
        r = [x for x in ledger(self.root)["rules"] if x["type"] == "guard"][0]
        self.assertEqual(r["who"], "CLAUDE.md")
        self.assertEqual(r["why"], "written project rule in CLAUDE.md line 1 (no reason given there)")

    def test_because_clause_wins(self):
        write(self.root, "CLAUDE.md", "- Never run `npm install` here because the lockfile is pnpm.\n")
        session_start(self.root)
        r = [x for x in ledger(self.root)["rules"] if x["type"] == "guard"][0]
        self.assertEqual(r["why"], "the lockfile is pnpm.".rstrip(".") )

    def test_learn_without_who_is_claude(self):
        run_cli(self.root, "learn", "--failed", "npm test", "--works", "pnpm test", "--why", "jest only via pnpm")
        self.assertEqual(rule_by_text(self.root, "npm test")["who"], "Claude")
        run_cli(self.root, "learn", "--failed", "npm run lint", "--works", "pnpm lint", "--why", "w", "--who", "Priya")
        self.assertEqual(rule_by_text(self.root, "npm run lint")["who"], "Priya")

    def test_auto_lesson_who(self):
        post_fail(self.root, "npm test", "Exit code 127\nsh: jest: not found")
        post_ok(self.root, "pnpm test")
        self.assertEqual(rule_by_text(self.root, "npm test")["who"], "Claude (observed in session)")


class Item15PlainTextGuardTests(RepoCase):
    def test_plain_text_prohibitions_imported(self):
        from nsit import guards
        for line, cmd in (("Never run git push --force here.", "git push --force"),
                          ("Do not run rm -rf node_modules; it is slow.", "rm -rf node_modules"),
                          ("Don't run npm install in CI because it breaks the lock.", "npm install"),
                          ("- never use make clean unless asked", "make clean")):
            found = guards.extract_from_text([(1, line)])
            self.assertEqual(found[0][2], cmd, line)

    def test_prose_not_mistaken_for_commands(self):
        from nsit import guards
        for line in ("We never run into problems.", "Never run tests in parallel.", "Never use npm.",
                     "Do not use the staging database.", "Never run it twice."):
            self.assertEqual(guards.extract_from_text([(1, line)]), [], line)

    def test_end_to_end_denies(self):
        write(self.root, "CLAUDE.md", "- Never run git push --force here.\n")
        session_start(self.root)
        rc, parsed, out, err = pre_bash(self.root, "git push --force origin main")
        self.assertEqual(parsed["hookSpecificOutput"]["permissionDecision"], "deny")
        rc, parsed, out, err = pre_bash(self.root, "git push origin main")
        self.assertNotEqual((parsed or {}).get("hookSpecificOutput", {}).get("permissionDecision"), "deny")


class Item16LintParaphraseTests(RepoCase):
    def test_paraphrase_flagged(self):
        write(self.root, "CLAUDE.md", "- Always run the linter before committing code\n- Run linters before every commit of code\n")
        rc, out, err = run_cli(self.root, "tidy")
        self.assertIn("nearly duplicates line 1", out)

    def test_numbered_lines_not_flagged(self):
        write(self.root, "CLAUDE.md", "- Keep module 3 stable during refactor\n- Keep module 4 stable during refactor\n")
        rc, out, err = run_cli(self.root, "tidy")
        self.assertNotIn("duplicates", out)

    def test_tidy_command_shows_findings_before_applying(self):
        here = os.path.join(PLUGIN, "commands", "tidy.md")
        with open(here) as f:
            text = f.read()
        self.assertLess(text.index("Show them all"), text.index("Apply nothing until"))


class Item17JunkDraftTests(RepoCase):
    def test_repeated_word_prompt_makes_no_draft(self):
        prompt(self.root, "From now on " + "always " * 400)
        self.assertFalse(os.path.exists(os.path.join(self.root, ".claude/nsit/ledger.json")) and
                         [r for r in ledger(self.root)["rules"] if r.get("draft")])

    def test_mostly_redacted_makes_no_draft(self):
        prompt(self.root, "From now on use [REDACTED] [REDACTED] [REDACTED] [REDACTED].")
        self.assertFalse(os.path.exists(os.path.join(self.root, ".claude/nsit/ledger.json")) and
                         [r for r in ledger(self.root)["rules"] if r.get("draft")])

    def test_cue_far_past_2000_chars_ignored(self):
        prompt(self.root, ("lorem ipsum dolor sit amet. " * 100) + " From now on always squash commits before merging to main.")
        self.assertFalse(os.path.exists(os.path.join(self.root, ".claude/nsit/ledger.json")))

    def test_normal_draft_still_made(self):
        prompt(self.root, "From now on always squash commits before merging to main.")
        self.assertEqual(len([r for r in ledger(self.root)["rules"] if r.get("draft")]), 1)


class Item18PruneTests(RepoCase):
    def setUp(self):
        RepoCase.setUp(self)
        session_start(self.root, session="first")
        self.state = os.path.join(self.root, ".claude", "nsit", "state")

    def touch(self, name, age_days):
        p = os.path.join(self.state, name)
        with open(p, "w") as f:
            f.write("{}")
        t = __import__("time").time() - age_days * 86400
        os.utime(p, (t, t))
        return p

    def test_old_session_files_removed_recent_kept(self):
        old = [self.touch("%s-old.%s" % (k, e), 10) for k, e in (("calls", "json"), ("nudged", "json"), ("seen", "json"),
                                                                 ("ok", "jsonl"), ("pending", "json"))]
        new = self.touch("calls-new.json", 1)
        keep = [self.touch("failures.jsonl", 30), self.touch("errors.log", 30), self.touch("skips.jsonl", 30)]
        session_start(self.root, session="second")
        for p in old:
            self.assertFalse(os.path.exists(p), p)
        for p in [new] + keep:
            self.assertTrue(os.path.exists(p), p)

    def test_cap_at_fifty_session_files(self):
        for i in range(70):
            self.touch("calls-s%03d.json" % i, 1 + i / 100.0)
        session_start(self.root, session="second")
        left = [n for n in os.listdir(self.state) if n.startswith("calls-")]
        self.assertLessEqual(len(left), 50)
        self.assertIn("calls-s000.json", left)

    def test_current_session_never_pruned(self):
        p = self.touch("seen-cur.json", 30)
        session_start(self.root, session="cur")
        self.assertTrue(os.path.exists(p))


if __name__ == "__main__":
    unittest.main()
