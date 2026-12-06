import os
import unittest

from helpers import *


class GuardImportTests(RepoCase):
    files = {"CLAUDE.md": "# Rules\n"
                          "- Never run `rm -rf` on the dist folder because CI caches it.\n"
                          "- Use `pnpm` instead of `npm` for everything.\n"
                          "- Use `vitest`, not `jest`.\n"
                          "- Don't use `git push --force`.\n"
                          "- Do not use `any` in TypeScript.\n"
                          "- We like tests.\n", "README.md": "x\n"}

    def guards(self):
        return [r for r in ledger(self.root)["rules"] if r["source"]["kind"] == "claude-md"]

    def test_import_creates_guards(self):
        session_start(self.root)
        gs = self.guards()
        pats = sorted(g["enforce"]["forbid_command"] for g in gs)
        self.assertEqual(len(gs), 4, pats)
        for g in gs:
            self.assertEqual(g["type"], "guard")
            self.assertEqual(g["enforce"]["mode"], "block")  # explicit prohibitions block on the first attempt
            self.assertTrue(g["source"]["quote"])
            self.assertTrue(g["why"])
            self.assertEqual(g["violations"], 0)
        rm = [g for g in gs if "rm" in g["enforce"]["forbid_command"]][0]
        self.assertIn("CI caches it", rm["why"])
        self.assertRegex("rm -rf dist", rm["enforce"]["forbid_command"])
        self.assertRegex("rm -fr dist", rm["enforce"]["forbid_command"])
        self.assertNotRegex("rm -r dist", rm["enforce"]["forbid_command"])
        # CLAUDE.md lines are not duplicated into a managed block
        self.assertNotIn("nsit:begin", read(self.root, "CLAUDE.md"))

    def test_import_is_idempotent(self):
        session_start(self.root)
        first = read(self.root, ".claude/nsit/ledger.json")
        for i in range(3):
            session_start(self.root, session="s%d" % i)
            run_cli(self.root, "check")
        self.assertEqual(read(self.root, ".claude/nsit/ledger.json"), first)

    def test_removed_line_retires_guard(self):
        session_start(self.root)
        write(self.root, "CLAUDE.md", "# Rules\n- We like tests.\n")
        session_start(self.root, session="s2")
        self.assertTrue(all(g["status"] == "retired" for g in self.guards()))

    def test_retired_guard_not_reimported(self):
        session_start(self.root)
        g = [g for g in self.guards() if "git push" in g["text"]][0]
        run_cli(self.root, "retire", g["id"], "--reason", "we changed our mind")
        session_start(self.root, session="s2")
        self.assertEqual(len([x for x in self.guards() if "git push" in x["text"]]), 1)
        self.assertEqual([x for x in self.guards() if "git push" in x["text"]][0]["status"], "retired")

    def test_explicit_prohibition_blocks_first_attempt(self):
        session_start(self.root)
        rc, parsed, out, err = pre_bash(self.root, "git push --force origin main")
        o = parsed["hookSpecificOutput"]
        self.assertEqual(o["permissionDecision"], "deny")
        self.assertIn("git push --force", o["permissionDecisionReason"])
        g = [g for g in self.guards() if "git push" in g["text"]][0]
        self.assertEqual(g["violations"], 1)

    def test_warn_then_block_escalation_for_inferred_rules(self):
        self.add_ok("--text", "Avoid force pushes", "--why", "history", "--forbid-cmd", r"^git push .*--force")
        rc, parsed, out, err = pre_bash(self.root, "git push origin main --force")
        out1 = parsed["hookSpecificOutput"]
        self.assertNotIn("permissionDecision", out1)
        self.assertIn("was just broken", out1["additionalContext"])
        self.assertIn("next violation is blocked", out1["additionalContext"])
        r = ledger(self.root)["rules"][0]
        self.assertEqual(r["violations"], 1)
        rc, parsed, out, err = pre_bash(self.root, "git push origin main --force")
        self.assertEqual(parsed["hookSpecificOutput"]["permissionDecision"], "deny")
        r = ledger(self.root)["rules"][0]
        self.assertEqual((r["violations"], r["enforce"]["mode"]), (2, "block"))
        self.assertIn("escalated", [h["event"] for h in r["history"]])

    def test_flag_order_and_short_flag_tolerance(self):
        session_start(self.root)
        for cmd in ("git push origin main --force", "git push -f", "git push -u -f origin main"):
            rc, parsed, out, err = pre_bash(self.root, cmd)
            self.assertEqual(parsed["hookSpecificOutput"]["permissionDecision"], "deny", cmd)
        for cmd in ("git push --force-with-lease", "git push origin main", "git status"):
            rc, parsed, out, err = pre_bash(self.root, cmd)
            self.assertEqual(out.strip(), "", cmd)

    def test_bash_c_and_substitution_are_unwrapped(self):
        session_start(self.root)
        for cmd in ('bash -c "cd web && git push --force"', "sh -c 'npm install x'", 'eval "npm i; npm install y"',
                    "echo $(npm install z)"):
            rc, parsed, out, err = pre_bash(self.root, cmd)
            self.assertEqual(parsed["hookSpecificOutput"]["permissionDecision"], "deny", cmd)

    def test_instead_of_guard_message_points_to_alternative(self):
        session_start(self.root)
        rc, parsed, out, err = pre_bash(self.root, "npm install left-pad")
        reason = parsed["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("Use `pnpm` instead of `npm`", reason)

    def test_chained_commands_are_split(self):
        session_start(self.root)
        rc, parsed, out, err = pre_bash(self.root, "cd web && npm install")
        self.assertEqual(parsed["hookSpecificOutput"]["permissionDecision"], "deny")
        rc, parsed, out, err = pre_bash(self.root, "echo hi; FOO=1 sudo npm install | tee log")
        self.assertEqual(parsed["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_no_false_positive_inside_quotes_or_args(self):
        session_start(self.root)
        for cmd in ("echo 'npm install is forbidden'", "git commit -m \"never run npm\"", "grep npm package.json",
                    "pnpm install", "ls dist"):
            rc, parsed, out, err = pre_bash(self.root, cmd)
            self.assertEqual(out.strip(), "", cmd)


class BlockModeTests(RepoCase):
    def test_deny_output_shape_and_content(self):
        self.add_ok("--text", "Use pnpm, not npm", "--why", "lockfile is pnpm-lock.yaml", "--who", "Sam",
                    "--quote", "we use pnpm here, I told you", "--forbid-cmd", r"^npm (i|install|run|ci)\b", "--block",
                    "--message", "Use `pnpm install` / `pnpm run <script>`.")
        rc, parsed, stdout, err = pre_bash(self.root, "npm install express")
        self.assertEqual(rc, 0)
        self.assertEqual(list(parsed.keys()), ["hookSpecificOutput"])
        o = parsed["hookSpecificOutput"]
        self.assertEqual(o["hookEventName"], "PreToolUse")
        self.assertEqual(o["permissionDecision"], "deny")
        reason = o["permissionDecisionReason"]
        for frag in ("Use pnpm, not npm", "lockfile is pnpm-lock.yaml", "Sam", "we use pnpm here, I told you",
                     "Use `pnpm install`", "nsit retire", time_today()):
            self.assertIn(frag, reason)
        self.assertEqual(ledger(self.root)["rules"][0]["violations"], 1)

    def test_block_every_time_and_non_matching_allowed(self):
        self.add_ok("--text", "Never touch prod db", "--why", "incident", "--forbid-cmd", r"^psql .*prod", "--block")
        for i in range(2):
            rc, parsed, out, err = pre_bash(self.root, "psql -h prod-db -c 'select 1'")
            self.assertEqual(parsed["hookSpecificOutput"]["permissionDecision"], "deny")
        rc, parsed, out, err = pre_bash(self.root, "psql -h localhost")
        self.assertEqual(out.strip(), "")

    def test_never_blocks_the_nsit_cli(self):
        self.add_ok("--text", "No npm at all", "--why", "pnpm", "--forbid-cmd", "nsit|npm", "--block")
        for cmd in ("nsit list", "python3 " + NSIT + " add --text 'never run npm' --why w"):
            rc, parsed, out, err = pre_bash(self.root, cmd)
            self.assertNotEqual(parsed["hookSpecificOutput"]["permissionDecision"], "deny", cmd)
        rc, parsed, out, err = pre_bash(self.root, "cd /p && nsit retire r-1 --reason npm")
        self.assertEqual(out.strip(), "")  # not auto-allowed (chained) but never blocked either

    def test_forbid_path_blocks_edits(self):
        self.add_ok("--text", "Do not edit generated files", "--why", "overwritten by codegen", "--forbid-path",
                    "src/generated/**", "--block")
        for tool, ti in (("Edit", {"file_path": os.path.join(self.root, "src/generated/a.ts"), "old_string": "a", "new_string": "b"}),
                         ("Write", {"file_path": os.path.join(self.root, "src/generated/deep/b.ts"), "content": "x"})):
            rc, parsed, out, err = pre_tool(self.root, tool, ti)
            self.assertEqual(parsed["hookSpecificOutput"]["permissionDecision"], "deny", tool)
            self.assertIn("overwritten by codegen", parsed["hookSpecificOutput"]["permissionDecisionReason"])
        rc, parsed, out, err = pre_tool(self.root, "Edit", {"file_path": os.path.join(self.root, "src/app.ts")})
        self.assertEqual(out.strip(), "")
        rc, parsed, out, err = pre_tool(self.root, "Read", {"file_path": os.path.join(self.root, "src/generated/a.ts")})
        self.assertEqual(out.strip(), "")

    def test_expired_rule_no_longer_enforced(self):
        self.add_ok("--text", "No npm until v2", "--why", "migration", "--forbid-cmd", "^npm", "--block",
                    "--until-date", "2026-01-01")
        run_cli(self.root, "check")
        rc, parsed, out, err = pre_bash(self.root, "npm test")
        self.assertEqual(out.strip(), "")

    def test_escalate_converts_warn_to_block(self):
        self.add_ok("--text", "Do not run db:reset", "--why", "wipes data", "--forbid-cmd", r"^npm run db:reset")
        rid = ledger(self.root)["rules"][0]["id"]
        run_cli(self.root, "escalate", rid)
        rc, parsed, out, err = pre_bash(self.root, "npm run db:reset")
        self.assertEqual(parsed["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_correction_prompt_escalates_matching_rule_by_itself(self):
        self.add_ok("--text", "Do not run db:reset", "--why", "wipes data", "--forbid-cmd", r"^npm run db:reset")
        rid = ledger(self.root)["rules"][0]["id"]
        rc, parsed, out, err = prompt(self.root, "I told you not to run db:reset again!")
        self.assertIn(rid, ctx(parsed))
        self.assertEqual(ledger(self.root)["rules"][0]["enforce"]["mode"], "block")
        rc, parsed, out, err = pre_bash(self.root, "npm run db:reset")
        self.assertEqual(parsed["hookSpecificOutput"]["permissionDecision"], "deny")


def time_today():
    import datetime
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")


if __name__ == "__main__":
    unittest.main()
