"""Round 3 (audit items 1, 2, 3): secrets in plain words and flag forms never reach disk."""
import json
import os
import sys
import time
import unittest

from helpers import *

sys.path.insert(0, LIB)
from nsit import redact  # noqa: E402

# (text containing the secret, the secret itself)
PROSE = [
    ("the db password is hunter", "hunter"),
    ("the db password is swordfish", "swordfish"),
    ("our passphrase is mango", "mango"),
    ("the token is zebra99", "zebra99"),
    ("the api key is walrus", "walrus"),
    ("set the apikey to quokka7", "quokka7"),
    ("use the apikey to quokka8", "quokka8"),
    ("please use key narwhal for it", "narwhal"),
]
FLAGS = [
    ("mysql -psecret123abc -h db", "secret123abc"),
    ("mysql -u root -pplainword db", "plainword"),
    ("sshpass -p hunter3 ssh me@host", "hunter3"),
    ("docker login -u me -p s3cr3tw reg.example.com", "s3cr3tw"),
    ("docker login --username me --password lobster reg.example.com", "lobster"),
    ("deploy --password falcon9 now", "falcon9"),
    ("deploy --password=falcon8 now", "falcon8"),
    ("deploy --token otter123 now", "otter123"),
    ("deploy --api-key=heron456 now", "heron456"),
    ("deploy --db-secret panda789 now", "panda789"),
]


class RedactFormTests(unittest.TestCase):
    def test_prose_forms(self):
        for text, secret in PROSE:
            out = redact.redact(text)
            self.assertNotIn(secret, out, text)
            self.assertIn("[REDACTED]", out, text)

    def test_flag_forms(self):
        for text, secret in FLAGS:
            out = redact.redact(text)
            self.assertNotIn(secret, out, text)

    def test_redacted_command_stays_usable(self):
        self.assertEqual(redact.redact("mysql -psecret123abc -h db"), "mysql -p[REDACTED] -h db")
        self.assertEqual(redact.redact("sshpass -p hunter3 ssh me@host"), "sshpass -p [REDACTED] ssh me@host")
        self.assertEqual(redact.redact("deploy --token otter123 now"), "deploy --token [REDACTED] now")
        self.assertEqual(redact.redact("the db password is swordfish."), "the db password is [REDACTED].")

    def test_innocent_commands_untouched(self):
        for s in ("mkdir -p dir/sub", "tar -pxf a.tar", "psql -p 5432 -h x", "docker login --password-stdin reg.io",
                  "mysql -p -h db", "ls -p", "the token is expired", "the password is hashed with bcrypt",
                  "the key is to keep it simple", "use key bindings", "npm install --save-dev x",
                  "git commit --no-verify -m x", "mysql -p[REDACTED] -h db"):
            self.assertEqual(redact.redact(s), s, s)


class RedactSpeedTests(unittest.TestCase):
    def test_long_adversarial_inputs_are_fast(self):
        cases = ["a." * 15000, "a" * 40000, "token-" * 10000, "password." * 8000, ("a" * 39 + "token") * 1000,
                 "key:" * 20000, "--token " * 8000, "password is " * 5000, "abc " * 100000 + "password=hunter22",
                 "mysql " + "-p " * 5000, "sshpass " + "-p " * 5000, "a.b://" * 5000, "x:" * 20000 + "token="]
        for t in cases:
            t0 = time.time()
            redact.redact(t)
            self.assertLess(time.time() - t0, 3.0, t[:20])

    def test_long_input_still_redacts_secrets(self):
        t = "filler words here " * 5000 + "password=hunter22xx " + "more filler " * 5000
        out = redact.redact(t)
        self.assertNotIn("hunter22xx", out)
        self.assertEqual(len(redact.redact("x" * 100000)), 100000)

    def test_failure_hook_fast_with_huge_error(self):
        root = make_repo()
        self.addCleanup(__import__("shutil").rmtree, root, True)
        t0 = time.time()
        rc, parsed, out, err = post_fail(root, "npm test", "Exit code 1\n" + "a." * 40000 + " password is hunter")
        self.assertEqual(rc, 0)
        self.assertLess(time.time() - t0, 8.0)
        self.assertNotIn("hunter", read(root, ".claude/nsit/state/failures.jsonl"))


class WritePathTests(RepoCase):
    def assert_clean(self, secret):
        for p in all_files(self.root):
            with open(p, "rb") as f:
                self.assertNotIn(secret.encode(), f.read(), "%s leaked into %s" % (secret, p))

    def test_prompt_paths(self):
        for text, secret in PROSE:
            prompt(self.root, "From now on %s, use it always because ops said so." % text)
            self.assert_clean(secret)
        for text, secret in FLAGS:
            prompt(self.root, "Remember: always run `%s` here because that is how we deploy." % text)
            self.assert_clean(secret)

    def test_cli_add_paths(self):
        for text, secret in PROSE + FLAGS:
            run_cli(self.root, "add", "--text", "Run the deploy as follows: " + text, "--why", "ops: " + text,
                    "--quote", text)
            self.assert_clean(secret)

    def test_cli_learn_paths(self):
        for text, secret in FLAGS:
            rc, out, err = run_cli(self.root, "learn", "--failed", text, "--works", "make deploy-safe", "--why",
                                   "the flag form leaks; " + text, "--quote", text)
            self.assert_clean(secret)
            rc, out, err = run_cli(self.root, "learn", "--failed", "make deploy-bad", "--works", text,
                                   "--why", "use this one", "--warn")
            self.assert_clean(secret)

    def test_failure_hook_paths(self):
        for i, (text, secret) in enumerate(FLAGS):
            post_fail(self.root, text, "Exit code 1\naccess denied. " + PROSE[i % len(PROSE)][0], session="s%d" % i)
            self.assert_clean(secret)
            self.assert_clean(PROSE[i % len(PROSE)][1])

    def test_auto_lesson_path(self):
        for i, (text, secret) in enumerate(FLAGS):
            sid = "al%d" % i
            post_fail(self.root, text, "Exit code 1\nboom", session=sid)
            post_ok(self.root, text.split()[0] + " --version", session=sid)
            self.assert_clean(secret)

    def test_redacted_command_makes_a_usable_lesson(self):
        rc, out, err = run_cli(self.root, "learn", "--failed", "mysql -psecret123abc -h db", "--works",
                               "mysql --defaults-file=~/.my.cnf -h db", "--why", "the password prompt hangs in CI")
        self.assertEqual(rc, 0, err)
        rule = [r for r in ledger(self.root)["rules"] if r["type"] == "lesson"][0]
        self.assertIn("mysql -p[REDACTED] -h db", rule["text"])
        self.assertIsNotNone(rule.get("enforce"))
        self.assert_clean("secret123abc")


if __name__ == "__main__":
    unittest.main()
