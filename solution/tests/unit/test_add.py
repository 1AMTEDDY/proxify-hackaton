import os
import unittest

from helpers import *


class AddTests(RepoCase):
    def test_add_with_all_fields(self):
        out = self.add_ok("--text", "Leave the checkout page alone", "--why", "redesign in flight",
                          "--who", "Priya", "--quote", "leave checkout alone until the redesign merges",
                          "--paths", "src/checkout/**,src/cart/**", "--tasks", "checkout,payment",
                          "--commands", "^git push", "--until-merged", "redesign", "--anchors", "src/checkout",
                          "--type", "decision")
        self.assertIn("Recorded", out)
        r = rule_by_text(self.root, "checkout page")
        self.assertEqual(r["why"], "redesign in flight")
        self.assertEqual(r["who"], "Priya")
        self.assertEqual(r["source"]["quote"], "leave checkout alone until the redesign merges")
        self.assertEqual(r["source"]["kind"], "prompt")
        self.assertEqual(r["scope"]["paths"], ["src/checkout/**", "src/cart/**"])
        self.assertEqual(r["scope"]["tasks"], ["checkout", "payment"])
        self.assertEqual(r["scope"]["commands"], ["^git push"])
        self.assertEqual(r["expires"]["kind"], "branch-merged")
        self.assertEqual(r["expires"]["value"], "redesign")
        self.assertEqual(r["anchors"], ["src/checkout"])
        self.assertEqual(r["status"], "active")
        self.assertEqual(r["violations"], 0)
        self.assertTrue(r["id"].startswith("r-"))
        self.assertRegex(r["when"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(r["history"][0]["event"], "created")
        # scoped rule never lands in CLAUDE.md
        self.assertFalse(os.path.exists(os.path.join(self.root, "CLAUDE.md")))
        rules = read(self.root, ".claude/nsit/RULES.md")
        for frag in ("Priya", "redesign in flight", "leave checkout alone", "branch redesign is merged", "src/checkout/**"):
            self.assertIn(frag, rules)

    def test_brace_globs_survive_comma_split(self):
        self.add_ok("--text", "Keep components typed", "--why", "typing", "--paths", "src/**/*.{ts,tsx},lib/**")
        self.assertEqual(rule_by_text(self.root, "components")["scope"]["paths"], ["src/**/*.{ts,tsx}", "lib/**"])

    def test_who_defaults_to_git_user(self):
        self.add_ok("--text", "Use tabs in Makefiles", "--why", "make requires them")
        self.assertEqual(rule_by_text(self.root, "tabs")["who"], "Dana Dev")

    def test_who_falls_back_to_the_user(self):
        import shutil
        root = make_repo()
        self.addCleanup(shutil.rmtree, root, True)
        env = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
        # remove local user.name
        git(root, "config", "--unset", "user.name")
        rc, out, err = run_cli(root, "add", "--text", "Prefer small commits", "--why", "reviewability", env=env)
        self.assertEqual(rc, 0, err)
        self.assertEqual(rule_by_text(root, "small commits")["who"], "the user")

    def test_refuses_without_why(self):
        rc, out, err = self.add("--text", "Use pnpm")
        self.assertNotEqual(rc, 0)
        self.assertIn("--why", err)
        self.assertFalse(os.path.exists(os.path.join(self.root, ".claude/nsit/ledger.json")))
        rc, out, err = self.add("--text", "Use pnpm", "--why", "   ")
        self.assertNotEqual(rc, 0)

    def test_global_rule_goes_into_managed_block(self):
        self.add_ok("--text", "Use pnpm, not npm", "--why", "lockfile is pnpm-lock.yaml", "--who", "Sam")
        md = read(self.root, "CLAUDE.md")
        self.assertIn("<!-- nsit:begin -->", md)
        self.assertIn("## Project memory (kept by never-say-it-twice)", md)
        self.assertIn(".claude/nsit/RULES.md", md)
        self.assertIn("Use pnpm, not npm (why: lockfile is pnpm-lock.yaml; Sam,", md)
        self.assertIn("<!-- nsit:end -->", md)

    def test_existing_claude_md_text_preserved(self):
        write(self.root, "CLAUDE.md", "# Mine\n\nKeep this paragraph.\n")
        self.add_ok("--text", "Run tests before commit", "--why", "CI is slow")
        md = read(self.root, "CLAUDE.md")
        self.assertTrue(md.startswith("# Mine\n\nKeep this paragraph.\n"))
        self.assertIn("Run tests before commit", md)

    def test_path_scoped_rule_file_format(self):
        self.add_ok("--text", "Validate input in handlers", "--why", "security review", "--paths", "src/api/**/*.ts")
        files = [f for f in os.listdir(os.path.join(self.root, ".claude/rules")) if f.startswith("nsit-")]
        self.assertEqual(len(files), 1)
        txt = read(self.root, ".claude/rules/" + files[0])
        self.assertTrue(txt.startswith('---\npaths:\n  - "src/api/**/*.ts"\n---\n'))
        self.assertIn("Validate input in handlers", txt)
        self.assertIn("security review", txt)
        self.assertFalse(os.path.exists(os.path.join(self.root, "CLAUDE.md")))

    def test_invalid_inputs(self):
        for args in (["--until-date", "tomorrow"], ["--forbid-cmd", "(unclosed"], ["--block"],
                     ["--until-merged", "a", "--until-tag", "v1"], ["--type", "bogus"], ["--until-version", "x"]):
            rc, out, err = self.add("--text", "Some rule here", "--why", "reason", *args)
            self.assertNotEqual(rc, 0, args)
            self.assertTrue(err.strip(), args)

    def test_expiry_flags_map_to_kinds(self):
        cases = [("--until-tag", "v2.*", "tag"), ("--until-version", "2.0.0", "version"),
                 ("--until-date", "2031-01-01", "date"), ("--until-file", "docs/new.md", "file-exists"),
                 ("--while-file", "legacy.txt", "file-missing"), ("--until-merged", "feat-x", "branch-merged")]
        for i, (flag, val, kind) in enumerate(cases):
            self.add_ok("--text", "Alpha%d unique%d wording%d" % (i, i * 7, i * 13), "--why", "w", flag, val, "--paths", "zz%d/**" % i)
            self.assertEqual(rule_by_text(self.root, "Alpha%d" % i)["expires"]["kind"], kind)


class SupersedeTests(RepoCase):
    def test_supersede_keeps_history_on_both(self):
        self.add_ok("--text", "Use npm for installs", "--why", "default", "--who", "Sam")
        old_id = rule_by_text(self.root, "npm for installs")["id"]
        out = self.add_ok("--text", "Use pnpm, not npm for installs", "--why", "pnpm-lock.yaml exists", "--who", "Sam")
        self.assertIn("Superseded " + old_id, out)
        old = [r for r in ledger(self.root)["rules"] if r["id"] == old_id][0]
        new = rule_by_text(self.root, "pnpm, not npm")
        self.assertEqual(old["status"], "superseded")
        self.assertEqual(old["superseded_by"], new["id"])
        self.assertEqual(new["status"], "active")
        self.assertIn("superseded", [h["event"] for h in old["history"]])
        self.assertIn("supersedes", [h["event"] for h in new["history"]])
        md = read(self.root, "CLAUDE.md")
        self.assertIn("pnpm", md)
        self.assertNotIn("Use npm for installs", md)
        self.assertIn("(superseded:", read(self.root, ".claude/nsit/RULES.md"))

    def test_same_forbid_pattern_supersedes(self):
        self.add_ok("--text", "Never install packages with npm", "--why", "a", "--forbid-cmd", "^npm i")
        self.add_ok("--text", "Totally different wording about dependency tooling", "--why", "b", "--forbid-cmd", "^npm i")
        statuses = sorted(r["status"] for r in ledger(self.root)["rules"])
        self.assertEqual(statuses, ["active", "superseded"])

    def test_opposite_polarity_supersedes(self):
        self.add_ok("--text", "Always use semicolons", "--why", "style")
        self.add_ok("--text", "Never use semicolons", "--why", "new style guide")
        st = dict((r["text"], r["status"]) for r in ledger(self.root)["rules"])
        self.assertEqual(st["Always use semicolons"], "superseded")
        self.assertEqual(st["Never use semicolons"], "active")

    def test_unrelated_rules_coexist(self):
        self.add_ok("--text", "Use pnpm", "--why", "a")
        self.add_ok("--text", "Write changelog entries for releases", "--why", "b")
        self.assertEqual([r["status"] for r in ledger(self.root)["rules"]], ["active", "active"])

    def test_narrower_scope_does_not_supersede_global(self):
        self.add_ok("--text", "Always use tabs for indentation", "--why", "style")
        out = self.add_ok("--text", "Never use tabs for indentation in docs", "--why", "markdown", "--paths", "docs/**")
        self.assertEqual([r["status"] for r in ledger(self.root)["rules"]], ["active", "active"])
        self.assertIn("kept", out)

    def test_new_flag_skips_supersede(self):
        self.add_ok("--text", "Use pnpm for installs", "--why", "a")
        self.add_ok("--text", "Use pnpm for installs", "--why", "b", "--new")
        self.assertEqual([r["status"] for r in ledger(self.root)["rules"]], ["active", "active"])

    def test_explicit_replaces_and_inherited_violations(self):
        self.add_ok("--text", "Block force pushes", "--why", "history", "--forbid-cmd", "^git push --force", "--block")
        old_id = ledger(self.root)["rules"][0]["id"]
        self.add_ok("--text", "Deploy only from main", "--why", "release hygiene", "--replaces", old_id)
        self.assertEqual(rule_by_text(self.root, "Block force")["status"], "superseded")

    def test_identical_text_replaced_not_duplicated(self):
        self.add_ok("--text", "Run lint before every commit", "--why", "CI")
        self.add_ok("--text", "Run lint before every commit", "--why", "CI fails otherwise")
        active = [r for r in ledger(self.root)["rules"] if r["status"] == "active"]
        self.assertEqual(len(active), 1)
        md = read(self.root, "CLAUDE.md")
        self.assertEqual(md.count("Run lint before every commit"), 1)


class OverlapAndReplaceLineTests(RepoCase):
    files = {"CLAUDE.md": "# Project\n\n- Always use npm for installs\n- Run the linter before pushing\n"
                          "- Keep functions small\n", "README.md": "x\n"}

    def test_reports_conflicting_claude_md_line(self):
        out = self.add_ok("--text", "Use pnpm, not npm", "--why", "pnpm-lock.yaml")
        self.assertIn("CHECK CLAUDE.md:3", out)
        self.assertIn("Always use npm for installs", out)
        self.assertNotIn("Keep functions small", out)

    def test_reports_rules_dir_lines(self):
        write(self.root, ".claude/rules/style.md", "- Always use npm in scripts\n")
        out = self.add_ok("--text", "Use pnpm, not npm", "--why", "pnpm-lock.yaml")
        self.assertIn(".claude/rules/style.md:1", out)

    def test_replaces_line_removes_exact_line_and_records_history(self):
        self.add_ok("--text", "Use pnpm, not npm", "--why", "pnpm-lock.yaml", "--replaces-line",
                    "- Always use npm for installs")
        md = read(self.root, "CLAUDE.md")
        self.assertNotIn("Always use npm for installs", md)
        self.assertIn("Run the linter before pushing", md)
        self.assertIn("Use pnpm, not npm", md)
        hist = rule_by_text(self.root, "pnpm, not npm")["history"]
        self.assertTrue(any(h["event"] == "replaced-line" and "Always use npm for installs" in h["detail"]
                            for h in hist))

    def test_replaces_line_in_other_file(self):
        write(self.root, "docs/AGENTS.md", "keep me\nAlways use npm here\n")
        self.add_ok("--text", "Use pnpm, not npm", "--why", "lock", "--replaces-line", "Always use npm here",
                    "--in", "docs/AGENTS.md")
        self.assertEqual(read(self.root, "docs/AGENTS.md"), "keep me\n")

    def test_replaces_line_missing_stops_before_saving(self):
        # Third review: warning and adding anyway left two clashing lines, so a missing line now stops the add.
        rc, out, err = self.add("--text", "Use pnpm, not npm", "--why", "lock", "--replaces-line", "no such line")
        self.assertEqual(rc, 2)
        self.assertIn("Nothing was saved", err)
        self.assertNotIn("Use pnpm", read(self.root, "CLAUDE.md"))
        self.assertIn("Always use npm for installs", read(self.root, "CLAUDE.md"))

    def test_tidy_finds_duplicates_and_apply_removes_them(self):
        write(self.root, "CLAUDE.md", "- Keep functions small\n- Run the linter before pushing\n- Keep functions small\n")
        rc, out, err = run_cli(self.root, "tidy")
        self.assertEqual(rc, 0)
        self.assertIn("duplicate", out)
        rc, out, err = run_cli(self.root, "tidy", "--apply")
        self.assertEqual(read(self.root, "CLAUDE.md").count("Keep functions small"), 1)

    def test_list_show_retire_escalate(self):
        self.add_ok("--text", "Avoid the legacy importer", "--why", "it is broken", "--paths", "legacy/**",
                    "--forbid-cmd", "^python legacy/import")
        rid = ledger(self.root)["rules"][0]["id"]
        rc, out, _ = run_cli(self.root, "list")
        self.assertIn(rid, out)
        rc, out, _ = run_cli(self.root, "list", "--path", "src/other.py")
        self.assertNotIn(rid, out)
        rc, out, _ = run_cli(self.root, "list", "--path", "legacy/a/b.py")
        self.assertIn(rid, out)
        rc, out, _ = run_cli(self.root, "show", rid)
        self.assertIn('"why": "it is broken"', out)
        rc, out, _ = run_cli(self.root, "escalate", rid)
        self.assertEqual(ledger(self.root)["rules"][0]["enforce"]["mode"], "block")
        rc, out, err = run_cli(self.root, "retire", rid)
        self.assertNotEqual(rc, 0)
        rc, out, err = run_cli(self.root, "retire", rid, "--reason", "importer deleted")
        self.assertEqual(rc, 0)
        self.assertEqual(ledger(self.root)["rules"][0]["status"], "retired")
        self.assertFalse(os.path.exists(os.path.join(self.root, ".claude/rules")))


if __name__ == "__main__":
    unittest.main()
