import ast
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest

from helpers import *


class GarbageInputTests(RepoCase):
    EVENTS = ["session-start", "user-prompt-submit", "pre-tool-use", "post-tool-use", "post-tool-use-failure", "stop",
              "SessionStart", "bogus-event", ""]

    def test_garbage_stdin_exits_zero_with_no_output(self):
        for ev in self.EVENTS:
            for raw in ("", "not json at all {{{", "[1,2,3]", "null", '"str"', "\x00\x01\x02", "{" * 5000):
                rc, parsed, out, err = run_hook(self.root, ev, raw=raw)
                self.assertEqual(rc, 0, (ev, raw[:10]))
                if ev not in ("session-start", "SessionStart"):
                    self.assertEqual(out.strip(), "", (ev, raw[:10]))

    def test_wrong_shapes_exit_zero_quietly(self):
        # Third review: wrong field types are dropped on the way in, so no traceback is written at all.
        self.add_ok("--text", "Some rule", "--why", "w")
        bad = [("user-prompt-submit", {"prompt": 12345}), ("pre-tool-use", {"tool_name": "Bash", "tool_input": "oops"}),
               ("post-tool-use", {"tool_name": "Bash", "tool_input": ["x"]}),
               ("post-tool-use-failure", {"tool_name": "Bash", "tool_input": {"command": 5}, "error": {}}),
               ("stop", {"stop_hook_active": "yes", "session_id": 7}), ("session-start", {"cwd": 5, "source": []})]
        for ev, payload in bad:
            rc, parsed, out, err = run_hook(self.root, ev, payload)
            self.assertEqual(rc, 0, ev)
            self.assertEqual(err.strip(), "", ev)
        log = os.path.join(self.root, ".claude/nsit/state/errors.log")
        self.assertFalse(os.path.exists(log), read(self.root, ".claude/nsit/state/errors.log") if os.path.exists(log) else "")

    def test_corrupt_ledger_does_not_crash_hooks(self):
        write(self.root, ".claude/nsit/ledger.json", "{ this is not json")
        for fn in (lambda: session_start(self.root), lambda: pre_bash(self.root, "npm i"),
                   lambda: prompt(self.root, "From now on use pnpm"), lambda: stop(self.root)):
            rc, parsed, out, err = fn()
            self.assertEqual(rc, 0)
        rc, out, err = run_cli(self.root, "list")
        self.assertEqual(rc, 0)

    def test_ledger_with_odd_rule_shapes(self):
        write(self.root, ".claude/nsit/ledger.json",
              json.dumps({"version": 1, "rules": [{"id": "r-x", "status": "active", "text": "t", "enforce": {"mode": "warn"}},
                                                  {"id": "r-y", "status": "active", "scope": None, "text": "u"}]}))
        for fn in (lambda: session_start(self.root), lambda: pre_bash(self.root, "npm i"),
                   lambda: pre_tool(self.root, "Edit", {"file_path": "/x/y"}), lambda: prompt(self.root, "always do x")):
            self.assertEqual(fn()[0], 0)


class RootResolutionTests(RepoCase):
    def test_cwd_in_subdir_resolves_git_toplevel_without_env(self):
        os.makedirs(os.path.join(self.root, "sub/deeper"))
        env = dict(os.environ)
        env.pop("CLAUDE_PROJECT_DIR", None)
        sub = os.path.join(self.root, "sub/deeper")
        p = subprocess.run([sys.executable, NSIT, "add", "--text", "Use pnpm", "--why", "lock"], cwd=sub, env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(os.path.exists(os.path.join(self.root, ".claude/nsit/ledger.json")))
        self.assertFalse(os.path.exists(os.path.join(sub, ".claude")))

    def test_hook_cwd_field_used_when_no_env(self):
        env = dict(os.environ)
        env.pop("CLAUDE_PROJECT_DIR", None)
        sub = os.path.join(self.root, "pkg")
        os.makedirs(sub)
        payload = {"session_id": "s", "cwd": sub, "hook_event_name": "SessionStart", "source": "startup"}
        elsewhere = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, elsewhere, True)
        p = subprocess.run([sys.executable, NSIT, "hook", "session-start"], cwd=elsewhere, env=env,
                           input=json.dumps(payload), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True)
        self.assertEqual(p.returncode, 0)
        self.assertTrue(os.path.isdir(os.path.join(self.root, ".claude/nsit/state")))
        self.assertFalse(os.path.exists(os.path.join(elsewhere, ".claude")))

    def test_non_git_directory_works(self):
        d = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        rc, out, err = run_cli(d, "add", "--text", "Use pnpm", "--why", "lock")
        self.assertEqual(rc, 0, err)
        rc, parsed, out, err = session_start(d)
        self.assertEqual(rc, 0)
        rc, out, err = run_cli(d, "check")
        self.assertEqual(rc, 0)

    def test_runs_via_symlink_on_path(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        os.symlink(NSIT, os.path.join(d, "nsit"))
        env = env_for(self.root)
        env["PATH"] = d + os.pathsep + env["PATH"]
        p = subprocess.run(["nsit", "add", "--text", "Use pnpm", "--why", "lock"], cwd=self.root, env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_executable_and_shebang(self):
        self.assertTrue(os.stat(NSIT).st_mode & stat.S_IXUSR)
        with open(NSIT) as f:
            self.assertEqual(f.readline().strip(), "#!/usr/bin/env python3")


class RenderDeterminismTests(RepoCase):
    def snapshot(self):
        out = {}
        for p in all_files(self.root):
            if "/state/" in p:
                continue
            with open(p) as f:
                out[os.path.relpath(p, self.root)] = (f.read(), os.stat(p).st_mtime_ns)
        return out

    def test_no_churn_when_nothing_changed(self):
        self.add_ok("--text", "Use pnpm, not npm", "--why", "lock", "--who", "Sam", "--quote", "pnpm please")
        self.add_ok("--text", "Validate API input", "--why", "sec", "--paths", "src/api/**")
        self.add_ok("--text", "Hold billing", "--why", "audit", "--until-date", "2099-01-01", "--tasks", "billing")
        a = self.snapshot()
        time.sleep(0.05)
        for argv in (["render"], ["check"], ["render"]):
            run_cli(self.root, *argv)
        session_start(self.root)
        b = self.snapshot()
        self.assertEqual(a, b)  # contents and mtimes

    def test_ledger_is_sorted_indented_json(self):
        self.add_ok("--text", "Use pnpm", "--why", "lock")
        raw = read(self.root, ".claude/nsit/ledger.json")
        self.assertTrue(raw.startswith('{\n  "rules": ['))
        self.assertTrue(raw.endswith("}\n"))
        self.assertEqual(raw, json.dumps(json.loads(raw), indent=2, sort_keys=True) + "\n")

    def test_no_temp_files_left_behind(self):
        self.add_ok("--text", "Use pnpm", "--why", "lock")
        stray = [p for p in all_files(self.root) if p.endswith(".tmp") or p.endswith(".lock")]
        self.assertEqual(stray, [])

    def test_block_removed_when_no_global_rules_remain(self):
        write(self.root, "CLAUDE.md", "# Mine\n\ntext\n")
        self.add_ok("--text", "Use pnpm", "--why", "lock")
        rid = ledger(self.root)["rules"][0]["id"]
        run_cli(self.root, "retire", rid, "--reason", "changed")
        md = read(self.root, "CLAUDE.md")
        self.assertNotIn("nsit:begin", md)
        self.assertEqual(md, "# Mine\n\ntext\n")

    def test_claude_md_file_created_by_us_is_removed_when_empty(self):
        self.add_ok("--text", "Use pnpm", "--why", "lock")
        rid = ledger(self.root)["rules"][0]["id"]
        run_cli(self.root, "retire", rid, "--reason", "changed")
        self.assertFalse(os.path.exists(os.path.join(self.root, "CLAUDE.md")))

    def test_text_outside_block_is_never_touched(self):
        original = "# Mine\n\n- keep   odd   spacing\n\n\n- trailing\n"
        write(self.root, "CLAUDE.md", original)
        self.add_ok("--text", "Use pnpm", "--why", "lock")
        self.add_ok("--text", "Run lint", "--why", "ci")
        self.assertTrue(read(self.root, "CLAUDE.md").startswith(original))
        self.assertEqual(read(self.root, "CLAUDE.md").count("<!-- nsit:begin -->"), 1)

    def test_rules_md_lists_every_field(self):
        self.add_ok("--text", "Hold billing", "--why", "audit", "--who", "Lee", "--quote", "wait for audit",
                    "--tasks", "billing", "--until-tag", "v9", "--forbid-cmd", "^bill", "--block")
        md = read(self.root, ".claude/nsit/RULES.md")
        for frag in ("Hold billing", "**Why:** audit", "**Who:** Lee", '"wait for audit"', "tasks: billing",
                     "tag v9 exists", "mode: block", "**Violations:** 0", "**History:**", "created"):
            self.assertIn(frag, md)

    def test_orphan_rule_files_are_deleted(self):
        self.add_ok("--text", "Validate API input", "--why", "sec", "--paths", "src/api/**")
        write(self.root, ".claude/rules/nsit-old-orphan.md", "stale\n")
        write(self.root, ".claude/rules/mine.md", "user file\n")
        run_cli(self.root, "render")
        names = sorted(os.listdir(os.path.join(self.root, ".claude/rules")))
        self.assertIn("mine.md", names)
        self.assertNotIn("nsit-old-orphan.md", names)
        self.assertEqual(len([n for n in names if n.startswith("nsit-")]), 1)


class PlatformTests(unittest.TestCase):
    def sources(self):
        for base in (os.path.join(PLUGIN, "lib", "nsit"), os.path.join(PLUGIN, "bin")):
            for fn in sorted(os.listdir(base)):
                if fn.endswith(".py") or fn == "nsit":
                    path = os.path.join(base, fn)
                    with open(path) as f:
                        yield path, f.read()

    def test_python38_syntax(self):
        for path, src in self.sources():
            ast.parse(src, filename=path, feature_version=(3, 8))
            self.assertNotRegex(src, r"^\s*match\s+\S.*:\s*$", path)
            self.assertNotIn("removeprefix", src, path)
            self.assertNotIn("removesuffix", src, path)
            self.assertNotRegex(src, r"\)\s*\|\s*\{|\}\s*\|\s*\{", path)
            self.assertNotRegex(src, r"(def .*->\s*[\w\[\], ]+\s*\|\s*None)|(:\s*\w+\s*\|\s*None)", path)

    def test_stdlib_only(self):
        std = set(sys.stdlib_module_names) if hasattr(sys, "stdlib_module_names") else None
        for path, src in self.sources():
            tree = ast.parse(src)
            for node in ast.walk(tree):
                mods = []
                if isinstance(node, ast.Import):
                    mods = [a.name.split(".")[0] for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    mods = [node.module.split(".")[0]]
                for m in mods:
                    if std is not None and m != "nsit":
                        self.assertTrue(m in std, "%s imports non-stdlib %s" % (path, m))

    def test_hooks_json(self):
        with open(os.path.join(PLUGIN, "hooks", "hooks.json")) as f:
            cfg = json.load(f)["hooks"]
        self.assertEqual(sorted(cfg), ["PostToolUse", "PostToolUseFailure", "PreToolUse", "SessionStart", "Stop",
                                       "UserPromptSubmit"])
        for ev, groups in cfg.items():
            for g in groups:
                for h in g["hooks"]:
                    self.assertEqual(h["type"], "command")
                    self.assertEqual(h["timeout"], 10)
                    self.assertRegex(h["command"], r'^python3 "\$\{CLAUDE_PLUGIN_ROOT\}/bin/nsit" hook [a-z\-]+$')
        self.assertIn("Bash", cfg["PreToolUse"][0]["matcher"])
        self.assertEqual(cfg["PostToolUse"][0]["matcher"], "Bash|Edit|Write|MultiEdit")
        self.assertEqual(cfg["PostToolUseFailure"][0]["matcher"], "Bash")

    def test_every_hook_command_in_hooks_json_runs(self):
        root = make_repo()
        self.addCleanup(shutil.rmtree, root, True)
        with open(os.path.join(PLUGIN, "hooks", "hooks.json")) as f:
            cfg = json.load(f)["hooks"]
        env = env_for(root, {"CLAUDE_PLUGIN_ROOT": PLUGIN})
        for ev, groups in cfg.items():
            cmd = groups[0]["hooks"][0]["command"]
            p = subprocess.run(cmd, shell=True, cwd=root, env=env, input=json.dumps({"session_id": "s", "cwd": root}),
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
            self.assertEqual(p.returncode, 0, (ev, p.stderr))
            self.assertEqual(p.stderr.strip(), "", ev)


class SpeedTests(RepoCase):
    def test_hooks_are_fast(self):
        self.add_ok("--text", "Use pnpm", "--why", "lock", "--forbid-cmd", "^npm", "--block")
        for i in range(30):
            write(self.root, "src/f%d.ts" % i, "x")
        t = time.time()
        n = 6
        for i in range(n):
            pre_bash(self.root, "ls -la")
            prompt(self.root, "refactor the parser module please")
        per = (time.time() - t) / (2 * n)
        self.assertLess(per, 0.6, "average hook time %.3fs" % per)


if __name__ == "__main__":
    unittest.main()
