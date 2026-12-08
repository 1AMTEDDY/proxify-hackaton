import json
import os
import subprocess
import sys
import threading
import unittest

from helpers import *


def deny_reason(parsed):
    return parsed["hookSpecificOutput"]["permissionDecisionReason"]


class R1AllowOwnCliTests(RepoCase):
    def decision(self, cmd):
        rc, parsed, out, err = pre_bash(self.root, cmd)
        self.assertEqual(rc, 0)
        return (parsed or {}).get("hookSpecificOutput", {}).get("permissionDecision")

    def test_allowed_forms(self):
        for cmd in ('nsit add --text "Use pnpm; not npm" --why "lock (pnpm)"', "nsit list --all",
                    'python3 "%s" skip --reason "one-off"' % NSIT, NSIT + " check",
                    "nsit add --text 'cost is $5 `ok`' --why w", "python3 " + NSIT + " learn --failed 'npm test' --works 'pnpm test' --why w"):
            self.assertEqual(self.decision(cmd), "allow", cmd)

    def test_allowed_even_without_ledger_and_with_blocking_rules(self):
        self.assertFalse(os.path.exists(os.path.join(self.root, ".claude")))
        self.assertEqual(self.decision("nsit list"), "allow")
        self.add_ok("--text", "No nsit", "--why", "w", "--forbid-cmd", "nsit", "--block")
        self.assertEqual(self.decision("nsit list"), "allow")

    def test_everything_else_is_not_allowed(self):
        for cmd in ("nsit list; rm -rf /", "nsit list && ls", "nsit list | cat", "nsit list & ", "nsit list `id`",
                    "nsit list $(id)", "nsit list > out.txt", "nsit list < in", "nsit list\nls",
                    'nsit add --text "$(id)" --why w', 'nsit add --text "`id`" --why w', "ls", "npm test",
                    "echo nsit list", "FOO=1 nsit list", "sudo nsit list", "cat bin/nsit", "nsitx list",
                    'nsit add --text "unterminated', "python3 evil.py nsit", "bash -c 'nsit list'"):
            self.assertIsNone(self.decision(cmd), cmd)

    def test_non_bash_tools_never_allowed(self):
        rc, parsed, out, err = pre_tool(self.root, "Edit", {"file_path": os.path.join(self.root, "a.txt")})
        self.assertEqual(out.strip(), "")


class R2DraftTests(RepoCase):
    def setUp(self):
        RepoCase.setUp(self)
        git(self.root, "branch", "feature/redesign")
        os.makedirs(os.path.join(self.root, "src/checkout"))
        write(self.root, "src/checkout/a.ts", "x")
        commit_all(self.root, "checkout")

    def drafts(self):
        return [r for r in ledger(self.root)["rules"] if r.get("draft")]

    def test_strong_cue_saves_draft_with_everything_parsed(self):
        words = "Per Dana, leave src/checkout alone until the redesign branch is merged because the new flow replaces it."
        rc, parsed, out, err = prompt(self.root, words)
        d = self.drafts()[0]
        self.assertEqual(d["status"], "active")
        self.assertEqual(d["source"]["kind"], "prompt")
        self.assertEqual(d["source"]["quote"], words)  # verbatim
        self.assertEqual(d["who"], "Dana")
        self.assertIn("the new flow replaces it", d["why"])
        self.assertEqual(d["scope"]["paths"], ["src/checkout/**"])
        self.assertEqual(d["expires"]["kind"], "branch-merged")
        self.assertEqual(d["expires"]["value"], "feature/redesign")  # verified against real branches
        self.assertIn("Leave src/checkout alone", d["text"])
        self.assertNotIn("because", d["text"])
        c = ctx(parsed)
        self.assertIn("Saved draft " + d["id"], c)
        self.assertIn("nsit add --replaces " + d["id"], c)
        self.assertLess(len(c), 800)
        # rendered like any rule
        self.assertIn("src/checkout/**", read(self.root, ".claude/rules/" + [n for n in os.listdir(os.path.join(self.root, ".claude/rules"))][0]))
        self.assertIn("Draft:", read(self.root, ".claude/nsit/RULES.md"))

    def test_expiry_parsing_variants(self):
        cases = [("From now on freeze the API until v2.1 is released.", "tag", "v2.1*"),
                 ("We agreed to keep the old importer until 2027-03-01.", "date", "2027-03-01"),
                 ("From now on do not touch billing until audit-fixes lands.", "branch-merged", "audit-fixes")]
        for i, (text, kind, value) in enumerate(cases):
            prompt(self.root, text, session="v%d" % i)
        got = dict((r["expires"]["kind"], r["expires"]["value"]) for r in self.drafts() if r.get("expires"))
        for text, kind, value in cases:
            self.assertEqual(got.get(kind), value, kind)

    def test_version_kind_when_project_has_version(self):
        write(self.root, "package.json", '{"version": "1.0.0"}')
        prompt(self.root, "From now on keep the legacy API until v2.0 ships.")
        self.assertEqual(self.drafts()[0]["expires"]["kind"], "version")

    def test_weak_cues_only_nudge(self):
        rc, parsed, out, err = prompt(self.root, "Please always run the linter before you commit anything.")
        self.assertFalse(os.path.exists(os.path.join(self.root, ".claude/nsit/ledger.json")))
        self.assertIn("nsit add --text", ctx(parsed))
        rc, parsed, out, err = prompt(self.root, "Can you tell me what the router does?")
        self.assertEqual(out.strip(), "")

    def test_same_prompt_twice_does_not_duplicate(self):
        t = "From now on use pnpm instead of npm in this repo."
        prompt(self.root, t, session="a")
        prompt(self.root, t, session="b")
        self.assertEqual(len(self.drafts()), 1)

    def test_replaces_supersedes_draft_and_keeps_history(self):
        prompt(self.root, "From now on use pnpm instead of npm in this repo because of the lockfile.")
        d = self.drafts()[0]
        self.add_ok("--replaces", d["id"], "--text", "Use pnpm, not npm", "--why", "pnpm-lock.yaml", "--who", "Sam",
                    "--quote", "use pnpm")
        rules = ledger(self.root)["rules"]
        old = [r for r in rules if r["id"] == d["id"]][0]
        self.assertEqual(old["status"], "superseded")
        self.assertEqual([r["status"] for r in rules if r["id"] != d["id"]], ["active"])

    def test_overlapping_add_supersedes_draft_without_replaces(self):
        prompt(self.root, "Going forward we should never edit the generated client code by hand.")
        d = self.drafts()[0]
        self.add_ok("--text", "Do not hand-edit generated client code", "--why", "regenerated on build", "--paths", "src/client/**")
        self.assertEqual([r for r in ledger(self.root)["rules"] if r["id"] == d["id"]][0]["status"], "superseded")

    def test_unrefined_draft_stays_active_and_in_block(self):
        prompt(self.root, "From now on always squash commits before merging to main.")
        d = self.drafts()[0]
        self.assertEqual(d["status"], "active")
        self.assertIn("squash commits", read(self.root, "CLAUDE.md"))

    def test_existing_rule_prevents_second_draft(self):
        self.add_ok("--text", "Use pnpm, not npm", "--why", "lock")
        prompt(self.root, "From now on use pnpm, not npm in this repo.")
        self.assertEqual(self.drafts(), [])

    def test_secret_in_prompt_never_stored(self):
        key = "sk-ant-" + "Ab3" * 14
        prompt(self.root, "From now on never paste %s into chat, per Dana." % key)
        for p in all_files(self.root):
            with open(p, "rb") as f:
                self.assertNotIn(key.encode(), f.read(), p)

    def test_stop_hook_still_checks_once_after_draft(self):
        prompt(self.root, "From now on use pnpm instead of npm in this repo.")
        rc, parsed, out, err = stop(self.root)
        self.assertEqual(parsed["decision"], "block")
        rc, parsed, out, err = stop(self.root)
        self.assertEqual(out.strip(), "")


class AutoLessonTests(RepoCase):
    def test_lesson_saved_automatically_and_blocks_exact_failed_command(self):
        post_fail(self.root, "npm test", "Exit code 127\nsh: jest: not found")
        rc, parsed, out, err = post_ok(self.root, "pnpm test")
        les = [r for r in ledger(self.root)["rules"] if r["type"] == "lesson"][0]
        self.assertTrue(les["draft"])
        self.assertEqual(les["source"]["kind"], "failure")
        self.assertIn("npm test", les["source"]["quote"])
        self.assertNotIn("jest", json.dumps(les))
        rc, parsed, out, err = pre_bash(self.root, "npm test")
        self.assertEqual(parsed["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIn("pnpm test", deny_reason(parsed))
        rc, parsed, out, err = pre_bash(self.root, "npm test -- --watch", session="other")
        self.assertNotEqual((parsed or {}).get("hookSpecificOutput", {}).get("permissionDecision"), "deny")

    def test_window_of_five_bash_calls(self):
        post_fail(self.root, "npm test", "Exit code 1\nboom")
        for i in range(6):
            post_ok(self.root, "ls src%d" % i)
        rc, parsed, out, err = post_ok(self.root, "pnpm test")
        self.assertEqual([r for r in ledger(self.root)["rules"] if r["type"] == "lesson"] if os.path.exists(
            os.path.join(self.root, ".claude/nsit/ledger.json")) else [], [])

    def test_within_window_still_counts(self):
        post_fail(self.root, "npm test", "Exit code 1\nboom")
        for i in range(3):
            post_ok(self.root, "git status")
        post_ok(self.root, "pnpm test")
        self.assertEqual(len([r for r in ledger(self.root)["rules"] if r["type"] == "lesson"]), 1)

    def test_same_command_with_extra_flags_is_not_a_lesson(self):
        post_fail(self.root, "pytest", "Exit code 1\nFAILED test_a")
        post_ok(self.root, "pytest -x -k a")
        self.assertFalse(os.path.exists(os.path.join(self.root, ".claude/nsit/ledger.json")))

    def test_learn_refines_the_draft(self):
        post_fail(self.root, "npm test", "Exit code 1\nboom")
        post_ok(self.root, "pnpm test")
        run_cli(self.root, "learn", "--failed", "npm test", "--works", "pnpm test", "--why", "pnpm workspace")
        les = [r for r in ledger(self.root)["rules"] if r["type"] == "lesson"]
        self.assertEqual(sorted(r["status"] for r in les), ["active", "superseded"])


class R3SecretsTests(RepoCase):
    def test_failure_log_has_class_not_raw_output(self):
        key = "ghp_" + "Zx9" * 12
        post_fail(self.root, "curl -u me:hunter2xx https://x", "Exit code 22\nHTTP 401 unauthorized token %s password is S3cretPass!" % key)
        raw = read(self.root, ".claude/nsit/state/failures.jsonl")
        self.assertNotIn(key, raw)
        self.assertNotIn("S3cretPass", raw)
        self.assertNotIn("hunter2xx", raw)
        rec = json.loads(raw.splitlines()[0])
        self.assertEqual(rec["error"], "unauthorized")

    def test_prose_secret_shapes(self):
        from_lib = __import__("importlib").import_module
        sys.path.insert(0, LIB)
        redact = from_lib("nsit.redact")
        for s in ("the password is hunter2!", "db key: Zq81xK0pLm", "token = abcd1234efgh", "secret is correcthorsebattery"):
            self.assertIn("[REDACTED]", redact.redact(s), s)
        for s in ("the password is hashed with bcrypt", "key: value", "use the secret manager"):
            self.assertEqual(redact.redact(s), s, s)

    def test_prose_secret_in_add_not_on_disk(self):
        rc, out, err = self.add("--text", "Staging login uses the password is Tr0ub4dor&3 only", "--why", "w", "--quote", "key: Zq81xK0pLm9")
        self.assertEqual(rc, 0)
        for p in all_files(self.root):
            with open(p) as f:
                data = f.read()
            self.assertNotIn("Tr0ub4dor", data)
            self.assertNotIn("Zq81xK0pLm9", data)


class R5R12BlockTests(RepoCase):
    def test_claude_md_guard_not_echoed_and_block_skips_existing_lines(self):
        write(self.root, "CLAUDE.md", "- Never run `npm install` here. We use pnpm.\n- Always run the linter before pushing code\n")
        session_start(self.root)
        self.add_ok("--text", "Always run the linter before pushing code", "--why", "ci", "--new")
        self.add_ok("--text", "Write changelog entries for releases", "--why", "docs")
        md = read(self.root, "CLAUDE.md")
        self.assertEqual(md.count("npm install"), 1)
        self.assertEqual(md.count("run the linter before pushing code"), 1)
        self.assertIn("changelog entries", md)

    def test_imported_guard_message_names_alternative(self):
        write(self.root, "CLAUDE.md", "Never run `npm install` here. We use pnpm.\n")
        session_start(self.root)
        rc, parsed, out, err = pre_bash(self.root, "npm install lodash")
        self.assertEqual(parsed["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIn("Use `pnpm` instead of `npm install`", deny_reason(parsed))

    def test_block_capped_at_fifteen_most_violated_first(self):
        words = "alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima mike november oscar papa quebec romeo sierra tango".split()
        for i, w in enumerate(words):
            self.add_ok("--text", "Rule about %s%s handling" % (w, w[::-1]), "--why", "reason %d" % i, "--new")
        rid = [r for r in ledger(self.root)["rules"] if "tango" in r["text"]][0]
        self.add_ok("--text", "Never ship zebra", "--why", "z", "--forbid-cmd", "^zebra", "--block")
        pre_bash(self.root, "zebra go")
        md = read(self.root, "CLAUDE.md")
        block = md[md.index("<!-- nsit:begin -->"):]
        bullets = [l for l in block.splitlines() if l.startswith("- ") and "[r-" in l]
        self.assertEqual(len(bullets), 15)
        self.assertIn("zebra", block)  # most violated survives the cut
        self.assertRegex(block, r"- \.\.\. \d+ more in \.claude/nsit/RULES\.md")
        self.assertIn("tango", read(self.root, ".claude/nsit/RULES.md"))

    def test_lessons_section_short_and_capped(self):
        self.add_ok("--text", "Use tabs", "--why", "style")
        run_cli(self.root, "learn", "--failed", "npm test", "--works", "pnpm test", "--why", "pnpm")
        md = read(self.root, "CLAUDE.md")
        self.assertLess(md.index("Use tabs"), md.index("### How this project really works"))
        self.assertLess(md.index("### How this project really works"), md.index("pnpm test"))


class R6EditHookTests(RepoCase):
    def edit_hook(self, rel, tool="Edit"):
        return run_hook(self.root, "post-tool-use", {"hook_event_name": "PostToolUse", "tool_name": tool,
                                                      "tool_input": {"file_path": os.path.join(self.root, rel)},
                                                      "tool_response": {"filePath": rel}})

    def test_duplicates_and_contradictions_reported(self):
        write(self.root, "CLAUDE.md", "- Use tabs for indentation\n- Run the tests before commit\n- Use tabs for indentation\n"
                                       "- Always use semicolons\n- Never use semicolons\n")
        rc, parsed, out, err = self.edit_hook("CLAUDE.md")
        c = ctx(parsed)
        self.assertIn("repeats line 1", c)
        self.assertIn("contradicts", c)
        self.assertLess(len(c), 900)
        self.assertEqual(parsed["hookSpecificOutput"]["hookEventName"], "PostToolUse")

    def test_clean_file_is_silent_and_other_files_ignored(self):
        write(self.root, "CLAUDE.md", "- Use tabs\n- Run the tests before commit\n")
        rc, parsed, out, err = self.edit_hook("CLAUDE.md")
        self.assertEqual(out.strip(), "")
        write(self.root, "notes.md", "- a a a\n- a a a\n")
        rc, parsed, out, err = self.edit_hook("notes.md")
        self.assertEqual(out.strip(), "")

    def test_rules_dir_file_and_stale_lines(self):
        write(self.root, ".claude/rules/api.md", "- Validate input with zod always\n- Validate input with zod always\n")
        rc, parsed, out, err = self.edit_hook(".claude/rules/api.md", "Write")
        self.assertIn("repeats", ctx(parsed))
        write(self.root, "CLAUDE.md", "- The loader is `src/gone/loader.ts`.\n")
        rc, parsed, out, err = self.edit_hook("CLAUDE.md", "MultiEdit")
        self.assertIn("possibly stale", ctx(parsed))

    def test_conflict_with_ledger_rule(self):
        self.add_ok("--text", "Use pnpm, not npm", "--why", "lock")
        write(self.root, "CLAUDE.md", "- Always use npm for installs\n")
        rc, parsed, out, err = self.edit_hook("CLAUDE.md")
        self.assertIn("contradicts", ctx(parsed))

    def test_own_rule_files_ignored(self):
        self.add_ok("--text", "Validate input", "--why", "sec", "--paths", "src/api/**")
        name = [n for n in os.listdir(os.path.join(self.root, ".claude/rules"))][0]
        rc, parsed, out, err = self.edit_hook(".claude/rules/" + name)
        self.assertEqual(out.strip(), "")


class R7LearnTests(RepoCase):
    def test_learn_blocks_exact_command_by_default(self):
        self.assertEqual(run_cli(self.root, "learn", "--failed", "npm test", "--works", "pnpm test", "--why", "pnpm")[0], 0)
        rc, parsed, out, err = pre_bash(self.root, "npm test")
        self.assertEqual(parsed["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIn("pnpm test", deny_reason(parsed))
        # extra options are still the same command (so `make -C . test` can't slip past a `make test` lesson)
        rc, parsed, out, err = pre_bash(self.root, "npm test --watch")
        self.assertEqual(parsed["hookSpecificOutput"]["permissionDecision"], "deny")
        rc, parsed, out, err = pre_bash(self.root, "npm test-unit")
        self.assertEqual((parsed or {}).get("hookSpecificOutput", {}).get("permissionDecision"), None)
        rc, parsed, out, err = pre_bash(self.root, "npm run build")
        self.assertEqual(out.strip(), "")

    def test_no_block_and_warn_options(self):
        run_cli(self.root, "learn", "--failed", "npm test", "--works", "pnpm test", "--why", "pnpm", "--no-block")
        self.assertIsNone(ledger(self.root)["rules"][0]["enforce"])
        run_cli(self.root, "learn", "--failed", "yarn test", "--works", "pnpm test", "--why", "pnpm", "--warn", "--new")
        self.assertEqual(ledger(self.root)["rules"][1]["enforce"]["mode"], "warn")


class R8BranchMergeTests(RepoCase):
    def add_rule(self, branch):
        self.add_ok("--text", "Hold the %s area" % branch, "--why", "w", "--until-merged", branch, "--paths", "zz/**")

    def status(self):
        run_cli(self.root, "check")
        return ledger(self.root)["rules"][0]["status"]

    def make_branch(self, name):
        git(self.root, "checkout", "-q", "-b", name)
        write(self.root, name.replace("/", "_") + ".txt", "w")
        commit_all(self.root, "work")
        git(self.root, "checkout", "-q", "main")

    def test_squash_merge_with_pr_number(self):
        self.add_rule("redesign")
        self.make_branch("redesign")
        self.assertEqual(self.status(), "active")
        git(self.root, "merge", "-q", "--squash", "redesign")
        git(self.root, "commit", "-q", "-m", "redesign (#12)")
        git(self.root, "branch", "-q", "-D", "redesign")
        self.assertEqual(self.status(), "expired")

    def test_github_pull_request_merge_subject(self):
        self.add_rule("redesign")
        write(self.root, "x.txt", "x")
        commit_all(self.root, "Merge pull request #7 from dana/redesign")
        self.assertEqual(self.status(), "expired")

    def test_unrelated_mention_does_not_end_rule(self):
        self.add_rule("redesign")
        write(self.root, "x.txt", "x")
        commit_all(self.root, "fix typo in redesign docs")
        self.assertEqual(self.status(), "active")

    def test_branch_existed_and_is_now_gone(self):
        self.make_branch("redesign")
        self.add_rule("redesign")
        self.assertTrue(ledger(self.root)["rules"][0]["expires"]["tip"])
        self.assertEqual(self.status(), "active")
        git(self.root, "branch", "-q", "-D", "redesign")
        run_cli(self.root, "check")
        r = ledger(self.root)["rules"][0]
        self.assertEqual(r["status"], "stale")
        self.assertIn("was deleted without being merged", r["status_reason"])

    def test_deleted_unmerged_branch_is_stale_not_merged(self):
        self.make_branch("redesign")
        self.add_rule("redesign")
        git(self.root, "branch", "-q", "-D", "redesign")
        run_cli(self.root, "check")
        r = ledger(self.root)["rules"][0]
        self.assertEqual(r["status"], "stale")
        self.assertNotIn("after merging", r["status_reason"])
        self.assertIn("deleted without being merged", r["status_reason"])

    def test_branch_never_existed_is_not_merged(self):
        self.add_rule("redesign")
        self.assertEqual(self.status(), "active")

    def test_branch_created_after_rule_then_deleted(self):
        self.add_rule("redesign")
        self.make_branch("redesign")
        run_cli(self.root, "check")  # records the tip once the branch exists
        git(self.root, "branch", "-q", "-D", "redesign")
        self.assertEqual(self.status(), "stale")

    def test_gone_after_ff_merge_names_commit(self):
        self.make_branch("redesign")
        self.add_rule("redesign")
        git(self.root, "merge", "-q", "--ff-only", "redesign")
        git(self.root, "branch", "-q", "-d", "redesign")
        run_cli(self.root, "check")
        self.assertRegex(ledger(self.root)["rules"][0]["status_reason"], r"merged into main at [0-9a-f]{7}")


class R9BarePathTests(RepoCase):
    files = {"settings/app.yml": "a: 1\n", "src/app.ts": "x", "README.md": "x",
             "CLAUDE.md": "- Config lives in config/app.yml and the entry is src/app.ts.\n"
                          "- See https://example.com/docs/guide.md and e.g. client/server for details.\n"
                          "- Deploy docs: docs/deploy/notes.md.\n"}

    def test_bare_tokens_detected_with_move_suggestion(self):
        rc, out, err = run_cli(self.root, "check")
        self.assertIn("path `config/app.yml` does not exist (moved to settings/app.yml?)", out)
        self.assertIn("docs/deploy/notes.md", out)
        self.assertNotIn("src/app.ts` does not", out)
        self.assertNotIn("example.com", out)
        self.assertNotIn("client/server", out)

    def test_session_start_reports_it(self):
        rc, parsed, out, err = session_start(self.root)
        self.assertIn("config/app.yml -> settings/app.yml", ctx(parsed))  # one clear new place: fixed in place
        self.assertIn("docs/deploy/notes.md", ctx(parsed))  # no candidate: still reported


class R10NoiseTests(RepoCase):
    def test_empty_project_never_gets_claude_md(self):
        session_start(self.root)
        prompt(self.root, "add a test please")
        run_cli(self.root, "check")
        run_cli(self.root, "render")
        self.assertFalse(os.path.exists(os.path.join(self.root, "CLAUDE.md")))

    def test_scoped_only_rules_do_not_create_claude_md(self):
        self.add_ok("--text", "Validate input", "--why", "sec", "--paths", "src/api/**")
        self.assertFalse(os.path.exists(os.path.join(self.root, "CLAUDE.md")))


class R11ConcurrencyTests(RepoCase):
    def test_parallel_adds_all_recorded_and_ledger_valid(self):
        procs = []
        for i in range(10):
            procs.append(subprocess.Popen(
                [sys.executable, NSIT, "add", "--text", "Distinct rule number %d zz%dq" % (i, i * 31), "--why", "w%d" % i,
                 "--paths", "d%d/**" % i], cwd=self.root, env=env_for(self.root), stdout=subprocess.PIPE,
                stderr=subprocess.PIPE))
        for p in procs:
            p.communicate()
            self.assertEqual(p.returncode, 0)
        self.assertEqual(len(ledger(self.root)["rules"]), 10)

    def test_parallel_pre_tool_hooks_keep_violation_count(self):
        self.add_ok("--text", "No zebra", "--why", "w", "--forbid-cmd", "^zebra", "--block")
        procs = [subprocess.Popen([sys.executable, NSIT, "hook", "pre-tool-use"], cwd=self.root, env=env_for(self.root),
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  universal_newlines=True) for _ in range(8)]
        payload = json.dumps({"session_id": "s", "cwd": self.root, "tool_name": "Bash", "tool_input": {"command": "zebra"}})
        for p in procs:
            p.communicate(payload)
        self.assertEqual(ledger(self.root)["rules"][0]["violations"], 8)

    def test_corrupt_ledger_backed_up_and_session_continues(self):
        write(self.root, ".claude/nsit/ledger.json", "{ broken")
        rc, out, err = run_cli(self.root, "add", "--text", "Use pnpm", "--why", "lock")
        self.assertEqual(rc, 0, err)
        names = os.listdir(os.path.join(self.root, ".claude/nsit"))
        backups = [n for n in names if n.startswith("ledger.json.corrupt-")]
        self.assertEqual(len(backups), 1)
        self.assertEqual(read(self.root, ".claude/nsit/" + backups[0]), "{ broken")
        self.assertEqual(len(ledger(self.root)["rules"]), 1)

    def test_wrong_shape_ledger_backed_up(self):
        write(self.root, ".claude/nsit/ledger.json", '["not", "a", "ledger"]')
        session_start(self.root)
        self.assertTrue([n for n in os.listdir(os.path.join(self.root, ".claude/nsit")) if "corrupt" in n])


class R14SizeTests(RepoCase):
    def test_session_start_under_budget_even_with_many_findings(self):
        write(self.root, "CLAUDE.md", "".join("- See `src/gone%d/file%d.ts` and run `npm run missing%d`.\n" % (i, i, i)
                                               for i in range(30)) +
               "- Never run `npm install` here. We use pnpm.\n")
        write(self.root, "package.json", '{"scripts": {"build": "x"}}')
        for i in range(8):
            self.add_ok("--text", "Rule number %d about topic%d" % (i, i * 17), "--why", "because of reason %d" % i)
        rc, parsed, out, err = session_start(self.root)
        self.assertLess(len(ctx(parsed)), 1500)
        self.assertIn("nsit add", ctx(parsed))

    def test_tool_injections_are_short(self):
        for i in range(5):
            self.add_ok("--text", "Api rule %d: %s" % (i, "keep it tidy and explicit " * 6), "--why", "long reason " * 15,
                        "--quote", "long quote " * 20, "--paths", "src/api/**", "--tasks", "apirule%d" % i)
        rc, parsed, out, err = pre_tool(self.root, "Edit", {"file_path": os.path.join(self.root, "src/api/a.ts")})
        self.assertLess(len(ctx(parsed)), 700)
        rc, parsed, out, err = prompt(self.root, "work on apirule1 apirule2 apirule3 apirule4 now")
        self.assertLess(len(ctx(parsed)), 700)


class R15NoGitTests(unittest.TestCase):
    def test_everything_works_without_git_binary_or_repo(self):
        import shutil
        import tempfile
        d = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        env = {"PATH": "/nonexistent-dir", "NSIT_TEST_NOGIT": "1"}
        write(d, "CLAUDE.md", "- Never run `rm -rf` on dist.\n- See `gone/file.ts`.\n")
        rc, out, err = run_cli(d, "add", "--text", "Hold billing", "--why", "audit", "--until-merged", "fix-x", env=env)
        self.assertEqual(rc, 0, err)
        rc, out, err = run_cli(d, "add", "--text", "Tag gate", "--why", "w", "--until-tag", "v1*", env=env)
        self.assertEqual(rc, 0, err)
        rc, parsed, out, err = session_start(d, ) if False else run_hook(d, "session-start", {"source": "startup"}, env=env)
        self.assertEqual(rc, 0)
        self.assertIn("nsit add", ctx(parsed))
        rc, out, err = run_cli(d, "check", env=env)
        self.assertEqual(rc, 0, err)
        st = [r["status"] for r in ledger(d)["rules"] if r["type"] != "guard"]
        self.assertEqual(st, ["active", "active"])  # git-based expiry simply skipped
        rc, parsed, out, err = run_hook(d, "pre-tool-use", {"tool_name": "Bash", "tool_input": {"command": "rm -rf dist"}}, env=env)
        self.assertEqual(parsed["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertFalse(os.path.exists(os.path.join(d, ".claude/nsit/state/errors.log")))


if __name__ == "__main__":
    unittest.main()


class TestPureNsitChains(unittest.TestCase):
    """Claude often writes `nsit ... 2>&1 || python3 <path>/bin/nsit ...`; that must still self-approve."""

    def test_fallback_chain_allowed(self):
        from nsit import scope
        cmd = ('nsit add --text "Use imperative mood (for example \'Add X\')." --why "parser" 2>&1 || '
               'python3 ' + NSIT + ' add --text "Use imperative mood" --why "parser" 2>&1')
        self.assertTrue(scope.is_pure_nsit(cmd))

    def test_chain_with_other_command_refused(self):
        from nsit import scope
        for cmd in ('nsit list || rm -rf /', 'rm -rf / && nsit list', 'nsit list 2>&1 > out.txt',
                    'nsit list ; ls', 'nsit add --text "$(id)" --why x', 'nsit list | sh',
                    'nsit list &', 'nsit list || "rm" x'):
            self.assertFalse(scope.is_pure_nsit(cmd), cmd)

    def test_operators_inside_quotes_are_text(self):
        from nsit import scope
        self.assertTrue(scope.is_pure_nsit('nsit add --text "a && b || c (d)" --why "x; y"'))
