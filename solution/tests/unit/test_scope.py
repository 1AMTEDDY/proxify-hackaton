import os
import sys
import unittest

from helpers import *

sys.path.insert(0, LIB)
from nsit import scope  # noqa: E402


class GlobTests(unittest.TestCase):
    def test_patterns(self):
        cases = [
            ("src/api/**/*.ts", "src/api/a.ts", True), ("src/api/**/*.ts", "src/api/v1/deep/a.ts", True),
            ("src/api/**/*.ts", "src/api/a.js", False), ("src/api/**/*.ts", "src/other/a.ts", False),
            ("**/*.ts", "a.ts", True), ("**/*.ts", "x/y/a.ts", True), ("*.md", "docs/a/readme.md", True),
            ("/*.md", "README.md", True), ("/*.md", "docs/README.md", False),
            ("src/components/*.tsx", "src/components/A.tsx", True), ("src/components/*.tsx", "src/components/x/A.tsx", False),
            ("src/**/*.{ts,tsx}", "src/a/b.tsx", True), ("src/legacy/**", "src/legacy/a/b.py", True),
            ("src/legacy/", "src/legacy/a.py", True), ("src/legacy/**", "src/legacy2/a.py", False),
            ("migrations/*.sql", "migrations/001.sql", True), ("a?c.txt", "abc.txt", True), ("a?c.txt", "a/c.txt", False),
        ]
        for pat, path, want in cases:
            self.assertEqual(scope.glob_match(pat, path), want, (pat, path))

    def test_segments_and_prefixes(self):
        self.assertEqual(scope.split_segments("cd a && npm i; ls | wc -l"), ["cd a", "npm i", "ls", "wc -l"])
        self.assertEqual(scope.split_segments("echo 'a && b' && ls"), ["echo 'a && b'", "ls"])
        self.assertEqual(scope.command_segments("FOO=1 sudo npm ci"), ["npm ci"])


class ScopedInjectionTests(RepoCase):
    def edit(self, rel, session="sess-1", tool="Edit"):
        return pre_tool(self.root, tool, {"file_path": os.path.join(self.root, rel), "old_string": "a", "new_string": "b"},
                        session=session)

    def setUp(self):
        RepoCase.setUp(self)
        self.add_ok("--text", "API handlers must validate input with zod", "--why", "unvalidated input caused INC-42",
                    "--who", "Priya", "--quote", "all api handlers validate with zod", "--paths", "src/api/**/*.ts")

    def test_injected_on_matching_path_with_metadata(self):
        rc, parsed, out, err = self.edit("src/api/users.ts")
        c = ctx(parsed)
        self.assertIn("API handlers must validate input with zod", c)
        self.assertIn("INC-42", c)
        self.assertIn("Priya", c)
        self.assertIn("all api handlers validate with zod", c)
        self.assertNotIn("permissionDecision", parsed["hookSpecificOutput"])

    def test_not_injected_elsewhere(self):
        for rel in ("src/ui/button.tsx", "README.md", "src/api/readme.md"):
            rc, parsed, out, err = self.edit(rel)
            self.assertEqual(out.strip(), "", rel)

    def test_once_per_session_and_again_in_new_session(self):
        rc, parsed, out, err = self.edit("src/api/users.ts")
        self.assertTrue(out.strip())
        rc, parsed, out, err = self.edit("src/api/orders.ts")
        self.assertEqual(out.strip(), "")
        rc, parsed, out, err = pre_tool(self.root, "Read", {"file_path": os.path.join(self.root, "src/api/orders.ts")})
        self.assertEqual(out.strip(), "")
        rc, parsed, out, err = self.edit("src/api/users.ts", session="other-session")
        self.assertTrue(out.strip())

    def test_compact_resets_seen(self):
        self.edit("src/api/users.ts")
        session_start(self.root, source="compact")
        rc, parsed, out, err = self.edit("src/api/users.ts")
        self.assertTrue(out.strip())

    def test_read_tool_and_bash_path_mentions(self):
        rc, parsed, out, err = pre_tool(self.root, "Read", {"file_path": os.path.join(self.root, "src/api/x.ts")})
        self.assertIn("validate input with zod", ctx(parsed))
        rc, parsed, out, err = pre_bash(self.root, "sed -i s/a/b/ src/api/y.ts", session="s-b")
        self.assertIn("validate input with zod", ctx(parsed))
        rc, parsed, out, err = pre_bash(self.root, "ls src/ui", session="s-c")
        self.assertEqual(out.strip(), "")

    def test_path_rule_not_in_root_claude_md_but_in_rules_dir(self):
        self.assertFalse(os.path.exists(os.path.join(self.root, "CLAUDE.md")))
        names = os.listdir(os.path.join(self.root, ".claude/rules"))
        self.assertEqual(len(names), 1)
        self.assertTrue(names[0].startswith("nsit-"))

    def test_session_start_does_not_dump_scoped_text(self):
        rc, parsed, out, err = session_start(self.root)
        self.assertNotIn("validate input with zod", ctx(parsed))
        self.assertIn("1 scoped", ctx(parsed))


class CommandAndTaskScopeTests(RepoCase):
    def test_command_scoped_rule(self):
        self.add_ok("--text", "Run migrations with the wrapper script", "--why", "raw alembic skips audit logging",
                    "--commands", r"^alembic\b")
        rc, parsed, out, err = pre_bash(self.root, "cd db && alembic upgrade head")
        self.assertIn("wrapper script", ctx(parsed))
        rc, parsed, out, err = pre_bash(self.root, "alembic upgrade head")
        self.assertEqual(out.strip(), "")  # once per session
        rc, parsed, out, err = pre_bash(self.root, "git status", session="x")
        self.assertEqual(out.strip(), "")

    def test_task_keyword_injection_on_prompt(self):
        self.add_ok("--text", "Payments code needs two reviewers", "--why", "PCI audit", "--who", "Lee",
                    "--tasks", "payment,billing")
        rc, parsed, out, err = prompt(self.root, "Please refactor the Billing service to use async")
        c = ctx(parsed)
        self.assertIn("Payments code needs two reviewers", c)
        self.assertIn("PCI audit", c)
        self.assertIn("Lee", c)
        rc, parsed, out, err = prompt(self.root, "Also tweak billing again")
        self.assertNotIn("two reviewers", ctx(parsed))  # once per session
        rc, parsed, out, err = prompt(self.root, "Rename the button component", session="z")
        self.assertEqual(out.strip(), "")
        rc, parsed, out, err = prompt(self.root, "the prepayments table is odd", session="z2")
        self.assertEqual(out.strip(), "")  # word boundary: "prepayments" != "payment"

    def test_task_rule_never_in_claude_md(self):
        self.add_ok("--text", "Payments code needs two reviewers", "--why", "PCI audit", "--tasks", "payment")
        self.assertFalse(os.path.exists(os.path.join(self.root, "CLAUDE.md")))


if __name__ == "__main__":
    unittest.main()
