import os
import unittest

from helpers import *


def branch_with_commit(root, name, fname="feature.txt"):
    git(root, "checkout", "-q", "-b", name)
    write(root, fname, "work\n")
    commit_all(root, "work on " + name)


class BranchMergedTests(RepoCase):
    def check(self):
        return run_cli(self.root, "check")

    def test_not_ended_before_merge(self):
        self.add_ok("--text", "Do not touch the pricing page", "--why", "redesign pending", "--until-merged", "redesign")
        branch_with_commit(self.root, "redesign")
        git(self.root, "checkout", "-q", "main")
        rc, out, err = self.check()
        self.assertEqual(rule_by_text(self.root, "pricing")["status"], "active")
        self.assertNotIn("ended", out)

    def test_fresh_branch_without_commits_is_not_merged(self):
        self.add_ok("--text", "Do not touch the pricing page", "--why", "redesign pending", "--until-merged", "redesign")
        git(self.root, "branch", "redesign")
        self.check()
        self.assertEqual(rule_by_text(self.root, "pricing")["status"], "active")

    def test_real_merge_commit_ends_rule(self):
        self.add_ok("--text", "Do not touch the pricing page", "--why", "redesign pending", "--until-merged", "redesign",
                    "--paths", "src/pricing/**")
        write(self.root, "src/pricing/a.ts", "x\n")
        commit_all(self.root, "pricing")
        branch_with_commit(self.root, "redesign")
        git(self.root, "checkout", "-q", "main")
        write(self.root, "other.txt", "diverge\n")
        commit_all(self.root, "main moves on")
        git(self.root, "merge", "-q", "--no-ff", "-m", "Merge branch 'redesign'", "redesign")
        rc, out, err = self.check()
        r = rule_by_text(self.root, "pricing")
        self.assertEqual(r["status"], "expired")
        self.assertRegex(r["status_reason"], r"^branch redesign merged into main at [0-9a-f]{7,}$")
        self.assertIn("ended", out)
        self.assertIn("redesign merged into main", out)
        self.assertEqual(r["history"][-1]["event"], "expired")
        # removed from renders
        self.assertFalse(os.path.exists(os.path.join(self.root, ".claude/rules")))
        md = read(self.root, ".claude/nsit/RULES.md")
        self.assertIn("## History (1)", md)
        self.assertIn("(expired: branch redesign merged", md)

    def test_fast_forward_merge_ends_rule(self):
        self.add_ok("--text", "Freeze the billing module", "--why", "audit", "--until-merged", "audit-fixes")
        branch_with_commit(self.root, "audit-fixes")
        git(self.root, "checkout", "-q", "main")
        git(self.root, "merge", "-q", "--ff-only", "audit-fixes")
        self.check()
        self.assertEqual(rule_by_text(self.root, "billing")["status"], "expired")

    def test_deleted_branch_with_merge_commit_message(self):
        self.add_ok("--text", "Freeze the billing module", "--why", "audit", "--until-merged", "audit-fixes")
        branch_with_commit(self.root, "audit-fixes")
        git(self.root, "checkout", "-q", "main")
        git(self.root, "merge", "-q", "--no-ff", "-m", "Merge branch 'audit-fixes'", "audit-fixes")
        git(self.root, "branch", "-q", "-d", "audit-fixes")
        self.check()
        self.assertEqual(rule_by_text(self.root, "billing")["status"], "expired")

    def test_master_default_branch(self):
        root = make_repo()
        self.addCleanup(__import__("shutil").rmtree, root, True)
        git(root, "branch", "-m", "main", "master")
        run_cli(root, "add", "--text", "Freeze the billing module", "--why", "audit", "--until-merged", "fix")
        git(root, "checkout", "-q", "-b", "fix")
        write(root, "f.txt", "1\n")
        commit_all(root, "fix")
        git(root, "checkout", "-q", "master")
        git(root, "merge", "-q", "--no-ff", "-m", "Merge branch 'fix'", "fix")
        run_cli(root, "check")
        self.assertEqual(rule_by_text(root, "billing")["status"], "expired")


class OtherExpiryTests(RepoCase):
    files = {"package.json": '{"name": "x", "version": "1.4.2"}\n', "README.md": "x\n"}

    def status(self, frag):
        return rule_by_text(self.root, frag)["status"]

    def test_tag(self):
        self.add_ok("--text", "Hold the v2 migration", "--why", "waiting for release", "--until-tag", "v2.*")
        run_cli(self.root, "check")
        self.assertEqual(self.status("v2 migration"), "active")
        git(self.root, "tag", "v1.9.0")
        run_cli(self.root, "check")
        self.assertEqual(self.status("v2 migration"), "active")
        git(self.root, "tag", "v2.0.0")
        rc, out, err = run_cli(self.root, "check")
        self.assertEqual(self.status("v2 migration"), "expired")
        self.assertIn("tag v2.0.0 exists", out)

    def test_version_package_json(self):
        self.add_ok("--text", "Keep the legacy API", "--why", "clients", "--until-version", "2.0.0")
        run_cli(self.root, "check")
        self.assertEqual(self.status("legacy API"), "active")
        write(self.root, "package.json", '{"name": "x", "version": "2.0.0"}\n')
        run_cli(self.root, "check")
        self.assertEqual(self.status("legacy API"), "expired")

    def test_version_semver_compare_is_numeric(self):
        self.add_ok("--text", "Keep the legacy API", "--why", "clients", "--until-version", "1.10.0")
        run_cli(self.root, "check")
        self.assertEqual(self.status("legacy API"), "active")  # 1.4.2 < 1.10.0

    def test_version_pyproject_cargo_and_version_file(self):
        for fname, content in (("pyproject.toml", '[project]\nname="a"\nversion = "3.1.0"\n'),
                               ("Cargo.toml", '[package]\nname = "a"\nversion = "3.1.0"\n'),
                               ("VERSION", "3.1.0\n")):
            root = make_repo({fname: content})
            self.addCleanup(__import__("shutil").rmtree, root, True)
            run_cli(root, "add", "--text", "Old behaviour stays", "--why", "w", "--until-version", "3.0.5")
            run_cli(root, "check")
            self.assertEqual(rule_by_text(root, "Old behaviour")["status"], "expired", fname)

    def test_date(self):
        self.add_ok("--text", "Freeze deploys for the demo", "--why", "demo", "--until-date", "2026-12-24")
        run_cli(self.root, "check", env={"NSIT_TODAY": "2026-12-23"})
        self.assertEqual(self.status("Freeze deploys"), "active")
        rc, out, err = run_cli(self.root, "check", env={"NSIT_TODAY": "2026-12-24"})
        self.assertEqual(self.status("Freeze deploys"), "expired")
        self.assertIn("date 2026-12-24 has passed", out)

    def test_file_exists_and_missing(self):
        self.add_ok("--text", "Use the old config loader", "--why", "new one not ready", "--until-file", "src/config/v2.ts")
        self.add_ok("--text", "Keep compat shims in place", "--why", "legacy still ships", "--while-file", "legacy/README.md")
        run_cli(self.root, "check")
        self.assertEqual(self.status("config loader"), "active")
        self.assertEqual(self.status("compat shims"), "expired")  # legacy/README.md never existed
        write(self.root, "legacy/README.md", "x")
        write(self.root, "src/config/v2.ts", "x")
        run_cli(self.root, "check")
        self.assertEqual(self.status("config loader"), "expired")

    def test_file_missing_ends_when_deleted(self):
        write(self.root, "legacy/README.md", "x")
        self.add_ok("--text", "Keep compat shims in place", "--why", "legacy still ships", "--while-file", "legacy/README.md")
        run_cli(self.root, "check")
        self.assertEqual(self.status("compat shims"), "active")
        os.unlink(os.path.join(self.root, "legacy/README.md"))
        run_cli(self.root, "check")
        self.assertEqual(self.status("compat shims"), "expired")


class StalenessTests(RepoCase):
    def test_anchors_all_missing_is_stale(self):
        write(self.root, "src/old/a.py", "x")
        write(self.root, "src/old/b.py", "x")
        self.add_ok("--text", "Call legacy_sync before saving", "--why", "ordering", "--anchors", "src/old/a.py,src/old/b.py")
        run_cli(self.root, "check")
        self.assertEqual(rule_by_text(self.root, "legacy_sync")["status"], "active")
        os.unlink(os.path.join(self.root, "src/old/a.py"))
        run_cli(self.root, "check")
        self.assertEqual(rule_by_text(self.root, "legacy_sync")["status"], "active")  # one anchor left
        os.unlink(os.path.join(self.root, "src/old/b.py"))
        rc, out, err = run_cli(self.root, "check")
        r = rule_by_text(self.root, "legacy_sync")
        self.assertEqual(r["status"], "stale")
        self.assertIn("anchors no longer exist", r["status_reason"])
        self.assertIn("stale", out)

    def test_glob_with_no_matching_files_is_stale(self):
        write(self.root, "src/legacy/a.py", "x")
        self.add_ok("--text", "Legacy modules must keep python2 syntax", "--why", "old runtime", "--paths", "src/legacy/**")
        run_cli(self.root, "check")
        self.assertEqual(rule_by_text(self.root, "python2")["status"], "active")
        os.unlink(os.path.join(self.root, "src/legacy/a.py"))
        os.rmdir(os.path.join(self.root, "src/legacy"))
        run_cli(self.root, "check")
        r = rule_by_text(self.root, "python2")
        self.assertEqual(r["status"], "stale")
        self.assertIn("src/legacy/**", r["status_reason"])
        self.assertFalse(os.path.exists(os.path.join(self.root, ".claude/rules")))

    def test_glob_for_future_files_is_not_stale(self):
        self.add_ok("--text", "New API handlers validate input", "--why", "security", "--paths", "src/api/**")
        run_cli(self.root, "check")
        self.assertEqual(rule_by_text(self.root, "handlers")["status"], "active")

    def test_node_modules_ignored_when_matching(self):
        write(self.root, "node_modules/x/legacy/a.py", "x")
        self.add_ok("--text", "Legacy modules keep python2 syntax", "--why", "old", "--paths", "legacy/**")
        run_cli(self.root, "check")
        self.assertEqual(rule_by_text(self.root, "python2")["status"], "active")  # never matched -> unknown


class StaleReferenceTests(RepoCase):
    files = {
        "package.json": '{"scripts": {"build": "x", "test": "y"}}\n',
        "Makefile": "deploy:\n\techo hi\n\n.PHONY: deploy\n",
        "src/app.ts": "x\n",
        "CLAUDE.md": "# Rules\n"
                     "- Entry point is `src/app.ts`.\n"
                     "- Config lives in `src/config/legacy.ts`.\n"
                     "- Run `npm run lint` before pushing.\n"
                     "- Build with `pnpm build` and test with `pnpm test`.\n"
                     "- Ship with `make release`, or `make deploy`.\n"
                     "- Docs for next.js and e.g. client/server are prose.\n"
                     "- Run `yarn dev` locally.\n",
    }

    def test_detects_missing_paths_and_scripts(self):
        rc, out, err = run_cli(self.root, "check")
        self.assertIn("possibly stale, update or remove this line", out)
        self.assertIn("src/config/legacy.ts", out)
        self.assertIn("script `lint`", out)
        self.assertIn("make target `release`", out)
        self.assertIn("script `dev`", out)
        self.assertNotIn("src/app.ts` does not", out)
        self.assertNotIn("`build`", out)
        self.assertNotIn("`test`", out)
        self.assertNotIn("deploy", out.split("possibly stale")[-1].replace("make deploy", ""))
        self.assertNotIn("next.js", out)

    def test_session_start_reports_stale_lines(self):
        rc, parsed, stdout, err = session_start(self.root)
        self.assertEqual(rc, 0)
        c = ctx(parsed)
        self.assertIn("Possibly stale, update or remove this line", c)
        self.assertIn("- Config lives in `src/config/legacy.ts`.", c)
        self.assertIn("CLAUDE.md:3", c)

    def test_tidy_prints_them(self):
        rc, out, err = run_cli(self.root, "tidy")
        self.assertIn("possibly stale, update or remove this line", out)
        self.assertIn("npm run lint", out)

    def test_managed_block_lines_are_not_scanned(self):
        self.add_ok("--text", "Docs live in `docs/gone.md`", "--why", "w")
        rc, out, err = run_cli(self.root, "check")
        self.assertNotIn("docs/gone.md", out)


class NoticeTests(RepoCase):
    def test_notice_surfaces_at_next_session_start_once(self):
        self.add_ok("--text", "Do not touch the pricing page", "--why", "redesign", "--until-merged", "redesign")
        branch_with_commit(self.root, "redesign")
        git(self.root, "checkout", "-q", "main")
        git(self.root, "merge", "-q", "--no-ff", "-m", "Merge branch 'redesign'", "redesign")
        rc, parsed, _, _ = session_start(self.root, session="s2")
        self.assertIn("ended: branch redesign merged into main at", ctx(parsed))
        rc, parsed, _, _ = session_start(self.root, session="s3")
        self.assertNotIn("ended:", ctx(parsed))

    def test_head_change_on_prompt_runs_check(self):
        self.add_ok("--text", "Freeze the billing module", "--why", "audit", "--until-merged", "audit-fixes")
        session_start(self.root)
        branch_with_commit(self.root, "audit-fixes")
        git(self.root, "checkout", "-q", "main")
        git(self.root, "merge", "-q", "--ff-only", "audit-fixes")
        rc, parsed, _, _ = prompt(self.root, "carry on with the next ticket please")
        self.assertIn("Freeze the billing module", ctx(parsed))
        self.assertIn("ended", ctx(parsed))

    def test_post_tool_use_after_git_merge_reports(self):
        self.add_ok("--text", "Freeze the billing module", "--why", "audit", "--until-merged", "audit-fixes")
        branch_with_commit(self.root, "audit-fixes")
        git(self.root, "checkout", "-q", "main")
        git(self.root, "merge", "-q", "--ff-only", "audit-fixes")
        rc, parsed, _, _ = post_ok(self.root, "git merge audit-fixes")
        self.assertIn("Rule", ctx(parsed))
        self.assertIn("ended", ctx(parsed))


if __name__ == "__main__":
    unittest.main()
